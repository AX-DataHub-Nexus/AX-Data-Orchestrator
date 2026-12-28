"""Credits on the real local DB. Top-ups use provider 'mock' (development, no Toss keys) or a local fake Toss server:
results are MOCK, no money moves."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlalchemy import text

import idp
from test_members import client, h, invite, invite_token, workspace
from udcp import billing
from udcp.db import tenant_session
from udcp.errors import UdcpError
from udcp.provisioning import system_engine

pytestmark = pytest.mark.skipif(not idp.reachable(), reason="SKIPPED: Valkey not reachable (make up)")


@pytest.fixture
def ws(monkeypatch):
    monkeypatch.delenv("TOSS_SECRET_KEY", raising=False)
    monkeypatch.delenv("TOSS_CLIENT_KEY", raising=False)
    u = idp.User()
    yield u, workspace(u)
    u.delete()


def start(u, tid, amount=10000):
    r = client.post("/api/v1/billing/topups", headers=h(u, tid), json={"amount": amount})
    assert r.status_code == 201, r.text
    return r.json()


def confirm(u, tid, t, **over):
    return client.post("/api/v1/billing/topups/confirm", headers=h(u, tid),
                       json={"order_id": t["order_id"], "payment_key": "pk_mock", "amount": t["amount"]} | over)


def test_mock_topup_adds_credits_once(ws):
    u, tid = ws
    over = client.get("/api/v1/billing", headers=h(u, tid)).json()
    assert over["credits"] == 0 and over["free"]["quota"] == billing.FREE_MESSAGES and over["checkout"]["provider"] == "mock"
    t = start(u, tid)
    assert t["mock"] and t["credits"] == 10000 and "/app/w/zz_test_" in t["success_url"] and t["success_url"].endswith("/billing?topup=success")
    assert confirm(u, tid, t, amount=1).json()["error_code"] == "VAL.INVALID_INPUT"  # the browser's amount is not trusted
    r = confirm(u, tid, t)
    assert r.status_code == 200 and r.json() == {"state": "DONE", "credits": 10000, "balance": 10000}
    assert confirm(u, tid, t).json()["balance"] == 10000  # a repeated confirm adds nothing
    over = client.get("/api/v1/billing", headers=h(u, tid)).json()
    assert over["credits"] == 10000 and over["topups"][0]["mock"] and over["ledger"][0]["reason"] == "topup"
    assert client.post("/api/v1/billing/topups", headers=h(u, tid), json={"amount": 1234}).json()["error_code"] == "VAL.INVALID_INPUT"


def test_billing_off_refuses_top_ups_but_keeps_credits(ws, monkeypatch):
    u, tid = ws
    t = start(u, tid)  # started while on
    from udcp import admin
    admin.adjust_credits(client.get("/api/v1/tenants/current", headers=h(u, tid)).json()["slug"], 300, "베타 지급", "ops")
    monkeypatch.setenv("UDCP_BILLING", "off")
    over = client.get("/api/v1/billing", headers=h(u, tid)).json()
    assert over["billing_enabled"] is False and over["packs"] == [] and over["checkout"]["provider"] is None
    assert over["credits"] == 300 and over["free"]["quota"] == billing.FREE_MESSAGES
    for r in (client.post("/api/v1/billing/topups", headers=h(u, tid), json={"amount": 5000}), confirm(u, tid, t)):
        assert r.status_code == 409 and r.json()["error_code"] == "BILLING.DISABLED", r.text
    monkeypatch.setenv("UDCP_BILLING", "yes")  # anything but "on" is off
    assert client.get("/api/v1/billing", headers=h(u, tid)).json()["billing_enabled"] is False


def test_only_managers_top_up(ws):
    u, tid = ws
    editor = idp.User()
    try:
        invite(u, tid, editor.email, "editor")
        client.post("/api/v1/invitations/accept", headers=h(editor), json={"token": invite_token(editor.email)})
        r = client.post("/api/v1/billing/topups", headers=h(editor, tid), json={"amount": 5000})
        assert r.status_code == 403 and r.json()["error_code"] == "PERM.DENIED"
        assert client.get("/api/v1/billing", headers=h(editor, tid)).status_code == 200  # everyone sees the balance
    finally:
        editor.delete()


def test_spending_never_overdraws(ws):
    u, tid = ws
    with tenant_session(tid) as s:
        s.execute(text("insert into platform.credit_balances (tenant_id, balance) values (:t, 15)"), {"t": tid})
    assert billing.use_ai(tid, "u", "m:x", False, 10) == "credits"
    with pytest.raises(UdcpError) as e:
        billing.use_ai(tid, "u", "m:x", False, 10)
    assert e.value.code == "BILLING.CREDITS_REQUIRED" and billing.balance(tid) == 5
    assert billing.use_ai(tid, "u", "m:x", False, None) == "own_key" and billing.balance(tid) == 5
    with system_engine().connect() as s:
        assert s.execute(text("select sum(delta) from platform.credit_ledger where tenant_id = :t"), {"t": tid}).scalar() == -10


def test_api_role_cannot_rewrite_the_ledger(ws):
    u, tid = ws
    with pytest.raises(Exception, match="permission denied"):
        with tenant_session(tid) as s:
            s.execute(text("update platform.credit_ledger set delta = 1000000"))


def test_no_provider_outside_development_is_skipped(ws, monkeypatch):
    u, tid = ws
    monkeypatch.setattr(billing, "APP_ENV", "production")
    r = client.post("/api/v1/billing/topups", headers=h(u, tid), json={"amount": 5000})
    assert r.status_code == 503 and r.json()["error_code"] == "BILLING.NOT_CONFIGURED"


def test_mock_topup_never_credits_outside_development(ws, monkeypatch):
    u, tid = ws
    t = start(u, tid)  # created in development (e.g. a restored dump), confirmed elsewhere
    monkeypatch.setattr(billing, "APP_ENV", "production")
    assert confirm(u, tid, t).json()["error_code"] == "BILLING.NOT_CONFIGURED" and billing.balance(tid) == 0


SEEN: list[dict] = []
REPLY: list[tuple[int, dict]] = []


class FakeToss(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        SEEN.append({"path": self.path, "idem": self.headers.get("Idempotency-Key"),
                     "body": json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
        status, body = REPLY.pop(0)
        out = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):  # noqa: N802
        SEEN.append({"path": self.path})
        status, body = REPLY.pop(0)
        out = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


def test_toss_confirm_checks_the_amount_and_records_failures(ws, monkeypatch):
    """MOCK: a local fake Toss server; the real API is never called."""
    u, tid = ws
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeToss)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(billing, "TOSS_API", f"http://127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setenv("TOSS_SECRET_KEY", "test_sk_mock")
    monkeypatch.setenv("TOSS_CLIENT_KEY", "test_ck_mock")
    SEEN.clear()
    REPLY.clear()
    try:
        t = start(u, tid, 5000)
        assert t["provider"] == "toss" and t["client_key"] == "test_ck_mock"
        REPLY.append((200, {"status": "DONE", "paymentKey": "pk_1", "totalAmount": 5000,
                            "receipt": {"url": "https://receipt.example/1"}}))
        assert confirm(u, tid, t, payment_key="pk_1").json()["balance"] == 5000
        assert SEEN[0] == {"path": "/v1/payments/confirm", "idem": t["order_id"],
                           "body": {"paymentKey": "pk_1", "orderId": t["order_id"], "amount": 5000}}

        t2 = start(u, tid, 5000)
        REPLY.append((400, {"code": "NOT_FOUND_PAYMENT", "message": "x"}))  # a wrong key: not final, stays PENDING
        assert confirm(u, tid, t2, payment_key="typo").json()["error_code"] == "BILLING.PAYMENT_FAILED"
        with system_engine().connect() as s:
            assert s.execute(text("select state from platform.topups where order_id = :o"), {"o": t2["order_id"]}).scalar() == "PENDING"
        REPLY.append((400, {"code": "REJECT_CARD_PAYMENT", "message": "x"}))
        r = confirm(u, tid, t2, payment_key="pk_2")
        assert r.status_code == 402 and r.json()["error_code"] == "BILLING.PAYMENT_FAILED"
        assert confirm(u, tid, t2, payment_key="pk_2").json()["error_code"] == "BILLING.PAYMENT_FAILED"  # stays FAILED
        assert billing.balance(tid) == 5000 and len(SEEN) == 3
        with system_engine().connect() as s:
            state = s.execute(text("select state, failure_code from platform.topups where order_id = :o"), {"o": t2["order_id"]}).one()
        assert tuple(state) == ("FAILED", "REJECT_CARD_PAYMENT")
    finally:
        srv.shutdown()


def test_prices_must_be_positive():
    assert billing._prices("a:b=5, c:d=1") == {"a:b": 5, "c:d": 1}
    for bad in ("a:b=0", "a:b=-5"):  # 0 = unlimited free calls, negative = minted credits
        with pytest.raises(ValueError):
            billing._prices(bad)


def test_free_allowance_is_also_capped_per_person(ws, monkeypatch):
    import uuid
    u, tid = ws
    monkeypatch.setattr(billing, "FREE_PER_USER", 1)
    actor = "zz-" + uuid.uuid4().hex  # the per-person counter is keyed by the caller, across workspaces
    assert billing.use_ai(tid, actor, "m:x", True, 5) == "free"
    with pytest.raises(UdcpError) as e:  # the workspace still has allowance; this person does not: credits instead
        billing.use_ai(tid, actor, "m:x", True, 5)
    assert e.value.code == "BILLING.CREDITS_REQUIRED"
    assert billing.use_ai(tid, "zz-" + uuid.uuid4().hex, "m:x", True, 5) == "free"  # a teammate is not affected


def test_pending_toss_topups_are_reconciled_by_order_id(ws, monkeypatch):
    """MOCK: a local fake Toss server. The browser never came back; the worker asks Toss and settles."""
    u, tid = ws
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeToss)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(billing, "TOSS_API", f"http://127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setenv("TOSS_SECRET_KEY", "test_sk_mock")
    monkeypatch.setenv("TOSS_CLIENT_KEY", "test_ck_mock")
    SEEN.clear()
    REPLY.clear()
    try:
        paid, dropped, waiting = start(u, tid, 5000), start(u, tid, 5000), start(u, tid, 5000)
        import os

        from sqlalchemy import create_engine
        e = os.environ  # superuser stands in for time passing
        admin = create_engine(f"postgresql+psycopg://{e['PG_ADMIN_USER']}:{e['PG_ADMIN_PASSWORD']}@127.0.0.1:{e['PG_PORT']}/{e['PG_DATABASE']}")
        with admin.begin() as c:
            c.execute(text("update platform.topups set created_at = now() - interval '20 minutes' where tenant_id = :t"), {"t": tid})
            c.execute(text("update platform.topups set created_at = now() - interval '2 days' where order_id = :o"), {"o": dropped["order_id"]})
        admin.dispose()
        replies = {paid["order_id"]: (200, {"status": "DONE", "orderId": paid["order_id"], "paymentKey": "pk_r", "totalAmount": 5000}),
                   dropped["order_id"]: (404, {"code": "NOT_FOUND_PAYMENT", "message": "x"}),
                   waiting["order_id"]: (200, {"status": "IN_PROGRESS", "orderId": waiting["order_id"]})}
        monkeypatch.setattr(billing, "_toss", _fake_by_order(billing._toss, replies))
        assert billing.reconcile_topups(system_engine()) >= 2
        with system_engine().connect() as s:
            got = dict(s.execute(text("select order_id, state from platform.topups where tenant_id = :t"), {"t": tid}).all())
        assert got == {paid["order_id"]: "DONE", dropped["order_id"]: "FAILED", waiting["order_id"]: "PENDING"}
        assert billing.balance(tid) == 5000
        assert billing.reconcile_topups(system_engine()) == 0 or billing.balance(tid) == 5000  # a second pass never credits twice
    finally:
        srv.shutdown()


def _fake_by_order(real, replies):
    def call(path, body=None, idem=None):
        oid = path.rsplit("/", 1)[-1]
        if oid in replies:
            REPLY.append(replies[oid])
            return real(path, body, idem)
        raise UdcpError("BILLING.PROVIDER_UNAVAILABLE", "other test's order")
    return call


def test_free_allowance_stops_at_the_monthly_token_budget(ws, monkeypatch):
    import uuid
    _, tid = ws
    monkeypatch.setattr(billing, "FREE_TOKENS", 1000)
    actor = "zz-" + uuid.uuid4().hex
    assert billing.use_ai(tid, actor, "m:x", True, 5) == "free"
    billing.add_tokens(tid, 900, 200)  # one long tool loop used the month's budget
    with pytest.raises(UdcpError) as e:
        billing.use_ai(tid, actor, "m:x", True, 5)
    assert e.value.code == "BILLING.CREDITS_REQUIRED"
    assert billing.use_ai(tid, actor, "m:x", True, None) == "own_key"  # the workspace's own key is not capped
