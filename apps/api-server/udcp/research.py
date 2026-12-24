"""Research: read a public OpenAPI (3.x or Swagger 2.0) document and turn it into something usable.

Output: the read-only (GET) operations with their parameters, the list each response holds (records path and
fields), pagination parameters, the auth the API wants, and a connection draft that POST /connections accepts as is.
The document is fetched through egress (pinned IP, no redirects, size cap) and parsed with yaml.safe_load; it is
untrusted data: nothing in it is executed or followed outside the document itself ($ref is local only).
"""
import json
import uuid
from urllib.parse import urljoin, urlsplit

import yaml
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from . import egress, profile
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


def _records(doc: dict, schema) -> tuple[str | None, list[dict]]:
    """Where the list of records sits in a response: '' = the body is the list, 'data' = body.data, None = no list."""
    schema = _ref(doc, schema)
    if schema.get("type") == "array":
        return "", _fields(doc, schema.get("items"))
    for name, p in (schema.get("properties") or {}).items():
        p = _ref(doc, p)
        if p.get("type") == "array" and _fields(doc, p.get("items")):
            return _s(name, 100), _fields(doc, p.get("items"))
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
