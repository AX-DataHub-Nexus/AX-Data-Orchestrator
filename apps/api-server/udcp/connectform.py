"""Connect forms: the fields one source needs before its data can be read, from one generic model.

A form is plain data the chat renders inline: non-secret fields (label, pattern, help, value), a path template the
fields fill, and where the records sit. Keys never appear here: they go through the connection's own key fields to
the vault. Every form is derived (directory sample, OpenAPI operation, crawled page, research draft) and may carry
model- or site-written text, so it is capped and validated here; nothing in a form runs anything. POST /connections
and POST /datasets still validate what is finally sent (egress policy, path pattern).

Field `at`: "path" fills `{name}` in the template (URL-encoded unless raw), "query" appends name=value when set,
"meta" stays out of the URL (records_path, guide-only values). access: "api" (connect, test, import),
"crawl" (web_page connection, an HTML table), "guide" (no programmatic read here: what to fetch and how).
"""
import json
import re
from functools import cache
from urllib.parse import quote, urlsplit

from .config import ROOT
from .redact import redact

MAX_FIELDS = 12
MAX_VALUE = 300
NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_.\[\]-]{0,59}$")  # also the query parameter name for at="query"
PATH = r"^/[^\s#]{0,299}$"
RECORDS = r"^[A-Za-z0-9_.-]{0,100}$"
_NO_KEY = r"(?!.*[sS][eE][rR][vV][iI][cC][eE][kK][eE][yY])"  # the key is added by the connection, never typed here


def field(name: str, label: str, *, at: str = "path", required: bool = True, pattern: str | None = None,
          options: list[list[str]] | None = None, help: str = "", value: str = "", raw: bool = False) -> dict:
    return {"name": name, "label": label, "at": at, "required": required, "pattern": pattern, "options": options,
            "help": help, "value": value, "raw": raw}


def records(value: str = "") -> dict:
    return field("records_path", "목록 위치", at="meta", required=False, pattern=RECORDS, value=value,
                 help="응답에서 행 목록이 있는 곳(예: response.body.items). 비우면 자동으로 찾아요.")


def form(source: str, path: str, fields: list[dict], *, access: str = "api", page_param: str = "", note: str = "",
         guide: list[str] | None = None, links: list[dict] | None = None) -> dict:
    return {"source": str(source)[:150], "access": access, "path": path, "fields": fields[:MAX_FIELDS],
            "page_param": page_param, "note": note[:500], "guide": guide or [], "links": links or []}


def path_field(path: str) -> dict:
    return field("path", "가져올 경로", raw=True, pattern=PATH, value=path if re.fullmatch(PATH, path or "") else "",
                 help="기본 주소 뒤에 붙는 경로와 조건(GET). 예: /v1/items?page=1")


