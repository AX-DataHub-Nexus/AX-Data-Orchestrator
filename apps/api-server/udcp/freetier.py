"""Hard stops at the free plans production runs on (ADR-0015 §8, limits ADR-0016 §7; user decision 2026-12-28: never
exceed a free plan).

Without a card only R2 can bill; Render and Neon stop the service at their limits instead. So metered actions are
counted and refused *before* they happen once a cap is reached (RATE.FREE_TIER_REACHED; the counters reopen next
month): for R2 this prevents a bill, for Render egress (5 GB a month) an outage until next month.

- Source of truth: Postgres platform.free_usage through SECURITY DEFINER functions (migration 0032), per person, then
  workspace, then the whole platform. A workspace's person is its creator. Any database error refuses (fail closed);
  nothing falls back to "allow" (unlike ratelimit.take).
- R2 operations: storage.py and scripts/backup.py call charge_s3 (PUT/POST/LIST = class A, GET/HEAD = class B).
- Firecrawl credits: firecrawl.py charges them before each call; a refusal there falls back to the built-in reader.
- Outbound bytes: install() wraps httpx's transport, so every request to an outside host is charged before it is sent
  (R2 uploads, egress.py connectors, AI calls, metrics push, login).
- API responses: EgressMeter (main.py) adds what each response sends. Global egress >= SOFT: downloads and API-token
  calls get 503; >= HARD: everything but ESSENTIAL (health, login, logout). Backups and essential calls may use RESERVE.
- Render has no host NIC counter, so the app count alone applies; the 1 GB between RESERVE (4000 MB) and Render's
  5 GB covers what the app cannot see (queries to Neon, TLS, proxy headers). Compare with Render's Outbound Bandwidth
  graph weekly.
- Neon (100 CU-hours, 5 GB egress a month): estimated, never counted; the app cannot see either. They are kept low by
  letting Neon sleep (no periodic DB reads: metrics.py pushes cached values) and a fixed 0.25 CU. At the limit Neon
  suspends, it does not bill. Watch the Neon console weekly (ADR-0016 §7).
- Months: UTC for every counter (Render's billing cycle start 확인 필요).
- Guard only when UDCP_FREE_TIER_GUARD=on (render.yaml). Off: nothing is counted and nothing refused.
"""
import contextlib
import contextvars
import ipaddress
import logging
import os
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from .errors import UdcpError

