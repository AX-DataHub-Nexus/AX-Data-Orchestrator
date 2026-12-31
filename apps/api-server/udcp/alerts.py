"""Internal-error mail to the platform operators (UDCP_PLATFORM_ADMINS), without an external alerting service.

A fingerprint is the error code plus the route template or job kind: never a URL, body, user, workspace or exception
text. Its first error is mailed at once; repeats are counted and mailed as one digest at most once per WINDOW, by the
next error or by the worker's sweep (flush). At most PER_DAY mails a UTC day in total (Brevo free: 300 recipients).
report() only queues: one daemon thread talks to Valkey and the mail server, so a request never waits. Best effort: a
failure here is logged and never reported again (no loop). A mail that fails keeps its count for the next digest.
"""
import logging
import os
import queue
import threading
import time
from datetime import datetime, timezone
from functools import cache
from urllib.parse import quote

import redis

from . import config, mail, ratelimit
from .errors import CATALOG, UdcpError

log = logging.getLogger("udcp.alerts")
WINDOW, DAY = 3600, 86_400
PER_DAY = int(os.environ.get("UDCP_ALERT_MAILS_PER_DAY", "20"))
OPEN, COUNT, GATE = "udcp:alert:open", "udcp:alert:count:", "udcp:alert:gate:"
_events: queue.Queue = queue.Queue(maxsize=1000)


def report(code: str, where: str, trace_id: str | None) -> None:
    """Queue one internal error. `where`: "GET /route/{template}" or "job <kind>", never user data. Never raises."""
    if not config.operators():
        return
    try:
        _start()
        _events.put_nowait((f"{code}|{where}", 1, time.time(), time.time(), trace_id or "-"))
    except Exception as e:  # noqa: BLE001  a full queue or no thread: the error itself is already in the log
        log.warning("alert dropped (%s)", type(e).__name__)


@cache
def _start() -> None:
    threading.Thread(target=_loop, name="udcp-alerts", daemon=True).start()


def _loop() -> None:
    while True:
        event = _events.get()
        try:
            _handle(*event)
        except Exception as e:  # noqa: BLE001  log only: reporting this would loop
            log.warning("alert failed (%s)", type(e).__name__)
        finally:
            _events.task_done()


def _handle(fp: str, n: int, first: float, last: float, trace_id: str) -> None:
    try:
        _add(fp, n, first, last, trace_id)
        _send_due(fp)
    except redis.RedisError:  # no shared count: this process still mails the first one per WINDOW
        if ratelimit._take_local(f"alert:{fp}", 1, WINDOW):
            _mail(fp, n, first, last, trace_id)


def _add(fp: str, n: int, first: float, last: float, trace_id: str) -> None:
    key = COUNT + fp
    p = ratelimit._client().pipeline()
    p.hincrby(key, "n", n).hsetnx(key, "first", first).hset(key, mapping={"last": last, "trace": trace_id})
    p.expire(key, 2 * DAY).sadd(OPEN, fp).expire(OPEN, 2 * DAY).execute()


def _send_due(fp: str) -> bool:
    """Mail what is counted for fp, unless it was mailed within WINDOW or the daily cap is reached (then it stays)."""
    c = ratelimit._client()
    if not c.set(GATE + fp, 1, nx=True, ex=WINDOW):
        return False
    row, _, _ = c.pipeline().hgetall(COUNT + fp).delete(COUNT + fp).srem(OPEN, fp).execute()
    if not row:
        return False
    d = {k.decode(): v.decode() for k, v in row.items()}
    counted = fp, int(d["n"]), float(d["first"]), float(d["last"]), d["trace"]
    if _mail(*counted):
        return True
    _add(*counted)
    return False


def _mail(fp: str, n: int, first: float, last: float, trace_id: str) -> bool:
    if not ratelimit.take("platform", "alert", PER_DAY, DAY):
        log.warning("alert mail cap reached: %d a day", PER_DAY)
        return False
    code, where = fp.split("|", 1)

    def at(t: float) -> str:
        return f"{datetime.fromtimestamp(t, timezone.utc):%Y-%m-%d %H:%M:%S} (UTC)"
    link = (f"{config.CONSOLE_URL}/admin/jobs?group=failed&kind={quote(where[4:], safe='')}\n\n"
            if where.startswith("job ") else "")
    try:
        mail.send(sorted(config.operators()), f"[Nexus] 서버 내부 오류 {n}건: {code}",
                  f"서버에서 내부 오류가 발생했어요.\n\n오류 코드: {code}\n설명: {CATALOG[code]['ko']}\n위치: {where}\n"
                  f"횟수: {n}건 (지난 알림 이후)\n처음: {at(first)}\n마지막: {at(last)}\n마지막 추적 ID: {trace_id}\n\n{link}"
                  "추적 ID로 서버 로그를 찾아 주세요. 같은 오류는 한 시간에 한 번만 모아서 알려 드려요.\n")
        return True
    except Exception as e:  # noqa: BLE001  mail.py already maps failures; whatever it is, only log it
        log.warning("alert mail failed (%s)", type(e).__name__)
        if isinstance(e, UdcpError) and e.code in ("RATE.FREE_TIER_REACHED", "DB.CONNECTION_FAILED"):
            # refused before sending (egress cap, or the DB that counts it is down): an outage must not use up the cap
            ratelimit._client().decr(f"t:platform:rl:alert:{int(time.time() // DAY)}")
        return False


def flush() -> int:
    """Worker sweep: digests whose WINDOW has passed with no new error to trigger them. Never raises."""
    if not config.operators():
        return 0
    try:
        return sum(_send_due(fp.decode()) for fp in ratelimit._client().smembers(OPEN))
    except Exception as e:  # noqa: BLE001
        log.warning("alert digest failed (%s)", type(e).__name__)
        return 0
