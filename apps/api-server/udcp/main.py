import logging
import os
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import redis
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from .config import APP_ENV, EGRESS_IPS
from . import freetier, metrics, ratelimit, storage, tracing
from .db import engine
from .errors import UdcpError
from .redact import install as install_redaction
from .state_machine import DEFINITIONS
from .vault import check_environment
from .audit import router as audit_router
from .connections import router as connections_router
from .members import router as members_router
from .research import router as research_router
from .datasets import router as datasets_router
from .assistant import router as assistant_router
from .browse import router as browse_router
from .tuning import router as tuning_router
from .billing import router as billing_router
from .pipelines import router as pipelines_router
from .apitokens import router as apitokens_router
from .webhooks import router as webhooks_router
from .tenants import router as tenants_router
from .session import check_environment as check_identity, dev_router as dev_session_router, router as session_router

install_redaction()
log = logging.getLogger("udcp")


@asynccontextmanager
async def lifespan(_: FastAPI):
    check_environment()  # fail at boot, not at the first secret write
    check_identity()  # ADR-0015 review H4: no dev identity values outside development
    metrics.start("udcp-api", metrics.api)
    yield

_PUBLIC_DOCS = APP_ENV != "production"  # `make types` builds from app.openapi() and needs no served document
app = FastAPI(title="UDCP Control Plane", version="0.1.0", lifespan=lifespan, redoc_url=None,
              openapi_url="/api/v1/openapi.json" if _PUBLIC_DOCS else None, docs_url="/api/v1/docs" if _PUBLIC_DOCS else None)
TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")


@app.middleware("http")
async def trace_id(request: Request, call_next):
    m = TRACEPARENT.match(request.headers.get("traceparent", ""))
    # with tracing on, the trace id is the request span's (Tempo), already continuing an incoming traceparent
    request.state.trace_id = tracing.current_trace_id() or (m.group(1) if m else uuid.uuid4().hex)
    try:
        response = await call_next(request)
    except Exception:  # the catch-all 500 handler answers outside this middleware
        metrics.count(500)
        raise
    metrics.count(response.status_code)
    response.headers["X-Trace-Id"] = request.state.trace_id
    return response


tracing.setup("udcp-api", app, engine)  # after the middleware above, so the request span wraps it
app.add_middleware(freetier.EgressMeter)  # outermost: counts every response, 503 at the free egress cap (ADR-0015 §8)


def problem(request: Request, err: UdcpError) -> JSONResponse:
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


HTTP_CODES = {404: "VAL.NOT_FOUND", 405: "VAL.METHOD_NOT_ALLOWED"}


@app.exception_handler(StarletteHTTPException)
async def on_http_error(request: Request, err: StarletteHTTPException):
    return problem(request, UdcpError(HTTP_CODES.get(err.status_code, "VAL.INVALID_INPUT")))


@app.exception_handler(DBAPIError)
async def on_db_error(request: Request, err: DBAPIError):
    code = DB_CODES.get(getattr(err.orig, "sqlstate", None))
    return problem(request, UdcpError(code)) if code else await on_unexpected(request, err)


DB_CODES = {
    "UT001": "TENANT.CONTEXT_MISSING",  # platform.current_tenant(): no tenant context (fail-closed)
    "UT002": "TENANT.LAST_OWNER",
    "UT003": "VAL.INVITATION_INVALID",
    "23505": "CONFLICT.ALREADY_EXISTS",
    "22023": "VAL.INVALID_INPUT",
    "40001": "CONFLICT.CONCURRENT_UPDATE",
    "40P01": "CONFLICT.CONCURRENT_UPDATE",
}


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
app.include_router(apitokens_router)
app.include_router(webhooks_router)


@app.get("/api/v1/health")
def health():
    try:
        with engine.connect() as c:
            c.execute(text("select 1"))
    except Exception as e:
        raise UdcpError("DB.CONNECTION_FAILED", type(e).__name__)
    return {"status": "HEALTHY", "environment": APP_ENV, "components": {"postgres": "HEALTHY"}}


_STATUS: dict = {"at": 0.0, "body": None}
_STATUS_LOCK = threading.Lock()


@app.get("/api/v1/status")
def status():
    """Public status page: one word per component, no versions, hosts or error text. Cached 15 s for every caller."""
    if time.monotonic() - _STATUS["at"] < 15 and _STATUS["body"]:
        return _STATUS["body"]
    with _STATUS_LOCK:  # one refresh at a time; the rest get the fresh copy
        if time.monotonic() - _STATUS["at"] < 15 and _STATUS["body"]:
            return _STATUS["body"]
        return _status_now()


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
             "storage": up(lambda: storage._call("HEAD", "status-probe").status_code < 500),
             "worker": up(lambda: bool(ratelimit._client().exists("udcp:worker:alive")))}
    body = {"status": "UP" if all(v == "UP" for v in parts.values()) else "DEGRADED", "components": parts,
            "at": datetime.now(timezone.utc).isoformat()}
    _STATUS.update(at=time.monotonic(), body=body)
    return body


@app.get("/api/v1/meta/egress")
def egress_ips():
    """Public: the addresses Nexus connects from, for customers' firewall allowlists. Empty = not fixed yet."""
    return {"ips": EGRESS_IPS}


@app.get("/api/v1/meta/state-machines")
def state_machines():
    return DEFINITIONS
