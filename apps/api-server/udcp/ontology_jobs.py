"""Background jobs of the ontology manager (ADR-0019 §4, §5): extract proposals, check a draft, rebind refreshed data.

All run under tenant_session (udcp_app, RLS). Results land in one transaction that holds the workspace's ontology lock
and is fenced by the job's lease, and only if what they were computed from is still what is there.
"""
import json
import re
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone
from functools import partial

from sqlalchemy import text

from .audit import record
from .auth import Principal, TenantCtx
from .db import tenant_session
from .errors import UdcpError
from .objindex import budget, connect
from .ontology import index_columns, index_of, lock, most, new_draft, open_draft, published_row, quality, tidy
from .ontology_extract import Source, by_rules, with_ai
from .ontology_model import MAX_DEFINITION, Definition, LinkType, ObjectType
from .ontology_sql import View, inclusion, key_problems
from .state_machine import transition

BUDGET = 600  # seconds of index builds and scans per job; the worker's deadline is 900 and counts as a crash
AI_UNTIL = 660  # seconds into an extraction after which no AI call (up to 180 s) starts
ISSUES = 200  # errors, and warnings, kept in a check's answer
PROPOSED = 2 * MAX_DEFINITION  # bytes of proposals one draft holds, decided ones included
NEWEST = """select distinct on (v.dataset_id) v.dataset_id, v.id, v.data_key, v.row_count, v.fields, v.truncated,
                   d.name, d.connection_id, d.source
            from platform.dataset_versions v join platform.datasets d on d.id = v.dataset_id
            order by v.dataset_id, v.created_at desc"""


def _fence(s, job) -> None:
    """A run that lost its lease (reaper, deadline) must not write: another run may already have."""
    lock(s, job.tenant_id)
    if s.execute(text("select 1 from platform.jobs where id = :j and lease_owner = :me and lease_until > now()"),
                 {"j": job.id, "me": job.owner}).first() is None:
        raise UdcpError("CONFLICT.STATE_CHANGED", "lease lost before the result was stored")


def _newest(tid) -> dict:
    with tenant_session(tid) as s:
        return {v.dataset_id: v for v in s.execute(text(NEWEST))}


# ---- extract -----------------------------------------------------------------------------------------------------

_FROM = re.compile(r'^\s*select\b[^;]*?\bfrom\s+"?(?:(\w+)"?\."?)?(\w+)"?\s*(?:(?:where|order\s+by|limit)\b[^;]*)?;?\s*$', re.I | re.S)


def _table_of(sql: str | None) -> str | None:
    """'schema.table' when the query plainly reads one table; joins and subqueries name none."""
    m = _FROM.match(sql or "")
    if not m or re.search(r"\b(join|union)\b|\(\s*select", sql, re.I):
        return None
    return f"{m.group(1) or 'public'}.{m.group(2)}"


def _foreign_keys(tid, versions: dict) -> dict[uuid.UUID, list[dict]]:
    """Catalog foreign keys between datasets that each read one table of the same connection."""
    table = {(v.connection_id, _table_of(v.source.get("sql"))): did for did, v in versions.items() if v.connection_id}
    with tenant_session(tid) as s:
        catalogs = s.execute(text("select id, catalog from platform.connections where id = any(:c) and catalog is not null"),
                             {"c": list({c for c, t in table if t})}).all()
    out: dict[uuid.UUID, list[dict]] = {}
    for c in catalogs:
        for g in c.catalog.get("groups") or []:
            for i in g.get("items") or []:
                did = table.get((c.id, f"{g['name']}.{i['name']}"))
                for fk in i.get("fks") or [] if did else []:
                    if ref := table.get((c.id, fk["ref"])):
                        out.setdefault(did, []).append({"cols": fk["cols"], "ref_dataset": ref, "ref_cols": fk["ref_cols"]})
    return out


def _same_link(p: dict) -> tuple:
    return p["from_id"], p["to_id"], tuple((c["from_column"], c["to_column"]) for c in p["on"])


def _sources(tid, versions: dict, wanted: set, known: set, fks: dict) -> tuple[list[Source], list[dict]]:
    """(datasets to read, those that cannot be)"""
    sources, skipped = [], []
    for did, v in versions.items():
        if wanted and did not in wanted and did not in known:
            continue
        opener = partial(_open, tid, v)
        try:
            if not v.row_count or not v.fields:
                raise UdcpError("DATA.NO_RECORDS", "no rows")
            opener([])  # also refuses what is too big for an index
        except UdcpError as e:
            if e.entry["retryable"] or e.code == "VAL.ONTOLOGY_TOO_SLOW":
                raise
            skipped.append({"dataset_id": str(did), "name": v.name, "error_code": e.code})
            continue
        sources.append(Source(did, v.name, v.id, v.fields, v.row_count, v.truncated, opener, fks.get(did, [])))
    return sources, skipped


