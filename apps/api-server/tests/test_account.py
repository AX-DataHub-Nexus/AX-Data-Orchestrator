"""Feature-gap MUST items (2026-12-29): terms consent (M1), my data and workspace export (M2), mail preferences and the
optional-mail cap (M3), the DB sign-up allowlist and waitlist (M4), `admin today` (M8), audit paging (M9).
Real Postgres, Valkey and Mailpit; no mocks."""
import json
import time
import uuid

import pytest
from sqlalchemy import create_engine, text

import idp
from test_members import client, h, workspace
from test_notify import drain, inbox
from udcp import admin, notify, tenants, worker
from udcp.audit import record
from udcp.config import LEGAL_VERSION, db_url
from udcp.db import engine, tenant_session
from udcp.provisioning import system_engine

pytestmark = pytest.mark.skipif(not idp.reachable(), reason="SKIPPED: Valkey not reachable (make up)")
SLUG = lambda: "zz_test_" + uuid.uuid4().hex[:12]  # noqa: E731
OK = {"version": LEGAL_VERSION, "terms": True, "privacy": True, "age14": True}


@pytest.fixture
def people():
    made = []

    def make(**kw):
        u = idp.User(**kw)
        made.append(u)
        return u
    yield make
    for u in made:
        u.delete()


def test_no_workspace_before_consent_and_records_are_append_only(people):
    u = people(consented=False)
    assert client.get("/api/v1/me", headers=h(u)).json()["consent_required"] is True
    r = client.post("/api/v1/tenants", headers=h(u), json={"slug": SLUG(), "name": "x"})
    assert r.status_code == 403 and r.json()["error_code"] == "AUTH.CONSENT_REQUIRED"
    assert client.post("/api/v1/me/consents", headers=h(u), json=OK | {"age14": False}).status_code == 422
    r = client.post("/api/v1/me/consents", headers=h(u), json=OK | {"version": "1999-01-01"})
    assert r.status_code == 422 and r.json()["error_code"] == "VAL.INVALID_INPUT"  # a stale screen
    r = client.post("/api/v1/me/consents", headers=h(u), json=OK)
    assert r.status_code == 201 and r.json()["required"] is False
    assert {x["doc"] for x in r.json()["records"]} == {"terms", "privacy", "age14"}
    assert client.post("/api/v1/tenants", headers=h(u), json={"slug": SLUG(), "name": "x"}).status_code == 201
    for sql in ("update platform.consents set version = 'x'", "delete from platform.consents",
                "insert into platform.consents (user_sub, doc, version) values ('x', 'terms', 'x')"):
        with pytest.raises(Exception, match="permission denied"), engine.begin() as c:  # the API role
            c.execute(text(sql))


def test_newer_terms_do_not_send_a_member_back_to_sign_up(people, monkeypatch):
    u = people()  # accepted LEGAL_VERSION
    assert client.get("/api/v1/me", headers=h(u)).json()["legal_updated"] is False
    monkeypatch.setattr(tenants, "LEGAL_VERSION", "2099-01-01")
    me = client.get("/api/v1/me", headers=h(u)).json()
    assert (me["consent_required"], me["legal_updated"], me["legal_version"]) == (False, True, "2099-01-01")
    assert client.post("/api/v1/tenants", headers=h(u), json={"slug": SLUG(), "name": "x"}).status_code == 201
    assert client.post("/api/v1/me/consents", headers=h(u), json=OK | {"version": "2099-01-01"}).status_code == 201
    assert client.get("/api/v1/me", headers=h(u)).json()["legal_updated"] is False
    new = people(consented=False)  # never signed up: still asked, and not told that something changed
    me = client.get("/api/v1/me", headers=h(new)).json()
    assert (me["consent_required"], me["legal_updated"]) == (True, False)


def test_db_allowlist_and_waitlist(people, monkeypatch):
    monkeypatch.setenv("UDCP_SIGNUP", "invite")
    monkeypatch.setenv("UDCP_SIGNUP_ALLOW", "")
    u = people()
    for _ in range(2):  # a retry does not add a second row
        r = client.post("/api/v1/tenants", headers=h(u), json={"slug": SLUG(), "name": "x"})
        assert r.status_code == 403 and r.json()["error_code"] == "TENANT.SIGNUP_CLOSED"
    assert [w["email"] for w in admin.waitlist()].count(u.email) == 1
    try:
        assert u.email in admin.allow("add", u.email.upper(), "zz_test")
        assert client.post("/api/v1/tenants", headers=h(u), json={"slug": SLUG(), "name": "x"}).status_code == 201
        admin.allow("add", "@zz-test-domain.example", "zz_test")
        from udcp.tenants import signup_allowed
        assert signup_allowed("a@zz-test-domain.example", "zz-test-domain.example")
        assert not signup_allowed("a@zz-test-domain.example")  # a domain entry still needs the hd claim
    finally:
        admin.allow("remove", u.email, "zz_test")
        assert "zz-test-domain.example" not in admin.allow("remove", "zz-test-domain.example", "zz_test")
    assert client.post("/api/v1/tenants", headers=h(u), json={"slug": SLUG(), "name": "x"}).status_code == 403
    old = f"zz-old-{uuid.uuid4().hex[:8]}@example.com"
    owner = create_engine(db_url("migrator"))  # only the owner can backdate a row
    with owner.begin() as c:
        c.execute(text("insert into platform.waitlist (email, created_at) values (:e, now() - interval '91 days')"), {"e": old})
    owner.dispose()
    worker._prune("waitlist", "created_at < now() - interval '90 days'")  # the worker PRUNE entry (see worker.py)
    left = {w["email"] for w in admin.waitlist()}
    assert old not in left and u.email in left


