"""Platform-operator console API (ADR-0017): dashboard, members, workspaces, usage, jobs, mail, cross-workspace audit,
system and sign-up. Only for the operator: one verified Google email on UDCP_PLATFORM_ADMINS (more than one is
refused unless UDCP_PLATFORM_ADMINS_ALLOW_MANY=1); everyone else gets 404, so the routes do not show they exist.

Cross-workspace reads go through the SECURITY DEFINER functions of migrations 0038 to 0041 as udcp_app, paginated in
the database, one connection a request; this module never loads the system role. Every action, and every read of a member's or workspace's
detail, is written to platform.admin_actions (0040), an action in the transaction that makes it. Changes to a workspace or job go through the state machine in a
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
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text

from . import config, freetier
from .audit import record
from .auth import Principal, principal
from .db import engine, tenant_session
from .errors import CATALOG, UdcpError
from .state_machine import transition

router = APIRouter(prefix="/api/v1/admin")
log = logging.getLogger("udcp.platform_admin")
MAIL_PER_DAY = 300  # Brevo free plan, recipients a day (ADR-0016 §0)
ALERT_PCT = 80
TOTAL_CAP = 10_000  # admin_audit and admin_jobs_list stop counting one past this (0041)
BACKUP_STALE = timedelta(hours=26)  # daily, plus slack for a late GitHub Actions run
KST = timezone(timedelta(hours=9))
PageNo = Annotated[int, Query(ge=1, le=100_000)]
Size = Annotated[int, Query(ge=1, le=200)]
Day = Annotated[date | None, Query(ge=date(2020, 1, 1), le=date(2099, 12, 31))]  # until + 1 day must still be a date
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]  # blanks are no reason


def is_admin(p: Principal) -> bool:
    admins = config.operators()
    if not admins and config.PLATFORM_ADMINS:
        log.error("UDCP_PLATFORM_ADMINS lists %d addresses; refused (set UDCP_PLATFORM_ADMINS_ALLOW_MANY=1 to allow)",
                  len(config.PLATFORM_ADMINS))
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


def _rows(c, sql: str, **kw) -> list[dict]:
    return [dict(r) for r in c.execute(text(sql), kw).mappings()]


def _paged(c, sql: str, page: int, size: int, stops: bool = False, **kw) -> dict:
    """`stops`: this function's total stops at TOTAL_CAP + 1."""
    rows = _rows(c, sql, limit=size, offset=(page - 1) * size, **kw)
    counted = rows or (_rows(c, sql, limit=1, offset=0, **kw) if page > 1 else [])  # past the end: still the real total
    total = counted[0]["total"] if counted else 0
    capped = stops and total > TOTAL_CAP
    for r in rows:
        del r["total"]
    return {"items": rows, "total": TOTAL_CAP if capped else total, "page": page, "size": size, "capped": capped}


def _listed(c, p: Principal, action: str, page: int, size: int, trace_id: str, /, **filters) -> None:
    """A list read in the trail: which filters were set, never what was typed."""
    audit_in(c, p, action, None, None,
             {"page": page, "size": size, "filters": {k: True for k, v in filters.items() if v not in (None, "")}}, trace_id)


def _like(q: str | None) -> str | None:
    q = (q or "").replace("\0", "").strip()[:200]  # Postgres text holds no NUL
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") if q else None


def _day(d: date | None) -> datetime | None:
    return datetime(d.year, d.month, d.day, tzinfo=KST) if d else None


def set_tenant_state(tid: uuid.UUID, to: str, reason: str, by: str, trace_id: str | None = None,
                     op: Principal | None = None) -> str:
    """suspend (to=SUSPENDED) or resume (to=ACTIVE). The state machine rejects anything but ACTIVE <-> SUSPENDED.
    `op`: the console's operator, whose trail row is written in the same transaction (the CLI has none)."""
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
        if op:
            audit_in(s, op, "workspace.suspended" if to == "SUSPENDED" else "workspace.resumed", "tenant", str(tid),
                     {"reason": reason[:500]}, trace_id)
    return to


