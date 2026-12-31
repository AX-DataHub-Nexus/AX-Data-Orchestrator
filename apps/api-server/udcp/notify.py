"""Failure mail (P1): the outbox relay. Marks state events published and mails a workspace's owners and admins about
failures nobody is watching:
- a job that ended FAILED (a data import or a scheduled refresh),
- a refresh schedule that turned itself off (worker._sync_one),
- a connection whose key expired (connection -> NOT_CONFIGURED, reason secret.expired),
- a key that expires within WARN_DAYS (once per key version).
It also mails membership news, best-effort so a mail never undoes the change: the inviter when an invitation is
accepted, a member who was removed (both queued by members.py), and the owners when a workspace is scheduled for
deletion (the tenant -> DELETION_SCHEDULED state event).
One mail per subject per DEDUPE seconds (Valkey), so an hourly refresh that keeps failing mails once a day. Events
older than FRESH (three sweeps, if that is longer: an event waits for a sweep, and a failed mail for the next one) are
only marked published: turning the relay on never mails about old history. Delivery is at most once per event: events
are marked before mailing; a mail that fails is logged, its dedupe key released and its event reopened.
A finished dataset refresh is also POSTed, signed, to the workspace's webhook_out connections: at least once while
FRESH (a failed delivery reopens the event, so receivers dedupe by id). One pass spends at most HOOK_PASS seconds on
deliveries and HOOK_SHARE on one workspace, checked before each send (one send may overshoot by egress.DEADLINE), so slow
receivers hold back neither other workspaces nor the sweeper. A receiver that failed is not tried again in that pass, and
after PAUSE_AFTER failed passes its connection becomes CONNECTION_FAILED until a person tests it again.
Job-failure mail is optional (M3): a member can turn it off per workspace (platform.notify_prefs), and a workspace
sends at most OPTIONAL_MAIL_PER_DAY of it a UTC day, so one noisy workspace cannot spend the provider quota that
invitations need. Every other mail here is essential and ignores both.
"""
import json
import logging
import math
import time
from datetime import timedelta

from sqlalchemy import text

from .audit import record
from .config import CONSOLE_URL, OPTIONAL_MAIL_PER_DAY, SWEEP_EVERY, operators
from .errors import CATALOG, UdcpError
from .mail import ROLE_KO, send
from .provisioning import system_engine
from .state_machine import transition

log = logging.getLogger("udcp.notify")
DEDUPE, FRESH, WARN_DAYS, BATCH = 86_400, timedelta(hours=1), 7, 200
HOOK_PASS, HOOK_SHARE, PAUSE_AFTER = 30.0, 10.0, 5
RETRY = (60, 300, 900)  # seconds until the relay runs again after a pass that reopened events; then only the sweeps do
# shortcut: in memory, a restart forgets them and the next sweep retries; a deliveries table if delivery must be guaranteed
retry_at: float | None = None  # time.time() of that next run, read by worker.next_wait
_tries = 0
_slow: set = set()  # receivers and workspaces whose last delivery failed: served last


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
    except (OSError, ValueError, UdcpError) as e:
        log.warning("notify mail failed: %s", type(e).__name__)
        try:
            _client().delete(key)
        except Exception:
            pass
        return False


def _url(s, tid, page: str = "") -> str:
    """Console link that opens this workspace (/app/w/<slug>/<page>); /app<page> if it is gone."""
    slug = s.execute(text("select slug from platform.tenants where id = :t"), {"t": tid}).scalar()
    return f"{CONSOLE_URL}/app/w/{slug}{page}" if slug else f"{CONSOLE_URL}/app{page}"


def _managers(s, tid, optional: bool = False) -> tuple[str, list[str]]:
    """optional: leave out managers who turned job-failure mail off for this workspace."""
    name = s.execute(text("select name from platform.tenants where id = :t and state = 'ACTIVE'"), {"t": tid}).scalar()
    if name is None:  # deleted or scheduled for deletion: nobody to tell
        return "", []
    to = s.execute(text("""select email from platform.memberships m where tenant_id = :t and role in ('owner', 'admin')
        and email is not null and not (:o and exists (select 1 from platform.notify_prefs p
            where p.tenant_id = m.tenant_id and p.user_sub = m.user_sub and not p.job_failures)) order by email"""),
                   {"t": tid, "o": optional}).scalars().all()
    return name, list(to)


