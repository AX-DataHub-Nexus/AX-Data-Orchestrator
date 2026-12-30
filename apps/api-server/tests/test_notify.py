"""Failure mail: real Postgres outbox, real worker transitions, real SMTP to Mailpit."""
import json
import os
import time
import uuid

import httpx
import pytest
from sqlalchemy import text

from udcp import notify, worker
from udcp.errors import UdcpError
from udcp.provisioning import system_engine

MAILPIT = f"http://127.0.0.1:{os.environ.get('MAILPIT_PORT', '18025')}"


def inbox(addr: str) -> list[dict]:
    try:
        return httpx.get(f"{MAILPIT}/api/v1/search", params={"query": f'bcc:"{addr}"'}, timeout=5).json()["messages"]
    except httpx.HTTPError:
        pytest.skip("SKIPPED: Mailpit not reachable (make up)")


def drain() -> None:
    while notify.relay():
        pass


def test_failed_import_mails_managers_once_and_old_events_stay_quiet(tenant, monkeypatch):
    owner, viewer = f"zz-own-{uuid.uuid4().hex[:8]}@example.com", f"zz-view-{uuid.uuid4().hex[:8]}@example.com"
    with system_engine().begin() as s:
        for addr, role in ((owner, "owner"), (viewer, "viewer")):
            s.execute(text("insert into platform.memberships (tenant_id, user_sub, email, role) values (:t, :u, :e, :r)"),
                      {"t": tenant, "u": addr, "e": addr, "r": role})
    inbox(owner)  # skips early without Mailpit

    def bad(_):
        raise UdcpError("AUTH.INVALID_CREDENTIALS", "host db.internal rejected user=svc")  # detail must not be mailed
    monkeypatch.setattr(worker, "HANDLERS", {"dataset.ingest": bad})
    did = str(uuid.uuid4())

    def fail_once():
        with system_engine().begin() as s:
            s.execute(text("insert into platform.jobs (tenant_id, kind, max_attempts, payload) values (:t, 'dataset.ingest', 1, cast(:p as jsonb))"),
                      {"t": tenant, "p": json.dumps({"dataset_id": did})})
        assert worker.run(worker.claim()) == "FAILED"
        drain()

    fail_once()
    fail_once()  # the same dataset failing again the same day: no second mail
    time.sleep(0.5)
    got = inbox(owner)
    assert len(got) == 1 and "데이터 가져오기가 실패했어요" in got[0]["Subject"]
    body = httpx.get(f"{MAILPIT}/api/v1/message/{got[0]['ID']}").json()["Text"]
    assert "db.internal" not in body and "svc" not in body and "/app/w/zz_test_" in body and "/sources" in body
    assert inbox(viewer) == []  # owners and admins only

    with system_engine().begin() as s:  # history from before the relay ran: marked published, never mailed
        jid = s.execute(text("insert into platform.jobs (tenant_id, kind, state) values (:t, 'dataset.ingest', 'FAILED') returning id"),
                        {"t": tenant}).scalar_one()
        s.execute(text("""insert into platform.outbox (tenant_id, aggregate_type, aggregate_id, event_type, payload, created_at)
            values (:t, 'job', :j, 'udcp.state.changed', '{"to": "FAILED"}', now() - interval '2 hours')"""), {"t": tenant, "j": jid})
    drain()
    with system_engine().begin() as s:
        assert s.execute(text("select count(*) from platform.outbox where tenant_id = :t and published_at is null"), {"t": tenant}).scalar() == 0
    assert len(inbox(owner)) == 1


