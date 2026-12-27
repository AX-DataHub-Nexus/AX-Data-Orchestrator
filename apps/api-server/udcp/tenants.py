"""Self-service: who am I, my signed-in devices, create a workspace, read the current workspace."""
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from .audit import record, require_role
from .auth import Principal, TenantCtx, memberships_of, principal, tenant, tenant_any
from .config import OIDC_ISSUER
from .db import engine, tenant_session
from .errors import UdcpError
from .state_machine import transition

router = APIRouter(prefix="/api/v1")
# shortcut: fixed per-user cap against sign-up abuse; move to plan-based quotas when billing lands.
MAX_OWNED_TENANTS = 10
OWNERS = {"owner"}
GRACE_DAYS = 7  # the owner can restore until then; the worker purges after (worker.purge_tenants)


class TenantIn(BaseModel):
    slug: str = Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")
    name: str = Field(min_length=1, max_length=100)


@router.get("/me")
def me(p: Principal = Depends(principal)):
    return {"sub": p.sub, "email": p.email, "memberships": memberships_of(p.sub)}


def _account(method: str, path: str, authorization: str) -> httpx.Response:
    """Keycloak Account API with the caller's own token (audience 'account'): a user only ever sees and ends their
    own sessions, and the API holds no admin credential. The token was verified by principal() first."""
    try:
        r = httpx.request(method, f"{OIDC_ISSUER}/account{path}", headers={"Authorization": authorization,
                          "Accept": "application/json"}, timeout=10)
    except httpx.HTTPError as e:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", type(e).__name__) from None
    if r.status_code in (401, 403):
        raise UdcpError("PERM.DENIED", f"account api {r.status_code}")
    if r.status_code == 404:  # unknown session, or one that is not the caller's
        raise UdcpError("VAL.NOT_FOUND", "session")
    if r.status_code >= 400:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", f"account api {r.status_code}")
    return r


@router.get("/me/devices")
def my_devices(p: Principal = Depends(principal)):
    out = []
    try:
        devices = _account("GET", "/sessions/devices", f"Bearer {p.token}").json()
    except ValueError:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", "account api returned non-JSON") from None
    for d in devices:
        out.append({"os": d.get("os"), "os_version": d.get("osVersion"), "device": d.get("device"),
                    "mobile": bool(d.get("mobile")), "current": bool(d.get("current")), "last_access": d.get("lastAccess"),
                    "sessions": [{"id": x.get("id"), "browser": x.get("browser"), "ip": x.get("ipAddress"),
                                  "started": x.get("started"), "last_access": x.get("lastAccess"), "expires": x.get("expires"),
                                  "current": bool(x.get("current")),
                                  "apps": [c.get("clientName") or c.get("clientId") for c in x.get("clients", [])]}
                                 for x in d.get("sessions", [])]})
    return out


