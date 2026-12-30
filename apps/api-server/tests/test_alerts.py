"""Internal-error alerts: real Valkey for the counts and gates, mail captured, the queue's own thread doing the work."""
import uuid

import pytest
from fastapi.testclient import TestClient

from udcp import alerts, config, mail, ratelimit
from udcp.errors import UdcpError
from udcp.main import app

TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
client = TestClient(app, raise_server_exceptions=False)


@app.get("/api/v1/_test/alert/{secret_id}")
def boom(secret_id: str):
    raise RuntimeError(f"password=hunter2 for kim@example.com {secret_id}")


ROUTE = "GET /api/v1/_test/alert/{secret_id}"


def clear():
    c = ratelimit._client()
    for k in [*c.scan_iter(f"{alerts.GATE}*_test*"), *c.scan_iter(f"{alerts.COUNT}*_test*"), *c.scan_iter("t:platform:rl:alert:*")]:
        c.delete(k)
    for fp in c.smembers(alerts.OPEN):
        if b"_test" in fp:
            c.srem(alerts.OPEN, fp)


@pytest.fixture
def sent(monkeypatch):
    out = []
    for key in ("OPEN", "COUNT", "GATE"):  # own keys: flush() mails every open alert, also ones other tests left behind
        monkeypatch.setattr(alerts, key, f"zz_test:{getattr(alerts, key)}")
    monkeypatch.setattr(config, "PLATFORM_ADMINS", frozenset({"ops@example.com"}))
    monkeypatch.setattr(mail, "send", lambda to, subject, body: out.append((to, subject, body)))
    alerts._events.join()
    clear()
    yield out
    alerts._events.join()
    clear()


def hit(path="user-42"):
    r = client.get(f"/api/v1/_test/alert/{path}?token=hunter3", headers={"traceparent": f"00-{TRACE}-b7ad6b7169203331-01"})
    alerts._events.join()
    return r


def pass_window(where=ROUTE):
    assert ratelimit._client().delete(f"{alerts.GATE}INTERNAL.UNEXPECTED|{where}") == 1


def test_first_error_mails_and_repeats_become_one_digest(sent):
    assert hit().status_code == 500
    assert len(sent) == 1 and sent[0][0] == ["ops@example.com"]
    hit("user-43")
    hit("user-44")
    assert len(sent) == 1 and alerts.flush() == 0  # within the hour: counted only
    pass_window()
    assert alerts.flush() == 1 and "횟수: 2건" in sent[1][2]
    pass_window()
    assert alerts.flush() == 0  # nothing new: no empty digest
    hit()
    assert "횟수: 1건" in sent[2][2]  # a later error mails at once again


def test_mail_names_code_route_and_trace_but_no_user_data(sent):
    hit()
    _, subject, body = sent[0]
    assert "INTERNAL.UNEXPECTED" in subject and ROUTE in body and TRACE in body and "처음:" in body and "마지막:" in body
    for leak in ("user-42", "hunter2", "hunter3", "kim@example.com", "RuntimeError"):
        assert leak not in subject + body


def test_route_template_survives_the_origin_lock(sent, monkeypatch):
    from udcp import main
    monkeypatch.setattr(main, "ORIGIN_SECRET", b"s" * 32)  # production: OriginLock hands the app a copied scope
    r = client.get("/api/v1/_test/alert/user-42", headers={"x-origin-auth": "s" * 32, "x-client-ip": "203.0.113.5"})
    alerts._events.join()
    assert r.status_code == 500 and ROUTE in sent[0][2] and "203.0.113.5" not in sent[0][2]


def test_known_errors_and_no_operator_send_nothing(sent, monkeypatch):
    client.get("/api/v1/_test/nope")
    monkeypatch.setattr(config, "PLATFORM_ADMINS", frozenset())
    hit()
    assert sent == []
    monkeypatch.setattr(config, "PLATFORM_ADMINS", frozenset({"a@example.com", "stray@example.com"}))
    monkeypatch.setattr(config, "PLATFORM_ADMINS_ALLOW_MANY", False)  # a stray second address: nobody is operator
    hit()
    assert sent == []


def test_daily_cap_covers_all_fingerprints_and_keeps_the_count(sent, monkeypatch):
    monkeypatch.setattr(alerts, "PER_DAY", 2)
    jobs = [f"job _test_{uuid.uuid4().hex[:8]}" for _ in range(3)]
    for where in jobs:
        alerts.report("INTERNAL.UNEXPECTED", where, None)
    alerts._events.join()
    assert len(sent) == 2
    monkeypatch.setattr(alerts, "PER_DAY", 100)
    pass_window(jobs[2])
    assert alerts.flush() == 1 and jobs[2] in sent[2][2]


@pytest.mark.parametrize("error", [UdcpError("NET.MAIL_FAILED"), UdcpError("RATE.FREE_TIER_REACHED"), RuntimeError("x")])
def test_mail_failure_changes_nothing_for_the_caller_and_does_not_loop(sent, monkeypatch, error):
    tries = []

    def down(*a):
        tries.append(a)
        raise error
    monkeypatch.setattr(mail, "send", down)
    r = hit()
    assert r.status_code == 500 and r.json()["error_code"] == "INTERNAL.UNEXPECTED" and r.json()["trace_id"] == TRACE
    assert len(tries) == 1 and alerts._events.empty()
    monkeypatch.setattr(mail, "send", lambda *a: sent.append(a))
    pass_window()
    assert alerts.flush() == 1 and "횟수: 1건" in sent[0][2]  # not lost: in the next digest


def test_valkey_outage_still_mails_the_first_error(sent, monkeypatch):
    import redis

    class Down:
        def __getattr__(self, name):
            raise redis.ConnectionError("down")
    where = f"job _test_{uuid.uuid4().hex[:8]}"
    with monkeypatch.context() as m:  # undone before the fixture cleans up
        m.setattr(ratelimit, "_client", lambda: Down())
        for _ in range(3):
            alerts.report("INTERNAL.UNEXPECTED", where, None)
        alerts._events.join()
    assert len(sent) == 1


def test_a_job_error_links_to_the_failed_jobs_of_that_kind(sent):
    kind = f"_test_{uuid.uuid4().hex[:8]}"
    alerts.report("INTERNAL.UNEXPECTED", f"job {kind}", None)
    alerts._events.join()
    hit()
    assert f"\n{config.CONSOLE_URL}/admin/jobs?group=failed&kind={kind}\n" in sent[0][2]
    assert "/admin/jobs" not in sent[1][2]  # an API route has no job list
