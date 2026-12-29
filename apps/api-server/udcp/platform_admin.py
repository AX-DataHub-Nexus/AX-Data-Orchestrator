"""Platform-operator console API (ADR-0017): who signed up, every workspace's size, free-plan usage, mail and job
failures, and suspend/resume. Only for verified emails on UDCP_PLATFORM_ADMINS; everyone else gets 404, so the routes
do not show they exist.

Cross-workspace reads go through the SECURITY DEFINER functions of migration 0038 as udcp_app; this module never
loads the system role. Reads are logged (no workspace to put an audit event in); suspend/resume writes the state
transition and an audit event in the workspace, like the operator CLI (udcp.admin).
"""
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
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


def is_admin(p: Principal) -> bool:
    return p.grant is None and bool(p.email) and p.email.lower() in config.PLATFORM_ADMINS


def operator(p: Principal = Depends(principal)) -> Principal:
    if not is_admin(p):
        raise UdcpError("VAL.NOT_FOUND")
    return p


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


def _mail() -> dict | None:
    day = int(time.time() // 86_400)
    try:
        from .ratelimit import _client
        kv = _client()
        capped = sum(int(kv.get(k) or 0) >= config.OPTIONAL_MAIL_PER_DAY for k in kv.scan_iter(f"t:*:rl:mail:optional:{day}"))
        return {"sent_today": int(kv.get(f"udcp:mail:sent:{day}") or 0), "cap": MAIL_PER_DAY,
                "workspaces_at_optional_cap": capped}
    except Exception as e:  # noqa: BLE001  Valkey down: the rest of the page still helps
        log.warning("mail counters unreadable (%s)", type(e).__name__)
        return None


@router.get("/overview")
def overview(request: Request, p: Principal = Depends(operator)):
    since = datetime.now(timezone.utc) - timedelta(days=7)
    with engine.connect() as c:
        workspaces = [dict(r) for r in c.execute(text("select * from platform.admin_tenants()")).mappings()]
        signups = [dict(r) for r in c.execute(text("select * from platform.admin_signups(:s)"), {"s": since}).mappings()]
        jobs = [dict(r) for r in c.execute(text("select * from platform.admin_jobs(:s)"),
                                           {"s": since + timedelta(days=6)}).mappings()]
    log.warning("operator %s read the admin overview trace_id=%s", p.sub, request.state.trace_id)
    return {"workspaces": workspaces, "signups_7d": signups, "jobs_24h": jobs,
            "failures_24h": sum(j["n"] for j in jobs if j["state"] in ("FAILED", "TIMEOUT")),
            "free_tier": {"guard_on": freetier.on(),
                          "usage": [{"counter": k, "used": u, "cap": cap} for k, (u, cap) in freetier.usage().items()]},
            "mail": _mail()}


class StateIn(BaseModel):
    state: str = Field(pattern="^(ACTIVE|SUSPENDED)$")
    reason: str = Field(min_length=1, max_length=500)


@router.post("/workspaces/{tid}/state")
def change_state(tid: uuid.UUID, body: StateIn, request: Request, p: Principal = Depends(operator)):
    return {"state": set_tenant_state(tid, body.state, body.reason, p.sub, request.state.trace_id)}