# Hand-checked overrides on top of the generic derivation (facts: each source's official guide, read 2026-12-29).
OVERRIDES: dict[str, dict] = {
    "data_go_kr": form("공공데이터포털", "{service_path}?{query}", [
        field("service_path", "서비스 경로", raw=True, pattern=r"^/[A-Za-z0-9]{4,12}(/[A-Za-z0-9_.-]{1,80}){1,4}$",
              value="/1360000/VilageFcstInfoService_2.0/getVilageFcst",
              help="활용신청한 API 상세의 요청주소에서 https://apis.data.go.kr 뒤 부분이에요."),
        field("query", "요청 변수", raw=True, required=False, pattern=_NO_KEY + r"[^\s#?]{0,250}$",
              value="pageNo=1&numOfRows=1000&dataType=JSON&base_date={yesterday}&base_time=2300&nx=55&ny=127",
              help="API 명세의 요청변수를 a=1&b=2처럼 적어요. serviceKey는 연결이 넣어요."),
        records("response.body.items.item")], page_param="pageNo"),
    "kosis": form("KOSIS 국가통계포털",
                  "/Param/statisticsParameterData.do?method=getList&orgId={org_id}&tblId={tbl_id}&objL1={obj_l1}"
                  "&itmId={itm_id}&prdSe={prd_se}&newEstPrdCnt={recent}&format=json&jsonVD=Y", [
                      field("org_id", "기관 ID (orgId)", pattern=r"^[0-9]{1,5}$", value="101", help="통계표 URL·목록의 orgId"),
                      field("tbl_id", "통계표 ID (tblId)", pattern=r"^[A-Za-z0-9_]{1,40}$", value="DT_1IN1502"),
                      field("obj_l1", "분류값 (objL1)", pattern=r"^[A-Za-z0-9_+]{1,60}$", value="ALL", help="전체는 ALL"),
                      field("itm_id", "항목 (itmId)", pattern=r"^[A-Za-z0-9_+]{1,60}$", value="ALL", help="전체는 ALL"),
                      field("prd_se", "주기 (prdSe)", options=[["Y", "연"], ["Q", "분기"], ["M", "월"]], value="Y"),
                      field("recent", "최근 몇 기간", pattern=r"^[1-9][0-9]?$", value="3"),
                      records()]),
    "huggingface": form("Hugging Face 데이터셋",
                        "/rows?dataset={dataset}&config={config}&split={split}&offset=0&length=100", [
                            field("dataset", "데이터셋 ID", pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$",
                                  help="owner/name 형식 (예: stanfordnlp/imdb)"),
                            field("config", "구성 (config)", pattern=r"^[A-Za-z0-9_.-]{1,100}$", value="default",
                                  help="데이터셋 페이지나 /splits 응답의 config 이름"),
                            field("split", "분할 (split)", pattern=r"^[A-Za-z0-9_.-]{1,100}$", value="train"),
                            records("rows")],
                        note="한 번에 100행까지 읽어요. parquet로 변환된 데이터셋만 행을 읽을 수 있어요."),
    "usgs_earthquake": form("규모별 지진 목록", "/query?format=csv&starttime={starttime}&minmagnitude={minmagnitude}&limit=20000", [
        field("starttime", "시작일", pattern=r"^(19|20)\d\d-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$", value="2026-01-01",
              help="이날부터 지금까지 가져와요. 2026-01-01처럼 적어요."),
        field("minmagnitude", "규모", options=[[m, f"규모 {m} 이상"] for m in ("4.5", "5", "6", "7")], value="4.5"), records()],
        note="한 번에 20,000건까지 와요. 그보다 많으면 최근 지진부터 담기니 규모를 올리거나 시작일을 늦춰 주세요. 시각은 세계표준시(UTC)예요.")
    | {"name_by": ["starttime", "minmagnitude"]},
    # AI Hub: files come as tar/zip archives through aihubshell (https://api.aihub.or.kr/api/aihubshell.do, header apikey)
    "aihub": form("AI Hub", "", [
        field("datasetkey", "데이터셋 키 (datasetkey)", at="meta", pattern=r"^[0-9]{1,7}$",
              help="데이터셋 목록(aihubshell -mode l)의 맨 앞 번호"),
        field("filekey", "파일 키 (filekey)", at="meta", required=False, pattern=r"^(all|[0-9]{1,9}(,[0-9]{1,9}){0,99})$",
              value="all", help="쉼표로 여러 개. 비우거나 all이면 전체")],
        access="guide",
        guide=["curl -o aihubshell https://api.aihub.or.kr/api/aihubshell.do && chmod +x aihubshell",
               "export AIHUB_APIKEY='이메일로 받은 API 키'",
               "./aihubshell -mode l -datasetkey {datasetkey}",
               "./aihubshell -mode d -datasetkey {datasetkey} -filekey {filekey}"],
        links=[{"label": "파일 목록 (키 없이)", "url": "https://api.aihub.or.kr/info/{datasetkey}.do"}],
        note="AI Hub는 데이터를 tar·zip 묶음 파일로만 내려줘서 여기서 바로 읽을 수 없어요. 로그인 후 API 키를 발급받고(이메일로 와요), "
             "데이터셋마다 이용 신청 승인이 끝나야 내려받을 수 있어요. 학습용으로만 쓸 수 있고, 국외에서 쓰거나 반출하려면 별도 합의가 필요해요. "
             "키는 내 컴퓨터의 환경변수로만 넣고 대화에는 적지 마세요."),
    # 서울 열린데이터광장 OpenAPI answers on plain http only (port 8088 has no TLS, checked 2026-12-29): egress refuses it
    "seoul": form("서울 열린데이터광장", "", [
        field("dataset_id", "데이터셋 ID", at="meta", pattern=r"^OA-[0-9]{1,6}$", help="데이터셋 주소의 OA-숫자")],
        access="guide",
        links=[{"label": "데이터셋 페이지 (파일 내려받기)", "url": "https://data.seoul.go.kr/dataList/{dataset_id}/S/1/datasetView.do"}],
        note="서울 열린데이터광장 OpenAPI는 암호화되지 않은 http로만 열려 있어 키를 보내지 않아요. 데이터셋 페이지에서 파일로 내려받아 주세요."),
}


def for_source(key: str, src: dict) -> dict:
    """A directory source: its override, else its first tested request as an editable path."""
    if key in OVERRIDES:
        return OVERRIDES[key]
    s0 = next(iter(src.get("samples") or []), None) or {}
    return form(src.get("name", key), "{path}", [path_field(s0.get("path", "")), records(s0.get("records_path") or "")],
                page_param=s0.get("page_param") or "")


