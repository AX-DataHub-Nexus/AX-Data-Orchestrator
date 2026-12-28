"""Credits (ADR-0014): a workspace tops up a balance with a one-time card payment, and AI calls on the operator's
keys spend it. Every workspace also gets FREE_MESSAGES calls a month on the free model; a workspace's own AI key
(bring your own key) costs no credits.

Top-up flow (Toss Payments, one-time payment):
  1. POST /billing/topups (owner/admin): a PENDING top-up with a fresh order id; the console opens the Toss payment
     window with the public client key.
  2. Toss redirects to /app/w/<slug>/billing with paymentKey, orderId and amount; POST /billing/topups/confirm checks the
     amount against the PENDING row, confirms it with Toss, and only then adds the credits (one transaction).
Without TOSS_SECRET_KEY: development uses provider 'mock' (labelled mock everywhere, no money moves); any other
environment answers BILLING.NOT_CONFIGURED (SKIPPED).
"""
import base64
import logging
import os
import uuid
from contextvars import ContextVar
from datetime import date

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from . import ratelimit
from .audit import record, require_role
from .auth import TenantCtx, tenant
from .config import APP_ENV, CONSOLE_URL
from .db import tenant_session
from .errors import UdcpError

log = logging.getLogger("udcp.billing")
for _name in ("httpx", "httpcore"):  # httpx logs request URLs at INFO
    logging.getLogger(_name).setLevel(logging.WARNING)
router = APIRouter(prefix="/api/v1")
TOSS_API = "https://api.tosspayments.com"
MANAGERS = {"owner", "admin"}
FREE_MESSAGES = 30  # a month, on the free model (assistant.FREE_MODEL), paid for by the operator
# The allowance is per workspace, so it is also capped per person (across their workspaces) and for the whole service.
FREE_PER_USER = int(os.environ.get("UDCP_AI_FREE_PER_USER", "60"))  # per 30 days
FREE_DAILY_CAP = int(os.environ.get("UDCP_AI_FREE_DAILY_CAP", "2000"))  # operator-key calls a day, all workspaces
# tokens a month per workspace on the free allowance: 30 long tool-loop turns must not cost the operator without end
FREE_TOKENS = int(os.environ.get("UDCP_AI_FREE_TOKENS", "2000000"))
# 1 credit = 1 KRW, no bonus on any pack.
PACKS = [{"amount": a, "credits": a} for a in (5000, 10000, 30000, 50000)]


def _prices(raw: str) -> dict[str, int]:
    out = {}
    for part in filter(None, (p.strip() for p in raw.split(","))):
        model, _, cost = part.rpartition("=")
        if int(cost) <= 0:  # 0 would be unlimited free calls, a negative price would mint credits
            raise ValueError(f"UDCP_AI_CREDIT_MODELS: {model} needs a positive price")
        out[model] = int(cost)
    return out


# Models the workspace can use on the operator's keys, and their credits per call. shortcut: a flat price per call;
# switch to token-based prices if long conversations make some calls cost far more than others.
# Only the free model's provider runs on operator keys (ADR-0014 §1, 2026-12-23): every other AI is the workspace's own key.
PRICES = _prices(os.environ.get("UDCP_AI_CREDIT_MODELS", "gemini:gemini-3.5-flash-lite=5"))


def enabled() -> bool:
    """UDCP_BILLING=on takes card top-ups. Off (default, and anything but "on") refuses them: the operator has no
    business registration yet, so no paid sales. The free allowance and operator-granted credits keep working."""
    return os.environ.get("UDCP_BILLING", "off") == "on"


def _require_enabled() -> None:
    if not enabled():
        raise UdcpError("BILLING.DISABLED", "UDCP_BILLING is off")


def provider() -> str:
    if os.environ.get("TOSS_SECRET_KEY") and os.environ.get("TOSS_CLIENT_KEY"):
        return "toss"
    if APP_ENV == "development":
        return "mock"
    raise UdcpError("BILLING.NOT_CONFIGURED", "TOSS_SECRET_KEY/TOSS_CLIENT_KEY not set (SKIPPED)")


