"""Self-service: who am I, my signed-in devices, terms consent, my data and mail preferences, create a workspace,
read and export the current workspace."""
import hashlib
import json
import os
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import text

from . import freetier, ratelimit
from .audit import record, require_role
from .auth import Principal, TenantCtx, memberships_of, principal, tenant, tenant_any
from .config import LEGAL_VERSION, WORKSPACE_EXPORT_MAX_BYTES
from .db import engine, tenant_session
from .errors import UdcpError
from .platform_admin import is_admin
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
    consents = consents_of(p.sub)
    return {"sub": p.sub, "email": p.email, "memberships": memberships_of(p.sub), "legal_version": LEGAL_VERSION,
            "consent_required": consent_required(consents), "legal_updated": legal_updated(consents),
            "platform_admin": is_admin(p)}


CONSENT_DOCS = {"terms", "privacy", "age14"}


def consents_of(sub: str) -> list[dict]:
    with engine.begin() as c:
        return [dict(r) for r in c.execute(text("select * from platform.consents_of(:s)"), {"s": sub}).mappings()]


def consent_required(rows: list[dict]) -> bool:
    """Sign-up consent, once per person at any version. A newer text never sends a member back to the sign-up steps:
    the console announces it instead (terms art. 3, legal_updated)."""
    return not CONSENT_DOCS <= {r["doc"] for r in rows}


def legal_updated(rows: list[dict]) -> bool:
    """A member who has not accepted the current LEGAL_VERSION yet: show the notice, block nothing."""
    return not consent_required(rows) and not {"terms", "privacy"} <= {r["doc"] for r in rows if r["version"] == LEGAL_VERSION}


class ConsentIn(BaseModel):
    version: str = Field(max_length=40)  # the version the screen showed: a stale screen cannot accept a newer text
    terms: Literal[True]
    privacy: Literal[True]
    age14: Literal[True]  # 14 or older (PIPA art. 22-2): we have no legal-guardian consent flow


@router.get("/me/consents")
def my_consents(p: Principal = Depends(principal)):
    rows = consents_of(p.sub)
    return {"version": LEGAL_VERSION, "required": consent_required(rows), "records": rows}


@router.post("/me/consents", status_code=201)
def accept(body: ConsentIn, p: Principal = Depends(principal)):
    if body.version != LEGAL_VERSION:
        raise UdcpError("VAL.INVALID_INPUT", f"terms version {body.version} is not the current one")
    with engine.begin() as c:  # append-only: every acceptance is kept with its time
        for doc in sorted(CONSENT_DOCS):
            c.execute(text("select platform.consent_add(:s, :d, :v)"), {"s": p.sub, "d": doc, "v": LEGAL_VERSION})
    return my_consents(p)


