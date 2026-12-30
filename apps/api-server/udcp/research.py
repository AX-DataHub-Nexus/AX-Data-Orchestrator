"""Research: read a public OpenAPI (3.x or Swagger 2.0) document and turn it into something usable.

Output: the read-only (GET) operations with their parameters, the list each response holds (records path and
fields), pagination parameters, the auth the API wants, and a connection draft that POST /connections accepts as is.
The document is fetched through egress (pinned IP, no redirects, size cap) and parsed with yaml.safe_load; it is
untrusted data: nothing in it is executed or followed outside the document itself ($ref is local only).
"""
import json
import re
import uuid
from urllib.parse import quote_plus, urlencode, urljoin, urlsplit

import yaml
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from . import egress, profile, webtable
from .audit import record, require_role
from .auth import TenantCtx, tenant
from .db import tenant_session
from .errors import UdcpError

router = APIRouter(prefix="/api/v1")
MAX_SPEC = 5 * 1024 * 1024
MAX_YAML = 1024 * 1024  # pure-Python YAML parsing is slow; JSON may use the full MAX_SPEC
MAX_OPS = 200
PAGINATION = {"page", "per_page", "page_size", "pagesize", "limit", "offset", "cursor", "page_token", "pagetoken",
              "after", "before", "starting_after", "next", "skip", "top", "$top", "$skip"}


class _NoAliases(yaml.SafeLoader):
    """Anchors/aliases let a small document expand into a huge tree (billion laughs); OpenAPI does not need them."""
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("YAML aliases are not allowed")
        return super().compose_node(parent, index)


def _s(v, n: int) -> str:
    """Text from untrusted document values: strings and numbers only, never str() of a nested structure."""
    return v[:n] if isinstance(v, str) else str(v)[:n] if isinstance(v, (int, float)) and not isinstance(v, bool) else ""


def _ref(doc: dict, node, depth: int = 0):
    """Follow a local $ref (#/a/b). Remote refs and cycles past depth 8 resolve to {}."""
    while isinstance(node, dict) and "$ref" in node and depth < 8:
        ref = node["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/"):
            return {}
        node = doc
        for part in ref[2:].split("/"):
            node = node.get(part.replace("~1", "/").replace("~0", "~"), {}) if isinstance(node, dict) else {}
        depth += 1
    return node if isinstance(node, dict) and "$ref" not in node else {}


def _fields(doc: dict, schema, depth: int = 0) -> list[dict]:
    schema = _ref(doc, schema)
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    for part in (schema.get("allOf") if isinstance(schema.get("allOf"), list) else [])[:20]:
        props = {**props, **(_ref(doc, part).get("properties") or {})}
    out = []
    for name, p in list(props.items())[:100]:
        p = _ref(doc, p)
        out.append({"name": _s(name, 100), "type": _s(p.get("type"), 20) or ("object" if "properties" in p else "unknown"),
                    "description": _s(p.get("description"), 200)})
    return out


def _records(doc: dict, schema, depth: int = 0) -> tuple[str | None, list[dict]]:
    """Where the list of records sits in a response: '' = the body is the list, 'data' = body.data, None = no list."""
    schema = _ref(doc, schema)
    if schema.get("type") == "array":
        return "", _fields(doc, schema.get("items"))
    for name, p in (schema.get("properties") or {}).items():
        p = _ref(doc, p)
        if p.get("type") == "array" and _fields(doc, p.get("items")):
            return _s(name, 100), _fields(doc, p.get("items"))
    if depth < 4:  # an envelope such as data.go.kr's response.body.items.item
        for name, p in (schema.get("properties") or {}).items():
            inner, fields = _records(doc, p, depth + 1) if _ref(doc, p).get("properties") else (None, [])
            if inner is not None:
                return f"{_s(name, 100)}.{inner}".rstrip("."), fields
    return None, _fields(doc, schema)


def _response_schema(op: dict, v3: bool):
    responses = op.get("responses") if isinstance(op.get("responses"), dict) else {}
    r = responses.get("200") or responses.get(200) or responses.get("201") or responses.get("default") or {}
    if not isinstance(r, dict):
        return {}
    if not v3:
        return r.get("schema", {})
    content = r.get("content") if isinstance(r.get("content"), dict) else {}
    media = content.get("application/json") or next((v for k, v in content.items() if "json" in k), {})
    return media.get("schema", {}) if isinstance(media, dict) else {}