def _toss(path: str, body: dict | None = None, idem: str | None = None) -> dict:
    """POST with a body, GET without one."""
    auth = base64.b64encode(f"{os.environ['TOSS_SECRET_KEY']}:".encode()).decode()
    headers = {"Authorization": f"Basic {auth}", "Content-Type": "application/json"}
    if idem:
        headers["Idempotency-Key"] = idem
    try:  # fixed host, never user input
        r = (httpx.post(TOSS_API + path, json=body, headers=headers, timeout=15) if body is not None
             else httpx.get(TOSS_API + path, headers=headers, timeout=15))
    except httpx.HTTPError as e:
        raise UdcpError("BILLING.PROVIDER_UNAVAILABLE", type(e).__name__) from None
    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code >= 500:
        raise UdcpError("BILLING.PROVIDER_UNAVAILABLE", f"toss {r.status_code}")
    if r.status_code >= 400:
        raise UdcpError("BILLING.PAYMENT_FAILED", str(data.get("code", r.status_code))[:100])
    return data


# Toss error codes that mean the payment will never go through for this order.
FINAL_CODES = ("REJECT_", "EXCEED_", "INVALID_CARD", "INVALID_STOPPED_CARD", "NOT_AVAILABLE_PAYMENT", "PAY_PROCESS_ABORTED")


def month_start() -> date:
    return date.today().replace(day=1)


def use_ai(tid, actor: str, model: str, free_model: bool, cost: int | None, credits_ok: bool = True) -> str:
    """Pay for one AI call before it is made. cost None = the workspace's own key (no credits).
    Otherwise the free model uses the monthly allowance first; then credits, in one guarded UPDATE.
    -> "own_key" | "free" | "credits"; BILLING.CREDITS_REQUIRED when the balance is short."""
    m = month_start()
    with tenant_session(tid) as s:
        if free_model and cost is not None and s.execute(text("""insert into platform.ai_usage (tenant_id, month, messages)
                values (:t, :m, 1) on conflict (tenant_id, month) do update set messages = platform.ai_usage.messages + 1,
                updated_at = now() where platform.ai_usage.messages < :q
                  and platform.ai_usage.input_tokens + platform.ai_usage.output_tokens < :tok returning messages"""),
                {"t": tid, "m": m, "q": FREE_MESSAGES, "tok": FREE_TOKENS}).first():
            # only a call the workspace allowance covers counts against the person and the service (else paid
            # traffic would drain the free cap). shortcut: these counters live in Valkey (lost on restart).
            if ratelimit.take("user", f"free:{actor}", FREE_PER_USER, 30 * 86400) \
                    and ratelimit.take("service", "free", FREE_DAILY_CAP, 86400):
                return "free"
            s.execute(text("update platform.ai_usage set messages = messages - 1 where tenant_id = :t and month = :m"),
                      {"t": tid, "m": m})  # not free after all: give the workspace its message back, pay below
        s.execute(text("insert into platform.ai_usage (tenant_id, month) values (:t, :m) on conflict do nothing"),
                  {"t": tid, "m": m})  # a row for add_tokens
        if cost is None:
            return "own_key"
        if not credits_ok:  # a viewer who lost the race for the last free message
            raise UdcpError("PERM.DENIED", "viewers use the free allowance only, never credits")
        left = s.execute(text("update platform.credit_balances set balance = balance - :c, updated_at = now() "
                              "where balance >= :c returning balance"), {"c": cost}).scalar_one_or_none()
        if left is None:
            raise UdcpError("BILLING.CREDITS_REQUIRED", f"{cost} credits needed")
        s.execute(text("insert into platform.credit_ledger (tenant_id, delta, reason, ref, actor) "
                       "values (:t, :d, 'ai_message', :r, :a)"), {"t": tid, "d": -cost, "r": model[:120], "a": actor})
    return "credits"