def _kv():
    from .ratelimit import _client
    return _client()


def _mail() -> dict | None:
    day = int(time.time() // 86_400)
    try:
        kv = _kv()
        keys = list(kv.scan_iter(f"t:*:rl:mail:optional:{day}", count=1000))
        sent, failed, *optional = kv.mget([f"udcp:mail:sent:{day}", f"udcp:mail:failed:{day}", *keys])
        return {"sent_today": int(sent or 0), "failed_today": int(failed or 0), "cap": MAIL_PER_DAY,
                "workspaces_at_optional_cap": sum(int(n or 0) >= config.OPTIONAL_MAIL_PER_DAY for n in optional)}
    except Exception as e:  # noqa: BLE001  Valkey down: the rest of the page still helps
        log.warning("mail counters unreadable (%s)", type(e).__name__)
        return None


def _free(c) -> dict:
    return {"guard_on": freetier.on(),
            "usage": [{"counter": k, "used": u, "cap": cap} for k, (u, cap) in freetier.usage(c).items()]}


# Neon free plan, per project and month (neon.com/docs/introduction/plans, read 2026-12-29)
NEON_CAPS = {"neon_compute_seconds": 100 * 3600, "neon_transfer_bytes": 5 * 10**9, "neon_storage_bytes": 10**9}


def _neon(db_bytes: int) -> dict:
    """Neon's own numbers for this billing period (its API says they lag and are not for billing). Storage is this
    database's size: the API's storage field is deprecated and always 0. Cached 15 min. "off" without a key: only the
    storage meter. Production stays "off": a Neon key can manage the project, too much for the API process (ADR-0017)."""
    key, project = os.environ.get("NEON_API_KEY"), os.environ.get("NEON_PROJECT_ID")
    size = {"counter": "neon_storage_bytes", "cap": NEON_CAPS["neon_storage_bytes"],
            "used": db_bytes}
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


def _migration_latest() -> str | None:
    files = sorted((config.ROOT / "database/migrations/versions").glob("[0-9]*.py"))
    return files[-1].name.split("_")[0] if files else None


# ---- dashboard ----------------------------------------------------------------------------------------------------

@router.get("/overview")
def overview(p: Principal = Depends(operator)):
    from .main import status  # the public page's cached answer (STATUS_TTL)
    since = datetime.now(timezone.utc) - timedelta(days=1)
    with engine.connect() as c:
        kpis = _rows(c, "select * from platform.admin_kpis()")[0]
        trend = _rows(c, "select day, n from platform.admin_signups_daily(30)")
        jobs = _rows(c, "select * from platform.admin_jobs(:s)", s=since)
        misc = _rows(c, """select pg_database_size(current_database()) as bytes, platform.admin_migration_head() as head,
            (select count(*) from platform.account_blocks_list() where created_at > :s) as blocks,
            (select at from platform.admin_ops_marks() where kind = 'backup') as backup""", s=since)[0]
        free = _free(c)
    mail, neon, now_status, latest = _mail(), _neon(misc["bytes"]), status(), _migration_latest()
    alerts = [{"kind": "meter", "counter": u["counter"], "pct": round(100 * u["used"] / u["cap"], 1)}
              for u in free["usage"] + neon["usage"] if u["cap"] and 100 * u["used"] / u["cap"] >= ALERT_PCT]
    if mail and 100 * mail["sent_today"] / MAIL_PER_DAY >= ALERT_PCT:
        alerts.append({"kind": "meter", "counter": "mail", "pct": round(100 * mail["sent_today"] / MAIL_PER_DAY, 1)})
    avg = kpis["failed_prev_7d"] / 7
    if kpis["failed_24h"] >= 3 and kpis["failed_24h"] > 2 * avg:  # spike: 3+ and over twice the past week's daily mean
        alerts.append({"kind": "failed_spike", "n": kpis["failed_24h"], "avg": round(avg, 1)})
    if mail is None:
        alerts.append({"kind": "valkey_down"})
    alerts += [{"kind": "component_down", "component": k} for k, v in now_status["components"].items()
               if v != "UP" and k != "cache"]  # cache: valkey_down above is measured now, the status may be minutes old
    if misc["head"] != latest:
        alerts.append({"kind": "migration_mismatch", "head": misc["head"], "latest": latest})
    if misc["backup"] < datetime.now(timezone.utc) - BACKUP_STALE if misc["backup"] else config.APP_ENV == "production":
        alerts.append({"kind": "backup_stale", "at": misc["backup"]})
    if mail and mail["failed_today"]:
        alerts.append({"kind": "mail_failed", "n": mail["failed_today"]})
    if misc["blocks"]:
        alerts.append({"kind": "blocks_new", "n": misc["blocks"]})
    return {"kpis": kpis, "signups_daily": trend, "jobs_24h": jobs, "free_tier": free, "mail": mail, "neon": neon,
            "status": now_status, "alerts": alerts}


# ---- members ------------------------------------------------------------------------------------------------------

@router.get("/members")
def members(request: Request, q: str | None = None, since: Day = None, until: Day = None,
            has_workspace: bool | None = None,
            sort: Literal["signed_up_at", "email", "workspaces"] = "signed_up_at", desc: bool = True,
            page: PageNo = 1, size: Size = 50, p: Principal = Depends(operator)):
    with engine.begin() as c:
        _listed(c, p, "member.listed", page, size, request.state.trace_id, q=_like(q), since=since, until=until,
                has_workspace=has_workspace)
        return _paged(c, "select * from platform.admin_members(:q, :since, :until, :ws, null, :sort, :desc, :limit, :offset)",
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


ONE_MEMBER = "select * from platform.admin_members(null, null, null, null, array[cast(:s as text)], 'signed_up_at', true, 1, 0)"


def _sign_in(sub: str, blocked: bool) -> str:
    """ok | blocked | unknown. A CLI block lives only in Valkey, so an unreadable Valkey cannot say ok."""
    from . import session
    if blocked:
        return "blocked"
    try:
        return "blocked" if session._kv().exists(session._block(sub)) else "ok"
    except Exception as e:  # noqa: BLE001
        log.warning("sign-in state unreadable (%s)", type(e).__name__)
        return "unknown"


@router.get("/members/{sub}")
def member(sub: str, request: Request, p: Principal = Depends(operator)):
    with engine.begin() as c:
        found = _rows(c, ONE_MEMBER, s=sub)
        if not found:
            raise UdcpError("VAL.NOT_FOUND", "no such member")
        audit_in(c, p, "member.viewed", "user", sub, None, request.state.trace_id)
        profile = found[0]
        del profile["total"]
        block = _rows(c, "select * from platform.admin_member_block(:s, :e)", s=sub, e=profile["email"])
        out = {"profile": profile, "workspaces": _rows(c, "select * from platform.admin_member_workspaces(:s)", s=sub),
               "consents": _rows(c, "select * from platform.admin_member_consents(:s)", s=sub),
               "audit": _rows(c, "select * from platform.admin_member_audit(:s, 50)", s=sub),
               "sole_owner_of": _rows(c, """select w.tenant_id as id, w.slug from platform.admin_member_workspaces(:s) w
                   where w.role = 'owner' and w.state <> 'DELETED' and not exists (select 1
                     from platform.admin_workspace_members(w.tenant_id) m where m.role = 'owner' and m.user_sub <> :s)""", s=sub)}
    for b in block:  # the address when the block is on another account with it
        b["by_email"] = profile["email"] if b["by_email"] else None
    return out | {"self": sub == p.sub, "block": block[0] if block else None, "sessions": _sessions(sub), "sign_in": _sign_in(sub, bool(block))}


class ReasonIn(BaseModel):
    reason: Reason


@router.post("/members/{sub}/revoke-sessions")
def revoke_sessions(sub: str, body: ReasonIn, request: Request, p: Principal = Depends(operator)):
    from . import session
    if sub == p.sub:
        raise UdcpError("VAL.INVALID_INPUT", "use logout for your own sessions")
    n = (_sessions(sub) or {}).get("count", 0)
    with engine.begin() as c:
        if not _rows(c, ONE_MEMBER, s=sub):
            raise UdcpError("VAL.NOT_FOUND", "no such member")
        audit_in(c, p, "member.sessions_revoked", "user", sub, {"reason": body.reason, "sessions": n}, request.state.trace_id)
    try:
        session.end_all(sub)
    except Exception:  # noqa: BLE001  Valkey down: say so, the sessions are not ended
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", "session store unreachable") from None
    return {"revoked": n}


# ---- workspaces ---------------------------------------------------------------------------------------------------

@router.get("/workspaces")
def workspaces(request: Request, q: str | None = None, state: Literal["ACTIVE", "SUSPENDED", "DELETION_SCHEDULED"] | None = None,
               sort: Literal["created_at", "slug", "members", "bytes"] = "created_at", desc: bool = True,
               page: PageNo = 1, size: Size = 50, p: Principal = Depends(operator)):
    with engine.begin() as c:
        _listed(c, p, "workspace.listed", page, size, request.state.trace_id, q=_like(q), state=state)
        return _paged(c, "select * from platform.admin_workspaces(:q, :st, :sort, :desc, :limit, :offset)", page, size,
                      q=_like(q), st=state, sort=sort, desc=desc)


@router.get("/workspaces/{tid}")
def workspace(tid: uuid.UUID, request: Request, p: Principal = Depends(operator)):
    with engine.begin() as c:
        found = _rows(c, "select * from platform.admin_workspace(:t)", t=tid)
        if not found:
            raise UdcpError("VAL.NOT_FOUND", "no such workspace")
        audit_in(c, p, "workspace.viewed", "tenant", str(tid), None, request.state.trace_id)
        return {"workspace": found[0], "members": _rows(c, "select * from platform.admin_workspace_members(:t)", t=tid),
                "history": _rows(c, "select * from platform.admin_state_history('tenant', :t, 50, :t)", t=tid),
                "jobs": _jobs(c, 1, 10, tenant=tid)["items"]}


class StateIn(BaseModel):
    state: str = Field(pattern="^(ACTIVE|SUSPENDED)$")
    reason: Reason


@router.post("/workspaces/{tid}/state")
def change_state(tid: uuid.UUID, body: StateIn, request: Request, p: Principal = Depends(operator)):
    return {"state": set_tenant_state(tid, body.state, body.reason, p.sub, request.state.trace_id, op=p)}


# ---- usage --------------------------------------------------------------------------------------------------------

USAGE_COLS = ("slug", "state", "bytes", "jobs", "ai_messages", "ai_tokens", "egress_bytes", "r2_class_a", "r2_class_b")


@router.get("/usage")
def usage(request: Request, month: str | None = Query(None, pattern=r"^20\d{2}-(0[1-9]|1[0-2])$"),
          sort: Literal["egress_bytes", "bytes", "jobs", "ai_messages", "ai_tokens", "r2_class_a", "r2_class_b"] = "egress_bytes",
          desc: bool = True, page: PageNo = 1, size: Size = 50, format: Literal["json", "csv"] = "json",  # noqa: A002
          p: Principal = Depends(operator)):
    m = date.fromisoformat(f"{month}-01") if month else datetime.now(timezone.utc).date().replace(day=1)
    sql = "select * from platform.admin_usage(:m, :sort, :desc, :limit, :offset)"
    if format == "csv":  # the whole month, every workspace (the function caps at 5000)
        with engine.begin() as c:
            rows = _rows(c, sql, m=m, sort=sort, desc=desc, limit=5000, offset=0)
            audit_in(c, p, "usage.exported", "usage", m.isoformat()[:7], {"rows": len(rows)}, request.state.trace_id)
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(USAGE_COLS)
        w.writerows([r[c] for c in USAGE_COLS] for r in rows)
        return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",  # BOM: Excel reads it as UTF-8
                        headers={"Content-Disposition": f'attachment; filename="nexus-usage-{m.isoformat()[:7]}.csv"',
                                 "Cache-Control": "no-store"})
    with engine.connect() as c:
        return _paged(c, sql, page, size, m=m, sort=sort, desc=desc) | {"month": m.isoformat()[:7]}


# ---- jobs ---------------------------------------------------------------------------------------------------------

JOB_GROUPS = {"failed": ["FAILED", "TIMEOUT"], "running": ["QUEUED", "WAITING_APPROVAL", "INITIALIZING", "RUNNING", "RETRYING"],
              "done": ["COMPLETED", "CANCELLED"]}
WAITING = ("QUEUED", "RETRYING")  # = datasets.WAITING: a job that has not started can be cancelled; a running one finishes


def _error_ko(r: dict) -> dict:
    return r | {"error_ko": CATALOG.get(r["error_code"], {}).get("ko")}


def _jobs(c, page: int, size: int, states: list[str] | None = None, kind: str | None = None, tenant=None) -> dict:
    out = _paged(c, "select * from platform.admin_jobs_list(:st, :k, :t, :limit, :offset)", page, size, stops=True,
                 st=states, k=kind, t=tenant)
    return out | {"items": [_error_ko(r) for r in out["items"]]}


@router.get("/jobs")
def jobs(group: Literal["failed", "running", "done"] | None = None, kind: str | None = Query(None, max_length=60),
         tenant: uuid.UUID | None = None, page: PageNo = 1, size: Size = 50, p: Principal = Depends(operator)):
    with engine.connect() as c:
        return _jobs(c, page, size, JOB_GROUPS.get(group or ""), kind or None, tenant)


@router.get("/jobs/{jid}")
def job(jid: uuid.UUID, request: Request, p: Principal = Depends(operator)):
    with engine.begin() as c:
        found = _rows(c, "select * from platform.admin_job(:j)", j=jid)
        if not found:
            raise UdcpError("VAL.NOT_FOUND", "no such job")
        audit_in(c, p, "job.viewed", "job", str(jid), None, request.state.trace_id)
        return _error_ko(found[0]) | {
            "cancellable": found[0]["state"] in WAITING,
            "history": _rows(c, "select * from platform.admin_state_history('job', :j, 50, :t)", j=jid, t=found[0]["tenant_id"])}


@router.post("/jobs/{jid}/cancel")
def cancel_job(jid: uuid.UUID, body: ReasonIn, request: Request, p: Principal = Depends(operator)):
    with engine.connect() as c:  # given back before the tenant session opens: never two at once
        found = _rows(c, "select tenant_id, kind from platform.admin_job(:j)", j=jid)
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
        audit_in(s, p, "job.cancelled", "job", str(jid), {"kind": kind, "reason": body.reason}, request.state.trace_id)
    return {"state": "CANCELLED"}


# ---- mail ---------------------------------------------------------------------------------------------------------

@router.get("/mail")
def mail_stats(p: Principal = Depends(operator)):
    from .mail import LAST_FAILURE, RECENT
    today = int(time.time() // 86_400)
    try:
        kv = _kv()
        span = range(today - 13, today + 1)
        got = kv.mget([f"udcp:mail:{k}:{d}" for k in ("sent", "failed") for d in span] + [LAST_FAILURE])
        days = [{"day": datetime.fromtimestamp(d * 86_400, timezone.utc).date().isoformat(), "n": int(n or 0), "failed": int(f or 0)}
                for d, n, f in zip(span, got[:14], got[14:28], strict=True)]
        kinds = {k.decode() if isinstance(k, bytes) else k: int(v) for k, v in kv.hgetall(f"udcp:mail:kind:{today}").items()}
        recent = [json.loads(x) for x in kv.lrange(RECENT, 0, 49)]
    except Exception as e:  # noqa: BLE001
        log.warning("mail counters unreadable (%s)", type(e).__name__)
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", "mail counters unreadable (Valkey)") from None
    return {"cap": MAIL_PER_DAY, "days": days, "today_by_kind": kinds, "recent": recent, "summary": _mail(),
            "failed_today": days[-1]["failed"], "last_failure": json.loads(got[28]) if got[28] else None}


# ---- audit --------------------------------------------------------------------------------------------------------

MEMBER_TEXT = ("name", "upload", "sql")  # what a member typed; the console needs who, what and when


def _hide_member_text(r: dict) -> dict:
    return r | {"detail": {k: "(가림)" if k in MEMBER_TEXT and v else v for k, v in r["detail"].items()}}


@router.get("/audit")
def audit(request: Request, tenant: uuid.UUID | None = None, action: str | None = Query(None, max_length=60, pattern=r"^[a-z_.]*$"),
          actor: str | None = Query(None, max_length=255), since: Day = None, until: Day = None,
          page: PageNo = 1, size: Size = 50, p: Principal = Depends(operator)):
    with engine.begin() as c:
        _listed(c, p, "audit.listed", page, size, request.state.trace_id, tenant=tenant, action=action, actor=actor,
                since=since, until=until)
        out = _paged(c, "select * from platform.admin_audit(:t, :a, :actor, :since, :until, :limit, :offset)", page, size,
                     stops=True, t=tenant, a=action or None, actor=(actor or "").replace("\0", "") or None, since=_day(since),
                     until=_day(until + timedelta(days=1)) if until else None)
    return out | {"items": [_hide_member_text(r) for r in out["items"]]}


@router.get("/operator-log")
def operator_log(acts_only: bool = True, page: PageNo = 1, size: Size = 50, p: Principal = Depends(operator)):
    with engine.connect() as c:
        return _paged(c, "select * from platform.admin_actions_list(:limit, :offset, :acts)", page, size, acts=acts_only)


# ---- system and sign-up -------------------------------------------------------------------------------------------

def _signup_mode() -> str:
    return "open" if os.environ.get("UDCP_SIGNUP", "open") == "open" else "invite"


@router.get("/system")
def system(p: Principal = Depends(operator)):
    from . import freechain
    from .main import _status_now, app
    now_status = _status_now()
    with engine.connect() as c:
        marks = {r["kind"]: r["at"] for r in _rows(c, "select * from platform.admin_ops_marks()")}
        head = _rows(c, "select platform.admin_migration_head() as v")[0]["v"]
        tables = _rows(c, """select n.nspname || '.' || r.relname as name, pg_total_relation_size(r.oid) as bytes
            from pg_class r join pg_namespace n on n.oid = r.relnamespace
            where r.relkind in ('r', 'm') and n.nspname !~ '^pg_' and n.nspname <> 'information_schema'
            order by 2 desc nulls last limit 10""")
    return {"status": now_status, "environment": config.APP_ENV, "api_version": app.version,
            "commit": os.environ.get("RENDER_GIT_COMMIT") or os.environ.get("GIT_SHA"),
            "migration_head": head, "migration_latest": _migration_latest(),
            "backups": {k: marks.get(k) for k in ("backup", "restore_check")},  # null: no record
            "signup_mode": _signup_mode(), "ai": freechain.status(), "db_tables": tables,
            "admins_configured": len(config.PLATFORM_ADMINS)}


@router.get("/signup")
def signup(request: Request, page: PageNo = 1, size: Size = 50, p: Principal = Depends(operator)):
    with engine.begin() as c:
        _listed(c, p, "waitlist.listed", page, size, request.state.trace_id)
        return {"mode": _signup_mode(),
                "env_allow": len([e for e in os.environ.get("UDCP_SIGNUP_ALLOW", "").split(",") if e.strip()]),
                "allowlist": _rows(c, "select * from platform.admin_signup_allow()"),
                "waitlist": _paged(c, "select * from platform.admin_waitlist(:limit, :offset)", page, size)}
