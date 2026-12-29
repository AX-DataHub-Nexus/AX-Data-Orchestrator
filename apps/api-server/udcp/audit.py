"""Tamper-evident audit log (audit.audit_events, per-tenant hash chain built by a DB trigger)."""
import json

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from .auth import TenantCtx, tenant
from .db import tenant_session
from .errors import UdcpError

router = APIRouter(prefix="/api/v1")
MANAGERS = {"owner", "admin"}


def record(s: Session, tenant_id, actor: str | None, action: str, target_type: str | None = None,
           target_id: str | None = None, detail: dict | None = None, trace_id: str | None = None) -> None:
    """Append one event inside the caller's tenant transaction (commits or rolls back with the change)."""
    s.execute(text("""insert into audit.audit_events
        (tenant_id, actor_sub, action, target_type, target_id, detail, trace_id)
        values (:t, :a, :act, :tt, :tid, cast(:d as jsonb), :tr)"""),
        {"t": tenant_id, "a": actor, "act": action, "tt": target_type, "tid": target_id,
         "d": json.dumps(detail or {}, ensure_ascii=False, sort_keys=True), "tr": trace_id})


def require_role(ctx: TenantCtx, allowed: set[str]) -> None:
    if ctx.role not in allowed:
        raise UdcpError("PERM.DENIED", f"role {ctx.role} not in {sorted(allowed)}")


@router.get("/audit-events")
def list_events(request: Request, limit: int = 100, verify: bool = False, before_seq: int | None = None,
                ctx: TenantCtx = Depends(tenant)):
    """verify=true also checks the chain, which re-hashes every kept event: on demand only, else chain_intact is null.
    Newest first; the next page is before_seq=<next_before_seq>, null when there is none (cursor, M9)."""
    require_role(ctx, MANAGERS)
    n = max(1, min(limit, 500))
    with tenant_session(ctx.tenant_id) as s:
        rows = s.execute(text("""select seq, occurred_at, actor_sub, action, target_type, target_id, detail, trace_id
            from audit.audit_events where cast(:b as bigint) is null or seq < :b order by seq desc limit :n"""),
                         {"n": n, "b": before_seq}).mappings().all()
        broken = s.execute(text("select audit.first_broken_seq()")).scalar() if verify else None
    return {"chain_intact": (broken is None) if verify else None, "first_broken_seq": broken,
            "events": [dict(r) for r in rows], "next_before_seq": rows[-1]["seq"] if len(rows) == n else None}
