"""The assistant's three read tools over the published ontology. They run as the member who asks (RLS, _live) and see no
more than a dataset's sample does: values of names, addresses and free text are masked (text keys too; an integer key is a
number and passes, as it does in the sample). A masked property can be searched only for whole words the member wrote, or filters would spell the hidden values out one guess at a time. The member
gets the objects themselves as buttons. The assistant wraps what run() returns as untrusted data.
"""
import re
import uuid
from collections.abc import Callable
from urllib.parse import urlencode

from sqlalchemy import text

from .db import tenant_session
from .errors import UdcpError
from .ontology import OPS, Live, _key, _live
from .ontology_model import Definition, ObjectType, Property

ITEMS, GROUPS, BUTTONS = 20, 20, 6
HOW = ("count", "sum", "avg", "min", "max")
_obj = {"type": "object", "additionalProperties": False}
_WHERE = {"type": "array", "items": {**_obj, "properties": {
    "property": {"type": "string"}, "op": {"type": "string", "enum": list(OPS)}, "value": {"type": "string"}}, "required": ["property", "op", "value"]}}
TOOLS = [
    {"name": "describe_ontology",
     "description": "게시된 온톨로지(고객, 주문처럼 업무 말로 정리한 객체)의 종류, 속성, 관계, 개수. 업무 대상에 대한 질문이면 먼저 부른다.",
     "input_schema": {**_obj, "properties": {}, "required": []}},
    {"name": "find_objects",
     "description": "객체를 찾는다. 이름은 describe_ontology의 name을 쓴다. where는 모두 맞아야 한다. sort는 속성 또는 -속성, 없으면 빈 문자열. "
                    "이어진 객체를 보려면 from_ref에 앞 결과의 ref, link에 관계 name을 넣고, 아니면 둘 다 빈 문자열. 개수와 합계는 이 결과로 세지 말고 summarize_objects로 구한다.",
     "input_schema": {**_obj, "properties": {"type": {"type": "string"}, "where": _WHERE, "sort": {"type": "string"},
                                              "from_ref": {"type": "string"}, "link": {"type": "string"}},
                      "required": ["type", "where", "sort", "from_ref", "link"]}, "strict": True},
    {"name": "summarize_objects",
     "description": "모든 객체로 개수, 합계, 평균, 최소, 최대를 센다. how가 count면 measure는 빈 문자열. group_by는 속성, 날짜속성:month, 날짜속성:year, "
                    "관계 name(가리키는 대상별, 예: 고객별 주문 수) 또는 빈 문자열(전체). 결과가 큰 것부터 20개까지.",
     "input_schema": {**_obj, "properties": {"type": {"type": "string"}, "where": _WHERE, "how": {"type": "string", "enum": list(HOW)},
                                              "measure": {"type": "string"}, "group_by": {"type": "string"}},
                      "required": ["type", "where", "how", "measure", "group_by"]}, "strict": True},
]
NAMES = {t["name"] for t in TOOLS}
# what may follow a word in Korean and still leave it the word the member wrote: 김하나의, 김하나님에게, 1042번
_ENDING = "(?:님|씨|번)?(?:이|가|은|는|을|를|의|에|와|과|랑|이랑|도|만|로|으로|에서|에게|한테|께|부터|까지|이고|인)?"


def flagged(d: Definition, dataset_id) -> set[str]:
    """Columns of a dataset that any object type marks as personal: the flag is about the column, whoever reads it."""
    return {p.source_column for o in d.object_types if str(o.dataset_id) == str(dataset_id)
            for p in o.properties if p.pii and p.source_column}


def flagged_columns(ctx, dataset_id) -> set[str]:
    try:
        return flagged(_live(ctx).d, dataset_id)
    except UdcpError as e:
        if e.code != "VAL.NOT_FOUND":  # nothing published: nothing marked
            raise
        return set()


def _wrote(value: str, said: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(value.lower())}{_ENDING}(?!\w)", said.lower()) is not None