def _fitting(items: list[dict], skipped: list[dict], room: int) -> list[dict]:
    """Proposals that together fit in one definition; an object that does not is reported with its links and rules left out."""
    keep, out = [], set()
    for i in items:
        p = i["proposed"]
        size = len(json.dumps(p, ensure_ascii=False).encode())
        if size > room or out & {p.get("from_id"), p.get("to_id"), p.get("object_type_id")}:
            if i["kind"] == "object":
                out.add(p["id"])
                skipped.append({"dataset_id": p["dataset_id"], "name": i["evidence"]["dataset"], "error_code": "VAL.ONTOLOGY_TOO_BIG"})
            continue
        room -= size
        keep.append(i)
    return keep


def extract(job) -> dict:
    """payload: dataset_ids (empty: all), ai, by. New proposals replace the undecided ones about the same datasets;
    what a person accepted, edited or rejected in this draft stays and is not proposed again."""
    tid, wanted = job.tenant_id, {uuid.UUID(d) for d in job.payload.get("dataset_ids") or []}
    by = job.payload["by"]
    versions = _newest(tid)
    with tenant_session(tid) as s:
        r = open_draft(s) or published_row(s)
        role = s.execute(text("select role from platform.memberships where user_sub = :u"), {"u": by}).scalar()
        base = Definition.model_validate(r.definition) if r else Definition()
    if role not in ("owner", "admin", "editor"):
        raise UdcpError("PERM.DENIED", "the person who asked may no longer edit")
    known = {o.dataset_id for o in base.object_types}
    fks = _foreign_keys(tid, versions)
    start = time.monotonic()
    with budget(start + BUDGET):
        sources, skipped = _sources(tid, versions, wanted, known, fks)
        items = by_rules(sources, base)
    ai = {"calls": 0, "dropped": 0, "error_code": None, "not_sent": []}
    if job.payload.get("ai", True) and items:
        from .assistant import complete
        ctx = TenantCtx(tid, role, Principal(by, None))

        def ask(system: str, user: str) -> str:
            if time.monotonic() > start + AI_UNTIL:
                raise UdcpError("AI.PROVIDER_UNAVAILABLE", "no time left for an AI call")
            return complete(ctx, None, system, user)[0]
        ai = with_ai(items, sources, ask)
    covered = {s.dataset_id for s in sources}
    with tenant_session(tid) as s:
        _fence(s, job)
        v = open_draft(s) or new_draft(s, tid, by, base, job.trace_id)
        now = Definition.model_validate(v.definition)
        olds = s.execute(text("select * from platform.ontology_proposal_items where ontology_version_id = :v and state <> 'SUPERSEDED'"),
                         {"v": v.id}).all()
        decided = [o for o in olds if o.state != "PROPOSED"]
        superseded = 0
        fresh = {i["proposed"]["id"] for i in items if i["kind"] == "object"}
        looked_at = fresh | {str(o.id) for o in now.object_types if o.dataset_id in covered}
        for o in olds:
            p = o.proposed
            again = {p["from_id"], p["to_id"]} <= looked_at if o.kind == "link" else p.get("object_type_id", p.get("id")) in fresh
            if o.state == "PROPOSED" and again:
                transition(s, "ontology_proposal_item", o.id, "SUPERSEDED", expected_version=o.row_version, actor_type="system",
                           actor_id="worker", reason_code="extract.superseded", trace_id=job.trace_id)
                superseded += 1
        # decided meanwhile, or put in by hand: not proposed twice
        have = {str(o.dataset_id) for o in now.object_types} | {o.proposed["dataset_id"] for o in decided if o.kind == "object"}
        links = {_same_link(x.model_dump(mode="json")) for x in now.link_types} | {_same_link(o.proposed) for o in decided if o.kind == "link"}
        gone = {i["proposed"]["id"] for i in items if i["kind"] == "object" and i["proposed"]["dataset_id"] in have}
        keep = [i for i in items if not (i["kind"] == "object" and i["proposed"]["id"] in gone
                                         or i["kind"] == "link" and _same_link(i["proposed"]) in links
                                         or i["kind"] == "rule" and i["proposed"]["object_type_id"] in gone)]
        held = sum(len(json.dumps(o.proposed, ensure_ascii=False).encode()) for o in decided)
        keep = _fitting(keep, skipped, min(MAX_DEFINITION, PROPOSED - held))
        tidy(s)
        if keep:
            s.execute(text("""insert into platform.ontology_proposal_items (tenant_id, ontology_version_id, kind, origin, proposed, evidence)
                values (:t, :v, :k, :o, cast(:p as jsonb), cast(:e as jsonb))"""),
                [{"t": tid, "v": v.id, "k": i["kind"], "o": i["origin"], "p": json.dumps(i["proposed"], ensure_ascii=False),
                  "e": json.dumps(i["evidence"], ensure_ascii=False, default=str)} for i in keep])
        record(s, tid, "system:worker", "ontology.extracted", "ontology_version", str(v.id), {"proposed": len(keep), "by": by}, job.trace_id)
    return {"draft_id": str(v.id), "proposed": len(keep), "superseded": superseded, "skipped": skipped, "ai": ai}


