"""Operator CLI (udcp.admin): suspend/resume, credit adjust, refund, invite-only sign-up. Real local DB.
Toss is replaced by a fake function: refund results here are MOCK, no money moves."""
import uuid

import pytest
from sqlalchemy import text

import idp
from conftest import make_tenant, new_job
from udcp import admin, billing, worker
from udcp.db import tenant_session
from udcp.errors import UdcpError
from udcp.provisioning import system_engine
from udcp.tenants import signup_allowed


def _slug(tid):
    with system_engine().connect() as c:
        return c.execute(text("select slug from platform.tenants where id = :t"), {"t": tid}).scalar_one()


def _state(tid):
    with system_engine().connect() as c:
        return c.execute(text("select state from platform.tenants where id = :t"), {"t": tid}).scalar_one()


def _audit(tid, action):
    with tenant_session(tid) as s:
        return s.execute(text("select actor_sub, detail from audit.audit_events where action = :a"), {"a": action}).all()


def test_suspend_and_resume_go_through_the_state_machine(tenant):
    slug = _slug(tenant)
    with pytest.raises(UdcpError):
        admin.set_state(slug, "SUSPENDED", " ", "ops")  # a reason is required
    assert admin.set_state(slug, "SUSPENDED", "스팸 발송", "ops") == "SUSPENDED"
    assert _state(tenant) == "SUSPENDED"
    assert admin.set_state(slug, "SUSPENDED", "again", "ops") == "SUSPENDED"  # no-op, no second history row
    assert admin.set_state(slug, "ACTIVE", "소명 확인", "ops") == "ACTIVE"
    with system_engine().connect() as c:
        moves = c.execute(text("select from_state, to_state, actor_id, reason_text from platform.state_transitions "
                               "where entity_type = 'tenant' and entity_id = :t order by created_at"), {"t": tenant}).all()
    assert [tuple(m) for m in moves] == [("ACTIVE", "SUSPENDED", "operator:ops", "스팸 발송"),
                                         ("SUSPENDED", "ACTIVE", "operator:ops", "소명 확인")]
    assert _audit(tenant, "tenant.suspended")[0].actor_sub == "operator:ops"
    assert _audit(tenant, "tenant.resumed")


def test_resume_does_not_revive_a_workspace_scheduled_for_deletion(tenant):
    with tenant_session(tenant) as s:
        v = s.execute(text("select row_version from platform.tenants")).scalar_one()
        from udcp.state_machine import transition
        transition(s, "tenant", tenant, "DELETION_SCHEDULED", expected_version=v, actor_type="system")
    with pytest.raises(UdcpError) as e:
        admin.set_state(_slug(tenant), "ACTIVE", "x", "ops")
    assert e.value.code == "STATE.INVALID_TRANSITION"
    with pytest.raises(UdcpError) as e:
        admin.set_state(_slug(tenant), "SUSPENDED", "x", "ops")
    assert e.value.code == "STATE.INVALID_TRANSITION" and _state(tenant) == "DELETION_SCHEDULED"


def test_worker_does_not_claim_a_suspended_workspace_jobs(tenant):
    jid = new_job(tenant)
    admin.set_state(_slug(tenant), "SUSPENDED", "abuse", "ops")
    while (j := worker.claim(["test"])) is not None:  # drain whatever else is queued; ours must never come out
        assert j.id != jid
    with system_engine().connect() as c:
        assert c.execute(text("select state from platform.jobs where id = :j"), {"j": jid}).scalar_one() == "QUEUED"


def test_list_shows_state_members_and_usage(tenant):
    admin.adjust_credits(_slug(tenant), 700, "test grant", "ops")
    row = next(r for r in admin.list_tenants() if r["slug"] == _slug(tenant))
    assert row["state"] == "ACTIVE" and row["members"] == 0 and row["credits"] == 700 and row["bytes"] == 0


def test_credit_adjust_is_ledgered_audited_and_never_goes_negative(tenant):
    slug = _slug(tenant)
    assert admin.adjust_credits(slug, 1000, "보상", "ops") == 1000
    assert admin.adjust_credits(slug, -400, "회수", "ops") == 600
    for bad in ((-601, "too much"), (0, "zero"), (10, " ")):
        with pytest.raises(UdcpError):
            admin.adjust_credits(slug, *bad, "ops")
    assert billing.balance(tenant) == 600
    with tenant_session(tenant) as s:
        ledger = s.execute(text("select delta, reason, ref, actor from platform.credit_ledger order by id")).all()
    assert [tuple(x) for x in ledger] == [(1000, "grant", "보상", "operator:ops"), (-400, "grant", "회수", "operator:ops")]
    assert len(_audit(tenant, "credits.adjusted")) == 2