def test_job_failure_mail_respects_opt_out_and_the_daily_cap(tenant, monkeypatch):
    on, off = (f"zz-{k}-{uuid.uuid4().hex[:8]}@example.com" for k in ("on", "off"))
    with system_engine().begin() as s:
        for addr in (on, off):
            s.execute(text("insert into platform.memberships (tenant_id, user_sub, email, role) values (:t, :u, :e, 'admin')"),
                      {"t": tenant, "u": addr, "e": addr})
    with tenant_session(tenant) as s:
        s.execute(text("insert into platform.notify_prefs (tenant_id, user_sub, job_failures) values (:t, :u, false)"),
                  {"t": tenant, "u": off})
        assert notify._managers(s, tenant)[1] == sorted([on, off])  # essential mail (key expiry) still reaches both
        assert notify._managers(s, tenant, optional=True)[1] == [on]
    inbox(on)  # skips early without Mailpit
    monkeypatch.setattr(notify, "OPTIONAL_MAIL_PER_DAY", 1)

    def bad(_):
        raise ValueError("boom")
    monkeypatch.setattr(worker, "HANDLERS", {"dataset.ingest": bad})
    for _ in range(2):  # two datasets fail: the second mail is over the cap
        with system_engine().begin() as s:
            s.execute(text("insert into platform.jobs (tenant_id, kind, max_attempts, payload) "
                           "values (:t, 'dataset.ingest', 1, cast(:p as jsonb))"),
                      {"t": tenant, "p": json.dumps({"dataset_id": str(uuid.uuid4())})})
        assert worker.run(worker.claim()) == "FAILED"
        drain()
    time.sleep(0.5)
    assert len(inbox(on)) == 1 and inbox(off) == []
    with system_engine().begin() as s:  # leaving the workspace takes the preference with it (FK cascade)
        s.execute(text("delete from platform.memberships where tenant_id = :t and user_sub = :u"), {"t": tenant, "u": off})
        assert s.execute(text("select count(*) from platform.notify_prefs where tenant_id = :t"), {"t": tenant}).scalar() == 0


def test_mail_preferences_api(people):
    u = people()
    tid = workspace(u)
    assert client.get("/api/v1/me/notifications", headers=h(u, tid)).json() == {"job_failures": True}
    assert client.put("/api/v1/me/notifications", headers=h(u, tid), json={"job_failures": False}).status_code == 200
    assert client.get("/api/v1/me/notifications", headers=h(u, tid)).json() == {"job_failures": False}
    assert client.put("/api/v1/me/notifications", headers=h(u, tid), json={"job_failures": True}).json()["job_failures"]


def test_my_data_and_workspace_export(people):
    owner, viewer, other = people(), people(), people()
    tid, elsewhere = workspace(owner), workspace(other)
    with system_engine().begin() as s:
        s.execute(text("insert into platform.memberships (tenant_id, user_sub, email, role) values (:t, :u, :e, 'viewer')"),
                  {"t": tid, "u": viewer.id, "e": viewer.email})
    secret = "zz-secret-" + uuid.uuid4().hex
    r = client.post("/api/v1/connections", headers=h(owner, tid), json={
        "preset": "custom_rest", "name": "c-" + uuid.uuid4().hex[:6], "auth_type": "bearer",
        "config": {"endpoint": "http://127.0.0.1:9", "test_path": "/"}, "secret": {"value": secret}})
    assert r.status_code == 201, r.text

    r = client.get("/api/v1/me/export", headers=h(owner))
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    mine = r.json()
    assert mine["profile"]["sub"] == owner.id and {c["doc"] for c in mine["consents"]} == {"terms", "privacy", "age14"}
    assert any(e["action"] == "tenant.created" for e in mine["audit_events"])
    assert {str(m["tenant_id"]) for m in mine["memberships"]} == {tid} and elsewhere not in r.text

    assert client.get("/api/v1/tenants/current/export", headers=h(viewer, tid)).status_code == 403
    r = client.get("/api/v1/tenants/current/export", headers=h(owner, tid))
    assert r.status_code == 200, r.text
    ws = r.json()
    assert ws["workspace"]["id"] == tid and len(ws["connections"]) == 1 and ws["datasets"] == []
    assert secret not in r.text and "ciphertext" not in r.text and "dek" not in r.text.lower()
    assert any(e["action"] == "data.exported" for e in
               client.get("/api/v1/audit-events", headers=h(owner, tid)).json()["events"])
    for _ in range(2):
        assert client.get("/api/v1/me/export", headers=h(owner)).status_code == 200
    r = client.get("/api/v1/me/export", headers=h(owner))  # the 4th in an hour
    assert r.status_code == 429 and r.json()["error_code"] == "RATE.LIMITED"


def test_audit_log_pages_back_to_the_first_event(people):
    owner = people()
    tid = workspace(owner)
    with tenant_session(tid) as s:
        for i in range(250):
            record(s, uuid.UUID(tid), owner.id, "test.seeded", detail={"i": i})
    seen, cursor = [], None
    while True:
        q = "&before_seq=" + str(cursor) if cursor else ""
        page = client.get(f"/api/v1/audit-events?limit=100&verify=false{q}", headers=h(owner, tid)).json()
        seen += [e["seq"] for e in page["events"]]
        if (cursor := page["next_before_seq"]) is None:
            break
    assert seen == sorted(seen, reverse=True) and len(seen) == len(set(seen)) and min(seen) == 1 and len(seen) >= 251


def test_admin_today_prints_counts_without_addresses(capsys):
    assert admin.main(["today"]) == 0
    out = capsys.readouterr().out
    assert "new workspaces" in out and "failures" in out and "waitlist" in out and "@" not in out