def refund_ai(tid, actor: str, model: str, kind: str, cost: int | None) -> None:
    """Give back one prepaid call whose provider failed (its outage, not the caller's input). use_ai's kind."""
    with tenant_session(tid) as s:
        if kind == "free":
            s.execute(text("update platform.ai_usage set messages = greatest(messages - 1, 0), updated_at = now() "
                           "where tenant_id = :t and month = :m"), {"t": tid, "m": month_start()})
        elif kind == "credits" and cost:
            s.execute(text("update platform.credit_balances set balance = balance + :c, updated_at = now() where tenant_id = :t"),
                      {"c": cost, "t": tid})
            s.execute(text("insert into platform.credit_ledger (tenant_id, delta, reason, ref, actor) "
                           "values (:t, :d, 'refund', :r, :a)"), {"t": tid, "d": cost, "r": model[:120], "a": actor})


TURNS: ContextVar[list | None] = ContextVar("ai_turns", default=None)  # assistant._refund: did any turn succeed?


def add_tokens(tid, input_tokens: int, output_tokens: int) -> None:
    if (turns := TURNS.get()) is not None:
        turns.append(1)
    with tenant_session(tid) as s:
        s.execute(text("""update platform.ai_usage set input_tokens = input_tokens + :i, output_tokens = output_tokens + :o,
            updated_at = now() where tenant_id = :t and month = :m"""),
                  {"i": input_tokens, "o": output_tokens, "t": tid, "m": month_start()})


def balance(tid) -> int:
    with tenant_session(tid) as s:
        return s.execute(text("select balance from platform.credit_balances")).scalar_one_or_none() or 0


def free_left(tid) -> int:
    with tenant_session(tid) as s:
        used = s.execute(text("select messages from platform.ai_usage where month = :m"), {"m": month_start()}).scalar()
    return max(0, FREE_MESSAGES - (used or 0))


@router.get("/billing")
def overview(ctx: TenantCtx = Depends(tenant)):
    try:
        kind = provider() if enabled() else None
    except UdcpError:
        kind = None
    with tenant_session(ctx.tenant_id) as s:
        bal = s.execute(text("select balance from platform.credit_balances")).scalar_one_or_none() or 0
        usage = s.execute(text("select messages, input_tokens, output_tokens from platform.ai_usage where month = :m"),
                          {"m": month_start()}).one_or_none()
        tops = s.execute(text("""select order_id, amount, credits, state, provider, failure_code, receipt_url, created_at
            from platform.topups where state <> 'PENDING' order by created_at desc limit 12""")).mappings().all()
        ledger = s.execute(text("select delta, reason, ref, created_at from platform.credit_ledger "
                                "order by id desc limit 20")).mappings().all()
    return {"credits": bal, "billing_enabled": enabled(), "packs": PACKS if enabled() else [], "prices": [{"model": k, "credits": v} for k, v in PRICES.items()],
            "free": {"month": month_start(), "used": min(usage.messages if usage else 0, FREE_MESSAGES), "quota": FREE_MESSAGES},
            "tokens": {"input": usage.input_tokens if usage else 0, "output": usage.output_tokens if usage else 0},
            "topups": [dict(t) | {"mock": t["provider"] == "mock"} for t in tops], "ledger": [dict(x) for x in ledger],
            "checkout": {"provider": kind, "client_key": os.environ.get("TOSS_CLIENT_KEY") if kind == "toss" else None}}


class TopupIn(BaseModel):
    amount: int