def _auth(doc: dict, v3: bool) -> dict:
    schemes = (doc.get("components", {}) or {}).get("securitySchemes", {}) if v3 else doc.get("securityDefinitions", {})
    found = []
    for name, sc in (schemes or {}).items():
        sc = _ref(doc, sc)
        t, where = sc.get("type"), sc.get("in")
        if t == "apiKey" and where == "header":
            found.append({"auth_type": "api_key", "header_name": _s(sc.get("name"), 100), "supported": True})
        elif t == "http" and _s(sc.get("scheme"), 20).lower() == "bearer":
            found.append({"auth_type": "bearer", "supported": True})
        elif (t == "http" and _s(sc.get("scheme"), 20).lower() == "basic") or t == "basic":
            found.append({"auth_type": "basic", "supported": True})
        elif t in ("oauth2", "openIdConnect"):
            found.append({"auth_type": "oauth2", "supported": False, "note": "OAuth2 연결은 아직 지원하지 않아요(곧 열려요)."})
        elif t == "apiKey":
            found.append({"auth_type": "api_key", "supported": False, "note": f"키를 {_s(where, 20)}에 넣는 방식은 아직 지원하지 않아요."})
    return {"schemes": found[:10], "preferred": next((f for f in found if f["supported"]), None)}


def _base_url(doc: dict, v3: bool, spec_url: str) -> str | None:
    if v3:
        servers = doc.get("servers") if isinstance(doc.get("servers"), list) else []
        first = servers[0] if servers and isinstance(servers[0], dict) else {}
        raw = _s(first.get("url"), 500) if first else "/"
        variables = first.get("variables") if isinstance(first.get("variables"), dict) else {}
        for k, v in list(variables.items())[:20]:  # server variables: take each default
            raw = raw.replace("{" + _s(k, 50) + "}", _s(v.get("default") if isinstance(v, dict) else None, 100))
        base = urljoin(spec_url, raw)
    else:
        schemes = doc.get("schemes") if isinstance(doc.get("schemes"), list) and doc.get("schemes") else ["https"]
        host = _s(doc.get("host"), 200) or urlsplit(spec_url).netloc
        base = f"{_s(schemes[0], 10)}://{host}{_s(doc.get('basePath'), 200)}"
    u = urlsplit(base)
    return base.rstrip("/") if u.scheme in ("http", "https") and u.hostname else None


# Hosts where every subdomain is somebody else's site: two names under one of these are not the same owner.
_SHARED = ("github.io", "githubusercontent.com", "gitlab.io", "pages.dev", "workers.dev", "vercel.app", "netlify.app", "web.app",
           "firebaseapp.com", "herokuapp.com", "onrender.com", "run.app", "appspot.com", "cloudfront.net", "amazonaws.com",
           "azurewebsites.net", "azure-api.net", "windows.net", "hf.space", "readthedocs.io", "gitbook.io", "notion.site",
           "tistory.com", "blogspot.com", "wordpress.com", "fly.dev", "surge.sh", "replit.app", "ngrok.io", "ngrok-free.app")
_SECOND = {"co", "or", "go", "ac", "ne", "re", "pe", "com", "org", "net", "gov", "edu"}  # go.kr, co.uk, com.au


def same_site(a, b) -> bool:
    """Both https and run by the same owner as far as the names tell: one host, or two under one registered domain.
    A key is only ever asked for an address that passes this against the page or document it was read from.
    shortcut: a short list instead of the Public Suffix List; an unlisted shared host is the gap, use the PSL if one turns up."""
    ua, ub = (urlsplit(x) if isinstance(x, str) else urlsplit("") for x in (a, b))
    ha, hb = (ua.hostname or "").lower().rstrip("."), (ub.hostname or "").lower().rstrip(".")
    if ua.scheme != "https" or ub.scheme != "https" or not ha or not hb:
        return False
    if ha == hb:
        return True

    def owner(host: str) -> str | None:
        parts = host.split(".")
        if any(host == s or host.endswith("." + s) for s in _SHARED) or parts[-1].isdigit() or ":" in host:
            return None
        n = 3 if len(parts[-1]) == 2 and len(parts) > 2 and (parts[-2] in _SECOND or len(parts[-2]) == 2) else 2
        return ".".join(parts[-n:]) if len(parts) >= n else None
    return owner(ha) is not None and owner(ha) == owner(hb)


