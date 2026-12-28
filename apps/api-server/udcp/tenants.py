"""Self-service: who am I, my signed-in devices, create a workspace, read the current workspace."""
import os
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from .audit import record, require_role
from .auth import Principal, TenantCtx, memberships_of, principal, tenant, tenant_any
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


_OS = (("Windows", "Windows"), ("iPhone", "iOS"), ("iPad", "iPadOS"), ("Android", "Android"), ("Mac OS X", "macOS"),
       ("CrOS", "ChromeOS"), ("Linux", "Linux"))
_BROWSER = (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))


def _ua(ua: str) -> tuple[str | None, str | None]:
    """A coarse (os, browser) label from the User-Agent; the raw string is never shown."""
    return (next((n for k, n in _OS if k in ua), None), next((n for k, n in _BROWSER if k in ua), None))


@router.get("/me/devices")
def my_devices(request: Request, p: Principal = Depends(principal)):
    """The caller's own live sessions (session.py's per-user index), one device entry each."""
    from . import session
    out = []
    for d in session.devices(p.sub, request.cookies.get(session.SID_COOKIE)):
        os_, browser = _ua(d.get("ua") or "")
        out.append({"os": os_, "os_version": None, "device": None, "mobile": any(m in (d.get("ua") or "")
                    for m in ("Mobile", "Android", "iPhone")), "current": d["current"], "last_access": d.get("seen"),
                    "sessions": [{"id": d["id"], "browser": browser, "ip": d.get("ip"), "started": d.get("created"),
                                  "last_access": d.get("seen"), "expires": d.get("expires"), "current": d["current"],
                                  "apps": []}]})
    return out


@router.delete("/me/sessions/{sid}", status_code=204)
def end_session(sid: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")], p: Principal = Depends(principal)):
    from . import session
    if not session.end(p.sub, sid):  # unknown, or not the caller's own session
        raise UdcpError("VAL.NOT_FOUND", "session")


@router.delete("/me/sessions", status_code=204)
def end_all_sessions(p: Principal = Depends(principal)):
    """Sign out everywhere, this device included."""
    from . import session
    session.end_all(p.sub)


@router.delete("/me", status_code=204)
def leave_all(request: Request, p: Principal = Depends(principal)):
    """Account deletion, our half (ADR-0015 §3): drop every membership and every session. The Google account is the
    user's own. A sole owner of a live workspace must delete it or hand it over first, so no workspace is left
    without an owner."""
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
    from . import session
    session.end_all(p.sub)


def signup_allowed(email: str | None, hd: str | None = None) -> bool:
    """UDCP_SIGNUP=open (default) lets anyone make a workspace. Any other value (invite; a typo fails closed) allows
    only UDCP_SIGNUP_ALLOW: comma-separated emails or domains (example.com or @example.com). The email is verified.
    A domain entry counts only when the id token's `hd` claim names that domain (review H3): a verified address at a
    non-Workspace domain does not prove the domain still owns it."""
    if os.environ.get("UDCP_SIGNUP", "open") == "open":
        return True
    email = (email or "").strip().lower()
    for entry in filter(None, (e.strip().lower() for e in os.environ.get("UDCP_SIGNUP_ALLOW", "").split(","))):
        dom = entry.lstrip("@")
        if email and (email == entry or (email.endswith("@" + dom) and (hd or "").lower() == dom)):
            return True
    return False


@router.post("/tenants", status_code=201)
def create_tenant(body: TenantIn, request: Request, p: Principal = Depends(principal)):
    if not signup_allowed(p.email, p.hd):
        raise UdcpError("TENANT.SIGNUP_CLOSED", "invite-only sign-up: email not on UDCP_SIGNUP_ALLOW")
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