class _Reader:
    def __init__(self, live: Live, seen: dict, proposals: list, safe: Callable):
        self.live, self.seen, self.proposals, self._safe = live, seen, proposals, safe
        self.buttons: list[dict] = []
        self._shown: dict[uuid.UUID, set[str]] = {}

    def shown(self, o: ObjectType) -> set[str]:
        """Properties whose values may go to the AI provider: what the dataset's own profile allows, minus personal ones."""
        if o.id not in self._shown:
            self.profile([o])
        return self._shown[o.id]

    def profile(self, types: list[ObjectType]) -> None:
        with tenant_session(self.live.tid) as s:
            vs = {v.id: v for v in s.execute(text("select id, fields, row_count from platform.dataset_versions where id = any(:i)"),
                                             {"i": [self.live.bound[o.id].dataset_version_id for o in types]})}
        for o in types:
            if (v := vs.get(self.live.bound[o.id].dataset_version_id)) is None:  # replaced since this answer began
                raise UdcpError("CONFLICT.CURSOR_EXPIRED", "the bound version is gone")
            columns = self._safe(v.fields or [], v.row_count) - flagged(self.live.d, o.dataset_id)
            plain = {p.api_name for p in o.properties if p.source_column in columns}
            self._shown[o.id] = plain | {p.api_name for p in o.properties if p.derived and {p.derived.a, p.derived.b or p.derived.a} <= plain and not p.pii}

    def tests(self, o: ObjectType, where) -> list[tuple[str, str, str]]:
        out, said = [], self.seen.get("user_text", "")
        for w in (where or [])[:10]:
            name, op, value = str(w["property"]), str(w["op"]), str(w.get("value") or "")[:200]
            if op not in OPS:
                raise ValueError(op)
            if name in {p.api_name for p in o.properties} - self.shown(o) and op not in ("empty", "not_empty") \
                    and (op not in ("eq", "contains") or len(value) < 2 or not _wrote(value, said)):
                raise Masked(name)
            out.append((name, op, value))
        return out

    def sent(self, o: ObjectType) -> None:
        """Values of this object type go to the AI provider: its dataset belongs in the audit record."""
        self.seen["datasets"].append(str(o.dataset_id))

    def visible(self, o: ObjectType, name: str) -> str:
        if name in {p.api_name for p in o.properties} - self.shown(o):
            raise Masked(name)
        return name

    def ref(self, o: ObjectType, x: dict, note: str = "") -> str:
        """A name the model can use for one object instead of its key; the member gets it as a button."""
        refs = self.seen.setdefault("objects", {})
        ref = next((r for r, k in refs.items() if k == (o.api_name, x["key"])), None)
        if ref is None:
            ref = f"{o.api_name}#{len(refs) + 1}"
            refs[ref] = (o.api_name, x["key"])
        self.buttons.append({"label": (x["title"][:34] + note)[:40], "kind": "open",
                             "value": "/app/ontology?" + urlencode({"type": o.api_name, "key": x["key"]})})
        return ref

    def item(self, o: ObjectType, x: dict) -> dict:
        shown = self.shown(o)
        return {"ref": self.ref(o, x), "properties": {k: v if k in shown or v is None else "••••" for k, v in x["properties"].items()},
                "breaks_rules": [v["label"] for v in x["violations"]]}

    def card(self, o: ObjectType) -> None:
        """One card per answer: the objects of the last lookup that found some."""
        if not self.buttons:
            return
        self.proposals[:] = [p for p in self.proposals if p["id"] != self.seen.get("objects_card")]
        self.seen["objects_card"] = uuid.uuid4().hex
        self.proposals.append({"id": self.seen["objects_card"], "type": "choices",
                               "input": {"question": f"찾은 {o.label}", "options": self.buttons[:BUTTONS]}})


class Masked(Exception):
    pass


def run(ctx, name: str, args: dict, proposals: list, seen: dict, safe: Callable) -> tuple[object, str]:
    """(payload for _untrusted, a line for the model). Raises UdcpError, or ValueError/KeyError for malformed arguments."""
    try:
        live = _live(ctx)
    except UdcpError as e:
        if e.code != "VAL.NOT_FOUND":
            raise
        return {"published": False}, "게시된 온톨로지가 아직 없습니다. 온톨로지 화면에서 초안을 만들고 게시하면 물어볼 수 있다고 안내하세요."
    r = _Reader(live, seen, proposals, safe)
    try:
        return {"describe_ontology": _describe, "find_objects": _find, "summarize_objects": _summarize}[name](r, args)
    except Masked as e:
        return {"masked": str(e)}, ("이 속성의 값은 가려져 있습니다. 사용자가 대화에서 쓴 두 글자 이상의 단어 그대로, eq나 contains로만 찾을 수 있고, 정렬하거나 묶을 수 없습니다. "
                                    "대상별로 묶으려면 관계 name을 group_by에 쓰세요.")