def analyze(doc, spec_url: str) -> dict:
    if not isinstance(doc, dict) or not (_s(doc.get("openapi"), 10).startswith("3") or doc.get("swagger") == "2.0"):
        raise UdcpError("VAL.INVALID_SPEC", "not an OpenAPI 3.x or Swagger 2.0 document")
    v3 = "openapi" in doc
    ops = []
    for path, item in (doc.get("paths") or {}).items():
        item = _ref(doc, item)
        op = item.get("get") if isinstance(item.get("get"), dict) else None
        if op is None:
            continue
        params = [_ref(doc, p) for p in (item.get("parameters") or []) + (op.get("parameters") or [])]
        params = [{"name": _s(p.get("name"), 100), "in": _s(p.get("in"), 20), "required": p.get("required") is True}
                  for p in params if p.get("name")]
        records_path, fields = _records(doc, _response_schema(op, v3))
        ops.append({
            "path": _s(path, 300), "summary": _s(op.get("summary"), 200) or _s(op.get("operationId"), 200),
            "params": params[:30], "records_path": records_path, "fields": fields,
            "pagination": sorted({p["name"] for p in params if p["name"].lower() in PAGINATION}),
            "ready": not any(p["required"] for p in params) and "{" not in _s(path, 300),
        })
        if len(ops) >= MAX_OPS:
            break
    # Lists first: they are what becomes a table.
    ops.sort(key=lambda o: (o["records_path"] is None, not o["ready"], o["path"]))
    info = doc.get("info") if isinstance(doc.get("info"), dict) else {}
    auth, base = _auth(doc, v3), _base_url(doc, v3, spec_url)
    draft = None
    test_op = next((o for o in ops if o["ready"]), None)
    if base and test_op:
        pref = auth["preferred"] or {"auth_type": "none"}
        config = {"endpoint": base, "test_path": test_op["path"]}
        if pref["auth_type"] == "api_key":
            config["header_name"] = pref["header_name"]
        draft = {"preset": "custom_rest", "name": _s(info.get("title"), 100) or str(urlsplit(base).hostname)[:100],
                 "auth_type": pref["auth_type"], "config": config}
    return {"title": _s(info.get("title"), 200), "version": _s(info.get("version"), 50),
            "description": _s(info.get("description"), 1000), "base_url": base, "auth": auth,
            "operations": ops, "operation_count": len(ops), "connection_draft": draft}


def fetch(url: str) -> dict:
    try:
        reply = egress.get(url, {"Accept": "application/json, application/yaml;q=0.9, */*;q=0.1",
                                 "User-Agent": "UDCP-research/1"}, max_body=MAX_SPEC)
    except egress.Blocked:
        raise UdcpError("NET.EGRESS_BLOCKED", "destination not allowed") from None
    except Exception as e:  # DNS, TLS, timeouts: message may carry hosts/IPs, so only the type
        raise UdcpError("NET.UNEXPECTED_RESPONSE", type(e).__name__) from None
    if reply.status != 200:
        raise UdcpError("VAL.INVALID_SPEC", f"HTTP {reply.status}")
    if len(reply.body) >= MAX_SPEC:
        raise UdcpError("VAL.INVALID_SPEC", "document larger than 5 MB")
    try:
        doc = json.loads(reply.body)
    except RecursionError:
        raise UdcpError("VAL.INVALID_SPEC", "nested too deeply") from None
    except ValueError:
        if len(reply.body) > MAX_YAML:
            raise UdcpError("VAL.INVALID_SPEC", "YAML document larger than 1 MB") from None
        try:
            doc = yaml.load(reply.body, Loader=_NoAliases)  # SafeLoader: no object construction from tags
        except (yaml.YAMLError, RecursionError, ValueError):
            raise UdcpError("VAL.INVALID_SPEC", "neither JSON nor YAML") from None
    try:
        return analyze(doc, url)
    except UdcpError:
        raise
    except (AttributeError, TypeError, ValueError, KeyError, RecursionError) as e:  # odd shapes in an untrusted document
        raise UdcpError("VAL.INVALID_SPEC", type(e).__name__) from None