def for_openapi(result: dict) -> dict | None:
    """research.analyze's first list operation: its path and query parameters become fields."""
    op = next(iter(result.get("operations") or []), None)
    if not op or not re.fullmatch(PATH, op.get("path") or "") or "?" in op["path"]:
        return None
    fields, path = [], op["path"]
    for p in op.get("params") or []:
        n = str(p.get("name") or "")
        if p.get("in") not in ("path", "query") or not NAME.fullmatch(n) or n == "records_path" or len(fields) >= MAX_FIELDS - 1:
            continue
        if p["in"] == "path" and "{" + n + "}" not in path:
            continue
        fields.append(field(n, n, at=p["in"], required=bool(p.get("required")) or p["in"] == "path",
                            pattern=r"^[^\s#&?/]{1,200}$" if p["in"] == "path" else None))
    path = re.sub(r"\{(?![A-Za-z][A-Za-z0-9_.\[\]-]{0,59}\})[^}]*\}", "", path)  # placeholders we could not name
    return form(str(result.get("title") or "")[:150] or "OpenAPI", path, fields + [records(op.get("records_path") or "")],
                page_param=next(iter(op.get("pagination") or []), ""))


def for_page(got: dict) -> dict | None:
    """webtable.page: a page with tables becomes a crawl form (the page path and which table)."""
    tables = [t for t in got.get("tables") or [] if re.fullmatch(r"table\.[0-9]{1,3}", str(t.get("records_path")))][:20]
    u = urlsplit(str(got.get("url") or ""))
    if not tables or u.scheme != "https":
        return None
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    opts = [[t["records_path"], f"표 {i + 1} · {t.get('rows', 0)}행 · " + ", ".join(str(c) for c in t.get("columns", [])[:4])[:80]]
            for i, t in enumerate(tables)]
    return form(str(got.get("title") or u.hostname)[:150], "{path}", [
        path_field(path), field("records_path", "가져올 표", at="meta", options=opts, value=opts[0][0])], access="crawl",
        note="robots.txt가 막은 페이지는 읽지 않아요. 사이트 이용약관도 확인해 주세요.")


def for_file(name: str, url: str, note: str) -> dict | None:
    """An address that answers with a whole file: nothing to choose, its path is all there is."""
    u = urlsplit(url)
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    if u.scheme != "https" or not re.fullmatch(PATH, path):
        return None
    return form(name, "{path}", [path_field(path)], access="crawl", note=note)


def _ok(f: dict, v: str) -> str | None:
    """Korean error for one value, or None."""
    if not v:
        return f"{f['label']}을(를) 입력해 주세요." if f["required"] else None
    if len(v) > MAX_VALUE:
        return f"{f['label']}이(가) 너무 길어요({MAX_VALUE}자까지)."
    if f.get("options") and v not in [o[0] for o in f["options"]]:
        return f"{f['label']}은(는) 목록에서 골라 주세요."
    if f.get("pattern") and not re.fullmatch(f["pattern"], v):
        return f"{f['label']} 형식이 맞지 않아요." + (f" {f['help']}" if f.get("help") else "")
    return None


def validate(spec: dict, values: dict) -> dict[str, str]:
    return {f["name"]: e for f in spec["fields"] if (e := _ok(f, str(values.get(f["name"], "")).strip()))}


def build_path(spec: dict, values: dict) -> str:
    """The GET path the dataset reads; callers validate first. Unnamed placeholders ({yesterday}) stay for ingest."""
    path, query = spec["path"], []
    for f in spec["fields"]:
        v = str(values.get(f["name"], "")).strip()
        enc = v if f.get("raw") else quote(v, safe="/" if f["name"] == "dataset" else "")
        if f["at"] == "path":
            path = path.replace("{" + f["name"] + "}", enc)
        elif f["at"] == "query" and v:
            query.append(f"{f['name']}={enc}")
    path = path.rstrip("?&")
    return path + ("&" if "?" in path else "?") + "&".join(query) if query else path


def prefill(spec: dict, values) -> tuple[dict, list[str]]:
    """Model-extracted values on top of the form's defaults. Unknown names, invalid values and anything that looks
    like a secret are dropped (returned by name so the model can ask the user instead)."""
    known = {f["name"]: f for f in spec["fields"]}
    got, dropped = {}, []
    for item in (values or [])[:MAX_FIELDS * 2]:
        n, v = (str(item.get("name", ""))[:60], str(item.get("value", "")).strip()) if isinstance(item, dict) else ("", "")
        if n not in known or not v:
            continue
        if _ok(known[n], v) or redact(v) != v:
            dropped.append(n)
        else:
            got[n] = v
    # filled: the console merges a later proposal for the same source field by field (only what the model filled)
    return spec | {"fields": [f | ({"value": got[f["name"]], "filled": True} if f["name"] in got else {}) for f in spec["fields"]]}, dropped