def _optional_ok(tid) -> bool:
    """One more optional mail fits in this workspace's UTC day (Valkey window; per process if Valkey is down)."""
    from .ratelimit import take
    if take(tid, "mail:optional", OPTIONAL_MAIL_PER_DAY, 86_400):
        return True
    log.warning("optional mail cap reached: tenant %s, %d a day", tid, OPTIONAL_MAIL_PER_DAY)
    return False


# An error code or its recovery_action (docs/architecture/05) -> what to do, and the console page where it is done.
_SETUP = "데이터 화면에서 가져올 경로와 설정을 확인해 주세요."
ADVICE = {
    "VAL.SECRET_REQUIRED": ("데이터 연결 화면에서 이 연결이 켜져 있는지 보고 키를 넣어 주세요.", "/sources"),
    "NET.UNEXPECTED_RESPONSE": (_SETUP, "/data"),  # e.g. 404: the address answers, the path is wrong
    "RATE.FREE_TIER_REACHED": ("지금 할 일은 없어요. 다음 달 1일에 다시 열리면 예약된 새로고침이 이어져요.", "/data"),
    "RATE.STORAGE_FULL": ("데이터 화면에서 쓰지 않는 데이터셋을 지워 공간을 비워 주세요.", "/data"),
    "ROTATE_SECRET": ("데이터 연결 화면에서 새 키로 바꿔 주세요.", "/sources"),
    "REAUTHORIZE": ("데이터 연결 화면에서 이 연결을 다시 승인해 주세요.", "/sources"),
    "CHECK_ENDPOINT": ("데이터 연결 화면에서 주소와 접속 설정을 확인해 주세요.", "/sources"),
    "REQUEST_ACCESS": ("데이터 연결 화면에서 이 데이터를 읽을 권한이 있는 키인지 확인해 주세요.", "/sources"),
    "FIX_INPUT": (_SETUP, "/data"),
    "FIX_QUERY": ("데이터 화면에서 조회문(SQL)을 확인해 주세요.", "/data"),
    "CONTACT_ADMIN": ("다시 가져와도 계속 실패하면 운영자에게 알려 주세요.", "/data"),
}


def _advice(code: str) -> tuple[str, str, str]:
    """-> (cause, what to do, console page). Operator text only: no hosts, values or traces."""
    e = CATALOG.get(code, CATALOG["INTERNAL.UNEXPECTED"])
    todo, page = ADVICE.get(code) or ADVICE.get(e["recovery_action"]) or (
        ("잠시 뒤 다시 가져와 주세요. 예약된 새로고침은 다음 시각에 저절로 다시 시도해요.", "/data") if e["retryable"]
        else ("데이터 화면에서 원본 데이터를 확인한 뒤 다시 가져와 주세요.", "/data"))
    return e["ko"], todo, page


def _job_mail(s, r) -> dict | None:
    job = s.execute(text("select kind, payload, result from platform.jobs where id = :j"), {"j": r.aggregate_id}).one_or_none()
    if job is None or job.kind != "dataset.ingest":
        return None
    did = (job.payload or {}).get("dataset_id")
    ds = s.execute(text("select name from platform.datasets where id = :d"), {"d": did}).scalar() if did else None
    why, todo, page = _advice((job.result or {}).get("error_code", "INTERNAL.UNEXPECTED"))
    ws, to = _managers(s, r.tenant_id, optional=True)
    key = f"udcp:notify:{r.tenant_id}:ingest:{did}"
    if not to or not _first(key, DEDUPE) or not _optional_ok(r.tenant_id):
        return None
    return {"key": key, "to": to, "subject": f"[Nexus] '{ws}' 데이터 가져오기가 실패했어요",
            "body": f"'{ws}' 워크스페이스의 데이터셋 '{ds or '이름 없음'}'을 가져오지 못했어요.\n\n원인: {why}\n할 일: {todo}\n\n"
                    f"{_url(s, r.tenant_id, page)}\n\n같은 데이터셋은 하루에 한 번만 알려 드려요."}