def _settle(s, tid, t, actor: str, failed: str | None, pkey, receipt, trace) -> None:
    """Close a PENDING top-up: FAILED with its code, or DONE with the credits added (inside the caller's row lock)."""
    if failed:
        s.execute(text("update platform.topups set state = 'FAILED', failure_code = :f, updated_at = now() "
                       "where order_id = :o"), {"f": failed, "o": t.order_id})
        record(s, tid, actor, "credits.topup_failed", "topup", t.order_id,
               {"amount": t.amount}, trace)
    else:
        s.execute(text("update platform.topups set state = 'DONE', payment_key = :k, receipt_url = :r, updated_at = now() "
                       "where order_id = :o"), {"k": pkey, "r": receipt, "o": t.order_id})
        s.execute(text("""insert into platform.credit_balances (tenant_id, balance) values (:t, :c)
            on conflict (tenant_id) do update set balance = platform.credit_balances.balance + :c, updated_at = now()"""),
                  {"t": tid, "c": t.credits})
        s.execute(text("insert into platform.credit_ledger (tenant_id, delta, reason, ref, actor) "
                       "values (:t, :d, 'topup', :r, :a)"), {"t": tid, "d": t.credits, "r": t.order_id,
                                                              "a": actor})
        record(s, tid, actor, "credits.topped_up", "topup", t.order_id,
               {"amount": t.amount, "credits": t.credits, "mock": t.provider == "mock"}, trace)


@router.post("/billing/topups", status_code=201)
def start_topup(body: TopupIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, MANAGERS)
    _require_enabled()
    if not ratelimit.take(ctx.tenant_id, "topup", 20, 3600):
        raise UdcpError("RATE.TEST_LIMITED", "20 top-ups per hour per workspace")
    pack = next((p for p in PACKS if p["amount"] == body.amount), None)
    if pack is None:
        raise UdcpError("VAL.INVALID_INPUT", "not a credit pack")
    kind = provider()
    oid = f"nx-t{uuid.uuid4().hex[:24]}"
    with tenant_session(ctx.tenant_id) as s:
        s.execute(text("""insert into platform.topups (order_id, tenant_id, amount, credits, provider, created_by)
            values (:o, :t, :a, :c, :p, :u)"""), {"o": oid, "t": ctx.tenant_id, "a": pack["amount"], "c": pack["credits"],
                                                   "p": kind, "u": ctx.principal.sub})
        record(s, ctx.tenant_id, ctx.principal.sub, "credits.topup_started", "topup", oid,
               {"amount": pack["amount"], "mock": kind == "mock"}, request.state.trace_id)
        back = f"{CONSOLE_URL}/app/w/{s.execute(text('select slug from platform.tenants')).scalar_one()}/billing"  # RLS: own row
    return {"order_id": oid, "amount": pack["amount"], "credits": pack["credits"], "provider": kind, "mock": kind == "mock",
            "order_name": f"Nexus 크레딧 {pack['credits']:,}",
            "client_key": os.environ.get("TOSS_CLIENT_KEY") if kind == "toss" else None,
            "customer_key": str(uuid.uuid5(uuid.NAMESPACE_URL, f"udcp-tenant:{ctx.tenant_id}")),
            "success_url": f"{back}?topup=success", "fail_url": f"{back}?topup=fail"}


class ConfirmIn(BaseModel):
    order_id: str = Field(min_length=6, max_length=64)
    payment_key: str = Field(min_length=1, max_length=200)
    amount: int