@pytest.fixture
def paid(tenant):
    """A DONE Toss top-up of 10,000 with its credits on the balance (inserted directly: no Toss involved)."""
    oid = f"nx-t{uuid.uuid4().hex[:24]}"
    with tenant_session(tenant) as s:
        s.execute(text("""insert into platform.topups (order_id, tenant_id, amount, credits, state, provider, payment_key,
            created_by) values (:o, :t, 10000, 10000, 'DONE', 'toss', 'pk/../x', 'u')"""), {"o": oid, "t": tenant})
        s.execute(text("insert into platform.credit_balances (tenant_id, balance) values (:t, 10000)"), {"t": tenant})
    return tenant, oid


@pytest.fixture
def toss(monkeypatch):
    """MOCK Toss: records each call and answers with `reply`."""
    calls, reply = [], {"status": "CANCELED"}
    monkeypatch.setenv("TOSS_SECRET_KEY", "test_sk_mock")
    monkeypatch.setattr(billing, "_toss", lambda path, body=None, idem=None: calls.append((path, body, idem)) or reply)
    return calls, reply


def test_refund_cancels_at_toss_then_debits_once(paid, toss):
    tid, oid = paid
    calls, _ = toss
    assert admin.refund(oid, None, "고객 요청", "ops") == {"state": "REFUNDED", "amount": 10000, "credits": 10000}
    assert calls == [("/v1/payments/pk%2F..%2Fx/cancel", {"cancelReason": "고객 요청", "cancelAmount": 10000},
                      f"refund-{oid}")]
    assert admin.refund(oid, None, "again", "ops")["state"] == "ALREADY_REFUNDED" and len(calls) == 1
    assert billing.balance(tid) == 0
    with tenant_session(tid) as s:
        assert s.execute(text("select delta, reason, ref from platform.credit_ledger")).one() == (-10000, "refund", oid)
    assert len(_audit(tid, "credits.refunded")) == 1


def test_partial_refund_takes_back_its_share(paid, toss):
    tid, oid = paid
    assert admin.refund(oid, 3000, "부분", "ops")["credits"] == 3000
    assert billing.balance(tid) == 7000


def test_refund_without_the_toss_secret_is_skipped(paid, monkeypatch):
    tid, oid = paid
    monkeypatch.delenv("TOSS_SECRET_KEY", raising=False)
    assert admin.refund(oid, None, "x", "ops")["state"] == "SKIPPED"
    assert admin.main(["refund", oid]) == 2
    assert billing.balance(tid) == 10000


def test_refund_without_amount_gives_back_only_the_unused_part(paid, toss):
    tid, oid = paid
    calls, _ = toss
    admin.adjust_credits(_slug(tid), -2500, "spent", "ops")
    assert admin.refund(oid, None, "x", "ops") == {"state": "REFUNDED", "amount": 7500, "credits": 7500}
    assert calls[0][1]["cancelAmount"] == 7500 and billing.balance(tid) == 0


def test_unused_refund_uses_the_topups_own_price_rounded_down(tenant, toss):
    oid = f"nx-t{uuid.uuid4().hex[:24]}"
    with tenant_session(tenant) as s:  # a pack with bonus credits: 10,000 won bought 12,000 credits
        s.execute(text("""insert into platform.topups (order_id, tenant_id, amount, credits, state, provider, payment_key,
            created_by) values (:o, :t, 10000, 12000, 'DONE', 'toss', 'pk', 'u')"""), {"o": oid, "t": tenant})
        s.execute(text("insert into platform.credit_balances (tenant_id, balance) values (:t, 5001)"), {"t": tenant})
    assert admin.refund(oid, None, "x", "ops") == {"state": "REFUNDED", "amount": 4167, "credits": 5001}
    assert billing.balance(tenant) == 0


