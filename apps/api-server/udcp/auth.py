"""Authentication (a person's BFF session cookie, or a workspace API token as Bearer) and tenant selection.

ADR-0007: a request's tenant comes only from a verified identity plus a membership row, never from the client alone.
Routes take `principal` (who) or `tenant` (who + which workspace); tests enforce that every non-public route does.
"""
import hashlib
import uuid
from dataclasses import dataclass
from fastapi import Depends, Header, Request
from sqlalchemy import text

from .db import engine
from .errors import UdcpError


@dataclass(frozen=True)
class Principal:
    sub: str
    email: str | None
    grant: tuple | None = None  # API token: (tenant_id, role, state); it reaches only that workspace's APIs
    hd: str | None = None  # Google Workspace domain claim from the verified id token (signup domain rule)
    email_verified: bool = False  # the id token said email_verified (sessions made before this field count as not)


@dataclass(frozen=True)
class TenantCtx:
    tenant_id: uuid.UUID
    role: str
    principal: Principal
    state: str = "ACTIVE"


SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


API_TOKEN = "nx_"
TOKEN_RATE = 120  # requests a minute per API token: a leaked or looping script cannot flood the workspace

# Every route an API token may call (below /api/v1); any other route refuses tokens, so a new route is closed until it is
# listed here. The token's role and scopes still apply. Connections, keys, saved pipelines and members are for people.
TOKEN_ROUTES = frozenset({
    "GET /briefs", "POST /briefs",
    "GET /datasets", "GET /datasets/{did}", "GET /datasets/{did}/rows", "GET /datasets/{did}/openapi.json",
    "GET /datasets/{did}/runs", "GET /datasets/{did}/export.{fmt}",
    "POST /datasets/upload", "POST /datasets/{did}/refresh", "POST /datasets/{did}/runs/{jid}/cancel",
    "GET /pipelines", "GET /pipelines/{pid}", "GET /pipelines/{pid}/export.{fmt}", "POST /pipelines/run",
    "GET /connections", "GET /connections/{cid}/catalog",
    "GET /ontology", "GET /ontology/objects/{object_type}", "GET /ontology/objects/{object_type}/{key}",
    "GET /ontology/objects/{object_type}/{key}/links/{link}", "GET /ontology/openapi.json",
})


def caller(request: Request, authorization: str | None = Header(default=None)) -> Principal:
    """A person (session cookie) or a workspace API token (0020). Only `tenant` takes tokens."""
    raw = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else ""
    if not raw.startswith(API_TOKEN):
        return principal(request, authorization)
    with engine.begin() as c:
        row = c.execute(text("select * from platform.api_token_lookup(:h)"),
                        {"h": hashlib.sha256(raw.encode()).digest()}).one_or_none()
    if row is None:  # unknown, revoked, expired, or its creator left the workspace
        raise UdcpError("AUTH.UNAUTHENTICATED", "api token not valid")
    if f"{request.method} {request.scope['route'].path.removeprefix('/api/v1')}" not in TOKEN_ROUTES:
        raise UdcpError("PERM.DENIED", "this route is not open to api tokens")
    if row.scopes and not any(f"{request.url.path}/".startswith(f"/api/v1/{sc}/") for sc in row.scopes):
        raise UdcpError("PERM.DENIED", "outside this api token's scopes")
    from . import ratelimit
    if not ratelimit.take(row.tenant_id, f"token:{row.id}", TOKEN_RATE, 60):
        raise UdcpError("RATE.LIMITED", f"{TOKEN_RATE} requests a minute per api token")
    return Principal(f"token:{row.id}", None, grant=(row.tenant_id, row.role, row.state))


def principal(request: Request, authorization: str | None = Header(default=None)) -> Principal:
    if authorization and authorization.lower().startswith("bearer "):
        if authorization[7:].strip().startswith(API_TOKEN):  # account routes (workspaces, devices, deletion) are for people
            raise UdcpError("PERM.DENIED", "api tokens reach workspace APIs only")
        raise UdcpError("AUTH.UNAUTHENTICATED", "only workspace api tokens are accepted as bearer")  # no cookie fallback
    from . import session
    s = session.current(request)
    if s is None:
        raise UdcpError("AUTH.UNAUTHENTICATED")
    # Cookie auth: a custom header forces a CORS preflight (no CORS is enabled), so another site cannot send it.
    if request.method not in SAFE_METHODS and not session._csrf_ok(request):
        raise UdcpError("PERM.DENIED", "missing CSRF header")
    request.state.free_sub = s["sub"]  # free-tier person share (freetier.EgressMeter)
    return Principal(s["sub"], s.get("email"), hd=s.get("hd"), email_verified=s.get("email_verified") is True)


def memberships_of(sub: str) -> list[dict]:
    # one statement, no session settings: autocommit saves the BEGIN and COMMIT round trips on every request
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        return [dict(r) for r in c.execute(text("select * from platform.memberships_of(:s)"), {"s": sub}).mappings()]


def tenant(request: Request, p: Principal = Depends(caller), x_tenant_id: uuid.UUID | None = Header(default=None)) -> TenantCtx:
    """Every tenant API. A suspended (operator) or deletion-scheduled workspace is closed; only restore and its status
    use tenant_any."""
    ctx = tenant_any(request, p, x_tenant_id)
    if ctx.state == "SUSPENDED":
        raise UdcpError("TENANT.SUSPENDED", "workspace suspended by the operator")
    if ctx.state != "ACTIVE":
        raise UdcpError("TENANT.DELETION_SCHEDULED", "workspace scheduled for deletion")
    return ctx


def tenant_any(request: Request, p: Principal = Depends(caller), x_tenant_id: uuid.UUID | None = Header(default=None)) -> TenantCtx:
    if p.grant:
        tid, role, state = p.grant
        if x_tenant_id not in (None, tid):
            raise UdcpError("PERM.DENIED", "api token belongs to another tenant")
        request.state.free_tenant = tid  # free-tier share (freetier.EgressMeter): only a verified workspace is charged
        return TenantCtx(tid, role, p, state)
    ms = memberships_of(p.sub)
    if x_tenant_id is None:
        if len(ms) != 1:
            raise UdcpError("TENANT.SELECTION_REQUIRED")
        m = ms[0]
    else:
        m = next((m for m in ms if m["tenant_id"] == x_tenant_id), None)
        if m is None:
            raise UdcpError("PERM.DENIED", "not a member of the requested tenant")
    request.state.free_tenant = m["tenant_id"]
    return TenantCtx(m["tenant_id"], m["role"], p, m.get("state", "ACTIVE"))
