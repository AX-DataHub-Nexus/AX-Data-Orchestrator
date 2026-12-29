"""Platform-operator console API (ADR-0017): dashboard, members, workspaces, usage, jobs, mail, cross-workspace audit,
system and sign-up. Only for the operator: one verified Google email on UDCP_PLATFORM_ADMINS (more than one is
refused unless UDCP_PLATFORM_ADMINS_ALLOW_MANY=1); everyone else gets 404, so the routes do not show they exist.

Cross-workspace reads go through the SECURITY DEFINER functions of migrations 0038 and 0040 as udcp_app, paginated in
the database; this module never loads the system role. Every action, and every read of a member's or workspace's
detail, is written to platform.admin_actions (0040). Changes to a workspace or job go through the state machine in a
tenant session with the workspace's own audit event, like the operator CLI (udcp.admin).
"""
import csv
import io
import json
import logging
import os
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import text

from . import config, freetier
from .audit import record
from .auth import Principal, principal
from .db import engine, tenant_session
from .errors import UdcpError
from .state_machine import transition

router = APIRouter(prefix="/api/v1/admin")
log = logging.getLogger("udcp.platform_admin")
MAIL_PER_DAY = 300  # Brevo free plan, recipients a day (ADR-0016 §0)
ALERT_PCT = 80
PageNo = Annotated[int, Query(ge=1, le=100_000)]
Size = Annotated[int, Query(ge=1, le=200)]


def is_admin(p: Principal) -> bool:
    admins = config.PLATFORM_ADMINS
    if len(admins) > 1 and not config.PLATFORM_ADMINS_ALLOW_MANY:  # fail closed: a stray second address grants nothing
        log.error("UDCP_PLATFORM_ADMINS lists %d addresses; refused (set UDCP_PLATFORM_ADMINS_ALLOW_MANY=1 to allow)",
                  len(admins))
        return False
    google = p.sub.startswith("google:") or config.APP_ENV == "development"  # the dev login exists only locally
    return p.grant is None and google and p.email_verified and bool(p.email) and p.email.lower() in admins


def operator(p: Principal = Depends(principal)) -> Principal:
    if not is_admin(p):
        raise UdcpError("VAL.NOT_FOUND")
    return p


def audit_op(p: Principal, action: str, target_type: str | None, target_id: str | None, detail: dict | None,
             trace_id: str | None) -> None:
    """The operator's own trail (platform.admin_actions). A failure fails the request: no unrecorded operator action.
    Call it before an effect outside this database, or use audit_in inside the transaction that makes the change."""
    with engine.begin() as c:
        audit_in(c, p, action, target_type, target_id, detail, trace_id)


def audit_in(c, p: Principal, action: str, target_type: str | None, target_id: str | None, detail: dict | None,
             trace_id: str | None) -> None:
    c.execute(text("select platform.admin_log(:o, :a, :tt, :ti, cast(:d as jsonb), :tr)"),
              {"o": p.sub, "a": action, "tt": target_type, "ti": target_id,
               "d": json.dumps(detail or {}, ensure_ascii=False), "tr": trace_id})


def _rows(sql: str, **kw) -> list[dict]:
    with engine.connect() as c:
        return [dict(r) for r in c.execute(text(sql), kw).mappings()]


def _paged(sql: str, page: int, size: int, **kw) -> dict:
    rows = _rows(sql, limit=size, offset=(page - 1) * size, **kw)
    total = rows[0]["total"] if rows else 0
    for r in rows:
        del r["total"]
    return {"items": rows, "total": total, "page": page, "size": size}


def _like(q: str | None) -> str | None:
    q = (q or "").strip()[:200]
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") if q else None


def _day(d: date | None) -> datetime | None:
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc) if d else None


def set_tenant_state(tid: uuid.UUID, to: str, reason: str, by: str, trace_id: str | None = None) -> str:
    """suspend (to=SUSPENDED) or resume (to=ACTIVE). The state machine rejects anything but ACTIVE <-> SUSPENDED."""
    if not reason.strip():
        raise UdcpError("VAL.INVALID_INPUT", "a reason is required")
    with tenant_session(tid) as s:
        t = s.execute(text("select state, row_version from platform.tenants for update")).one_or_none()
        if t is None:
            raise UdcpError("VAL.NOT_FOUND", "no such workspace")
        if t.state == to:
            return to
        if t.state not in ("ACTIVE", "SUSPENDED"):  # a resume must not revive a workspace scheduled for deletion
            raise UdcpError("STATE.INVALID_TRANSITION", f"tenant {t.state}")
        action = "tenant.suspended" if to == "SUSPENDED" else "tenant.resumed"
        transition(s, "tenant", tid, to, expected_version=t.row_version, actor_type="user", actor_id=f"operator:{by}",
                   reason_code=action, reason_text=reason[:500], trace_id=trace_id)
        record(s, tid, f"operator:{by}", action, "tenant", str(tid), {"reason": reason[:500]}, trace_id)
    return to