def preset_values(key: str, **values: str) -> dict:
    """A curated form with these values in place of its examples (read from the source's own page or directory entry)."""
    spec = OVERRIDES[key]
    return spec | {"fields": [f | {"value": values.get(f["name"], f["value"])} for f in spec["fields"]]}


@cache
def _sigungu() -> list[tuple[str, str, str]]:
    """(5-digit code, 시·도, 시·군·구) of the official 법정동 file. A city split into 구 is listed by its 구 only.
    shortcut: as of the date in the file; replace the file when 시·군·구 change (the source updates once a year)."""
    return [tuple(x) for x in json.loads((ROOT / "packages/shared/regions/sigungu.json").read_text())["items"]]


_SIDO_SHORT = {"충청북도": ("충북",), "충청남도": ("충남",), "전북특별자치도": ("전북", "전라북"), "전남광주통합특별시": ("전남", "전라남", "광주"),
               "경상북도": ("경북",), "경상남도": ("경남",)}


def region_codes(want: str) -> tuple[list[list[str]], str]:
    """(시·군·구 to choose from as [code, name], the code when the words name exactly one). Never a guess: '고성군' or
    '중구' alone leaves the places of that name to choose from, '서울' leaves its 구, unknown words leave them all."""
    q = re.sub(r"\s", "", want)

    def hit(name: str) -> int:
        return len(name) if name and name in q else len(name) - 1 if len(name) > 2 and name[:-1] in q else 0
    rows = [(code, sido, name, *re.fullmatch(r"(?:(.+?시)(?=.+구$))?(.+)", name).groups()) for code, sido, name in _sigungu()]
    here = [r for r in rows if any(a in q for a in _SIDO_SHORT.get(r[1], (r[1][:2],)))]
    found = [r for r in here or rows if hit(r[4])] or [r for r in rows if len(r[4]) > 2 and hit(r[4]) and not here]
    in_city = [r for r in here or rows if r[3] and hit(r[3])]
    if both := [r for r in found if r in in_city]:
        found = both
    elif in_city and not found:
        found = in_city
    best = max((hit(r[4]) for r in found), default=0)  # 강남구 also contains 남구
    found = [r for r in found if hit(r[4]) == best]
    return [[r[0], f"{r[1]} {r[2]}"] for r in found or here or rows], found[0][0] if len(found) == 1 else ""


def _month(period: str) -> str:
    m = re.search(r"(20\d\d)\s*[년.\-/]?\s*(0?[1-9]|1[0-2])(?!\d)", period)
    return f"{m[1]}{int(m[2]):02d}" if m else "{this_month}" if re.search(r"이번\s*달|이달", period) else "{last_month}"


def data_go_kr(path: str, records_path: str = "", region: str = "", period: str = "") -> tuple[dict, list[str]]:
    """(the form of one data.go.kr request, what to tell the person). The real estate APIs take a 시·군·구 code and a
    contract month: the place comes from the person's words through the official code list, or is asked by name."""
    service, _, query = path.partition("?")
    extra, say = [], []
    if re.search(r"(^|&)LAWD_CD=", query):
        query = re.sub(r"(^|&)LAWD_CD=[^&]*", r"\1LAWD_CD={LAWD_CD}", query)
        options, code = region_codes(region)
        extra.append(field("LAWD_CD", "지역 (시·군·구)", options=options, value=code, help="한 번에 한 곳의 자료를 가져와요."))
        say.append(f"{options[0][1]} 한 곳의 한 달치만 가져와요" if code else "한 번에 한 시·군·구의 한 달치만 가져와요. 어느 곳인지 골라 주세요")
    if re.search(r"(^|&)DEAL_YMD=", query):
        query = re.sub(r"(^|&)DEAL_YMD=[^&]*", r"\1DEAL_YMD={DEAL_YMD}", query)
        extra.append(field("DEAL_YMD", "계약한 달", raw=True, pattern=r"^(20\d\d(0[1-9]|1[0-2])|\{(this|last)_month\})$", value=_month(period),
                           help="202511처럼 여섯 자리로 적어요. {last_month}는 가져올 때마다 지난달로 바뀌어요."))
    spec = preset_values("data_go_kr", service_path=service, query=query, records_path=records_path)
    # name_by: what tells one import from the next of the same source; the console puts it in the dataset's name
    return spec | {"fields": spec["fields"] + extra, "name_by": [f["name"] for f in extra]}, say  # after query: build_path fills in this order