def _paused_mail(s, r, p: dict) -> dict | None:
    """worker._sync_one turned the schedule off: essential, since nothing refreshes until a person acts."""
    ds = s.execute(text("select name from platform.datasets where id = :d"), {"d": r.aggregate_id}).scalar()
    ws, to = _managers(s, r.tenant_id)
    key = f"udcp:notify:{r.tenant_id}:paused:{r.aggregate_id}"
    if ds is None or not to or not _first(key, DEDUPE):
        return None
    why, todo, page = _advice(p.get("error_code", ""))
    return {"key": key, "to": to, "subject": f"[Nexus] '{ws}' 데이터 자동 새로고침을 멈췄어요",
            "body": f"'{ws}' 워크스페이스의 데이터셋 '{ds}'을 계속 가져올 수 없어 자동 새로고침을 껐어요.\n\n"
                    f"원인: {why}\n할 일: {todo}\n\n{_url(s, r.tenant_id, page)}\n\n"
                    "고친 뒤에는 데이터 화면에서 자동 새로고침을 다시 켜 주세요. 저절로 다시 켜지지는 않아요."}


def _expired_mail(s, r) -> dict | None:
    name = s.execute(text("select name from platform.connections where id = :c"), {"c": r.aggregate_id}).scalar()
    ws, to = _managers(s, r.tenant_id)
    key = f"udcp:notify:{r.tenant_id}:expired:{r.aggregate_id}"
    if not to or not _first(key, DEDUPE):
        return None
    return {"key": key, "to": to, "subject": f"[Nexus] '{ws}' 연결 '{name}'의 키가 만료됐어요",
            "body": f"'{ws}' 워크스페이스의 연결 '{name}'에 저장한 키가 만료돼 파기했어요. 이 연결을 쓰는 가져오기와 "
                    f"예약 새로고침이 멈춰요.\n\n데이터 연결 화면에서 새 키를 넣어 주세요.\n{_url(s, r.tenant_id, '/sources')}\n"}


def _hook_paused_mail(s, r) -> dict | None:
    name = s.execute(text("select name from platform.connections where id = :c"), {"c": r.aggregate_id}).scalar()
    ws, to = _managers(s, r.tenant_id)
    key = f"udcp:notify:{r.tenant_id}:hook_paused:{r.aggregate_id}"
    if name is None or not to or not _first(key, DEDUPE):
        return None
    return {"key": key, "to": to, "subject": f"[Nexus] '{ws}' 웹훅 '{name}' 전송을 멈췄어요",
            "body": f"'{ws}' 워크스페이스의 웹훅 '{name}'에 알림을 계속 보내지 못해 전송을 멈췄어요. 데이터 새로고침은 그대로 이어져요.\n\n"
                    f"할 일: 받는 주소가 열려 있는지 보고, 데이터 연결 화면에서 이 연결을 다시 테스트해 주세요. 성공하면 다시 보내요.\n"
                    f"{_url(s, r.tenant_id, '/sources')}\n"}


def _member_mail(s, r, p: dict) -> dict | None:
    """members.py queues these with the address to tell; the removed member's address is gone from memberships."""
    ws = s.execute(text("select name from platform.tenants where id = :t"), {"t": r.tenant_id}).scalar()
    to, ev = p.get("notify"), p.get("event")
    if not ws or not to:
        return None
    m = {"key": f"udcp:notify:outbox:{r.id}", "to": [to]}
    if ev == "member.joined":
        return m | {"subject": f"[Nexus] '{ws}' 초대를 수락했어요",
                    "body": f"보내신 초대를 {p.get('who') or '초대받은 분'}님이 수락해 '{ws}' 워크스페이스에 "
                            f"{ROLE_KO.get(p.get('role'), '구성원')} 역할로 참여했어요.\n\n{_url(s, r.tenant_id, '/members')}\n"}
    if ev == "member.removed":
        return m | {"subject": f"[Nexus] '{ws}' 워크스페이스에서 제외됐어요",
                    "body": f"'{ws}' 워크스페이스의 관리자가 회원님을 구성원에서 제외했어요. 이제 이 워크스페이스의 데이터에 "
                            "접근할 수 없어요.\n\n잘못된 일이라면 워크스페이스 관리자에게 문의해 주세요.\n"}
    return None


