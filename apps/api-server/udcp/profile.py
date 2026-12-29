"""Turn a source response into rows, then look at every row: schema, quality profile and improvement suggestions.

Pure functions, no I/O. The suggestions are rules over the real data (no AI): they are what step 6 of the flow
("check all the data and propose a better direction") stands on, and the assistant explains them rather than
inventing its own. Messages are Korean, for operators.
"""
import json
import re

from .errors import UdcpError

PII = re.compile(r"(^|_)(e?mail|phone|mobile|tel|(first|last|full|real|given|family|person|customer|member|user|"
                 r"employee|contact|patient|student|recipient|holder)_?name|address|birth|birthday|ssn|rrn|resident|passport|"
                 r"ip(_?addr)?)($|_)", re.I)
PEOPLE = re.compile(r"(^|_)(users?|customers?|members?|employees?|people|persons?|contacts?|patients?|students?|staff)($|_)", re.I)


def pii_column(col: str, table: str = "") -> bool:
    """A bare `name` is a person's name only in a table of people (a product or workspace name is not personal data)."""
    return bool(PII.search(col)) or (col.lower() == "name" and bool(PEOPLE.search(table)))


MAX_ROWS = 100_000
MAX_FIELDS = 200
DISTINCT_CAP = 10_000
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
PHONE = re.compile(r"^\+?[\d\s().-]{9,20}$")
PAGE_KEYS = {"next", "next_page", "nextpage", "next_cursor", "cursor", "next_page_token", "nextpagetoken",
             "has_more", "hasmore", "more", "continuation"}


def records(doc, path: str | None) -> list:
    """The list of records in a decoded response. path '' or None: auto (the body, or its first list of objects);
    'a.b': follow keys; a number steps into a list ('1' for World Bank's [meta, rows]). A lone object at the end
    is one record (data.go.kr sends item as an object when there is a single result)."""
    if path:
        node = doc
        for part in path.split("."):
            if isinstance(node, list) and part.isdigit():
                node = node[int(part)] if int(part) < len(node) else None
            else:
                node = node.get(part) if isinstance(node, dict) else None
        if isinstance(node, dict):
            node = [node]
        if not isinstance(node, list):
            raise UdcpError("DATA.NO_RECORDS", f"no list at {path}")
        return node
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict):
        for v in doc.values():
            if isinstance(v, list) and v and all(isinstance(x, dict) for x in v[:20]):
                return v
        if doc and (err := _error_reply(doc)):
            raise UdcpError("DATA.NO_RECORDS", f"the source answered with an error: {err}")
        body = doc["response"].get("body") if isinstance(doc.get("response"), dict) else None
        if isinstance(body, dict) and "items" in body:  # data.go.kr's envelope: items is the list, or holds it as item
            node = body["items"].get("item") if isinstance(body["items"], dict) else body["items"]
            if node:
                return node if isinstance(node, list) else [node]
            raise UdcpError("DATA.NO_RECORDS", "the source answered with no rows")
        if doc:
            return [doc]  # a single object becomes one row
    raise UdcpError("DATA.NO_RECORDS", "no list of records found")


_ERR_KEYS = ("error", "errors", "error_message", "errMsg", "returnAuthMsg", "fault")
_CODE_KEYS = ("resultCode", "result_code", "returnReasonCode")
_MSG_KEYS = ("message", "MESSAGE", "msg", "resultMsg")  # a bare 'code' is only an error code next to a message
_OK_CODES = {"0", "00", "000", "200", "INFO-000", "OK", "SUCCESS", "NORMAL_SERVICE"}


def _error_reply(doc: dict, depth: int = 0) -> str | None:
    """An error envelope sent with HTTP 200 (data.go.kr resultCode, Seoul INFO-200, {'error': ...}): never one row."""
    for k in _ERR_KEYS:
        if doc.get(k):
            return k
    for k in _CODE_KEYS + (("code", "CODE") if any(m in doc for m in _MSG_KEYS) else ()):
        v = doc.get(k)
        if isinstance(v, (str, int)) and str(v).upper() not in _OK_CODES:
            return f"{k}={str(v)[:20]}"
    if depth < 2:
        for v in doc.values():
            if isinstance(v, dict) and (err := _error_reply(v, depth + 1)):
                return err
    return None


def flatten(rec, prefix: str = "", depth: int = 0) -> dict:
    """Nested objects become dotted columns (two levels); lists stay whole (suggested as their own table)."""
    if not isinstance(rec, dict):
        return {prefix or "value": rec}
    out = {}
    for k, v in rec.items():
        key = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict) and depth < 1:
            out |= flatten(v, key, depth + 1)
        else:
            out[key] = v
    return out