def test_refund_is_refused_before_toss_when_nothing_is_left(paid, toss):
    tid, oid = paid
    calls, _ = toss
    admin.adjust_credits(_slug(tid), -9999, "spent", "ops")
    with pytest.raises(UdcpError):
        admin.refund(oid, 2, "x", "ops")  # an explicit amount still needs its credits on the balance
    with pytest.raises(UdcpError):
        admin.refund(oid, 10001, "x", "ops")
    admin.adjust_credits(_slug(tid), -1, "spent", "ops")
    with pytest.raises(UdcpError) as e:
        admin.refund(oid, None, "x", "ops")
    assert "all spent" in e.value.detail and calls == [] and billing.balance(tid) == 0


def test_a_replayed_toss_answer_books_what_toss_cancelled(paid, toss):
    tid, oid = paid
    _, reply = toss
    reply["cancels"] = [{"cancelAmount": 3000}]  # first run's answer (balance was smaller then), replayed by Toss
    assert admin.refund(oid, None, "x", "ops") == {"state": "REFUNDED", "amount": 3000, "credits": 3000}
    assert billing.balance(tid) == 7000


def test_refund_changes_nothing_when_toss_does_not_cancel(paid, toss):
    tid, oid = paid
    _, reply = toss
    reply["status"] = "DONE"
    with pytest.raises(UdcpError) as e:
        admin.refund(oid, None, "x", "ops")
    assert e.value.code == "BILLING.PAYMENT_FAILED" and billing.balance(tid) == 10000
    with tenant_session(tid) as s:
        assert s.execute(text("select refunded_amount from platform.topups where order_id = :o"), {"o": oid}).scalar() == 0


def test_cli_reports_errors_with_the_catalog_message(capsys):
    assert admin.main(["suspend", "zz_test_does_not_exist", "--reason", "x"]) == 1
    assert "VAL.NOT_FOUND" in capsys.readouterr().err
    t = make_tenant()
    assert admin.main(["--by", "ops", "credit", "adjust", _slug(t), "50", "보상"]) == 0
    assert billing.balance(t) == 50


def test_signup_allowlist(monkeypatch):
    monkeypatch.delenv("UDCP_SIGNUP", raising=False)
    assert signup_allowed("anyone@x.com")
    monkeypatch.setenv("UDCP_SIGNUP", "invite")
    monkeypatch.setenv("UDCP_SIGNUP_ALLOW", "ops@a.com, B.com ,@c.org")
    assert signup_allowed("OPS@a.com") and signup_allowed("x@b.com", "b.com") and signup_allowed("y@c.org", "c.org")
    assert not signup_allowed("other@a.com") and not signup_allowed("x@evilb.com", "evilb.com") and not signup_allowed(None)
    assert not signup_allowed("x@b.com")  # a domain entry needs the id token's hd claim (review H3)
    monkeypatch.setenv("UDCP_SIGNUP", "invte")  # a typo fails closed
    assert not signup_allowed("anyone@x.com") and signup_allowed("x@b.com", "b.com")


@pytest.mark.skipif(not idp.reachable(), reason="SKIPPED: Valkey not reachable (make up)")
def test_suspended_workspace_is_closed_to_its_members_and_signup_gate(monkeypatch):
    from test_members import client, h, workspace
    u = idp.User()
    try:
        tid = workspace(u)
        admin.set_state(_slug(uuid.UUID(tid)), "SUSPENDED", "abuse", "ops")
        r = client.get("/api/v1/connections", headers=h(u, tid))
        assert r.status_code == 403 and r.json()["error_code"] == "TENANT.SUSPENDED"
        assert any(m["tenant_id"] == tid and m["state"] == "SUSPENDED"
                   for m in client.get("/api/v1/me", headers=h(u)).json()["memberships"])
        assert client.post("/api/v1/tenants/current/restore", headers=h(u, tid)).status_code == 409  # owner cannot lift it
        admin.set_state(_slug(uuid.UUID(tid)), "ACTIVE", "ok", "ops")
        assert client.get("/api/v1/connections", headers=h(u, tid)).status_code == 200
        monkeypatch.setenv("UDCP_SIGNUP", "invite")
        monkeypatch.setenv("UDCP_SIGNUP_ALLOW", "nobody@example.org")
        r = client.post("/api/v1/tenants", headers=h(u), json={"slug": "zz_test_" + uuid.uuid4().hex[:12], "name": "x"})
        assert r.status_code == 403 and r.json()["error_code"] == "TENANT.SIGNUP_CLOSED"
    finally:
        u.delete()
