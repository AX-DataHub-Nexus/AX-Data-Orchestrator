"""Inbound webhooks (0022): POST /api/v1/hooks/{connection id} with a JSON body, signed by the sender.

The sender computes HMAC-SHA256 over the raw body with the connection's secret and sends it as
`X-Hub-Signature-256: sha256=<hex>` (GitHub's format; `X-Signature-256` is accepted too). An unknown hook and a bad
signature get the same 401, so the address alone reveals nothing. A body is stored once per connection (a replay
is acknowledged, not stored again); the first verified event marks the connection CONNECTED.
shortcut: no signed timestamp, so a captured body is accepted again once its row ages out (30 days); add a
timestamp header with a 5-minute window when a sender supports one.
"""
import hashlib
import hmac
import json
import re
import uuid

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import text

from . import ratelimit
from .auth import Principal, TenantCtx
from .connections import _row, unsealed
from .db import engine, tenant_session
from .errors import UdcpError
from .state_machine import allowed, transition

router = APIRouter(prefix="/api/v1")
MAX_BODY = 256 * 1024
RATE = 120  # events a minute per hook
KEEP = "30 days"
SIG_HEADERS = ("x-hub-signature-256", "x-signature-256")
SIG = re.compile(r"^sha256=[0-9a-f]{64}$")
PRE_RATE = 600  # any request a minute per hook id, before anything is looked up (same for unknown ids)


def signature(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _store(cid: uuid.UUID, body: bytes, sig: str, trace: str) -> dict:
    if not ratelimit.take("hooks", f"pre:{cid}", PRE_RATE, 60):  # bounds unsigned load before the lookup and unseal
        raise UdcpError("RATE.LIMITED", "webhook rate limit")
    if not SIG.match(sig):
        raise UdcpError("AUTH.INVALID_CREDENTIALS", "unknown hook or bad signature")
    with engine.connect() as c:  # before a tenant is known: the doorway answers only for a live webhook connection
        tid = c.execute(text("select platform.webhook_target(:c)"), {"c": cid}).scalar()
    if tid is None:
        raise UdcpError("AUTH.INVALID_CREDENTIALS", "unknown hook or bad signature")
    ctx = TenantCtx(tid, "system", Principal("webhook", None))
    _, secret, _ = unsealed(ctx, cid, trace)
    try:
        ok = hmac.compare_digest(signature(secret["value"], body), sig)
    finally:
        del secret
    if not ok:
        raise UdcpError("AUTH.INVALID_CREDENTIALS", "unknown hook or bad signature")
    if not ratelimit.take(tid, f"hook:{cid}", RATE, 60):  # only verified events count against the hook's budget
        raise UdcpError("RATE.LIMITED", "webhook rate limit")
    try:
        data = json.loads(body)
    except ValueError:
        raise UdcpError("VAL.INVALID_INPUT", "body must be JSON") from None
    if "\\u0000" in body.decode("utf-8", "replace"):  # jsonb cannot hold NUL
        raise UdcpError("VAL.INVALID_INPUT", "body holds a NUL character")
    with tenant_session(tid) as s:
        # lock first: the insert's foreign key takes KEY SHARE on the row, and upgrading that to FOR UPDATE while a
        # second event holds the same share deadlocks the two
        conn = _row(s, cid, lock=True)
        new = s.execute(text("""insert into platform.webhook_events (tenant_id, connection_id, body_sha256, body)
            values (:t, :c, :h, cast(:b as jsonb)) on conflict (connection_id, body_sha256) do nothing returning id"""),
            {"t": tid, "c": cid, "h": hashlib.sha256(body).digest(), "b": json.dumps(data)}).scalar()
        if conn["state"] != "CONNECTED" and allowed("connection", conn["state"], "CONNECTED"):
            transition(s, "connection", cid, "CONNECTED", expected_version=conn["row_version"], actor_type="system",
                       actor_id="webhook", reason_code="webhook.received", trace_id=trace)
    return {"stored": new is not None}


@router.post("/hooks/{cid}", status_code=202)
async def receive(cid: uuid.UUID, request: Request):
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise UdcpError("VAL.INVALID_INPUT", "body too large")
    sig = next((request.headers[h] for h in SIG_HEADERS if h in request.headers), "")
    return await run_in_threadpool(_store, cid, body, sig, request.state.trace_id)