def rows_from(body: bytes, path: str | None) -> tuple[list[dict], object]:
    from . import webtable
    m = webtable.TABLE_PATH.match(path or "")
    if m and body.lstrip()[:1] == b"<":  # a web page: the n-th HTML table (JSON never starts with <)
        ts = webtable.tables(body)
        i = int(m.group(1) or 0)
        if i >= len(ts):
            raise UdcpError("DATA.NO_RECORDS", f"the page has {len(ts)} tables")
        return ts[i][:MAX_ROWS], None
    try:
        doc = json.loads(body)
    except (ValueError, RecursionError):
        raise UdcpError("DATA.NO_RECORDS", "response is not JSON") from None
    recs = records(doc, path)
    return [flatten(r) for r in recs[:MAX_ROWS]], doc


def _type(v) -> str:
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float):
        return "number"
    if isinstance(v, list):
        return "array"
    if isinstance(v, dict):
        return "object"
    return "string"


NUM = re.compile(r"-?(0|[1-9]\d{0,14}|[1-9]\d{0,2}(,\d{3}){1,4})(\.\d+)?")  # no leading zero: codes like 00123 stay text


def coerce(rows: list[dict]) -> list[dict]:
    """Numbers sent as text ("1,234", "36.5"), common in Korean open data, become numbers when every non-empty value of
    a column is one. A column with any other text (a code, "-", "없음") keeps its text as sent; RAW is never changed."""
    cols: dict[str, bool] = {}
    for r in rows:
        for k, v in r.items():
            if v is None or v == "":
                continue
            cols[k] = cols.get(k, True) and isinstance(v, str) and bool(NUM.fullmatch(v.strip()))

    def num(v: str):
        t = v.strip().replace(",", "")
        return float(t) if "." in t else int(t)
    keep = [k for k, ok in cols.items() if ok]
    if not keep:
        return rows
    return [r | {k: num(r[k]) for k in keep if isinstance(r.get(k), str) and r[k] != ""} for r in rows]


def _shape(v: str) -> str:
    """'kim@ex.com' -> 'k••@e•.c••', '010-1234-5678' -> '•••-••••-••••': length and separators, not the value
    (a segment keeps its first letter, digits never show)."""
    out, start = [], True
    for ch in v[:40]:
        if ch in "@.-_ /:+()":
            out.append(ch)
            start = True
        else:
            out.append(ch if start and not ch.isdigit() else "•")
            start = False
    return "".join(out)


def _more_pages(doc, n: int) -> bool:
    if not isinstance(doc, dict):
        return False
    for k, v in doc.items():
        lk = str(k).lower()
        if lk in PAGE_KEYS and v not in (None, False, "", 0):
            return True
        if lk in ("total", "total_count", "totalcount") and isinstance(v, int) and v > n:
            return True
        if lk in ("links", "pagination", "meta", "paging") and _more_pages(v, n):
            return True
    return False


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def analyze(rows: list[dict], doc=None, wanted: list[str] | None = None) -> tuple[list[dict], dict, list[dict]]:
    """(fields, profile, suggestions)."""
    n = len(rows)
    names: list[str] = []
    for r in rows:
        for k in r:
            if k not in names and len(names) < MAX_FIELDS:
                names.append(k)
    fields = []
    for name in names:
        present = [v for v in (r.get(name) for r in rows) if v not in (None, "")]
        types: dict[str, int] = {}
        for v in present:
            types[_type(v)] = types.get(_type(v), 0) + 1
        distinct: set = set()
        for v in present:
            if len(distinct) >= DISTINCT_CAP:
                break
            distinct.add(json.dumps(v, sort_keys=True, default=str) if isinstance(v, (list, dict)) else v)
        f = {"name": name, "type": max(types, key=types.get) if types else "null",
             "null_rate": round(1 - len(present) / n, 4) if n else 1.0,
             "distinct": len(distinct), "distinct_capped": len(distinct) >= DISTINCT_CAP,
             "sample": [str(v)[:60] for v in present[:3]]}
        nums = [v for v in present if isinstance(v, (int, float)) and not isinstance(v, bool)]
        strs = [v for v in present if isinstance(v, str)]
        if nums:
            f |= {"min": min(nums), "max": max(nums)}
        if strs and sum(bool(DATE.match(s)) for s in strs) / len(strs) > 0.9:
            f |= {"format": "date", "min": min(strs), "max": max(strs)}
        lname = name.lower()
        if (strs and sum(bool(EMAIL.match(s)) for s in strs) / len(strs) > 0.5) or "email" in lname:
            f["pii"] = "email"
        elif "phone" in lname or "mobile" in lname or (strs and not f.get("format")
                                                       and sum(bool(PHONE.match(s)) for s in strs) / len(strs) > 0.8):
            f["pii"] = "phone"
        elif pii_column(name, "") and not nums:
            f["pii"] = "personal"
        if f.get("pii"):  # sample policy: a personal-data column shows its shape, never its values (min/max too)
            f["sample"] = [_shape(str(v)) for v in present[:3]]
            if f.get("format") != "date":
                f.pop("min", None), f.pop("max", None)
        fields.append(f)
    return fields, {"rows": n, "columns": len(fields)}, suggest(fields, n, doc, wanted or [])


