"""Workspace API tokens (0020): owners and admins make them for scripts and servers; the token is shown once.

A request with `Authorization: Bearer nx_...` acts in that one workspace with the token's role (editor or viewer,
capped by its creator's current role), audited as `token:<id>`. It reaches only the routes in auth.TOKEN_ROUTES;
every other route refuses tokens. Revoked, expired, or its creator left: the token stops working at once.
"""
import secrets
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from .audit import MANAGERS, record, require_role
from .auth import API_TOKEN, TenantCtx, tenant
from .db import tenant_session
from .errors import UdcpError
from .members import _token_hash

router = APIRouter(prefix="/api/v1")
COLUMNS = "id, name, role, scopes, prefix, created_by, created_at, expires_at, last_used_at, revoked_at"


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=60, pattern=r"^[^\x00-\x1f]+$")
    role: Literal["editor", "viewer"] = "viewer"
    days: int = Field(default=90, ge=1, le=365)
    # empty: every route in auth.TOKEN_ROUTES the role allows; otherwise only these areas of it (/api/v1/<scope>...)
    scopes: list[Literal["datasets", "pipelines", "connections", "briefs", "ontology"]] = Field(default=[], max_length=5)
    # only these datasets (/api/v1/datasets/<id>...): stored as 'datasets/<id>' scopes (0033); not the dataset list
    dataset_ids: list[uuid.UUID] = Field(default=[], max_length=20)


@router.get("/api-tokens")
def list_tokens(ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, MANAGERS)
    with tenant_session(ctx.tenant_id) as s:
        return [dict(r) for r in s.execute(text(f"select {COLUMNS} from platform.api_tokens order by created_at desc limit 100")).mappings()]


@router.post("/api-tokens", status_code=201)
def create_token(body: TokenIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, MANAGERS)  # a token is never a manager, so tokens cannot make tokens
    if body.dataset_ids and "datasets" in body.scopes:
        raise UdcpError("VAL.INVALID_INPUT", "'datasets' already covers every dataset; give dataset_ids or that scope")
    scopes = sorted(set(body.scopes) | {f"datasets/{d}" for d in body.dataset_ids})
    raw = API_TOKEN + secrets.token_urlsafe(32)
    with tenant_session(ctx.tenant_id) as s:
        if body.dataset_ids and s.execute(text("select count(*) from platform.datasets where id = any(:d)"),
                                          {"d": list(set(body.dataset_ids))}).scalar_one() != len(set(body.dataset_ids)):
            raise UdcpError("VAL.NOT_FOUND", "dataset not found")
        if s.execute(text("select count(*) from platform.api_tokens where revoked_at is null and expires_at > now()")).scalar_one() >= 20:
            raise UdcpError("RATE.API_TOKENS", "20 live api tokens per workspace")
        row = s.execute(text(f"""insert into platform.api_tokens (tenant_id, name, role, scopes, token_hash, prefix, created_by, expires_at)
            values (:t, :n, :r, :sc, :h, :p, :by, now() + make_interval(days => :d)) returning {COLUMNS}"""),
            {"t": ctx.tenant_id, "n": body.name, "r": body.role, "sc": scopes or None, "h": _token_hash(raw), "p": raw[:10],
             "by": ctx.principal.sub, "d": body.days}).mappings().one()
        record(s, ctx.tenant_id, ctx.principal.sub, "api_token.created", "api_token", str(row["id"]),
               {"name": body.name, "role": body.role, "days": body.days, "scopes": scopes}, request.state.trace_id)
    return {**dict(row), "token": raw}


@router.delete("/api-tokens/{token_id}", status_code=204)
def revoke_token(token_id: uuid.UUID, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, MANAGERS)
    with tenant_session(ctx.tenant_id) as s:
        if s.execute(text("update platform.api_tokens set revoked_at = now() where id = :i and revoked_at is null returning id"),
                     {"i": token_id}).first() is None:
            raise UdcpError("VAL.NOT_FOUND", "api token")
        record(s, ctx.tenant_id, ctx.principal.sub, "api_token.revoked", "api_token", str(token_id), None, request.state.trace_id)