def _deletion_mail(s, r) -> dict | None:
    t = s.execute(text("select name, delete_after from platform.tenants where id = :t"), {"t": r.tenant_id}).one_or_none()
    to = s.execute(text("select email from platform.memberships where tenant_id = :t and role = 'owner' "
                        "and email is not null order by email"), {"t": r.tenant_id}).scalars().all()
    key = f"udcp:notify:{r.tenant_id}:deletion:{t.delete_after:%Y%m%d}" if t and t.delete_after else ""
    # restored before the relay ran: nothing to tell; once per schedule date, so close/restore loops cannot mail-bomb
    if not key or not to or not _first(key, DEDUPE):
        return None
    return {"key": key, "to": list(to), "subject": f"[Nexus] '{t.name}' 워크스페이스 삭제가 예약됐어요",
            "body": f"'{t.name}' 워크스페이스를 닫았고 {t.delete_after:%Y-%m-%d %H:%M} (UTC)에 모든 데이터를 영구 삭제해요.\n\n"
                    f"그 전까지는 소유자가 콘솔에서 복원할 수 있어요.\n{_url(s, r.tenant_id)}\n\n"
                    "직접 요청한 적이 없다면 바로 복원하고 다른 소유자에게 알려 주세요.\n"}


def _blocked_mail(r, p: dict) -> dict | None:
    """moderation.block_account queued this (capped a day there): the platform operators learn of a new account block."""
    if not operators():
        return None
    return {"key": f"udcp:notify:outbox:{r.id}", "to": sorted(operators()),
            "subject": "[Nexus] 보안 위반으로 계정 이용을 제한했어요",
            "body": f"에이전트 대화에서 보안 위반 신호가 감지되어 이 계정의 로그인을 막았어요. 데이터는 지우지 않았어요.\n\n"
                    f"계정: {p.get('who')}\n신호: {p.get('reason')}\n\n잘못된 제한이면 차단 목록에서 해제해 주세요.\n"
                    f"{CONSOLE_URL}/admin/blocks\n"}


def _ingest_event(s, r) -> dict | None:
    """The event a webhook_out receiver gets: ids and counts only, never row data."""
    job = s.execute(text("select kind, payload, result from platform.jobs where id = :j"), {"j": r.aggregate_id}).one_or_none()
    if job is None or job.kind != "dataset.ingest":
        return None
    res = job.result or {}
    return {"id": str(r.id), "event": "dataset.refreshed", "dataset_id": (job.payload or {}).get("dataset_id"),
            "version_id": res.get("version_id"), "rows": res.get("rows"), "unchanged": bool(res.get("unchanged")),
            "at": r.created_at.isoformat()}


def _failed(tid, cid, status: int | None) -> None:
    """Count a failed pass of one receiver; the PAUSE_AFTER-th in a row (within a day of each other) pauses it."""
    from .db import tenant_session
    from .ratelimit import _client
    key = f"udcp:hookfail:{tid}:{cid}"
    try:  # Valkey down: no pause; never raises, or the events of this pass would be lost
        n = _client().incr(key)
        _client().expire(key, 86_400)
        if n < PAUSE_AFTER:
            return
        with tenant_session(tid) as s:
            c = s.execute(text("select state, row_version from platform.connections where id = :c for update"), {"c": cid}).one_or_none()
            if c and c.state == "CONNECTED":
                transition(s, "connection", cid, "CONNECTION_FAILED", expected_version=c.row_version, actor_type="system",
                           actor_id="system:notify", reason_code="webhook.delivery_failed")
                record(s, tid, "system:notify", "webhook.paused", "connection", str(cid),
                       {"status": f"{status // 100}xx" if status else "no_answer"})
        _client().delete(key)
    except Exception as e:
        log.warning("webhook_out failure count: %s", type(e).__name__)


def _deliver(tid, event: dict, until: float = math.inf, down: set | None = None) -> bool:
    """POST the event to each CONNECTED webhook_out connection of the workspace. False if any failed: the outbox row
    is reopened and every receiver gets it again (they dedupe by id). A workspace that is not ACTIVE sends nothing.
    until: time.monotonic() after which nothing more is sent. down: receivers that failed in this pass, skipped here."""
    from .auth import Principal, TenantCtx
    from .connections import post_event, unsealed
    from .db import tenant_session
    from .ratelimit import _client
    down = set() if down is None else down
    ctx = TenantCtx(tid, "system", Principal("notify", None))
    with tenant_session(tid) as s:
        cids = s.execute(text("select id from platform.connections where preset = 'webhook_out' and state = 'CONNECTED' "
                              "and exists (select 1 from platform.tenants where id = :t and state = 'ACTIVE') "
                              "order by created_at limit 5"), {"t": tid}).scalars().all()  # shortcut: 5 receivers per workspace
    ok = True
    for cid in sorted(cids, key=_slow.__contains__):
        if cid in down or time.monotonic() >= until:
            ok = False
            continue
        status = None
        try:
            conn, secret, _ = unsealed(ctx, cid, None)
            status = post_event(conn, secret, event).status
            del secret
        except Exception as e:  # one bad receiver never stops the others; the message may hold a host name
            log.warning("webhook_out delivery failed: %s", type(e).__name__)
        if status and 200 <= status < 300:
            _slow.discard(cid)
            try:
                _client().delete(f"udcp:hookfail:{tid}:{cid}")
            except Exception:
                pass
        else:
            ok = False
            down.add(cid)
            _slow.update((cid, tid))
            _failed(tid, cid, status)
    if ok:
        _slow.discard(tid)
    return ok