def _open(tid, v, columns: list) -> str:
    return index_of(tid, v, columns, wait=None)


# ---- checks ------------------------------------------------------------------------------------------------------

def _issue(code: str, message: str, target, prop: str | None = None, count: int | None = None) -> dict:
    return {"code": code, "message": message, "target_id": str(target.id), "property": prop, "count": count}


def _cols(v) -> list[str]:
    return [f["name"] for f in v.fields or []]


def _check_object(tid, d: Definition, o: ObjectType, v) -> tuple[list[dict], list[dict]]:
    """(errors, warnings) of one object type over every row of a dataset version: columns there, types right, key filled
    and unique, link targets unique. The index the reads need is built on the way."""
    cols = [f["name"] for f in v.fields or []]
    needed = {p.source_column: p for p in o.properties if p.source_column}
    if missing := [p for c, p in needed.items() if c not in cols]:
        return [_issue("SCHEMA.MISMATCH", f"{o.label}: '{p.source_column}' 열이 새 데이터에 없어요.", o, p.api_name) for p in missing], []
    errors, warnings = [], []
    view = View(o, cols)
    unique = {tuple(c.to_column for c in x.on) for x in d.link_types if x.to_id == o.id} | \
             {tuple(c.from_column for c in x.on) for x in d.link_types if x.from_id == o.id and x.cardinality == "1:1"}
    with closing(connect(index_of(tid, v, index_columns(d, o), wait=None))) as con:
        for p in o.properties:
            if p.derived or not (bad := view.mistyped(con, p)):
                continue
            filled = view.count_values(con, p.api_name)
            if bad * 2 > filled:
                errors.append(_issue("SCHEMA.MISMATCH", f"{o.label}: '{p.label}' 값 대부분이 정한 형식과 달라요.", o, p.api_name, bad))
            else:
                warnings.append(_issue("DATA.TYPE_ERROR", f"{o.label}: '{p.label}' 값 {bad:,}개가 정한 형식과 달라요.", o, p.api_name, bad))
        empty, dup = key_problems(con, [cols.index(c) for c in o.key])
        if empty:
            errors.append(_issue("DATA.REQUIRED_MISSING", f"{o.label}: 키가 비어 있는 행이 {empty:,}개 있어요.", o, None, empty))
        if dup:
            errors.append(_issue("DATA.DUPLICATE", f"{o.label}: 같은 키를 쓰는 행이 있어요(겹친 키 {dup:,}개). 다른 열을 키로 골라 주세요.", o, None, dup))
        for group in unique - {tuple(o.key)}:
            if n := key_problems(con, [cols.index(c) for c in group])[1]:
                errors.append(_issue("DATA.DUPLICATE", f"{o.label}: 관계에 쓰는 '{', '.join(group)}' 값이 겹쳐요({n:,}개). 한 객체만 가리킬 수 있어야 해요.", o, None, n))
        for r in o.rules:
            if n := view.count_violations(con, r):
                warnings.append(_issue("DATA.INTEGRITY_VIOLATION", f"{o.label}: '{r.label}' 규칙에 맞지 않는 객체가 {n:,}개 있어요.", o, r.property, n)
                                | {"rule_id": str(r.id)})
    if v.truncated is not False:
        warnings.append(_issue("DATA.TRUNCATED", f"{o.label}: " + ("원본의 일부 행만 가져왔어요. 빠진 객체가 있어요." if v.truncated else
                                                                "원본을 전부 가져왔는지 알 수 없어요. 데이터를 새로고침하면 확인돼요."), o))
    return errors, warnings