def _describe(r: _Reader, _args) -> tuple[object, str]:
    d, name = r.live.d, {o.id: o.api_name for o in r.live.d.object_types}
    r.profile(d.object_types)

    def prop(o: ObjectType, p: Property) -> str:
        return f"{p.api_name}: {p.label} ({p.type}{', ' + p.unit if p.unit else ''}{'' if p.api_name in r.shown(o) else ', 값 가려짐'})"
    return {"published": True, "objects": [
        {"name": o.api_name, "label": o.label, "about": o.description[:200], "count": r.live.bound[o.id].row_count, "truncated": r.live.bound[o.id].truncated,
         "properties": [prop(o, p) for p in o.properties[:25]], "more_properties": max(0, len(o.properties) - 25),
         "links": [{"name": x.api_name, "label": x.label, "to": name[x.to_id] if x.from_id == o.id else name[x.from_id],
                    "one": x.from_id == o.id or x.cardinality == "1:1"} for x in d.link_types if o.id in (x.from_id, x.to_id)]}
        for o in d.object_types]}, "truncated가 true면 원본의 일부만 있다는 뜻이니 답에 함께 말하세요."


NOTE = ("••••로 가린 값은 사용자 화면에 버튼으로 이름과 함께 나옵니다. 가린 값을 지어내지 말고 '아래에서 열어 볼 수 있어요'라고 안내하세요. "
        "ref는 다음 도구 호출에만 쓰고 답에는 적지 마세요.")


def _find(r: _Reader, args) -> tuple[object, str]:
    live, ref, link = r.live, str(args.get("from_ref") or ""), str(args.get("link") or "")
    eq, whole = [], True
    if ref:
        if ref not in r.seen.get("objects", {}):
            raise ValueError("ref")
        kind, key = r.seen["objects"][ref]
        start = live.object(kind)
        r.sent(start)
        o, mine, theirs, _ = live.other_end(start, link)
        opened, view = live.open(start)
        with opened as con:
            values = view.raw(con, _key(start, key), mine)
        whole = live.whole(start)
        if values is None or None in values:
            return {"total": 0, "items": []}, "이어진 객체가 없습니다."
        eq = list(zip(theirs, values))
    else:
        o = live.object(str(args["type"]))
    tests, sort = r.tests(o, args.get("where")), str(args.get("sort") or "")
    if sort:
        r.visible(o, sort.removeprefix("-"))
    opened, view = live.open(o)
    with opened as con:
        items, total = view.fetch(con, eq=eq, where=tests, sort=sort or None, limit=ITEMS)
    r.sent(o)
    out = {"type": o.api_name, "total": total, "items": [r.item(o, x) for x in items], "all_rows_read": whole and live.whole(o)}
    r.card(o)
    return out, NOTE


def _summarize(r: _Reader, args) -> tuple[object, str]:
    live, o = r.live, r.live.object(str(args["type"]))
    how, measure, by = str(args["how"]), str(args.get("measure") or ""), str(args.get("group_by") or "")
    if how not in HOW:
        raise ValueError(how)
    if how != "count":
        r.visible(o, measure)
    tests, name, _, part = r.tests(o, args.get("where")), *by.partition(":")
    link = next((x for x in live.d.link_types if x.api_name == by and x.from_id == o.id), None)
    if link:
        group = [(next(p.api_name for p in o.properties if p.source_column == c.from_column), "") for c in link.on]
    elif part not in ("", "month", "year"):
        raise ValueError(by)
    else:
        group = [(r.visible(o, name), part)] if by else []
    opened, view = live.open(o)
    with opened as con:
        rows, groups = view.summary(con, where=tests, group=group, how=how, measure=measure or None, limit=GROUPS)
    r.sent(o)
    out = {"type": o.api_name, "how": how, "all_rows_read": live.whole(o), "groups_in_all": groups}
    if not link:
        return out | {"groups": [{"value": v[0] if by else None, "objects": v[-2], "result": v[-1]} for v in rows]}, "결과는 모든 객체로 센 값입니다."
    target, done = live.d.object(link.to_id), []
    r.sent(target)
    opened, view = live.open(target)
    with opened as con:
        for *values, n, result in rows:
            hit = view.fetch(con, eq=[(c.to_column, v) for c, v in zip(link.on, values)], limit=1)[0] if None not in values else []
            shown = f"{result:,.10g}" if isinstance(result, float) else f"{result:,}" if isinstance(result, int) else str(result)
            done.append({**(r.item(target, hit[0]) if hit else {"ref": None, "note": "가리키는 대상이 비어 있거나 없음"}), "objects": n, "result": result})
            if hit:
                r.buttons[-1]["label"] = f"{hit[0]['title'][:24]} · {shown}"[:40]
    r.card(target)
    return out | {"groups": done}, "결과는 모든 객체로 센 값입니다. " + NOTE