def _deliver_all(hooks: list) -> list:
    """-> outbox ids to reopen: a receiver failed, or this pass or the workspace's share of it ran out of time."""
    end, spent, down, again = time.monotonic() + HOOK_PASS, {}, set(), []
    for i, tid, e in sorted(hooks, key=lambda h: h[1] in _slow):  # an old backlog must not go first in every pass
        t = time.monotonic()
        if t >= end or spent.get(tid, 0) >= HOOK_SHARE or not _deliver(tid, e, min(end, t + HOOK_SHARE - spent.get(tid, 0)), down):
            again.append(i)
        spent[tid] = spent.get(tid, 0) + time.monotonic() - t
    return again


def relay() -> int:
    """-> events marked published in this pass."""
    global retry_at, _tries
    with system_engine().begin() as s:
        rows = s.execute(text("""select id, tenant_id, aggregate_type, aggregate_id, payload, created_at, created_at > now() - :fresh as fresh
            from platform.outbox where published_at is null order by id for update skip locked limit :n"""),
                         {"fresh": max(FRESH, timedelta(seconds=3 * SWEEP_EVERY)), "n": BATCH}).all()
        if not rows:
            retry_at, _tries = None, 0
            return 0
        s.execute(text("update platform.outbox set published_at = now() where id = any(:ids)"), {"ids": [r.id for r in rows]})
        mails, hooks = [], []
        for r in rows:
            p = r.payload if isinstance(r.payload, dict) else json.loads(r.payload)
            if not r.fresh:
                continue
            if r.aggregate_type == "job" and p.get("to") == "FAILED":
                mails.append((r.id, _job_mail(s, r)))
            elif r.aggregate_type == "job" and p.get("to") == "COMPLETED" and (e := _ingest_event(s, r)):
                hooks.append((r.id, r.tenant_id, e))
            elif r.aggregate_type == "connection" and p.get("to") == "NOT_CONFIGURED" and p.get("reason_code") == "secret.expired":
                mails.append((r.id, _expired_mail(s, r)))
            elif r.aggregate_type == "connection" and p.get("reason_code") == "webhook.delivery_failed":
                mails.append((r.id, _hook_paused_mail(s, r)))
            elif r.aggregate_type == "dataset" and p.get("event") == "dataset.schedule_paused":
                mails.append((r.id, _paused_mail(s, r, p)))
            elif r.aggregate_type == "member":
                mails.append((r.id, _member_mail(s, r, p)))
            elif r.aggregate_type == "account" and p.get("event") == "account.blocked":
                mails.append((r.id, _blocked_mail(r, p)))
            elif r.aggregate_type == "tenant" and p.get("to") == "DELETION_SCHEDULED":
                mails.append((r.id, _deletion_mail(s, r)))
    # after the commit: a slow mail server never holds the outbox lock
    failed = [i for i, m in mails if m and not _mail(m["to"], m["subject"], m["body"], m["key"])]
    failed += _deliver_all(hooks)
    retry_at, _tries = (time.time() + RETRY[_tries], _tries + 1) if failed and _tries < len(RETRY) else (None, _tries if failed else 0)
    if failed:  # retried at retry_at and on every sweep while the event is still fresh; older ones are only marked
        with system_engine().begin() as s:
            s.execute(text("update platform.outbox set published_at = null where id = any(:ids)"), {"ids": failed})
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
                          f"만료되면 키를 파기하고 이 연결을 쓰는 작업이 멈춰요. 미리 새 키로 바꿔 주세요.\n\n{_url(s, r.tenant_id, '/sources')}\n", key)
    return sent