def _check_link(tid, d: Definition, x: LinkType, va, vb) -> tuple[dict, list[dict]]:
    """(LinkCheck, warnings): how many rows of version va find their object in vb."""
    a, b = d.object(x.from_id), d.object(x.to_id)
    ca, cb = _cols(va), _cols(vb)
    paths = [_open(tid, v, list(index_columns(d, o))) for v, o in ((va, a), (vb, b))]
    filled, hit = inclusion(*paths, [ca.index(c.from_column) for c in x.on], [cb.index(c.to_column) for c in x.on], connect)
    whole = va.truncated is False and vb.truncated is False
    return ({"link_id": str(x.id), "rows": filled, "matched": hit, "verified": whole},
            [_issue("DATA.INTEGRITY_VIOLATION", f"{x.label}: {a.label} {filled - hit:,}개가 가리키는 {b.label}을(를) 찾지 못했어요."
                    + ("" if whole else " 데이터가 잘려서 생긴 것일 수 있어요(미검증)."), x, None, filled - hit)] if filled > hit else [])


def _checked(tid, d: Definition) -> dict:
    versions = _newest(tid)
    errors, warnings, bindings, links = [], [], {}, []
    if not d.object_types:
        errors.append({"code": "VAL.INVALID_INPUT", "message": "승인한 객체가 아직 없어요. 객체를 하나 이상 승인해 주세요."})
    for o in d.object_types:
        v = versions.get(o.dataset_id)
        if v is None or not v.row_count:
            errors.append(_issue("DATA.NO_RECORDS", f"{o.label}: 연결된 데이터가 없거나 비어 있어요.", o))
            continue
        try:
            e, w = _check_object(tid, d, o, v)
        except UdcpError as x:
            if x.code not in ("VAL.ONTOLOGY_DATA_TOO_BIG", "VAL.ONTOLOGY_CELL_TOO_BIG"):
                raise
            e, w = [_issue(x.code, f"{o.label}: {x.entry['ko']}", o)], []
        errors += e
        warnings += w
        bindings[str(o.id)] = str(v.id)
    for x in d.link_types if not errors else []:
        found, w = _check_link(tid, d, x, *(versions[d.object(i).dataset_id] for i in (x.from_id, x.to_id)))
        links.append(found)
        warnings += w
    return {"checked_at": datetime.now(timezone.utc).isoformat(), "ok": not errors, "bindings": bindings, "errors": most(errors, ISSUES),
            "warnings": most(warnings, ISSUES), "links": links}


def validate(job) -> dict:
    """payload: version_id, row_version. The answer is dropped when the draft changed meanwhile."""
    tid, vid, rv = job.tenant_id, uuid.UUID(job.payload["version_id"]), job.payload["row_version"]

    def draft(s):
        return s.execute(text("""select id, state, definition from platform.ontology_versions
            where id = :i and row_version = :r and state in ('DRAFT', 'READY')"""), {"i": vid, "r": rv}).one_or_none()
    with tenant_session(tid) as s:
        v = draft(s)
    if v is None:
        return {"stale": True}
    with budget(time.monotonic() + BUDGET):
        out = _checked(tid, Definition.model_validate(v.definition))
    with tenant_session(tid) as s:
        _fence(s, job)
        v = draft(s)
        if v is None:
            return {"stale": True}
        s.execute(text("update platform.ontology_versions set validation = cast(:v as jsonb) where id = :i"),
                  {"v": json.dumps(out, ensure_ascii=False), "i": vid})
        to = "READY" if out["ok"] else "DRAFT"
        transition(s, "ontology_version", vid, to, expected_version=rv, actor_type="system", actor_id="worker",
                   reason_code="validate.passed" if out["ok"] else "validate.failed", trace_id=job.trace_id)
    return {"ok": out["ok"], "errors": len(out["errors"]), "warnings": len(out["warnings"])}


BOUND = """select b.object_type_id, b.quality, v.id, v.data_key, v.row_count, v.fields, v.truncated
           from platform.ontology_bindings b join platform.dataset_versions v on v.id = b.dataset_version_id"""