log = logging.getLogger("udcp.freetier")
CODE = "RATE.FREE_TIER_REACHED"
FULL = "RATE.SERVICE_FULL"  # storage: unlike the monthly counters it does not reopen by itself
STORE_DOWN = "DB.CONNECTION_FAILED"  # refused as well (fail closed), but retryable: the month is not over
MB, GB = 1024 * 1024, 1024 ** 3
_env = os.environ.get
# ~80% of each free limit (확인 필요 at sign-up): R2 1M class A / 10M class B ops a month, 10 GB; Render 5 GB egress
CLASS_A, CLASS_B = int(_env("UDCP_FREE_R2_CLASS_A", "800000")), int(_env("UDCP_FREE_R2_CLASS_B", "8000000"))
EGRESS_SOFT = int(_env("UDCP_FREE_EGRESS_SOFT_MB", "3000")) * MB      # downloads and API tokens stop
EGRESS_HARD = int(_env("UDCP_FREE_EGRESS_MB", "3500")) * MB           # everything but ESSENTIAL stops
EGRESS_RESERVE = int(_env("UDCP_FREE_EGRESS_RESERVE_MB", "4000")) * MB  # backups and essential calls only
STORAGE_CAP = int(float(_env("UDCP_FREE_R2_STORAGE_GB", "8")) * GB)
# Firecrawl free: 1,000 credits per billing month, which starts on the sign-up day (docs.firecrawl.dev/billing). One such
# month touches two UTC months, so at most half may be used in each: never more than 500, whatever the setting says.
FIRECRAWL = max(1, min(int(_env("UDCP_FREE_FIRECRAWL_CREDITS", "450")), 500))
# shares (security review 2026-12-28 H1): (person, workspace) caps per counter; workspace storage is datasets.STORAGE_QUOTA
SHARES = {"r2_class_a": (CLASS_A // 10, CLASS_A // 20), "r2_class_b": (None, CLASS_B // 20), "egress_bytes": (200 * MB, 200 * MB),
          "firecrawl_credits": (max(5, FIRECRAWL // 20), max(5, FIRECRAWL // 5))}
GLOBAL = {"r2_class_a": CLASS_A, "r2_class_b": CLASS_B, "egress_bytes": EGRESS_HARD, "firecrawl_credits": FIRECRAWL}
ALWAYS = {"firecrawl_credits"}  # counted with the guard off too: a development key has the same free plan
# Neon free: 1 GB, and the daily pg_dump leaves through its 5 GB a month. Past this nothing that grows the database starts.
DB_CAP = int(_env("UDCP_FREE_DB_MB", "450")) * MB
DB_TTL = 60.0  # seconds a process trusts the size it read
STORAGE_PERSON = int(_env("UDCP_FREE_STORAGE_PERSON_MB", "500")) * MB
OVERHEAD = 1500  # bytes per outbound request beyond headers and body: TCP/TLS handshake and framing
S3_CLASS = {"PUT": "r2_class_a", "POST": "r2_class_a", "LIST": "r2_class_a", "GET": "r2_class_b", "HEAD": "r2_class_b"}
ESSENTIAL = ("/api/v1/health", "/api/v1/auth/")
DOWNLOADS = ("/export.", "/rows")
SOFT_ONLY = ("/api/v1/ontology/objects/",)  # stop at the soft limit like downloads, but take no heavy slot: a screen reads several
HEAVY_SLOTS = 2  # downloads and API-token calls at once per process (review H-1): the door check stays meaningful
IP_LIMITED = ("/api/v1/health", "/api/v1/auth/session")  # cheap anonymous calls, per client IP (review M-3)
IP_RATE = 60  # a minute
LEVEL_TTL = 5.0  # seconds a process trusts its cached global egress before reading Postgres again (review M-5)
STREAM_FLUSH = 256 * 1024  # a streaming response is recorded every this many bytes, not only at the end
reserve = contextvars.ContextVar("free_reserve", default=False)  # True: essential call or backup, may use RESERVE
_lock = threading.Lock()
_pending: dict[tuple, int] = {}
_full: dict[tuple, str] = {}  # (counter, scope, subject) -> month this process saw it at its cap
_level: dict[str, tuple[str, int]] = {}  # counter -> (month, global total) as last seen
_level_at: dict[str, float] = {}  # counter -> monotonic time of the last read from Postgres
_flushed = {"t": 0.0}
_heavy = {"n": 0}


def on() -> bool:
    return _env("UDCP_FREE_TIER_GUARD", "off") == "on"


def month(counter: str) -> str:
    return datetime.now(timezone.utc).strftime("%Y%m")  # one boundary for all counters (ADR-0016 §7)


def level(counter: str) -> int:
    m, v = _level.get(counter, ("", 0))
    return v if m == month(counter) else 0


def _db(sql: str, **p):
    from sqlalchemy import text

    from .db import engine
    with engine.begin() as c:
        return c.execute(text(sql), p).one()


def _apply(counter: str, row, tenant, sub, m: str) -> None:
    """Remember what the database just said. A person over their share with no sub of their own (an API token: the
    person is the workspace's creator) is marked on that workspace, never on an empty subject (review C-1)."""
    if row.total is not None:
        _level[counter] = (m, max(row.total, level(counter)))
    if row.over == "person" and not sub:
        scope, subject = ("tenant", str(tenant)) if tenant else (None, "")
    else:
        scope, subject = row.over, {"person": sub or "", "tenant": str(tenant or ""), "global": ""}.get(row.over, "")
    if scope and (subject or scope == "global"):
        _full[(counter, scope, subject)] = m


def _charge(counter: str, n: int, strict: bool, tenant=None, sub: str | None = None, cap: int | None = None):
    person, ws = SHARES[counter]
    m = month(counter)  # once: a call across the month boundary must not count in one month and mark the next
    row = _db("select * from platform.free_charge(:m, :c, :n, :s, :g, :t, :tc, :p, :pc)", m=m, c=counter,
              n=n, s=strict, g=cap or GLOBAL[counter], t=tenant, tc=ws if tenant else None, p=sub, pc=person)
    _apply(counter, row, tenant, sub, m)
    return row


def charge(counter: str, n: int = 1, tenant=None, sub: str | None = None) -> None:
    """Count n units before the action; raise RATE.FREE_TIER_REACHED instead if they do not fit."""
    if n <= 0 or not (on() or counter in ALWAYS):
        return
    cap = EGRESS_RESERVE if counter == "egress_bytes" and reserve.get() else GLOBAL[counter]
    if level(counter) >= cap:
        raise UdcpError(CODE, f"{counter} at its cap for {month(counter)}")
    try:
        row = _charge(counter, n, True, tenant, sub, cap)
    except Exception as e:  # noqa: BLE001  fail closed: an uncounted write could be the one that costs money
        raise UdcpError(STORE_DOWN, f"usage store unavailable ({type(e).__name__})") from None
    if row.over:
        raise UdcpError(CODE, f"{counter} {row.over} share reached")


def charge_s3(op: str, tenant=None) -> None:
    """One R2 call: PUT/POST/LIST = class A, GET/HEAD = class B, DELETE free. Its bytes are charged by install()."""
    if name := S3_CLASS.get(op):
        charge(name, 1, tenant)


def record(n: int, tenant=None, sub: str | None = None) -> None:
    """Count response bytes that already left. Batched per (workspace, person): a flush every 64 KB or 5 s."""
    if not on() or n <= 0:
        return
    with _lock:
        _pending[(tenant, sub)] = _pending.get((tenant, sub), 0) + n
        if sum(_pending.values()) < 64 * 1024 and time.monotonic() - _flushed["t"] < 5:
            return
        _flushed["t"] = time.monotonic()
        batch = dict(_pending)
        _pending.clear()
    for (t, s), b in batch.items():
        try:
            _charge("egress_bytes", b, False, t, s)
        except Exception as e:  # noqa: BLE001  keep the bytes for the next flush; the next strict charge fails closed
            with _lock:
                _pending[(t, s)] = _pending.get((t, s), 0) + b
            log.warning("free-tier counter unavailable (%s)", type(e).__name__)


def is_full(counter: str, scope: str, subject) -> bool:
    return bool(subject) and _full.get((counter, scope, str(subject))) == month(counter)


def fresh_level(counter: str) -> int:
    """The global total, read from Postgres when the cached value is older than LEVEL_TTL (a restarted process starts
    at 0 otherwise). Raises if the database cannot be read: the caller refuses."""
    if time.monotonic() - _level_at.get(counter, -1e9) >= LEVEL_TTL:
        m = month(counter)
        v = _db("select platform.free_used(:m, :c) as v", m=m, c=counter).v
        _level[counter] = (m, max(v, level(counter)))
        _level_at[counter] = time.monotonic()
    return level(counter)


def _external(host: str) -> bool:
    try:
        return ipaddress.ip_address(host.strip("[]")).is_global
    except ValueError:  # compose service names have no dot; .internal/.local are private names
        return "." in host and not host.endswith((".local", ".internal", ".localhost"))


def _request_bytes(req: httpx.Request) -> int:
    head = len(req.method) + len(str(req.url)) + sum(len(k) + len(v) + 4 for k, v in req.headers.raw)
    return head + int(req.headers.get("content-length") or 0) + OVERHEAD


def install() -> None:
    """Charge every outbound httpx request to an outside host against egress_bytes before it is sent."""
    send = httpx.HTTPTransport.handle_request
    if getattr(send, "_freetier", False):
        return

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if on() and _external(request.url.host):
            charge("egress_bytes", _request_bytes(request))
        return send(self, request)
    handle_request._freetier = True
    httpx.HTTPTransport.handle_request = handle_request


install()


def metered_session():
    """requests.Session for the OTLP trace and log exporters (they use requests, not httpx): their bytes are charged
    before sending. At the cap the batch is answered 400 locally, so the exporter drops it without retrying."""
    import requests

    class Metered(requests.Session):
        def send(self, request, **kw):
            host = urlsplit(request.url).hostname or ""
            if on() and _external(host):
                n = len(request.body or b"") + len(request.url) + sum(len(k) + len(v) + 4 for k, v in request.headers.items())
                try:
                    charge("egress_bytes", n + OVERHEAD)
                except UdcpError:
                    r = requests.Response()
                    r.status_code, r.url, r.request, r._content = 400, request.url, request, b""
                    return r
            return super().send(request, **kw)
    return Metered()


def check_storage(tenant, adding: int) -> None:
    """Refuse a landing that would take the workspace creator past STORAGE_PERSON or R2 (all datasets + backups)
    past STORAGE_CAP. The workspace's own share is datasets.STORAGE_QUOTA."""
    if not on():
        return
    try:
        row = _db("select * from platform.stored_bytes_of(:t)", t=tenant)
    except Exception as e:  # noqa: BLE001  fail closed
        raise UdcpError(STORE_DOWN, f"usage store unavailable ({type(e).__name__})") from None
    if row.person + adding > STORAGE_PERSON:
        raise UdcpError("RATE.STORAGE_FULL", f"person storage {row.person}+{adding} over {STORAGE_PERSON}")
    if row.total + adding > STORAGE_CAP:
        raise UdcpError(FULL, f"r2 storage {row.total}+{adding} over {STORAGE_CAP}")


_db_size = {"v": 0, "at": -1e9}


def check_db() -> None:
    """Refuse new data, drafts and workspaces once the whole database is near its free limit. Reads and deletes go on."""
    if not on():
        return
    if time.monotonic() - _db_size["at"] >= DB_TTL:
        try:
            _db_size["v"] = _db("select pg_database_size(current_database()) as v").v
        except Exception as e:  # noqa: BLE001  fail closed
            raise UdcpError(STORE_DOWN, f"database size unreadable ({type(e).__name__})") from None
        _db_size["at"] = time.monotonic()
    if _db_size["v"] >= DB_CAP:
        raise UdcpError(FULL, f"database {_db_size['v']} over {DB_CAP}")


def cached_usage() -> dict[str, tuple[int, int]]:
    """counter -> (used, cap) as this process last saw it. No database read, so a periodic caller lets Neon sleep."""
    return {c: (level(c), cap) for c, cap in GLOBAL.items()}


def usage(conn=None) -> dict[str, tuple[int, int]]:
    """counter -> (used, cap) for the whole platform this month; storage is the current level. One statement, on the
    caller's connection when it has one."""
    from sqlalchemy import text

    from .db import engine
    sql = "select " + ", ".join(f"platform.free_used(:m, '{c}') as {c}" for c in GLOBAL) + \
        ", (select total from platform.stored_bytes_of(null)) as r2_storage_bytes"
    with contextlib.nullcontext(conn) if conn is not None else engine.connect() as c:
        row = c.execute(text(sql), {"m": month("")}).mappings().one()
    return {k: (row[k], cap) for k, cap in (GLOBAL | {"r2_storage_bytes": STORAGE_CAP}).items()}


class EgressMeter:
    """ASGI middleware for the API's responses (see the module doc). shortcut: counts uncompressed bytes, so it may overcount."""

    def __init__(self, app):
        self.app = app

    @staticmethod
    async def _refuse(send, code: str = CODE, status: int = 503) -> int:
        import json
        import uuid
        body = json.dumps(UdcpError(code, "free tier").to_problem(uuid.uuid4().hex, show_detail=False)).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/problem+json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
        return len(body) + 120

    async def __call__(self, scope, receive, send):
        # the uptime probe (every 5 min) must not read or charge Postgres, or Neon never suspends (ADR-0016 §3)
        if scope["type"] != "http" or scope["path"] == "/api/v1/livez" or not on():
            return await self.app(scope, receive, send)
        from starlette.concurrency import run_in_threadpool
        path, headers = scope["path"], dict(scope.get("headers") or [])
        essential = path.startswith(ESSENTIAL)
        if path in IP_LIMITED and not await run_in_threadpool(_ip_ok, scope):
            return await self._refuse(send, "RATE.LIMITED", 429)
        token = headers.get(b"authorization", b"").lower().startswith(b"bearer nx_")
        heavy = token or any(d in path for d in DOWNLOADS)
        if not essential:
            try:
                g = await run_in_threadpool(fresh_level, "egress_bytes")
            except Exception as e:  # noqa: BLE001  cannot tell how much is left: refuse (fail closed)
                log.warning("free-tier level unreadable (%s)", type(e).__name__)
                return await self._refuse(send, STORE_DOWN, 502)
            if g >= EGRESS_HARD or (g >= EGRESS_SOFT and (heavy or path.startswith(SOFT_ONLY))):
                n = await self._refuse(send)
                return await run_in_threadpool(record, n)
        if heavy:
            with _lock:
                busy = _heavy["n"] >= HEAVY_SLOTS
                _heavy["n"] += not busy
            if busy:
                return await self._refuse(send, "RATE.LIMITED", 429)
        unsent, who, refused = [0], [None, None], [False]
        reserve.set(essential)

        async def counting(message):
            if message["type"] == "http.response.start":
                state = scope.get("state") or {}
                tid = state.get("free_tenant")  # set by auth only after membership was checked
                who[:] = [tid, state.get("free_sub")]
                # reads only: a write has already happened by now, so its answer must reach the caller
                if not essential and scope["method"] in ("GET", "HEAD") and (
                        is_full("egress_bytes", "person", who[1]) or is_full("egress_bytes", "tenant", tid)):
                    refused[0] = True
                    unsent[0] += await self._refuse(send)
                    return
                unsent[0] += 20 + sum(len(k) + len(v) + 4 for k, v in message.get("headers", []))
            elif refused[0]:
                return
            elif message["type"] == "http.response.body":
                unsent[0] += len(message.get("body", b""))
                if unsent[0] >= STREAM_FLUSH:  # long streams count as they go, so the next request sees them
                    n, unsent[0] = unsent[0], 0
                    await run_in_threadpool(record, n, *who)
            await send(message)
        try:
            await self.app(scope, receive, counting)
        finally:
            if heavy:
                with _lock:
                    _heavy["n"] -= 1
            await run_in_threadpool(record, unsent[0], *who)


def _ip_ok(scope) -> bool:
    from . import ratelimit
    ip = ratelimit.net((scope.get("client") or ("?", 0))[0])
    return ratelimit.take(f"ip:{ip}", scope["path"].rsplit("/", 1)[-1], IP_RATE, 60)