def test_the_mail_window_is_longer_than_the_sweep_interval(tenant, monkeypatch):
    """Production sweeps hourly: an event from just after a sweep, or one whose mail failed, is older than an hour."""
    monkeypatch.setattr(notify, "SWEEP_EVERY", 3600, raising=False)
    owner = f"zz-late-{uuid.uuid4().hex[:8]}@example.com"
    inbox(owner)  # skips early without Mailpit
    with system_engine().begin() as s:
        s.execute(text("insert into platform.memberships (tenant_id, user_sub, email, role) values (:t, :u, :e, 'owner')"),
                  {"t": tenant, "u": owner, "e": owner})
        jid = s.execute(text("insert into platform.jobs (tenant_id, kind, state) values (:t, 'dataset.ingest', 'FAILED') returning id"),
                        {"t": tenant}).scalar_one()
        s.execute(text("""insert into platform.outbox (tenant_id, aggregate_type, aggregate_id, event_type, payload, created_at)
            values (:t, 'job', :j, 'udcp.state.changed', '{"to": "FAILED"}', now() - interval '70 minutes')"""), {"t": tenant, "j": jid})
    drain()
    time.sleep(0.5)
    assert len(inbox(owner)) == 1


@pytest.mark.parametrize("code,page,word", [
    ("AUTH.INVALID_CREDENTIALS", "/sources", "새 키"), ("VAL.SECRET_REQUIRED", "/sources", "키를 넣어"),
    ("NET.DNS_FAILED", "/sources", "주소"), ("NET.UNEXPECTED_RESPONSE", "/data", "경로"),
    ("DATA.NO_RECORDS", "/data", "경로"), ("NET.CONNECT_REFUSED", "/data", "잠시 뒤"),
    ("RATE.FREE_TIER_REACHED", "/data", "다음 달 1일")])
def test_the_failure_mail_says_what_to_do_for_the_cause(tenant, code, page, word):
    owner = f"zz-do-{uuid.uuid4().hex[:8]}@example.com"
    with system_engine().begin() as s:
        s.execute(text("insert into platform.memberships (tenant_id, user_sub, email, role) values (:t, :u, :e, 'owner')"),
                  {"t": tenant, "u": owner, "e": owner})
        jid = s.execute(text("insert into platform.jobs (tenant_id, kind, state, result) values (:t, 'dataset.ingest', 'FAILED', "
                             "cast(:r as jsonb)) returning id"), {"t": tenant, "r": json.dumps({"error_code": code})}).scalar_one()
        m = notify._job_mail(s, type("R", (), {"tenant_id": tenant, "aggregate_id": jid}))
        slug = s.execute(text("select slug from platform.tenants where id = :t"), {"t": tenant}).scalar_one()
    todo = next(ln for ln in m["body"].splitlines() if ln.startswith("할 일: "))
    assert word in todo and f"\n{notify.CONSOLE_URL}/app/w/{slug}{page}\n" in m["body"]


def test_deletion_mail_is_sent_once_per_schedule(tenant):
    owner = f"zz-del-{uuid.uuid4().hex[:8]}@example.com"
    inbox(owner)  # skips early without Mailpit
    with system_engine().begin() as s:
        s.execute(text("insert into platform.memberships (tenant_id, user_sub, email, role) values (:t, :u, :e, 'owner')"),
                  {"t": tenant, "u": owner, "e": owner})
        s.execute(text("update platform.tenants set delete_after = now() + interval '7 days' where id = :t"), {"t": tenant})
        for _ in range(2):  # e.g. close, restore, close again the same day
            s.execute(text("""insert into platform.outbox (tenant_id, aggregate_type, aggregate_id, event_type, payload)
                values (:t, 'tenant', :t, 'udcp.state.changed', '{"to": "DELETION_SCHEDULED"}')"""), {"t": tenant})
    drain()
    time.sleep(0.5)
    assert [m["Subject"] for m in inbox(owner)] == ["[Nexus] 'test' 워크스페이스 삭제가 예약됐어요"]


def test_a_newline_in_a_name_cannot_break_the_subject():
    addr = f"zz-nl-{uuid.uuid4().hex[:8]}@example.com"
    inbox(addr)
    from udcp.mail import send
    send([addr], "[Nexus] 'evil\r\nBcc: x@example.com' 실패", "본문")
    time.sleep(0.5)
    got = inbox(addr)
    assert got and got[0]["Subject"] == "[Nexus] 'evil Bcc: x@example.com' 실패"