def _download(data: dict, name: str) -> Response:
    return Response(json.dumps(jsonable_encoder(data), ensure_ascii=False, indent=1), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


def _export_slot(scope, key: str) -> None:
    if not ratelimit.take(scope, "export:" + hashlib.sha256(key.encode()).hexdigest()[:32], 3, 3600):
        raise UdcpError("RATE.LIMITED", "3 exports an hour")


@router.get("/me/export")
def export_me(request: Request, p: Principal = Depends(principal)):
    """The caller's own data (PIPA art. 35 access request, M2): profile, consents, devices, memberships and the audit
    events they did or that are about them (up to 1000 per workspace)."""
    from . import session
    _export_slot("me", p.sub)
    devices = [{k: v for k, v in d.items() if k != "id"} for d in session.devices(p.sub, request.cookies.get(session.SID_COOKIE))]
    out = {"exported_at": datetime.now(timezone.utc), "profile": {"sub": p.sub, "email": p.email},
           "consents": consents_of(p.sub), "devices": devices, "memberships": memberships_of(p.sub), "audit_events": []}
    for m in out["memberships"]:
        with tenant_session(m["tenant_id"]) as s:
            out["audit_events"] += [{"tenant_id": m["tenant_id"], **r} for r in s.execute(text("""select seq, occurred_at,
                actor_sub, action, target_type, target_id, detail from audit.audit_events
                where actor_sub = :s or target_id in (:s, :e) order by seq desc limit 1000"""),
                {"s": p.sub, "e": p.email or ""}).mappings()]
    return _download(out, "nexus-my-data.json")


@router.get("/tenants/current/export")
def export_tenant(request: Request, ctx: TenantCtx = Depends(tenant)):
    """Owner only: the workspace's definitions (members, connections without keys, datasets, pipelines), never row
    data (datasets have their own CSV download). Capped at WORKSPACE_EXPORT_MAX_BYTES."""
    from .connections import list_connections
    from .datasets import list_datasets
    from .ontology import OntologyOut, get_ontology
    from .pipelines import list_pipelines
    require_role(ctx, OWNERS)
    if ctx.principal.grant:
        raise UdcpError("PERM.DENIED", "workspace export is for people, not api tokens")
    _export_slot(ctx.tenant_id, ctx.principal.sub)
    with tenant_session(ctx.tenant_id) as s:
        ws = dict(s.execute(text("select id, slug, name, state, created_at from platform.tenants")).mappings().one())
        members = [dict(r) for r in s.execute(text("select email, role, created_at from platform.memberships order by created_at")).mappings()]
    out = {"exported_at": datetime.now(timezone.utc), "workspace": ws, "members": members,
           "connections": list_connections(ctx), "datasets": list_datasets(ctx), "pipelines": list_pipelines(ctx)["items"],
           "ontology": OntologyOut.model_validate(get_ontology(ctx)).model_dump(mode="json")}
    resp = _download(out, f"nexus-{ws['slug']}.json")
    if len(resp.body) > WORKSPACE_EXPORT_MAX_BYTES:
        raise UdcpError("VAL.WORKSPACE_EXPORT_TOO_LARGE", f"{len(resp.body)} bytes")
    with tenant_session(ctx.tenant_id) as s:
        record(s, ctx.tenant_id, ctx.principal.sub, "data.exported", "tenant", str(ctx.tenant_id),
               {"bytes": len(resp.body)}, request.state.trace_id)
    return resp


class NotifyIn(BaseModel):
    job_failures: bool


def _person(ctx: TenantCtx) -> None:
    if ctx.principal.grant:
        raise UdcpError("PERM.DENIED", "mail preferences belong to people, not api tokens")


@router.get("/me/notifications")
def my_notifications(ctx: TenantCtx = Depends(tenant)):
    """Optional mail for this workspace. Invitations, security, key expiry and deletion mails are always sent."""
    _person(ctx)
    with tenant_session(ctx.tenant_id) as s:
        on = s.execute(text("select job_failures from platform.notify_prefs where user_sub = :s"),
                       {"s": ctx.principal.sub}).scalar()
    return {"job_failures": on is not False}


@router.put("/me/notifications")
def set_notifications(body: NotifyIn, ctx: TenantCtx = Depends(tenant)):
    _person(ctx)
    with tenant_session(ctx.tenant_id) as s:
        s.execute(text("""insert into platform.notify_prefs (tenant_id, user_sub, job_failures) values (:t, :s, :j)
            on conflict (tenant_id, user_sub) do update set job_failures = excluded.job_failures, updated_at = now()"""),
                  {"t": ctx.tenant_id, "s": ctx.principal.sub, "j": body.job_failures})
    return {"job_failures": body.job_failures}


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
    only the allowlist: platform.signup_allow (`admin allow add`, no redeploy) or UDCP_SIGNUP_ALLOW (fallback):
    emails or domains (example.com or @example.com). The email is verified. A domain entry counts only when the id
    token's `hd` claim names that domain (review H3): a verified address at a non-Workspace domain does not prove the
    domain still owns it."""
    if os.environ.get("UDCP_SIGNUP", "open") == "open":
        return True
    email = (email or "").strip().lower()
    dom = email.rpartition("@")[2]
    with engine.begin() as c:
        if email and c.execute(text("select platform.signup_listed(:e, :d)"),
                               {"e": email, "d": dom if dom and (hd or "").lower() == dom else None}).scalar():
            return True
    for entry in filter(None, (e.strip().lower() for e in os.environ.get("UDCP_SIGNUP_ALLOW", "").split(","))):
        dom = entry.lstrip("@")
        if email and (email == entry or (email.endswith("@" + dom) and (hd or "").lower() == dom)):
            return True
    return False


TENANTS_SERVICE_PER_DAY = int(os.environ.get("UDCP_TENANTS_SERVICE_PER_DAY", "30"))


@router.post("/tenants", status_code=201)
def create_tenant(body: TenantIn, request: Request, p: Principal = Depends(principal)):
    if consent_required(consents_of(p.sub)):
        raise UdcpError("AUTH.CONSENT_REQUIRED", f"accept terms {LEGAL_VERSION} first (POST /me/consents)")
    if not signup_allowed(p.email, p.hd):
        if p.email:  # its own transaction: the waitlist row stays although the request fails
            with engine.begin() as c:
                c.execute(text("select platform.waitlist_join(:e)"), {"e": p.email.strip()})
        raise UdcpError("TENANT.SIGNUP_CLOSED", "invite-only sign-up: email not on the allowlist (waitlisted)")
    freetier.check_db()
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
        # last, and a refusal rolls the workspace back: a taken slug must not use up the day for everyone
        if not ratelimit.take("service", "tenant_create", TENANTS_SERVICE_PER_DAY, 86400):  # open sign-up: all of Nexus
            raise UdcpError("RATE.DAILY_WORKSPACES", "service-wide workspace creation cap reached today")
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
