"""Turn a source response into rows, then look at every row: schema, quality profile and improvement suggestions.

Pure functions, no I/O. The suggestions are rules over the real data (no AI): they are what step 6 of the flow
("check all the data and propose a better direction") stands on, and the assistant explains them rather than
inventing its own. Messages are Korean, for operators.
"""
import json
import re
import unicodedata
from xml.parsers import expat

from .errors import UdcpError

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
PHONE = re.compile(r"^\+?[\d\s().-]{9,20}$")
RRN = re.compile(r"^\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(-?)[1-8*][\d*]{6}$")  # resident or foreigner number, tail may be starred
CARD = re.compile(r"^\d{4}([ -]?)[\d*]{4}\1[\d*]{4}\1[\d*]{4}$|^\d{4}([ -])[\d*]{6}\2[\d*]{5}$")

# Column names. English rules see snake_case, Korean ones the name without separators and digits.
_WHO = (r"(고객|회원|사원|직원|임원|조합원|상담원|학생|교사|강사|교수|의사|가족|예금주|본인|신청인|수취인|수령인|수신인|발신인|대리인|"
        r"보증인|임차인|임대인|의뢰인|(?<!사업)(?<!공급)(?<!제조)자)")
PII_NAMES = [(kind, re.compile(en), re.compile(ko)) for kind, en, ko in (
    ("email", r"email|(^|_)(e_)?mail($|_)", r"이메일|메일주소|전자우편"),
    ("rrn", r"(^|_)(ssn|rrn|resident)($|_)", r"주민(등록)?번호|외국인(등록)?번호"),
    ("card", r"(^|_)card_?(no|num|number)($|_)", r"카드번호"),
    ("phone", r"phone|mobile|(^|_)tel($|_)", r"(전화|휴대폰|핸드폰)(번호|$)|연락처"),
    ("personal", r"(^|_)((first|last|full|real|given|family|person|customer|member|user|employee|contact|patient|student|"
                 r"recipient|holder)_?name|address|birth(day|date)?|dob|passport|ip(_?addr)?)($|_)",
     r"^(한글|영문)?(이름|성명|성함)(한글|영문)?$|" + _WHO + r"(이름|성명|성함|명)|주소|(?<![발학재위파평민])생(년|일)|여권번호|운전면허번호|"
     r"계좌번호|^(담당자|대표자|작성자|신청자|신청인|예금주|보호자|수령인|수취인|계약자)$"),
)]
NOT_PII = re.compile(r"(수|율|률|여부|_(count|cnt|rate|ratio))$")  # a count, a share or a yes/no about people
WEB_ADDRESS = re.compile(r"(web|site|url|homepage)_?address|(ip|아이피|웹|홈페이지|사이트|url|인터넷|mac|도메인|링크|이미지|서버)_?주소")
PEOPLE = re.compile(r"(^|_)(users?|customers?|members?|employees?|people|persons?|contacts?|patients?|students?|staff)($|_)", re.I)