def _quality(tid, end: float, d: Definition, moved: dict[uuid.UUID, list[dict]], serves: dict, held: dict) -> dict[uuid.UUID, str]:
    """What to store as `quality`: of the object types that move (with their warnings) and of those with a link into one.
    serves: object type id -> the version it will read. held: the quality stored now."""
    now, links = datetime.now(timezone.utc).isoformat(), {}
    for x in d.link_types:
        if x.from_id in moved or x.to_id in moved:
            try:
                with budget(end):
                    links[str(x.id)] = _check_link(tid, d, x, serves[x.from_id], serves[x.to_id])
            except UdcpError as e:
                if e.entry["retryable"]:
                    raise
                links[str(x.id)] = None, [_issue(e.code, f"{x.label}: 이어지는지 확인하지 못했어요. {e.entry['ko']}", x)]
    out = {}
    for o in d.object_types:
        mine = {i for i in links if next(x for x in d.link_types if str(x.id) == i).from_id == o.id}
        old = held.get(o.id) or {"checked_at": now, "issues": [], "links": []}
        if o.id not in moved and (not mine or not held.get(o.id)):
            continue
        kept = [i for i in old["issues"] if i.get("target_id") not in mine] if o.id not in moved else moved[o.id]
        out[o.id] = quality(d, o, {
            "checked_at": now if o.id in moved else old["checked_at"],
            "warnings": [*kept, *(w for i in mine for w in links[i][1])],
            "links": [*(x for x in old["links"] if o.id not in moved and x["link_id"] not in mine), *(links[i][0] for i in mine if links[i][0])]})
    return out


def bind(job) -> dict:
    """payload: dataset_id, again (also count the problems of a version that is served already). The newest version of a
    dataset that published object types read: checked against the published definition, and served only if that is still
    the published one (ADR-0019 §5). Otherwise the version that passed before stays, with the reasons."""
    tid, did = job.tenant_id, uuid.UUID(job.payload["dataset_id"])
    end = time.monotonic() + BUDGET
    for _ in range(3):
        with tenant_session(tid) as s:
            pub = published_row(s)
            bound = {b.object_type_id: b for b in s.execute(text(BOUND))}
        v = _newest(tid).get(did)
        if pub is None or v is None:
            return {"moved": 0}
        d = Definition.model_validate(pub.definition)
        if set(bound) != {o.id for o in d.object_types}:
            continue  # published between the two reads
        found: dict[uuid.UUID, tuple[list[dict], list[dict]]] = {}
        for o in d.object_types:
            if o.dataset_id == did and (job.payload.get("again") or bound[o.id].id != v.id):
                try:
                    with budget(end):
                        found[o.id] = _check_object(tid, d, o, v)
                except UdcpError as e:
                    if e.entry["retryable"]:
                        raise
                    found[o.id] = [_issue(e.code, f"{o.label}: {e.entry['ko']}", o)], []
        moved = {oid: w for oid, (e, w) in found.items() if not e}
        stored = _quality(tid, end, d, moved, {oid: v if oid in moved else b for oid, b in bound.items()},
                          {oid: b.quality for oid, b in bound.items()})
        with tenant_session(tid) as s:
            _fence(s, job)
            now = published_row(s)
            newest = s.execute(text("select id from platform.dataset_versions where dataset_id = :d order by created_at desc limit 1"),
                               {"d": did}).scalar()
            still = {b.object_type_id: b.id for b in s.execute(text(BOUND))}
            if now is None or now.id != pub.id or newest != v.id or still != {oid: b.id for oid, b in bound.items()}:
                continue  # published or refreshed meanwhile: that answer was about the old definition or data
            for oid, (errors, _w) in found.items():
                s.execute(text("""update platform.ontology_bindings set last_error_code = :c, checked_at = now(), issues = cast(:i as jsonb),
                    dataset_version_id = case when cast(:c as text) is null then :v else dataset_version_id end
                    where object_type_id = :o and dataset_id = :d"""),
                    {"c": errors[0]["code"] if errors else None, "i": json.dumps(most(errors, 20), ensure_ascii=False) if errors else None,
                     "v": v.id, "o": oid, "d": did})
            for oid, q in stored.items():
                s.execute(text("update platform.ontology_bindings set quality = cast(:q as jsonb) where object_type_id = :o"), {"q": q, "o": oid})
            out = {"moved": len(moved), "refused": sorted({e[0]["code"] for e, _w in found.values() if e})}
            if found:
                record(s, tid, "system:worker", "ontology.rebound", "dataset", str(did), out, job.trace_id)
        return out
    raise UdcpError("CONFLICT.STATE_CHANGED", "the ontology was published again during every check")
