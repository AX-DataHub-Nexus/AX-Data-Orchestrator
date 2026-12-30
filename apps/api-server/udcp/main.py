import asyncio
import hmac
import importlib
import ipaddress
import json
import logging
import os
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import redis
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from .config import APP_ENV, CONSOLE_URL, EGRESS_IPS
from . import alerts, freetier, metrics, ratelimit, storage, tracing
from .db import engine
from .errors import UdcpError
from .redact import install as install_redaction
from .state_machine import DEFINITIONS
from .vault import check_environment
from .audit import router as audit_router
from .connections import router as connections_router
from .members import router as members_router
from .research import router as research_router
from .datasets import MAX_RAW
from .datasets import router as datasets_router
from .assistant import router as assistant_router
from .browse import router as browse_router
from .tuning import router as tuning_router
from .billing import router as billing_router
from .pipelines import router as pipelines_router
from .ontology import router as ontology_router
from .apitokens import router as apitokens_router
from .webhooks import router as webhooks_router
from .moderation import router as moderation_router
from .tenants import router as tenants_router
from .platform_admin import router as platform_admin_router
from .session import check_environment as check_identity, dev_router as dev_session_router, router as session_router

install_redaction()
log = logging.getLogger("udcp")


ORIGIN_SECRET = os.environ.get("UDCP_ORIGIN_SECRET", "").encode()
LIVEZ = "/api/v1/livez"


def check_origin_lock() -> None:
    """Production runs on Render (ADR-0016 §1), where anyone can reach onrender.com directly: without the lock they
    bypass the Pages proxy and can set any client IP. Refuse to start in production without a strong secret."""
    if APP_ENV == "production" and len(ORIGIN_SECRET) < 32:
        raise RuntimeError("UDCP_ORIGIN_SECRET must be set (32+ characters) in production")


WORKER_THREADS: list[threading.Thread] = []  # the in-process worker, for shutdown and /status
# Render waits 30 s after SIGTERM (default); uvicorn first drains requests for up to 10 s (--timeout-graceful-shutdown in
# the Dockerfile). A job still running after that is recovered by the next boot's reaper once its lease runs out.
SHUTDOWN_JOIN = 15


@asynccontextmanager
async def lifespan(_: FastAPI):
    check_environment()  # fail at boot, not at the first secret write
    check_identity()  # ADR-0015 review H4: no dev identity values outside development
    check_origin_lock()
    metrics.start("udcp-api", metrics.api)
    stop = threading.Event()
    if os.environ.get("UDCP_INPROCESS_WORKER") == "1":
        # ADR-0016 §2: off by default; it puts udcp_system in the API process (AGENTS.md exception, user approval
        # first). Imported by name so the import contract (main never imports provisioning) keeps guarding routers.
        worker = importlib.import_module("udcp.worker")
        WORKER_THREADS[:] = worker.start_inprocess(stop)
    yield
    if WORKER_THREADS:
        stop.set()
        worker.wake.set()  # idle slots sleep on wake, not on stop
        deadline = time.monotonic() + SHUTDOWN_JOIN
        for t in WORKER_THREADS:
            t.join(max(0.0, deadline - time.monotonic()))
        WORKER_THREADS.clear()

_PUBLIC_DOCS = APP_ENV != "production"  # `make types` builds from app.openapi() and needs no served document
app = FastAPI(title="UDCP Control Plane", version="0.1.0", lifespan=lifespan, redoc_url=None, redirect_slashes=False,
              openapi_url="/api/v1/openapi.json" if _PUBLIC_DOCS else None, docs_url="/api/v1/docs" if _PUBLIC_DOCS else None)
TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")


def _route(request: Request) -> str:
    """Method and route template, never the real path (it can hold ids). "-": failed before a route matched."""
    route = request.scope.get("route")
    return f"{request.method} {route.path}" if route else getattr(request.state, "route", "-")


@app.middleware("http")
async def trace_id(request: Request, call_next):
    m = TRACEPARENT.match(request.headers.get("traceparent", ""))
    # with tracing on, the trace id is the request span's (Tempo), already continuing an incoming traceparent
    request.state.trace_id = tracing.current_trace_id() or (m.group(1) if m else uuid.uuid4().hex)
    try:
        response = await call_next(request)
    except Exception:  # the catch-all 500 handler answers outside this middleware
        metrics.count(500)
        request.state.route = _route(request)  # that handler may see a copied scope without the route (OriginLock)
        raise
    metrics.count(response.status_code)
    response.headers["X-Trace-Id"] = request.state.trace_id
    return response