def _kv():
    from .ratelimit import _client
    return _client()


def _mail() -> dict | None:
    day = int(time.time() // 86_400)
    try:
        kv = _kv()
        capped = sum(int(kv.get(k) or 0) >= config.OPTIONAL_MAIL_PER_DAY for k in kv.scan_iter(f"t:*:rl:mail:optional:{day}"))
        return {"sent_today": int(kv.get(f"udcp:mail:sent:{day}") or 0), "cap": MAIL_PER_DAY,
                "workspaces_at_optional_cap": capped}
    except Exception as e:  # noqa: BLE001  Valkey down: the rest of the page still helps
        log.warning("mail counters unreadable (%s)", type(e).__name__)
        return None


def _free() -> dict:
    return {"guard_on": freetier.on(),
            "usage": [{"counter": k, "used": u, "cap": cap} for k, (u, cap) in freetier.usage().items()]}


# Neon free plan, per project and month (neon.com/docs/introduction/plans, read 2026-12-29)
NEON_CAPS = {"neon_compute_seconds": 100 * 3600, "neon_transfer_bytes": 5 * 10**9, "neon_storage_bytes": 10**9}


def _neon() -> dict:
    """Neon's own numbers for this billing period (its API says they lag and are not for billing). Storage is this
    database's size: the API's storage field is deprecated and always 0. Cached 15 min. "off" without a key: only the
    storage meter. Production stays "off": a Neon key can manage the project, too much for the API process (ADR-0017)."""
    key, project = os.environ.get("NEON_API_KEY"), os.environ.get("NEON_PROJECT_ID")
    size = {"counter": "neon_storage_bytes", "cap": NEON_CAPS["neon_storage_bytes"],
            "used": _rows("select pg_database_size(current_database()) as n")[0]["n"]}
    if not (key and project):
        return {"status": "off", "usage": [size]}
    cache = "udcp:neon:usage"
    try:
        if hit := _kv().get(cache):
            return json.loads(hit)
    except Exception as e:  # noqa: BLE001
        log.warning("neon usage cache unreadable (%s)", type(e).__name__)
    try:
        r = httpx.get(f"https://console.neon.tech/api/v2/projects/{project}", timeout=5,
                      headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
        r.raise_for_status()
        d = r.json()["project"]
        used = {"neon_compute_seconds": int(d["compute_time_seconds"]), "neon_transfer_bytes": int(d["data_transfer_bytes"]),
                "neon_storage_bytes": size["used"]}
        out = {"status": "ok", "usage": [{"counter": k, "used": used[k], "cap": cap} for k, cap in NEON_CAPS.items()]}
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:  # type only: the request carries the key
        log.warning("neon usage unavailable (%s)", type(e).__name__)
        out = {"status": "error", "usage": [size]}
    try:
        _kv().set(cache, json.dumps(out), ex=900 if out["status"] == "ok" else 60)
    except Exception as e:  # noqa: BLE001
        log.warning("neon usage cache unwritable (%s)", type(e).__name__)
    return out


# ---- dashboard ----------------------------------------------------------------------------------------------------

@router.get("/overview")
def overview(p: Principal = Depends(operator)):
    since = datetime.now(timezone.utc) - timedelta(days=1)
    kpis = _rows("select * from platform.admin_kpis()")[0]
    trend = _rows("select day, n from platform.admin_signups_daily(30)")
    jobs = _rows("select * from platform.admin_jobs(:s)", s=since)
    free, mail, neon = _free(), _mail(), _neon()
    alerts = [{"kind": "meter", "counter": u["counter"], "pct": round(100 * u["used"] / u["cap"], 1)}
              for u in free["usage"] + neon["usage"] if u["cap"] and 100 * u["used"] / u["cap"] >= ALERT_PCT]
    if mail and 100 * mail["sent_today"] / MAIL_PER_DAY >= ALERT_PCT:
        alerts.append({"kind": "meter", "counter": "mail", "pct": round(100 * mail["sent_today"] / MAIL_PER_DAY, 1)})
    avg = kpis["failed_prev_7d"] / 7
    if kpis["failed_24h"] >= 3 and kpis["failed_24h"] > 2 * avg:  # spike: 3+ and over twice the past week's daily mean
        alerts.append({"kind": "failed_spike", "n": kpis["failed_24h"], "avg": round(avg, 1)})
    if mail is None:
        alerts.append({"kind": "valkey_down"})
    return {"kpis": kpis, "signups_daily": trend, "jobs_24h": jobs, "free_tier": free, "mail": mail, "neon": neon,
            "alerts": alerts}


# ---- members ------------------------------------------------------------------------------------------------------

@router.get("/members")
def members(q: str | None = None, since: date | None = None, until: date | None = None,
            has_workspace: bool | None = None,
            sort: Literal["signed_up_at", "email", "workspaces"] = "signed_up_at", desc: bool = True,
            page: PageNo = 1, size: Size = 50, p: Principal = Depends(operator)):
    audit_op(p, "member.listed", None, None, {"page": page, "size": size}, None)
    return _paged("select * from platform.admin_members(:q, :since, :until, :ws, null, :sort, :desc, :limit, :offset)",
                  page, size, q=_like(q), since=_day(since), until=_day(until + timedelta(days=1)) if until else None,
                  ws=has_workspace, sort=sort, desc=desc)


def _sessions(sub: str) -> dict | None:
    """Live sign-in sessions: how many and when, never the devices' addresses or agents."""
    from . import session
    try:
        ds = session.devices(sub, None)
    except Exception as e:  # noqa: BLE001
        log.warning("session list unreadable (%s)", type(e).__name__)
        return None
    return {"count": len(ds), "last_login": max((d["created"] for d in ds), default=None),
            "last_seen": max((d["seen"] for d in ds), default=None)}


@router.get("/members/{sub}")
def member(sub: str, request: Request, p: Principal = Depends(operator)):
    found = _rows("select * from platform.admin_members(null, null, null, null, array[cast(:s as text)], 'signed_up_at', true, 1, 0)",
                  s=sub)
    if not found:
        raise UdcpError("VAL.NOT_FOUND", "no such member")
    audit_op(p, "member.viewed", "user", sub, None, request.state.trace_id)
    profile = found[0]
    del profile["total"]
    return {"profile": profile, "sessions": _sessions(sub),
            "workspaces": _rows("select * from platform.admin_member_workspaces(:s)", s=sub),
            "consents": _rows("select * from platform.admin_member_consents(:s)", s=sub),
            "audit": _rows("select * from platform.admin_member_audit(:s, 50)", s=sub)}


class ReasonIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/members/{sub}/revoke-sessions")
def revoke_sessions(sub: str, body: ReasonIn, request: Request, p: Principal = Depends(operator)):
    from . import session
    if sub == p.sub:
        raise UdcpError("VAL.INVALID_INPUT", "use logout for your own sessions")
    if not _rows("select 1 from platform.admin_members(null, null, null, null, array[cast(:s as text)], 'signed_up_at', true, 1, 0)", s=sub):
        raise UdcpError("VAL.NOT_FOUND", "no such member")
    n = (_sessions(sub) or {}).get("count", 0)
    audit_op(p, "member.sessions_revoked", "user", sub, {"reason": body.reason, "sessions": n}, request.state.trace_id)
    try:
        session.end_all(sub)
    except Exception:  # noqa: BLE001  Valkey down: say so, the sessions are not ended
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", "session store unreachable") from None
    return {"revoked": n}


# ---- workspaces ---------------------------------------------------------------------------------------------------

@router.get("/workspaces")
def workspaces(q: str | None = None, state: Literal["ACTIVE", "SUSPENDED", "DELETION_SCHEDULED"] | None = None,
               sort: Literal["created_at", "slug", "members", "bytes"] = "created_at", desc: bool = True,
               page: PageNo = 1, size: Size = 50, p: Principal = Depends(operator)):
    audit_op(p, "workspace.listed", None, None, {"page": page, "size": size}, None)
    return _paged("select * from platform.admin_workspaces(:q, :st, :sort, :desc, :limit, :offset)", page, size,
                  q=_like(q), st=state, sort=sort, desc=desc)


@router.get("/workspaces/{tid}")
def workspace(tid: uuid.UUID, request: Request, p: Principal = Depends(operator)):
    found = _rows("select * from platform.admin_workspace(:t)", t=tid)
    if not found:
        raise UdcpError("VAL.NOT_FOUND", "no such workspace")
    audit_op(p, "workspace.viewed", "tenant", str(tid), None, request.state.trace_id)
    return {"workspace": found[0], "members": _rows("select * from platform.admin_workspace_members(:t)", t=tid),
            "history": _rows("select * from platform.admin_state_history('tenant', :t, 50)", t=tid),
            "jobs": _paged("select * from platform.admin_jobs_list(null, null, :t, :limit, :offset)", 1, 10, t=tid)["items"]}


class StateIn(BaseModel):
    state: str = Field(pattern="^(ACTIVE|SUSPENDED)$")
    reason: str = Field(min_length=1, max_length=500)


@router.post("/workspaces/{tid}/state")
def change_state(tid: uuid.UUID, body: StateIn, request: Request, p: Principal = Depends(operator)):
    to = set_tenant_state(tid, body.state, body.reason, p.sub, request.state.trace_id)
    audit_op(p, "workspace.suspended" if to == "SUSPENDED" else "workspace.resumed", "tenant", str(tid),
             {"reason": body.reason}, request.state.trace_id)
    return {"state": to}


# ---- usage --------------------------------------------------------------------------------------------------------

USAGE_COLS = ("slug", "state", "bytes", "jobs", "ai_messages", "ai_tokens", "egress_bytes", "r2_class_a", "r2_class_b")


@router.get("/usage")
def usage(request: Request, month: str | None = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
          sort: Literal["egress_bytes", "bytes", "jobs", "ai_messages", "ai_tokens", "r2_class_a", "r2_class_b"] = "egress_bytes",
          desc: bool = True, page: PageNo = 1, size: Size = 50, format: Literal["json", "csv"] = "json",  # noqa: A002
          p: Principal = Depends(operator)):
    m = date.fromisoformat(f"{month}-01") if month else datetime.now(timezone.utc).date().replace(day=1)
    sql = "select * from platform.admin_usage(:m, :sort, :desc, :limit, :offset)"
    if format == "csv":  # the whole month, every workspace (the function caps at 5000)
        rows = _rows(sql, m=m, sort=sort, desc=desc, limit=5000, offset=0)
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(USAGE_COLS)
        w.writerows([r[c] for c in USAGE_COLS] for r in rows)
        audit_op(p, "usage.exported", "usage", m.isoformat()[:7], {"rows": len(rows)}, request.state.trace_id)
        return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",  # BOM: Excel reads it as UTF-8
                        headers={"Content-Disposition": f'attachment; filename="nexus-usage-{m.isoformat()[:7]}.csv"',
                                 "Cache-Control": "no-store"})
    return _paged(sql, page, size, m=m, sort=sort, desc=desc) | {"month": m.isoformat()[:7], "free_tier": _free()}


# ---- jobs ---------------------------------------------------------------------------------------------------------

JOB_GROUPS = {"failed": ["FAILED", "TIMEOUT"], "running": ["QUEUED", "WAITING_APPROVAL", "INITIALIZING", "RUNNING", "RETRYING"],
              "done": ["COMPLETED", "CANCELLED"]}
WAITING = ("QUEUED", "RETRYING")  # = datasets.WAITING: a job that has not started can be cancelled; a running one finishes


@router.get("/jobs")
def jobs(group: Literal["failed", "running", "done"] | None = None, kind: str | None = Query(None, max_length=60),
         tenant: uuid.UUID | None = None, page: PageNo = 1, size: Size = 50, p: Principal = Depends(operator)):
    return _paged("select * from platform.admin_jobs_list(:st, :k, :t, :limit, :offset)", page, size,
                  st=JOB_GROUPS.get(group or ""), k=kind or None, t=tenant)


@router.get("/jobs/{jid}")
def job(jid: uuid.UUID, p: Principal = Depends(operator)):
    found = _rows("select * from platform.admin_job(:j)", j=jid)
    if not found:
        raise UdcpError("VAL.NOT_FOUND", "no such job")
    return found[0] | {"cancellable": found[0]["state"] in WAITING,
                       "history": _rows("select * from platform.admin_state_history('job', :j, 50)", j=jid)}


@router.post("/jobs/{jid}/cancel")
def cancel_job(jid: uuid.UUID, body: ReasonIn, request: Request, p: Principal = Depends(operator)):
    found = _rows("select tenant_id, kind from platform.admin_job(:j)", j=jid)
    if not found:
        raise UdcpError("VAL.NOT_FOUND", "no such job")
    tid, kind = found[0]["tenant_id"], found[0]["kind"]
    with tenant_session(tid) as s:  # the row lock keeps the worker's claim from taking it while we cancel
        j = s.execute(text("select state, row_version from platform.jobs where id = :j for update"), {"j": jid}).one()
        if j.state not in WAITING:
            raise UdcpError("STATE.INVALID_TRANSITION", f"{j.state} cannot be cancelled here")
        transition(s, "job", jid, "CANCELLED", expected_version=j.row_version, actor_type="user",
                   actor_id=f"operator:{p.sub}", reason_code="operator.cancelled", reason_text=body.reason,
                   trace_id=request.state.trace_id)
        record(s, tid, f"operator:{p.sub}", "job.cancelled", "job", str(jid), {"kind": kind, "reason": body.reason},
               request.state.trace_id)
    audit_op(p, "job.cancelled", "job", str(jid), {"kind": kind, "reason": body.reason}, request.state.trace_id)
    return {"state": "CANCELLED"}


# ---- mail ---------------------------------------------------------------------------------------------------------

@router.get("/mail")
def mail_stats(p: Principal = Depends(operator)):
    from .mail import RECENT
    today = int(time.time() // 86_400)
    try:
        kv = _kv()
        days = [{"day": datetime.fromtimestamp(d * 86_400, timezone.utc).date().isoformat(), "n": int(kv.get(f"udcp:mail:sent:{d}") or 0)}
                for d in range(today - 13, today + 1)]
        kinds = {k.decode() if isinstance(k, bytes) else k: int(v) for k, v in kv.hgetall(f"udcp:mail:kind:{today}").items()}
        recent = [json.loads(x) for x in kv.lrange(RECENT, 0, 49)]
    except Exception as e:  # noqa: BLE001
        log.warning("mail counters unreadable (%s)", type(e).__name__)
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", "mail counters unreadable (Valkey)") from None
    return {"cap": MAIL_PER_DAY, "days": days, "today_by_kind": kinds, "recent": recent, "summary": _mail()}


# ---- audit --------------------------------------------------------------------------------------------------------

@router.get("/audit")
def audit(tenant: uuid.UUID | None = None, action: str | None = Query(None, max_length=60, pattern=r"^[a-z_.]*$"),
          actor: str | None = Query(None, max_length=255), since: date | None = None, until: date | None = None,
          page: PageNo = 1, size: Size = 50, p: Principal = Depends(operator)):
    audit_op(p, "audit.listed", None, None, {"page": page, "size": size}, None)
    return _paged("select * from platform.admin_audit(:t, :a, :actor, :since, :until, :limit, :offset)", page, size,
                  t=tenant, a=action or None, actor=actor or None, since=_day(since),
                  until=_day(until + timedelta(days=1)) if until else None)


@router.get("/operator-log")
def operator_log(page: PageNo = 1, size: Size = 50, p: Principal = Depends(operator)):
    return _paged("select * from platform.admin_actions_list(:limit, :offset)", page, size)


# ---- system and sign-up -------------------------------------------------------------------------------------------

@router.get("/system")
def system(p: Principal = Depends(operator)):
    from .main import _status_now, app
    files = sorted((config.ROOT / "database/migrations/versions").glob("[0-9]*.py"))
    backups = {}
    try:
        kv = _kv()
        for key, name in (("udcp:backup:last_ok", "backup"), ("udcp:backup:restore_ok", "restore_check")):
            t = kv.get(key)
            backups[name] = datetime.fromtimestamp(float(t), timezone.utc).isoformat() if t else None
    except Exception:  # noqa: BLE001
        backups = None
    return {"status": _status_now(), "environment": config.APP_ENV, "api_version": app.version,
            "commit": os.environ.get("RENDER_GIT_COMMIT") or os.environ.get("GIT_SHA"),
            "migration_head": _rows("select platform.admin_migration_head() as v")[0]["v"],
            "migration_latest": files[-1].name.split("_")[0] if files else None, "backups": backups,
            "admins_configured": len(config.PLATFORM_ADMINS)}


@router.get("/signup")
def signup(page: PageNo = 1, size: Size = 50, p: Principal = Depends(operator)):
    audit_op(p, "waitlist.listed", None, None, {"page": page, "size": size}, None)
    return {"mode": "open" if os.environ.get("UDCP_SIGNUP", "open") == "open" else "invite",
            "env_allow": len([e for e in os.environ.get("UDCP_SIGNUP_ALLOW", "").split(",") if e.strip()]),
            "allowlist": _rows("select * from platform.admin_signup_allow()"),
            "waitlist": _paged("select * from platform.admin_waitlist(:limit, :offset)", page, size)}