def test_smtp_login_is_refused_without_tls(monkeypatch):
    from udcp import mail
    monkeypatch.setattr(mail, "SMTP_USER", "relay-user")
    monkeypatch.setattr(mail, "SMTP_STARTTLS", False)
    with pytest.raises(UdcpError) as e:
        mail.send(["x@example.com"], "s", "b")
    assert e.value.code == "NET.MAIL_FAILED"


def test_a_mail_that_fails_to_send_is_retried_on_the_next_relay(tenant, monkeypatch):
    owner = f"zz-own-{uuid.uuid4().hex[:8]}@example.com"
    with system_engine().begin() as s:
        s.execute(text("insert into platform.memberships (tenant_id, user_sub, email, role) values (:t, :u, :e, 'owner')"),
                  {"t": tenant, "u": owner, "e": owner})
        jid = s.execute(text("insert into platform.jobs (tenant_id, kind, state, payload) values (:t, 'dataset.ingest', 'FAILED', "
                             "cast(:p as jsonb)) returning id"), {"t": tenant, "p": json.dumps({"dataset_id": str(uuid.uuid4())})}).scalar_one()
        oid = s.execute(text("""insert into platform.outbox (tenant_id, aggregate_type, aggregate_id, event_type, payload)
            values (:t, 'job', :j, 'udcp.state.changed', '{"to": "FAILED"}') returning id"""), {"t": tenant, "j": jid}).scalar_one()
    inbox(owner)  # skips early without Mailpit

    def down(*_):
        raise OSError("smtp down")
    monkeypatch.setattr(notify, "send", down)
    notify.relay()
    with system_engine().connect() as s:
        assert s.execute(text("select published_at from platform.outbox where id = :o"), {"o": oid}).scalar() is None
    monkeypatch.undo()
    drain()
    time.sleep(0.5)
    assert len(inbox(owner)) == 1


def test_webhooks_are_skipped_for_a_suspended_workspace(tenant, monkeypatch):
    from types import SimpleNamespace

    from udcp import admin, connections
    with system_engine().begin() as s:
        slug = s.execute(text("select slug from platform.tenants where id = :t"), {"t": tenant}).scalar_one()
        s.execute(text("""insert into platform.connections (tenant_id, name, preset, auth_type, state, created_by)
            values (:t, 'hook', 'webhook_out', 'api_key', 'CONNECTED', 'u')"""), {"t": tenant})
    posted = []
    monkeypatch.setattr(connections, "unsealed", lambda ctx, cid, _: (None, None, None))
    monkeypatch.setattr(connections, "post_event", lambda c, s, e: posted.append(e) or SimpleNamespace(status=200))  # MOCK receiver
    admin.set_state(slug, "SUSPENDED", "abuse", "ops")
    assert notify._deliver(tenant, {"id": "1"}) is True and posted == []  # done, not retried
    admin.set_state(slug, "ACTIVE", "ok", "ops")
    assert notify._deliver(tenant, {"id": "2"}) is True and posted == [{"id": "2"}]


def test_block_mail_links_to_the_block_list(monkeypatch):
    from types import SimpleNamespace

    from udcp import config
    monkeypatch.setattr(config, "PLATFORM_ADMINS", frozenset({"ops@example.com"}))
    m = notify._blocked_mail(SimpleNamespace(id=1), {"who": "x@example.com", "reason": "security.egress_metadata"})
    assert f"\n{config.CONSOLE_URL}/admin/blocks\n" in m["body"] and "해지했" not in m["body"]


def test_every_failure_advice_is_keyed_by_a_real_code_or_action():
    """A renamed error code must not silently fall back to the generic advice."""
    from udcp.errors import CATALOG
    known = set(CATALOG) | {e["recovery_action"] for e in CATALOG.values()}
    assert set(notify.ADVICE) <= known
    assert "지워" in notify._advice("RATE.STORAGE_FULL")[1]