class ResearchIn(BaseModel):
    url: str = Field(min_length=8, max_length=500, pattern=r"^https?://")
    brief_id: uuid.UUID | None = None  # rank operations by how many of the brief's fields they return


def rank(result: dict, wanted: list[str]) -> dict:
    """Step 6 on research: score every list operation against the need and put the best match first."""
    for op in result["operations"]:
        op["coverage"] = profile.coverage(wanted, op["fields"])
    result["operations"].sort(key=lambda o: (-(o["coverage"]["score"] or 0), o["records_path"] is None, not o["ready"]))
    best = result["operations"][0] if result["operations"] else None
    result["best_for_brief"] = best["path"] if best and best["coverage"]["score"] else None
    return result


@router.post("/research/openapi")
def research_openapi(body: ResearchIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    from .connections import EDITORS, _take_test_slot  # same per-workspace cap as connection tests (outbound call)
    from .datasets import brief_fields
    require_role(ctx, EDITORS)
    wanted = []
    if body.brief_id:
        with tenant_session(ctx.tenant_id) as s:
            wanted = brief_fields(s, body.brief_id)
    _take_test_slot(ctx.tenant_id)
    with tenant_session(ctx.tenant_id) as s:  # outbound call on the workspace's behalf: host only, not the full URL
        record(s, ctx.tenant_id, ctx.principal.sub, "research.fetched", "research", None,
               {"host": urlsplit(body.url).hostname}, request.state.trace_id)
    result = fetch(body.url)
    return (rank(result, wanted) if wanted else result) | {"source_url": body.url}


_DATE_SAMPLE = ((re.compile(r"^20\d{6}$"), "{yesterday}"), (re.compile(r"^20\d\d-\d\d-\d\d$"), "{yesterday_iso}"))
# the real estate APIs' own two variables: the form (connectform.data_go_kr) fills the place, never this page
_ASKED = {"lawd_cd": "{LAWD_CD}", "deal_ymd": "{last_month}"}
_FORMAT_PARAM = {"returntype", "_type", "type", "datatype", "resulttype", "format"}


def _query(params: list[dict], fmt: str) -> str | None:
    """The request variables of a data.go.kr API filled from its own specification; None when a required one has no
    sample value there (nothing is made up)."""
    out, asked = [], False
    want = "json" if "JSON" in fmt else "xml"
    for p in params:
        name, low = p["name"], p["name"].lower()
        if low == "servicekey" or not re.fullmatch(r"[^\s=&#?]{1,60}", name):
            continue
        v = "1" if low == "pageno" else "100" if low == "numofrows" else (want.upper() if low == "datatype" else want) if low in _FORMAT_PARAM \
            else _ASKED.get(low)
        asked |= low in _FORMAT_PARAM
        if v is None:
            if not p["required"]:
                continue
            v = next((to for rx, to in _DATE_SAMPLE if rx.match(p["sample"])), None) or quote_plus(p["sample"])
            if not v or v == "-":
                return None
        out.append(f"{name}={v}")
    if not asked and want == "json" and fmt != "JSON":
        out.append("_type=json")  # the gateway's usual switch where the page names no format variable
    return "&".join(out)


def _item(node, depth: int = 0) -> dict:
    """The properties of the row object ('item') in a data.go.kr response schema: header > body > items > item."""
    if not isinstance(node, dict) or depth > 12:
        return {}
    row = node.get("item")
    if isinstance(row, dict) and isinstance(p := row.get("properties") or (row.get("items") or {}).get("properties"), dict):
        return p
    return next((p for v in node.values() if (p := _item(v, depth + 1))), {})


def data_go_kr_detail(url: str) -> dict:
    """One Open API page of data.go.kr: what it holds, its request address, variables and answer columns, approval and
    cost, all as the page states them. `path` is None when the page does not give enough for a request."""
    html = webtable.decode(webtable.fetch(url, 1024 * 1024))
    md, p = webtable.markdown(html.encode(), url)
    fact = {k: (m.group(1).strip() if (m := re.search(rf"^- {k}\n([^\n-][^\n]*)", md, re.M)) else "") for k in
            ("설명", "데이터 포맷", "키워드", "비용부과유무", "업데이트 주기", "심의유형", "API 유형")}
    title = next((x[2:].strip() for x in md.splitlines() if x.startswith("# ")), p.title)
    out = {"title": title[:150], "summary": fact["설명"][:600], "keywords": fact["키워드"][:200], "format": fact["데이터 포맷"],
           "approval": fact["심의유형"][:100], "cost": fact["비용부과유무"][:50], "cycle": fact["업데이트 주기"][:50],
           "columns": [], "path": None, "elsewhere": "LINK" in fact["API 유형"]}  # LINK: the agency's own site and key
    spec = re.search(r"const swaggerJson = `(.*?)`;", html, re.S)
    base = re.search(r"https?://apis\.data\.go\.kr(/[A-Za-z0-9_./-]{3,200})", md)
    if spec and spec.group(1).strip():
        try:  # a JSON document inside a JavaScript template literal
            raw = json.loads(re.sub(r"\\([\\`$])", r"\1", spec.group(1)))
            doc = analyze(raw, url)
        except (ValueError, UdcpError):
            return out
        op = next(iter(doc["operations"]), None)
        root = urlsplit(doc["base_url"] or "")
        if not op or root.hostname != "apis.data.go.kr":
            return out
        out["columns"] = [f["description"] or f["name"] for f in op["fields"] if f["name"] not in ("header", "body")] \
            or [str(p.get("description") or k) for k, p in _item(raw.get("paths")).items() if isinstance(p, dict)]  # inside an envelope
        params = [p | {"sample": ""} for p in op["params"] if p["in"] == "query"]
        if '"numOfRows"' in spec.group(1) and not any(p["name"].lower() == "numofrows" for p in params):
            params += [{"name": n, "required": True, "sample": ""} for n in ("pageNo", "numOfRows")]  # named in the answer only
        query = _query(params, out["format"])
        path = root.path.rstrip("/") + op["path"]
    elif base:
        tables = [webtable._rows(t) for t in p.tables]
        spec_tables = [t for t in tables if t and "항목명(영문)" in t[0]][:2]
        if len(spec_tables) < 2:
            return out
        out["columns"] = [r.get("항목명(국문)", "") for r in spec_tables[1]
                          if r["항목명(영문)"].lower() not in ("resultcode", "resultmsg", "numofrows", "pageno", "totalcount", "items", "item")]
        query = _query([{"name": r["항목명(영문)"], "required": r.get("항목구분", "").startswith("필"), "sample": r.get("샘플데이터", "")}
                        for r in spec_tables[0]], out["format"])
        path = base.group(1)
    else:
        return out
    out["columns"] = [c[:60] for c in out["columns"] if c][:60]
    if query is not None and ("JSON" in out["format"] or "XML" in out["format"]) and len(query) <= 250 and "{" not in path:
        out["path"] = f"{path}?{query}"
    return out


FILE_PAGE = re.compile(r"https://www\.data\.go\.kr/data/(\d{1,12})/fileData\.do")
_FILE_BUTTON = r"fn_fileDataDown\(\s*'%s'\s*,\s*'([^']{1,100})'\s*,\s*'([^']{0,60})'\s*,\s*'(\d{1,6})'"
READABLE = ("CSV", "TSV", "XLSX", "JSON", "XML", "ZIP")  # what profile.rows_from reads, as the portal names formats


def _file_button(html: str, pk: str) -> tuple[str, ...] | None:
    """(detail id, file id, number) of the page's own download button; none when the agency's site holds the file."""
    m = re.search(_FILE_BUTTON % pk, html)
    return m.groups() if m else None


def data_go_kr_file_page(url: str) -> dict:
    """One file entry of data.go.kr as its page describes it (schema.org Dataset): columns, licence, format, cycle.
    `here`: the portal itself hands the file out; `ready`: and in a format read here. Nothing is downloaded."""
    m = FILE_PAGE.fullmatch(url)
    if not m:
        raise UdcpError("VAL.INVALID_INPUT", "not a data.go.kr file page")
    html = webtable.decode(webtable.fetch(url, 1024 * 1024))
    doc: dict = {}
    for raw in re.findall(r"<script[^>]*ld\+json[^>]*>(.*?)</script>", html, re.S):
        try:
            d = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if isinstance(d, dict) and d.get("@type") == "Dataset":
            doc = d

    def named(key: str) -> list[dict]:
        v = doc.get(key)
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []
    lic = doc.get("license")
    fmt = str(doc.get("encodingFormat") or "").upper()[:30]
    here = _file_button(html, m[1]) is not None
    return {"title": str(doc.get("name") or "")[:150], "summary": str(doc.get("description") or "")[:600],
            "keywords": str(doc.get("keywords") or "")[:200], "format": fmt, "updated": str(doc.get("dateModified") or "")[:10],
            "license": str(lic.get("name") or "")[:80] if isinstance(lic, dict) else "",
            "cycle": next((str(p.get("value") or "")[:50] for p in named("additionalProperty") if p.get("name") == "업데이트 주기"), ""),
            "columns": [str(c["name"])[:60] for c in named("variableMeasured") if c.get("name")][:60],
            "here": here, "ready": here and any(f in READABLE for f in re.split(r"\W+", fmt))}


def data_go_kr_file(url: str, budget: int) -> bytes:
    """The newest file of a data.go.kr file page, got the way the page's own button gets it: no sign-in, robots.txt
    checked for every address. The file id changes with each upload, so it is looked up every time.
    The portal asks for a captcha when it wants a person: then this stops, and never asks for the file anyway."""
    m = FILE_PAGE.fullmatch(url)
    button = m and _file_button(webtable.decode(webtable.fetch(url, 1024 * 1024)), m[1])
    if not button:
        raise UdcpError("DATA.DOWNLOAD_BY_HAND", "the page has no download button of its own")
    root = "https://www.data.go.kr"

    def ask(path: str, form: dict) -> dict:
        try:
            if not webtable.allowed(root + path):
                raise UdcpError("DATA.ROBOTS_DISALLOWED", "robots.txt disallows this address")
            r = egress.get(root + path, webtable.HEADERS | {"Content-Type": "application/x-www-form-urlencoded"},
                           max_body=256 * 1024, method="POST", content=urlencode(form).encode())
        except UdcpError:
            raise
        except Exception as e:  # noqa: BLE001 - DNS, TLS, timeout: one catalog code
            raise UdcpError(egress.classify_exc(e)[1], type(e).__name__) from None
        if r.status == 403:  # the page shows its captcha for this
            raise UdcpError("DATA.DOWNLOAD_BY_HAND", "the portal asks for a person (403)")
        try:
            got = json.loads(r.body) if r.status == 200 else None
        except ValueError:
            got = None
        if not isinstance(got, dict):
            raise UdcpError("NET.UNEXPECTED_RESPONSE", f"HTTP {r.status}")
        return got
    detail, file_id, number = button
    got = ask("/tcs/dss/selectFileDataDownload.do", {"publicDataPk": m[1], "publicDataDetailPk": detail, "atchFileId": file_id,
                                                     "fileDetailSn": number, "publicDataTyCode": "PR0051"})
    file = {"atchFileId": str(got.get("atchFileId") or ""), "fileDetailSn": str(got.get("fileDetailSn") or "")}
    if got.get("status") is not True or not all(re.fullmatch(r"\w{1,60}", v) for v in file.values()):
        raise UdcpError("DATA.DOWNLOAD_BY_HAND", "the portal gave no file")
    if ask("/cmm/cmm/check-limit.json", file).get("needCaptcha") is not False:
        raise UdcpError("DATA.DOWNLOAD_BY_HAND", "the portal asks for a person (captcha)")
    body = webtable.fetch(f"{root}/cmm/cmm/fileDownload.do?{urlencode(file)}", budget)
    if len(body) >= budget:
        raise UdcpError("VAL.FILE_TOO_LARGE", f"file larger than {budget // (1024 * 1024)} MB")
    return body