def suggest(fields: list[dict], n: int, doc, wanted: list[str]) -> list[dict]:
    out: list[dict] = []

    def add(level: str, code: str, message: str, field: str | None = None):
        out.append({"level": level, "code": code, "message": message, "field": field})

    if n == 0:
        add("warn", "EMPTY", "가져온 행이 없어요. 경로와 조건을 확인해 주세요.")
        return out
    keys = [f for f in fields if f["null_rate"] == 0 and f["distinct"] == n and not f["distinct_capped"]
            and f["type"] in ("string", "integer")]
    key = next((f for f in keys if _norm(f["name"]) in ("id", "uuid", "key") or _norm(f["name"]).endswith("id")),
               keys[0] if keys else None)
    if key and n > 1:
        add("info", "KEY", f"'{key['name']}' 열은 모든 행에서 값이 달라요. 키로 쓰면 다음 적재부터 바뀐 행만 반영할 수 있어요.", key["name"])
    elif n > 1:
        add("warn", "NO_KEY", "모든 행을 구분하는 열이 없어요. 중복 확인과 변경분 적재가 어려워요.")
    if _more_pages(doc, n):
        add("warn", "MORE_PAGES", f"응답에 다음 페이지 정보가 있어요. 지금은 {n}행까지만 가져왔어요. 페이지 설정(최대 페이지 수)을 늘리면 더 받을 수 있어요.")
    for f in fields:
        if f["null_rate"] >= 0.5:
            add("warn", "MOSTLY_EMPTY", f"'{f['name']}' 열은 {round(f['null_rate'] * 100)}%가 비어 있어요. 빼거나 다른 출처로 채우는 걸 검토해 보세요.", f["name"])
        elif f["distinct"] == 1 and n > 1:
            add("info", "CONSTANT", f"'{f['name']}' 열은 값이 하나뿐이에요. 분석에는 도움이 안 될 수 있어요.", f["name"])
        if f["type"] == "array":
            add("info", "NESTED_LIST", f"'{f['name']}' 열에는 목록이 들어 있어요. 별도 표로 나누면 집계하기 쉬워요.", f["name"])
        if f.get("format") == "date":
            add("info", "DATE", f"'{f['name']}'은 날짜 열이에요({f['min'][:10]} ~ {f['max'][:10]}). 기간별 집계나 변경분 적재 기준으로 쓸 수 있어요.", f["name"])
        if f.get("pii"):
            add("warn", "PII", f"'{f['name']}' 열은 개인정보({'이메일' if f['pii'] == 'email' else '전화번호'})로 보여요. 공유하기 전에 가리는 걸 권해요.", f["name"])
    if wanted:
        c = coverage(wanted, fields)
        add("info" if not c["missing"] else "warn", "BRIEF_COVERAGE",
            f"니즈에 적은 열 {len(wanted)}개 중 {len(c['matched'])}개가 이 데이터에 있어요."
            + (f" 없는 열: {', '.join(c['missing'][:10])}. 리서치에서 이 열을 주는 다른 엔드포인트를 찾아보세요." if c["missing"] else ""))
    return out


def drift(before: list[dict] | None, after: list[dict]) -> list[dict]:
    """Columns that changed since the previous version: gone, new, or a different type ('null' = no values, ignored).
    A warn suggestion each, so a source that changed shape is seen before a pipeline silently reads blanks."""
    if not before:
        return []
    old = {f["name"]: f.get("type") for f in before}
    new = {f["name"]: f.get("type") for f in after}
    out = [{"level": "warn", "code": "SCHEMA_DRIFT", "field": k,
            "message": f"'{k}' 열이 지난 버전에는 있었는데 이번에는 없어요. 원본이 바뀌었는지 확인해 주세요."}
           for k in old if k not in new]
    out += [{"level": "info", "code": "SCHEMA_DRIFT", "field": k, "message": f"'{k}' 열이 이번에 새로 생겼어요."}
            for k in new if k not in old]
    out += [{"level": "warn", "code": "SCHEMA_DRIFT", "field": k,
             "message": f"'{k}' 열의 형식이 {old[k]}에서 {new[k]}(으)로 바뀌었어요. 이 열을 쓰는 가공 단계를 확인해 주세요."}
            for k in new if k in old and "null" not in (old[k], new[k]) and old[k] != new[k]]
    return out[:20]


def coverage(wanted: list[str], fields: list[dict]) -> dict:
    """How many of the brief's fields a schema (from research or from data) offers. 'customer.email' matches 'email'."""
    have = {_norm(f["name"]) for f in fields} | {_norm(f["name"].split(".")[-1]) for f in fields}
    matched = [w for w in wanted if _norm(w) in have]
    return {"matched": matched, "missing": [w for w in wanted if w not in matched],
            "score": round(len(matched) / len(wanted), 2) if wanted else None}
