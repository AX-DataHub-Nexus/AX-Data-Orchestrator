"""OIDC authentication (BFF session cookie, or a bearer token for tests and API clients) and tenant selection.

ADR-0007: a request's tenant comes only from a verified identity plus a membership row, never from the client alone.
Routes take `principal` (who) or `tenant` (who + which workspace); tests enforce that every non-public route does.
"""
import hashlib
import uuid
from dataclasses import dataclass, field
from functools import cache

import jwt
from fastapi import Depends, Header, Request
from sqlalchemy import text

from .config import OIDC_AUDIENCE, OIDC_ISSUER
from .db import engine
from .errors import UdcpError


@dataclass(frozen=True)
class Principal:
    sub: str
    email: str | None
    token: str = field(default="", repr=False, compare=False)  # for Keycloak's Account API on the user's behalf
    grant: tuple | None = None  # API token: (tenant_id, role, state); it reaches only that workspace's APIs


@dataclass(frozen=True)
class TenantCtx:
    tenant_id: uuid.UUID
    role: str
    principal: Principal
    state: str = "ACTIVE"


@cache
def _jwks() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{OIDC_ISSUER}/protocol/openid-connect/certs", cache_keys=True, lifespan=300)


SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


API_TOKEN = "nx_"
TOKEN_RATE = 120  # requests a minute per API token: a leaked or looping script cannot flood the workspace


def caller(request: Request, authorization: str | None = Header(default=None)) -> Principal:
    """A person (session or OIDC bearer) or a workspace API token (0020). Only `tenant` takes tokens."""
    raw = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else ""
    if not raw.startswith(API_TOKEN):
        return principal(request, authorization)
    with engine.begin() as c:
        row = c.execute(text("select * from platform.api_token_lookup(:h)"),
                        {"h": hashlib.sha256(raw.encode()).digest()}).one_or_none()
    if row is None:  # unknown, revoked, expired, or its creator left the workspace
        raise UdcpError("AUTH.UNAUTHENTICATED", "api token not valid")
    if row.scopes and not any(request.url.path.startswith(f"/api/v1/{sc}") for sc in row.scopes):
        raise UdcpError("PERM.DENIED", "outside this api token's scopes")
    from . import ratelimit
    if not ratelimit.take(row.tenant_id, f"token:{row.id}", TOKEN_RATE, 60):
        raise UdcpError("RATE.LIMITED", f"{TOKEN_RATE} requests a minute per api token")
    return Principal(f"token:{row.id}", None, grant=(row.tenant_id, row.role, row.state))


def principal(request: Request, authorization: str | None = Header(default=None)) -> Principal:
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        if token.startswith(API_TOKEN):  # account routes (workspaces, devices, account deletion) are for people
            raise UdcpError("PERM.DENIED", "api tokens reach workspace APIs only")
    else:
        from . import session
        token = session.access_token(request)
        if token is None:
            raise UdcpError("AUTH.UNAUTHENTICATED")
        # Cookie auth: a custom header forces a CORS preflight (no CORS is enabled), so another site cannot send it.
        if request.method not in SAFE_METHODS and (request.headers.get("x-csrf") != "1" or
                                                   request.headers.get("sec-fetch-site") not in (None, "same-origin")):
            raise UdcpError("PERM.DENIED", "missing CSRF header")
    claims = verify_access(token)
    return Principal(claims["sub"], claims.get("email"), token)


def verify_access(token: str) -> dict:
    try:
        key = _jwks().get_signing_key_from_jwt(token).key
    except jwt.PyJWKClientConnectionError as e:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", type(e).__name__)
    except jwt.PyJWTError as e:
        raise UdcpError("AUTH.UNAUTHENTICATED", type(e).__name__)
    try:  # algorithms pinned: no alg=none / HS256 key-confusion
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=OIDC_AUDIENCE, issuer=OIDC_ISSUER,
                            options={"require": ["exp", "iat", "iss", "aud", "sub"]}, leeway=30)
    except jwt.PyJWTError as e:
        raise UdcpError("AUTH.UNAUTHENTICATED", type(e).__name__)
    if claims.get("email_verified") is not True:
        raise UdcpError("PERM.DENIED", "email not verified")
    return claims


def memberships_of(sub: str) -> list[dict]:
    with engine.begin() as c:
        return [dict(r) for r in c.execute(text("select * from platform.memberships_of(:s)"), {"s": sub}).mappings()]


def tenant(p: Principal = Depends(caller), x_tenant_id: uuid.UUID | None = Header(default=None)) -> TenantCtx:
    """Every tenant API. A workspace scheduled for deletion is closed; only restore and its status use tenant_any."""
    ctx = tenant_any(p, x_tenant_id)
    if ctx.state != "ACTIVE":
        raise UdcpError("TENANT.DELETION_SCHEDULED", "workspace scheduled for deletion")
    return ctx


def tenant_any(p: Principal = Depends(caller), x_tenant_id: uuid.UUID | None = Header(default=None)) -> TenantCtx:
    if p.grant:
        tid, role, state = p.grant
        if x_tenant_id not in (None, tid):
            raise UdcpError("PERM.DENIED", "api token belongs to another tenant")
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
    return TenantCtx(m["tenant_id"], m["role"], p, m.get("state", "ACTIVE"))