tracing.setup("udcp-api", app, engine)  # after the middleware above, so the request span wraps it
app.add_middleware(freetier.EgressMeter)  # counts every response, 503 at the free egress cap (ADR-0015 §8)


async def _problem(send, code: str) -> None:
    err = UdcpError(code)
    body = json.dumps(err.to_problem(uuid.uuid4().hex, show_detail=False)).encode()
    await send({"type": "http.response.start", "status": err.entry["status"],
                "headers": [(b"content-type", b"application/problem+json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


MAX_BODY = 2 * 1024 * 1024  # every request body; the Pages proxy caps at the same size (ADR-0016 §1). Webhooks: 256 KB
BODY_SECONDS = 20  # a whole body (2 MB at ~100 KB/s) must arrive within this; a trickling client must not hold a slot
# Replaces uvicorn --limit-concurrency, which counted idle keep-alive connections too and answered livez 503 under load.
# 512 MB, one process: at most READING bodies buffered (READING x MAX_BODY = 80 MB) and IN_FLIGHT requests in the app.
READING = 40
IN_FLIGHT = 40


class BodyLimit:
    """413 FILE.TOO_LARGE past MAX_BODY bytes, by Content-Length or, for chunked bodies, while reading. The body is read
    here first (at most MAX_BODY, one request's worth) and replayed: an error raised inside a reader would surface as a
    500 through the http middleware's task group. A body that needs more than one read takes one of READING slots, so
    slow uploads cannot crowd out short requests (they then wait for an IN_FLIGHT slot like any other)."""

    reading = 0

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        length = dict(scope.get("headers") or []).get(b"content-length", b"")
        if length.isdigit() and int(length) > MAX_BODY:
            return await _problem(send, "FILE.TOO_LARGE")
        body = bytearray()
        slot = False
        try:
            async with asyncio.timeout(BODY_SECONDS):
                while True:
                    m = await receive()
                    if m["type"] != "http.request":  # client went away before the body ended
                        return
                    body += m.get("body", b"")
                    if len(body) > MAX_BODY:
                        return await _problem(send, "FILE.TOO_LARGE")
                    if not m.get("more_body"):
                        break
                    if not slot:
                        if BodyLimit.reading >= READING:
                            return await _problem(send, "RES.CPU_THROTTLED")
                        BodyLimit.reading += 1
                        slot = True
        except TimeoutError:
            return await _problem(send, "TIMEOUT.READ")
        finally:
            if slot:
                BodyLimit.reading -= 1
        pending = [{"type": "http.request", "body": bytes(body), "more_body": False}]

        async def replay():  # then the real receive, so streaming responses still see a disconnect
            return pending.pop() if pending else await receive()
        await self.app(scope, replay, send)


class InFlight:
    """At most IN_FLIGHT requests inside the app at once (after their body arrived); the rest get 503 at once. LIVEZ is
    never refused, so Render's health check and the uptime probe see a busy service, not a dead one."""

    active = 0

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == LIVEZ:
            return await self.app(scope, receive, send)
        if InFlight.active >= IN_FLIGHT:
            return await _problem(send, "RES.CPU_THROTTLED")
        InFlight.active += 1
        try:
            return await self.app(scope, receive, send)
        finally:
            InFlight.active -= 1


class OriginLock:
    """ADR-0016 §1, outermost: with UDCP_ORIGIN_SECRET set, only the Pages Function (which adds X-Origin-Auth) gets in;
    everything else is a 404, except the uptime probe on LIVEZ. Only then is X-Client-IP (CF-Connecting-IP, set by the
    Function after dropping the incoming one) trusted as the client address for rate limits, free-tier and audit."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "lifespan"):  # no websockets here: refuse them before anything else runs
            return await send({"type": "websocket.close", "code": 1008})
        if scope["type"] != "http" or not ORIGIN_SECRET or scope["path"] == LIVEZ:
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        if not hmac.compare_digest(headers.get(b"x-origin-auth", b""), ORIGIN_SECRET):
            return await _problem(send, "VAL.NOT_FOUND")
        try:
            ip = str(ipaddress.ip_address(headers.get(b"x-client-ip", b"").decode("ascii").strip()))
        except ValueError:  # missing or malformed: keep the peer address
            ip = None
        if ip:
            scope = dict(scope, client=(ip, 0))
        return await self.app(scope, receive, send)


app.add_middleware(InFlight)
app.add_middleware(BodyLimit)
app.add_middleware(OriginLock)  # outermost: a refused request reaches nothing else


SIGN_IN_PAGES = {"/api/v1/auth/login", "/api/v1/auth/callback"}  # the browser itself opens these: nothing reads JSON there


def problem(request: Request, err: UdcpError) -> Response:
    if err.entry["status"] == 500:  # our own fault; 502-504 name an outside system or a limit
        alerts.report(err.code, _route(request), request.state.trace_id)
    if request.url.path in SIGN_IN_PAGES and "text/html" in request.headers.get("accept", ""):
        return RedirectResponse(f"{CONSOLE_URL}/login?failed=1", 302,
                                headers={"X-Trace-Id": request.state.trace_id, "Cache-Control": "no-store"})
    # shortcut: technical detail shown in development only; gate on audit:read for operators later.
    body = err.to_problem(request.state.trace_id, show_detail=APP_ENV == "development")
    # X-Trace-Id set here too: the catch-all 500 handler runs outside the http middleware.
    return JSONResponse(body, status_code=body["status"], media_type="application/problem+json",
                        headers={"X-Trace-Id": request.state.trace_id})


@app.exception_handler(UdcpError)
async def on_udcp_error(request: Request, err: UdcpError):
    return problem(request, err)


@app.exception_handler(RequestValidationError)
async def on_validation(request: Request, err: RequestValidationError):
    # loc/type only: pydantic's `input`/`ctx` echo submitted values, which may be secrets (review H3)
    return problem(request, UdcpError("VAL.INVALID_INPUT", str([(e["loc"], e["type"]) for e in err.errors()])[:1000]))


HTTP_CODES = {404: "VAL.NOT_FOUND", 405: "VAL.METHOD_NOT_ALLOWED", 413: "FILE.TOO_LARGE"}


@app.exception_handler(StarletteHTTPException)
async def on_http_error(request: Request, err: StarletteHTTPException):
    return problem(request, UdcpError(HTTP_CODES.get(err.status_code, "VAL.INVALID_INPUT")))


@app.exception_handler(DBAPIError)
async def on_db_error(request: Request, err: DBAPIError):
    state = getattr(err.orig, "sqlstate", None) or ""
    # OperationalError without a sqlstate: no connection at all (refused, DNS, dropped mid-query)
    code = DB_CODES.get(state) or DB_CLASSES.get(state[:2]) or \
        ("DB.CONNECTION_FAILED" if isinstance(err, OperationalError) and not state else None)
    if code is None:
        return await on_unexpected(request, err)
    log.warning("db error %s sqlstate=%s -> %s trace_id=%s", type(err.orig).__name__, state, code, request.state.trace_id)
    return problem(request, UdcpError(code))


@app.exception_handler(PoolTimeout)
async def on_pool_timeout(request: Request, err: PoolTimeout):
    log.warning("db pool exhausted trace_id=%s", request.state.trace_id)
    return problem(request, UdcpError("DB.CONNECTION_FAILED"))


DB_CODES = {
    "UT001": "TENANT.CONTEXT_MISSING",  # platform.current_tenant(): no tenant context (fail-closed)
    "UT002": "TENANT.LAST_OWNER",
    "UT003": "VAL.INVITATION_INVALID",
    "23505": "CONFLICT.ALREADY_EXISTS",
    "22023": "VAL.INVALID_INPUT",
    "40001": "CONFLICT.CONCURRENT_UPDATE",
    "40P01": "CONFLICT.CONCURRENT_UPDATE",
    "55P03": "CONFLICT.CONCURRENT_UPDATE",  # lock_timeout: someone else holds the row
    "57014": "TIMEOUT.READ",  # statement_timeout (roles.psql)
}
# 08 connection, 53 too many connections or out of space, 57 shutting down: retry later. 22: a value Postgres cannot hold (NUL).
DB_CLASSES = {"08": "DB.CONNECTION_FAILED", "53": "DB.CONNECTION_FAILED", "57": "DB.CONNECTION_FAILED", "22": "VAL.INVALID_INPUT"}


@app.exception_handler(redis.RedisError)
async def on_store_error(request: Request, err: redis.RedisError):
    # Valkey holds sessions and login state (session.py): a store failure fails closed with a known code, not a 500
    log.warning("session store error %s trace_id=%s", type(err).__name__, request.state.trace_id)
    return problem(request, UdcpError("AUTH.PROVIDER_UNAVAILABLE"))


@app.exception_handler(Exception)
async def on_unexpected(request: Request, err: Exception):
    log.exception("unhandled error trace_id=%s", request.state.trace_id)
    return problem(request, UdcpError("INTERNAL.UNEXPECTED"))  # never echo the raw exception


app.include_router(session_router)
if APP_ENV == "development" and not os.environ.get("GOOGLE_CLIENT_ID"):  # dev sign-in only while Google is not set
    app.include_router(dev_session_router)
app.include_router(tenants_router)
app.include_router(members_router)
app.include_router(audit_router)
app.include_router(connections_router)
app.include_router(research_router)
app.include_router(datasets_router)
app.include_router(assistant_router)
app.include_router(browse_router)
app.include_router(tuning_router)
app.include_router(billing_router)
app.include_router(pipelines_router)
app.include_router(ontology_router)
app.include_router(apitokens_router)
app.include_router(webhooks_router)
app.include_router(platform_admin_router)
app.include_router(moderation_router)


@app.get(LIVEZ)
def livez():
    """Liveness for the uptime monitor and Render's health check: touches neither the DB nor Valkey, so Neon can
    suspend (ADR-0016 §3). /health is the readiness check."""
    return {"status": "UP"}


HEALTH_TTL = 300
_HEALTH: dict = {"at": float("-inf"), "err": None}


@app.get("/api/v1/health")
def health():
    """Readiness. The DB verdict is cached HEALTH_TTL for every caller: anonymous probes must not keep Neon awake
    (ADR-0016 §3). /livez never touches the DB."""
    if time.monotonic() - _HEALTH["at"] >= HEALTH_TTL:
        try:
            with engine.connect() as c:
                c.execute(text("select 1"))
            err = None
        except Exception as e:  # noqa: BLE001  (cached as a verdict, re-raised below)
            err = type(e).__name__
        _HEALTH.update(at=time.monotonic(), err=err)
    if _HEALTH["err"]:
        raise UdcpError("DB.CONNECTION_FAILED", _HEALTH["err"])
    return {"status": "HEALTHY", "environment": APP_ENV, "components": {"postgres": "HEALTHY"}}


STATUS_TTL = 300
_STATUS: dict = {"at": 0.0, "body": None}
_STATUS_LOCK = threading.Lock()


@app.get("/api/v1/status")
def status():
    """Public status page: one word per component, no versions, hosts or error text. Cached STATUS_TTL for every caller:
    an open status tab must not keep Neon awake (ADR-0016 §3)."""
    if time.monotonic() - _STATUS["at"] < STATUS_TTL and _STATUS["body"]:
        return _STATUS["body"]
    with _STATUS_LOCK:  # one refresh at a time; the rest get the fresh copy
        if time.monotonic() - _STATUS["at"] < STATUS_TTL and _STATUS["body"]:
            return _STATUS["body"]
        return _status_now()


def _worker_alive() -> bool:
    """In-process worker (ADR-0016 §2): its threads, no DB. A separate worker: the key its sweeper keeps in Valkey."""
    if not WORKER_THREADS:
        return bool(ratelimit._client().exists("udcp:worker:alive"))
    dead = [t.name for t in WORKER_THREADS if not t.is_alive()]
    if dead:
        log.error("in-process worker threads died: %s", ", ".join(dead))
    return not dead


def _status_now() -> dict:

    def up(check) -> str:
        try:
            return "UP" if check() is not False else "DOWN"
        except Exception:  # noqa: BLE001  (any failure is just "down" here)
            return "DOWN"

    def db():
        with engine.connect() as c:
            c.execute(text("select 1"))
    parts = {"api": "UP", "database": up(db), "cache": up(lambda: ratelimit._client().ping()),
             "storage": up(lambda: storage._call("HEAD", "status-probe").status_code in (200, 404)),
             "worker": up(_worker_alive)}
    body = {"status": "UP" if all(v == "UP" for v in parts.values()) else "DEGRADED", "components": parts,
            "at": datetime.now(timezone.utc).isoformat()}
    _STATUS.update(at=time.monotonic(), body=body)
    return body


@app.get("/api/v1/meta/egress")
def egress_ips():
    """Public: the addresses Nexus connects from, for customers' firewall allowlists. Empty = not fixed yet."""
    return {"ips": EGRESS_IPS}


@app.get("/api/v1/meta/limits")
def limits():
    """Public: the largest file this deployment takes, so the console checks it before sending."""
    return {"upload_bytes": MAX_RAW}


@app.get("/api/v1/meta/state-machines")
def state_machines():
    return DEFINITIONS