@router.delete("/me/sessions/{sid}", status_code=204)
def end_session(sid: Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{8,64}$")], p: Principal = Depends(principal)):
    _account("DELETE", f"/sessions/{sid}", f"Bearer {p.token}")
    from .session import end_kc_session
    end_kc_session(sid)  # our cookie sessions bound to that Keycloak session end now, not at the next refresh


@router.delete("/me", status_code=204)
def leave_all(request: Request, p: Principal = Depends(principal)):
    """Account deletion, our half: drop every membership. The identity itself is deleted at Keycloak by the user
    (kc_action=delete_account), so the API still holds no admin credential. A sole owner of a live workspace must
    delete it or hand it over first, so no workspace is left without an owner."""
    ms = memberships_of(p.sub)
    for m in ms:
        if m["role"] == "owner" and m["state"] == "ACTIVE":
            with tenant_session(m["tenant_id"]) as s:
                if s.execute(text("select count(*) from platform.memberships where role = 'owner'")).scalar_one() == 1:
                    raise UdcpError("TENANT.LAST_OWNER", "sole owner of a live workspace")
    for m in ms:
        with tenant_session(m["tenant_id"], p.sub) as s:
            # their agent conversations can quote workspace data: they leave with the member (0019)
            s.execute(text("delete from platform.conversations where user_sub = :s"), {"s": p.sub})
            s.execute(text("delete from platform.memberships where user_sub = :s"), {"s": p.sub})
            record(s, m["tenant_id"], p.sub, "member.account_deleted", "member", p.sub, None, request.state.trace_id)


@router.post("/tenants", status_code=201)
def create_tenant(body: TenantIn, request: Request, p: Principal = Depends(principal)):
    with engine.begin() as c:  # duplicate slug -> 23505 -> CONFLICT.ALREADY_EXISTS (main.on_db_error)
        # one creation per person at a time, so parallel requests cannot all pass the count below
        c.execute(text("select pg_advisory_xact_lock(hashtextextended(:s, 0))"), {"s": "tenant_create:" + p.sub})
        owned = c.execute(text("select count(*) from platform.memberships_of(:s) where role = 'owner'"),
                          {"s": p.sub}).scalar_one()
        made = c.execute(text("select platform.created_count(:s)"), {"s": p.sub}).scalar_one()  # stepping down frees nothing
        if max(owned, made) >= MAX_OWNED_TENANTS:
            raise UdcpError("PERM.DENIED", "workspace limit reached")
        tid = c.execute(text("select platform.provision_tenant(:slug, :name, :sub, :email)"),
                        {"slug": body.slug, "name": body.name, "sub": p.sub, "email": p.email}).scalar_one()
    with tenant_session(tid) as s:
        record(s, tid, p.sub, "tenant.created", "tenant", str(tid), {"slug": body.slug}, request.state.trace_id)
    return {"id": tid, "slug": body.slug, "name": body.name, "role": "owner"}


@router.get("/tenants/current")
def current_tenant(ctx: TenantCtx = Depends(tenant_any)):
    with tenant_session(ctx.tenant_id) as s:  # RLS: only this tenant's row is visible
        row = s.execute(text("select id, slug, name, state, created_at, delete_after from platform.tenants")).mappings().one()
    return {**row, "role": ctx.role}


class DeleteIn(BaseModel):
    confirm: str = Field(max_length=41)  # the workspace slug, typed by the owner


@router.post("/tenants/current/delete")
def schedule_delete(body: DeleteIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    """Close the workspace now and purge it after GRACE_DAYS. Nothing is deleted yet."""
    require_role(ctx, OWNERS)
    trace = request.state.trace_id
    with tenant_session(ctx.tenant_id) as s:
        t = s.execute(text("select slug, row_version from platform.tenants for update")).one()
        if body.confirm != t.slug:
            raise UdcpError("VAL.INVALID_INPUT", "confirmation does not match the workspace slug")
        transition(s, "tenant", ctx.tenant_id, "DELETION_SCHEDULED", expected_version=t.row_version, actor_type="user",
                   actor_id=ctx.principal.sub, reason_code="tenant.deletion_requested", trace_id=trace)
        after = s.execute(text("update platform.tenants set delete_after = now() + make_interval(days => :d) "
                               "returning delete_after"), {"d": GRACE_DAYS}).scalar_one()
        record(s, ctx.tenant_id, ctx.principal.sub, "tenant.deletion_scheduled", "tenant", str(ctx.tenant_id),
               {"delete_after": after.isoformat()}, trace)
    return {"state": "DELETION_SCHEDULED", "delete_after": after}


@router.post("/tenants/current/restore")
def restore_tenant(request: Request, ctx: TenantCtx = Depends(tenant_any)):
    require_role(ctx, OWNERS)
    with tenant_session(ctx.tenant_id) as s:
        t = s.execute(text("select state, row_version from platform.tenants for update")).one()
        if t.state != "DELETION_SCHEDULED":
            raise UdcpError("STATE.INVALID_TRANSITION", f"tenant {t.state}")
        transition(s, "tenant", ctx.tenant_id, "ACTIVE", expected_version=t.row_version, actor_type="user",
                   actor_id=ctx.principal.sub, reason_code="tenant.restored", trace_id=request.state.trace_id)
        s.execute(text("update platform.tenants set delete_after = null"))
        record(s, ctx.tenant_id, ctx.principal.sub, "tenant.restored", "tenant", str(ctx.tenant_id), None,
               request.state.trace_id)
    return {"state": "ACTIVE"}