@router.post("/billing/topups/confirm")
def confirm_topup(body: ConfirmIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    """Idempotent: a repeated confirm of a DONE top-up returns it without adding credits again."""
    require_role(ctx, MANAGERS)
    _require_enabled()
    if not ratelimit.take(ctx.tenant_id, "topup-confirm", 60, 3600):
        raise UdcpError("RATE.TEST_LIMITED", "60 confirms per hour per workspace")
    failed = None
    with tenant_session(ctx.tenant_id) as s:
        t = s.execute(text("select * from platform.topups where order_id = :o for update"), {"o": body.order_id}).one_or_none()
        if t is None:
            raise UdcpError("VAL.NOT_FOUND", "no such top-up")
        if t.state == "DONE":
            return {"state": "DONE", "credits": t.credits, "balance": balance(ctx.tenant_id)}
        if t.state == "FAILED":
            raise UdcpError("BILLING.PAYMENT_FAILED", "top-up already failed")
        if body.amount != t.amount:  # the amount comes back through the browser: never trust it over our own row
            raise UdcpError("VAL.INVALID_INPUT", "amount does not match the order")
        if t.provider == "mock":
            if APP_ENV != "development":  # a mock row (restored dump, test leftovers) never adds credits elsewhere
                raise UdcpError("BILLING.NOT_CONFIGURED", "mock top-up outside development")
            pkey, receipt = f"mock_{t.order_id}", None
        else:
            # The lock on the row is held through this call, so two confirms of one order cannot both add credits.
            try:
                d = _toss("/v1/payments/confirm", {"paymentKey": body.payment_key, "orderId": t.order_id,
                                                   "amount": t.amount}, idem=t.order_id)
            except UdcpError as e:
                # Only a final card/limit refusal kills the order. Anything else (a mistyped key, our own bad secret,
                # 429, ALREADY_PROCESSED_PAYMENT) leaves it PENDING so a later confirm can still credit a real payment.
                if e.code != "BILLING.PAYMENT_FAILED" or not str(e.detail).startswith(FINAL_CODES):
                    raise
                d = {"status": "FAILED", "code": e.detail}
            if d.get("status") != "DONE" or d.get("totalAmount", t.amount) != t.amount:
                failed = str(d.get("code") or d.get("status"))[:100]
            pkey = d.get("paymentKey") or body.payment_key
            receipt = _receipt(d)
        _settle(s, ctx.tenant_id, t, ctx.principal.sub, failed, pkey, receipt, request.state.trace_id)
    if failed:  # raised after the commit, so the FAILED row sticks
        raise UdcpError("BILLING.PAYMENT_FAILED", failed)
    return {"state": "DONE", "credits": t.credits, "balance": balance(ctx.tenant_id)}


def _receipt(d: dict) -> str | None:
    r = (d.get("receipt") or {}).get("url")
    return r if isinstance(r, str) and r.startswith("https://") and len(r) <= 500 else None


def reconcile_topups(engine) -> int:
    """Worker sweep: Toss top-ups left PENDING (the browser never came back, or our side failed after Toss approved).
    Ask Toss by order id and settle: DONE adds the credits, ABORTED/EXPIRED/CANCELED fail it, a payment Toss never saw
    fails after a day. Needs an API-individual secret key (test_sk/live_sk); a widget key (gsk) cannot look up orders."""
    if not os.environ.get("TOSS_SECRET_KEY"):
        return 0
    with engine.connect() as c:  # the worker passes the udcp_system engine; the API process never loads it
        rows = c.execute(text("""select tenant_id, order_id, created_at < now() - interval '1 day' as stale from platform.topups
            where state = 'PENDING' and provider = 'toss' and created_at < now() - interval '15 minutes'
            order by created_at limit 20""")).all()
    settled = 0
    for r in rows:
        try:
            d = _toss(f"/v1/payments/orders/{r.order_id}")  # our own order id: nx-t + hex
        except UdcpError as e:
            if not (r.stale and e.code == "BILLING.PAYMENT_FAILED" and str(e.detail).startswith("NOT_FOUND")):
                log.warning("top-up reconcile %s: %s", r.order_id, e.code)
                continue
            d = {"status": "EXPIRED"}
        status = d.get("status")
        if status not in ("DONE", "ABORTED", "EXPIRED", "CANCELED"):
            continue  # still in progress at Toss
        with tenant_session(r.tenant_id) as s:
            t = s.execute(text("select * from platform.topups where order_id = :o for update"), {"o": r.order_id}).one()
            if t.state != "PENDING":
                continue  # a confirm settled it meanwhile
            ok = status == "DONE" and d.get("totalAmount") == t.amount and d.get("orderId", t.order_id) == t.order_id
            if status == "DONE" and not ok:
                log.error("top-up reconcile %s: Toss amount does not match the order", r.order_id)
            _settle(s, r.tenant_id, t, "system:reconcile", None if ok else ("AMOUNT_MISMATCH" if status == "DONE" else status),
                    d.get("paymentKey") or t.payment_key, _receipt(d), None)
        settled += 1
    return settled