def _name_kind(col: str) -> str | None:
    col = unicodedata.normalize("NFKC", col)
    en = re.sub(r"[\W_]+", "_", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", col)).lower()
    ko = re.sub(r"(필수|선택)$", "", re.sub(r"[\W\d_]+", "", col).lower())
    if NOT_PII.search(en) or NOT_PII.search(ko):
        return None
    en, ko = WEB_ADDRESS.sub("", en), WEB_ADDRESS.sub("", ko)
    return next((kind for kind, rx_en, rx_ko in PII_NAMES if rx_en.search(en) or rx_ko.search(ko)), None)


def pii_column(col: str, table: str = "") -> bool:
    """A bare `name` is a person's name only in a table of people (a product or workspace name is not personal data)."""
    return bool(_name_kind(col)) or (col.lower() == "name" and bool(PEOPLE.search(table)))


def _is_rrn(v: str) -> bool:
    """Without the hyphen a barcode or a millisecond timestamp looks the same, so the check digit decides (numbers issued
    since October 2020 have none: those need the hyphen or a telling column name)."""
    m = RRN.match(v)
    if not m or m[3] or "*" in v:
        return bool(m)
    return (11 - sum(int(d) * w for d, w in zip(v, (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5))) % 11) % 10 == int(v[12])


def _is_card(v: str) -> bool:
    if not CARD.match(v) or not v.isdigit():  # grouped or starred: the shape is enough; bare digits need the Luhn check
        return bool(CARD.match(v))
    return sum(int(d) if i % 2 else sum(divmod(int(d) * 2, 10)) for i, d in enumerate(v)) % 10 == 0


def pii_kind(col: str, vals: list) -> str | None:
    """email, rrn, card, phone or personal, by the shape of the non-empty values and then the column name."""
    vals = [v for v in vals if isinstance(v, (str, int))]
    strs = [v for v in vals if isinstance(v, str)]

    def share(test, of) -> float:
        return sum(bool(test(str(v).strip())) for v in of) / len(of) if of else 0
    if share(EMAIL.match, strs) > 0.5:
        return "email"
    if share(_is_rrn, vals) > 0.8:
        return "rrn"
    if share(_is_card, vals) > 0.8:
        return "card"
    return _name_kind(col) or ("phone" if share(lambda v: PHONE.match(v) and not DATE.match(v), strs) > 0.8 else None)


MAX_ROWS = 100_000
MAX_FIELDS = 200
DISTINCT_CAP = 10_000
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")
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
            err = _error_reply(doc) if isinstance(doc, dict) else None
            raise UdcpError("DATA.NO_RECORDS", f"the source answered with an error: {err}" if err else f"no list at {path}")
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
        if isinstance(v, (str, int)) and str(v).upper() not in _OK_CODES and str(v).strip("0"):  # 0000 is fine too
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


XML_DEPTH, XML_ELEMENTS = 32, 1_000_000  # real answers use ~6 levels; the 20 MB body cap leaves ~500k real elements


def xml_doc(body: bytes) -> dict:
    """An XML answer in the shape its JSON twin has: {root: {child: value}}. Repeated siblings become a list, an empty
    element None, text stays text as sent (codes keep their zeros). Attributes count only where they are the data: on an
    element with nothing inside, and as the name in odcloud's <col name="...">. A DTD or entity is refused, never expanded.
    Built while parsing, so nothing but `body` and the result is held.
    shortcut: attributes next to text or children (units, ids) are dropped; keep them when a real source needs one."""
    head = re.match(rb"\s*<\?xml[^>]{0,200}encoding=[\"'](euc-kr|ks_c_5601-1987|cp949|ms949)[\"']", body[:300], re.I)
    if head:  # older Korean services; expat does not know these
        body = body.decode("cp949", "replace").encode()
    p = expat.ParserCreate("utf-8" if head else None)
    p.buffer_text = True
    top: dict = {}
    stack: list[list] = [[None, top, None, set()]]  # name, children, text, names already a list
    left = XML_ELEMENTS

    def refuse(*_):
        raise UdcpError("DATA.NO_RECORDS", "XML with a DTD or entities is not read")

    def start(tag, attrs):
        nonlocal left
        left -= 1
        if left < 0 or len(stack) > XML_DEPTH:
            raise UdcpError("VAL.INVALID_INPUT", "XML with too many or too deeply nested elements; narrow the request")
        tag = tag.rpartition(":")[2]
        if tag == "col" and "name" in attrs:
            tag, attrs = attrs["name"], None
        stack.append([tag, attrs, None, None])  # children replace the attributes once there are any

    def text(data):
        if stack[-1][0] is not None:
            stack[-1][2] = (stack[-1][2] or "") + data

    def end(_):
        name, inner, chars, lists = stack.pop()
        if lists is None:  # no child elements
            attrs = {k: v for k, v in (inner or {}).items() if ":" not in k and k != "xmlns"}
            inner = (chars or "").strip() or attrs or None
        up = stack[-1]
        if up[3] is None:
            up[1], up[3] = {}, set()
        kids, many = up[1], up[3]
        if name not in kids:
            kids[name] = inner
        elif name in many:
            kids[name].append(inner)
        else:
            kids[name] = [kids[name], inner]
            many.add(name)

    p.StartDoctypeDeclHandler = p.EntityDeclHandler = p.ExternalEntityRefHandler = refuse
    p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = start, end, text
    try:
        p.Parse(body, True)
    except expat.ExpatError:
        raise UdcpError("DATA.NO_RECORDS", "response is not well-formed XML") from None
    if "html" in top:
        raise UdcpError("DATA.NO_RECORDS", "response is a web page, not data")
    return top


_ROW_NAMES = {"item", "row", "record", "data", "list"}


def _xml_records(doc: dict, path: str | None) -> list:
    """records() for an XML document. XML cannot say "a list of one" or "an empty list", and wraps lists in one more
    element than JSON, so: an error envelope is refused first, a path may leave out the root, and a wrapper element is
    stepped into. Without a path: the first repeated element with children, else a lone item/row."""
    if err := _error_reply(doc):
        raise UdcpError("DATA.NO_RECORDS", f"the source answered with an error: {err}")
    root = next(iter(doc.values()))
    if path:
        try:
            recs = records(doc, path)
        except UdcpError:
            recs = records(root, path)
        while len(recs) == 1 and isinstance(recs[0], dict) and len(recs[0]) == 1:
            inner = next(iter(recs[0].values()))
            if not isinstance(inner, dict) and not (isinstance(inner, list) and isinstance(inner[0], dict)):
                break
            recs = inner if isinstance(inner, list) else [inner]
        return recs
    level, lone = [doc], None
    while level:  # breadth first: the outermost list is the table, lists inside a record stay in it
        below = []
        for node in level:
            for k, v in node.items():
                if isinstance(v, list) and any(isinstance(x, dict) for x in v[:20]):
                    return [x for x in v if x is not None]
                if isinstance(v, dict):
                    if lone is None and k.lower() in _ROW_NAMES:
                        lone = v
                    below.append(v)
        level = below
    if lone is not None:
        return [lone]
    if isinstance(root, dict) and not any(isinstance(v, dict) for v in root.values()) and any(root.values()):
        return [root]  # one flat object is one row, as for JSON
    raise UdcpError("DATA.NO_RECORDS", "the source answered with no rows")


def rows_from(body: bytes, path: str | None, cap: int = 10 * 1024 * 1024) -> tuple[list[dict], object]:
    """(rows, the parsed document) of a response: JSON, XML, a page's table (path table.N), or a file as uploads take it
    (CSV, TSV, pipes, XLSX, ZIP). cap: bytes a ZIP or XLSX may unpack to. An HTML or text error is never a row."""
    from . import filerows, webtable
    m = webtable.TABLE_PATH.match(path or "")
    if m and body.lstrip()[:1] == b"<":  # a web page: the n-th HTML table (JSON never starts with <)
        ts = webtable.tables(body)
        i = int(m.group(1) or 0)
        if i >= len(ts):
            raise UdcpError("DATA.NO_RECORDS", f"the page has {len(ts)} tables")
        return ts[i][:MAX_ROWS], None
    if re.match(rb"(?:\xef\xbb\xbf)?\s*<", body):  # JSON never starts with <; some pages open with many blank lines
        doc = xml_doc(body)
        recs = _xml_records(doc, path)
    else:
        try:
            doc = json.loads(body)
        except (ValueError, RecursionError):
            # a path into the document says JSON or XML was expected: then text is an error message, not a table
            if (path and not m) or (got := filerows.from_body(body, cap)) is None:
                raise UdcpError("DATA.NO_RECORDS", "response is not JSON, XML or a table file") from None
            return got, None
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
        if kind := pii_kind(name, present):  # sample policy: a personal-data column shows its shape, never its values (min/max too)
            f |= {"pii": kind, "sample": [_shape(str(v)) for v in present[:3]]}
            f.pop("min", None), f.pop("max", None)
        fields.append(f)
    return fields, {"rows": n, "columns": len(fields)}, suggest(fields, n, doc, wanted or [])


PII_LABEL = {"email": "이메일", "phone": "전화번호", "rrn": "주민등록번호", "card": "카드번호", "personal": "이름·주소·생년월일 등"}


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
        add("info", "KEY", f"'{key['name']}' 열은 모든 행에서 값이 달라요. 행을 구분하는 키로 쓸 수 있어요. 바뀐 행만 반영하려면 데이터셋을 새로 만들 때 이 열을 키로 고르세요.", key["name"])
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
            span = f"({f['min'][:10]} ~ {f['max'][:10]})" if "min" in f else ""  # personal dates keep no range
            add("info", "DATE", f"'{f['name']}'은 날짜 열이에요{span}. 기간별 집계나 변경분 적재 기준으로 쓸 수 있어요.", f["name"])
        if f.get("pii"):
            add("warn", "PII", f"'{f['name']}' 열은 개인정보({PII_LABEL[f['pii']]})로 보여요. 공유하기 전에 가리는 걸 권해요.", f["name"])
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
