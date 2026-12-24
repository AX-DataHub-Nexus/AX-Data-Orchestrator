"""Failure mail (P1): the outbox relay. Marks state events published and mails a workspace's owners and admins about
failures nobody is watching:
- a job that ended FAILED (a data import or a scheduled refresh),
- a connection whose key expired (connection -> NOT_CONFIGURED, reason secret.expired),
- a key that expires within WARN_DAYS (once per key version).
One mail per subject per DEDUPE seconds (Valkey), so an hourly refresh that keeps failing mails once a day. Events
older than FRESH are only marked published: turning the relay on never mails about old history. Delivery is at most
once per event: events are marked before mailing; a mail that fails is logged and its dedupe key released.
"""
import json
import logging
from datetime import timedelta

from sqlalchemy import text

from .config import CONSOLE_URL
from .errors import CATALOG
from .mail import send
from .provisioning import system_engine

log = logging.getLogger("udcp.notify")
DEDUPE, FRESH, WARN_DAYS, BATCH = 86_400, timedelta(hours=1), 7, 200


def _first(key: str, ttl: int, down: bool = True) -> bool:
    """True the first time `key` is seen within ttl. Valkey down: `down` (relay: True, as each event fires once and
    a duplicate beats a lost mail; the expiry sweep: False, or it would mail every run until Valkey is back)."""
    from .ratelimit import _client
    try:
        return bool(_client().set(key, 1, nx=True, ex=ttl))
    except Exception as e:
        log.warning("notify dedupe unavailable: %s", type(e).__name__)
        return down


def _mail(to: list[str], subject: str, body: str, key: str) -> bool:
    """One failed mail never stops the rest; its dedupe key is released so the next event or sweep tries again."""
    from .ratelimit import _client
    try:
        send(to, subject, body)
        return True
    except (OSError, ValueError) as e:
        log.warning("notify mail failed: %s", type(e).__name__)
        try:
            _client().delete(key)
        except Exception:
            pass
        return False


def _managers(s, tid) -> tuple[str, list[str]]:
    name = s.execute(text("select name from platform.tenants where id = :t and state = 'ACTIVE'"), {"t": tid}).scalar()
    if name is None:  # deleted or scheduled for deletion: nobody to tell
        return "", []
    to = s.execute(text("select email from platform.memberships where tenant_id = :t and role in ('owner', 'admin') "
                        "and email is not null order by email"), {"t": tid}).scalars().all()
    return name, list(to)


def _job_mail(s, r) -> dict | None:
    job = s.execute(text("select kind, payload, result from platform.jobs where id = :j"), {"j": r.aggregate_id}).one_or_none()
    if job is None or job.kind != "dataset.ingest":
        return None
    did = (job.payload or {}).get("dataset_id")
    ds = s.execute(text("select name from platform.datasets where id = :d"), {"d": did}).scalar() if did else None
    code = (job.result or {}).get("error_code", "INTERNAL.UNEXPECTED")
    why = CATALOG.get(code, CATALOG["INTERNAL.UNEXPECTED"])["ko"]  # operator text only: no hosts, values or traces
    ws, to = _managers(s, r.tenant_id)
    key = f"udcp:notify:{r.tenant_id}:ingest:{did}"
    if not to or not _first(key, DEDUPE):
        return None
    return {"key": key, "to": to, "subject": f"[Nexus] '{ws}' 데이터 가져오기가 실패했어요",
            "body": f"'{ws}' 워크스페이스의 데이터셋 '{ds or '이름 없음'}'을 가져오지 못했어요.\n\n원인: {why}\n"
                    f"여러 번 다시 시도했지만 실패해서 멈췄어요. 연결 상태를 확인한 뒤 다시 가져오기를 눌러 주세요.\n\n"
                    f"{CONSOLE_URL}/app/data\n\n같은 데이터셋은 하루에 한 번만 알려 드려요."}


def _expired_mail(s, r) -> dict | None:
    name = s.execute(text("select name from platform.connections where id = :c"), {"c": r.aggregate_id}).scalar()
    ws, to = _managers(s, r.tenant_id)
    key = f"udcp:notify:{r.tenant_id}:expired:{r.aggregate_id}"
    if not to or not _first(key, DEDUPE):
        return None
    return {"key": key, "to": to, "subject": f"[Nexus] '{ws}' 연결 '{name}'의 키가 만료됐어요",
            "body": f"'{ws}' 워크스페이스의 연결 '{name}'에 저장한 키가 만료돼 파기했어요. 이 연결을 쓰는 가져오기와 "
                    f"예약 새로고침이 멈춰요.\n\n데이터 연결 화면에서 새 키를 넣어 주세요.\n{CONSOLE_URL}/app/sources\n"}


def relay() -> int:
    """-> events marked published in this pass."""
    with system_engine().begin() as s:
        rows = s.execute(text("""select id, tenant_id, aggregate_type, aggregate_id, payload, created_at > now() - :fresh as fresh
            from platform.outbox where published_at is null order by id for update skip locked limit :n"""),
                         {"fresh": FRESH, "n": BATCH}).all()
        if not rows:
            return 0
        s.execute(text("update platform.outbox set published_at = now() where id = any(:ids)"), {"ids": [r.id for r in rows]})
        mails = []
        for r in rows:
            p = r.payload if isinstance(r.payload, dict) else json.loads(r.payload)
            if not r.fresh:
                continue
            if r.aggregate_type == "job" and p.get("to") == "FAILED":
                mails.append(_job_mail(s, r))
            elif r.aggregate_type == "connection" and p.get("to") == "NOT_CONFIGURED" and p.get("reason_code") == "secret.expired":
                mails.append(_expired_mail(s, r))
    for m in filter(None, mails):  # after the commit: a slow mail server never holds the outbox lock
        _mail(m["to"], m["subject"], m["body"], m["key"])
    return len(rows)


def warn_expiring() -> int:
    """Keys that expire within WARN_DAYS: one warning per key version."""
    with system_engine().connect() as s:
        rows = s.execute(text(f"""select c.id, c.tenant_id, c.name, v.version, v.expires_at from platform.secret_versions v
            join platform.connections c on c.id = v.connection_id
            where v.status = 'current' and v.expires_at > now() and v.expires_at <= now() + interval '{WARN_DAYS} days'
            order by v.expires_at limit 500""")).all()  # shortcut: 500 per sweep, the rest on the next sweeps
        sent = 0
        for r in rows:
            ws, to = _managers(s, r.tenant_id)
            key = f"udcp:notify:{r.tenant_id}:expiring:{r.id}:{r.version}"
            if not to or not _first(key, (WARN_DAYS + 1) * 86_400, down=False):
                continue
            sent += _mail(to, f"[Nexus] '{ws}' 연결 '{r.name}'의 키가 곧 만료돼요",
                          f"'{ws}' 워크스페이스의 연결 '{r.name}'에 저장한 키가 {r.expires_at:%Y-%m-%d %H:%M} (UTC)에 만료돼요.\n"
                          f"만료되면 키를 파기하고 이 연결을 쓰는 작업이 멈춰요. 미리 새 키로 바꿔 주세요.\n\n{CONSOLE_URL}/app/sources\n", key)
    return sent
