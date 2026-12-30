"""Operator console API (ADR-0017): allowlist gating, cross-workspace aggregates through the 0038 functions as
udcp_app, and suspend/resume. Real Postgres and Valkey (tests/idp.py sessions)."""
import json
import time
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError

import idp
from conftest import new_job
from test_members import h, join, workspace
from udcp import config, freechain, mail, platform_admin, session
from udcp.db import engine, tenant_session
from udcp.main import app

pytestmark = pytest.mark.skipif(not idp.reachable(), reason="SKIPPED: Valkey not reachable (make up)")
client = TestClient(app, raise_server_exceptions=False)
ADMIN_GETS = ["/api/v1/admin/overview", "/api/v1/admin/members", "/api/v1/admin/workspaces", "/api/v1/admin/usage",
              "/api/v1/admin/usage?format=csv", "/api/v1/admin/jobs", "/api/v1/admin/mail", "/api/v1/admin/audit",
              "/api/v1/admin/operator-log", "/api/v1/admin/system", "/api/v1/admin/signup"]


@pytest.fixture(autouse=True)
def _until_merged(monkeypatch):
    """freechain.status() and mail.LAST_FAILURE come from the ops branch: stand-ins only where they do not exist yet."""
    if not hasattr(freechain, "status"):
        monkeypatch.setattr(freechain, "status", lambda: [{"id": "groq", "configured": False, "resting_s": 0, "last_error": None}], raising=False)
    if not hasattr(mail, "LAST_FAILURE"):
        monkeypatch.setattr(mail, "LAST_FAILURE", "udcp:mail:last_failure", raising=False)


@pytest.fixture
def people(monkeypatch):
    made = []

    def make():
        made.append(idp.User())
        return made[-1]
    op = make()
    monkeypatch.setattr(config, "PLATFORM_ADMINS", frozenset({op.email}))
    yield op, make
    for u in made:
        u.delete()


def test_only_listed_people_see_the_console(people, monkeypatch):
    op, make = people
    other = make()
    unverified = idp.User(verified=False)
    monkeypatch.setattr(config, "PLATFORM_ADMINS", frozenset({op.email, unverified.email}))
    monkeypatch.setattr(config, "PLATFORM_ADMINS_ALLOW_MANY", True)
    assert client.get("/api/v1/admin/overview", headers=h(unverified)).status_code == 404  # listed, email not verified
    unverified.delete()
    monkeypatch.setattr(config, "PLATFORM_ADMINS_ALLOW_MANY", False)  # two addresses without the opt-in: nobody
    assert client.get("/api/v1/admin/overview", headers=h(op)).status_code == 404
    monkeypatch.setattr(config, "PLATFORM_ADMINS", frozenset({op.email}))
    assert client.get("/api/v1/me", headers=h(op)).json()["platform_admin"] is True
    assert client.get("/api/v1/me", headers=h(other)).json()["platform_admin"] is False
    for path in ADMIN_GETS:
        assert client.get(path, headers=h(op)).status_code == 200, path
        r = client.get(path, headers=h(other))
        assert r.status_code == 404 and r.json()["error_code"] == "VAL.NOT_FOUND", path  # not 403: no such route for them
        assert client.get(path).status_code == 401, path
    r = client.post("/api/v1/admin/workspaces/00000000-0000-0000-0000-000000000000/state", headers=h(other),
                    json={"state": "SUSPENDED", "reason": "x"})
    assert r.status_code == 404


def _bytes(tid, n):
    with tenant_session(tid) as s:
        did = s.execute(text("""insert into platform.datasets (tenant_id, name, source, created_by)
            values (:t, 'd', '{"upload": {}}', 'x') returning id"""), {"t": tid}).scalar_one()
        s.execute(text("insert into platform.dataset_versions (tenant_id, dataset_id, raw_key, data_key, row_count, bytes) "
                       "values (:t, :d, 'r', 'd', 1, :n)"), {"t": tid, "d": did, "n": n})


def _ops(op):
    with engine.connect() as c:
        return [tuple(r) for r in c.execute(text("select action, target_id from platform.admin_actions_list(200, 0, false) "
                                                 "where operator_sub = :o"), {"o": op.id})]


def test_overview_and_lists_aggregate_across_workspaces(people):
    op, make = people
    a, b, member = make(), make(), make()
    ta, tb = workspace(a), workspace(b)
    join(a, ta, member, "viewer")
    _bytes(tb, 1234)
    new_job(ta, state="FAILED")
    body = client.get("/api/v1/admin/overview", headers=h(op)).json()
    assert body["kpis"]["members"] >= 3 and body["kpis"]["new_7d"] >= 3 and body["kpis"]["failed_24h"] >= 1
    assert len(body["signups_daily"]) == 30 and body["signups_daily"][-1]["n"] >= 3
    assert any(j["kind"] == "test" and j["state"] == "FAILED" for j in body["jobs_24h"])
    assert {u["counter"] for u in body["free_tier"]["usage"]} >= {"egress_bytes", "r2_storage_bytes"}
    assert body["mail"]["cap"] == 300 and body["mail"]["sent_today"] >= 1  # the invitation above was sent

    ws = client.get("/api/v1/admin/workspaces?q=zz_test_&size=200", headers=h(op)).json()
    rows = {w["id"]: w for w in ws["items"]}
    assert (rows[ta]["members"], rows[ta]["bytes"], rows[ta]["owner_email"]) == (2, 0, a.email)
    assert (rows[tb]["members"], rows[tb]["bytes"], rows[tb]["owner_email"]) == (1, 1234, b.email)
    one = client.get("/api/v1/admin/workspaces?q=zz_test_&size=1&page=2&sort=bytes", headers=h(op)).json()
    assert len(one["items"]) == 1 and one["total"] == ws["total"] >= 2 and one["page"] == 2
    top = client.get("/api/v1/admin/workspaces?q=zz_test_&size=1&sort=bytes&desc=true", headers=h(op)).json()["items"][0]
    assert top["bytes"] >= 1234

    m = client.get(f"/api/v1/admin/members?q={member.email}", headers=h(op)).json()
    assert m["total"] == 1 and m["items"][0]["user_sub"] == member.id and m["items"][0]["workspaces"] == 1
    assert client.get("/api/v1/admin/members?q=%25", headers=h(op)).json()["total"] == 0  # LIKE wildcards are literal
    page1 = client.get("/api/v1/admin/members?size=2&sort=email&desc=false", headers=h(op)).json()
    page2 = client.get("/api/v1/admin/members?size=2&page=2&sort=email&desc=false", headers=h(op)).json()
    assert page1["total"] >= 3 and not {x["user_sub"] for x in page1["items"]} & {x["user_sub"] for x in page2["items"]}

    d = client.get(f"/api/v1/admin/workspaces/{ta}", headers=h(op)).json()
    assert d["workspace"]["members"] == 2 and {x["user_sub"] for x in d["members"]} == {a.id, member.id}
    assert d["jobs"][0]["state"] == "FAILED"
    md = client.get(f"/api/v1/admin/members/{member.id}", headers=h(op)).json()
    assert [w["tenant_id"] for w in md["workspaces"]] == [ta] and md["workspaces"][0]["role"] == "viewer"
    assert {c["doc"] for c in md["consents"]} == {"terms", "privacy", "age14"}
    assert md["audit"] and {e["tenant_id"] for e in md["audit"]} == {ta}  # what the member did, in their workspace
    assert md["sessions"]["count"] >= 1
    assert client.get("/api/v1/admin/members/google:nobody", headers=h(op)).status_code == 404
    assert md["block"] is None and md["sign_in"] == "ok" and md["sole_owner_of"] == []
    assert client.get(f"/api/v1/admin/members/{a.id}", headers=h(op)).json()["sole_owner_of"] == [{"id": ta, "slug": d["workspace"]["slug"]}]
    assert ("member.viewed", member.id) in _ops(op) and ("workspace.viewed", ta) in _ops(op)

    u = client.get("/api/v1/admin/usage?sort=bytes&size=200", headers=h(op)).json()
    assert {x["id"]: x for x in u["items"]}[tb]["bytes"] == 1234 and u["month"] == u["month"][:7] and "free_tier" not in u
    csv = client.get("/api/v1/admin/usage?format=csv", headers=h(op))
    assert csv.headers["content-type"].startswith("text/csv") and csv.text.lstrip("\ufeff").startswith("slug,state,bytes")
    assert ("usage.exported", u["month"]) in _ops(op)

    j = client.get(f"/api/v1/admin/jobs?group=failed&tenant={ta}", headers=h(op)).json()
    assert j["total"] == 1 and j["items"][0]["slug"].startswith("zz_test_")
    assert client.get(f"/api/v1/admin/jobs?group=failed&tenant={tb}", headers=h(op)).json()["total"] == 0
    au = client.get(f"/api/v1/admin/audit?tenant={tb}", headers=h(op)).json()
    assert au["total"] >= 1 and {e["tenant_id"] for e in au["items"]} == {tb}
    assert client.get(f"/api/v1/admin/audit?actor={member.id}", headers=h(op)).json()["total"] >= 1
    sysinfo = client.get("/api/v1/admin/system", headers=h(op)).json()
    assert set(sysinfo["backups"]) == {"backup", "restore_check"} and sysinfo["signup_mode"] in ("open", "invite")
    assert {"id", "configured", "resting_s", "last_error"} == set(sysinfo["ai"][0])
    sizes = [t["bytes"] for t in sysinfo["db_tables"]]
    assert len(sizes) == 10 and sizes == sorted(sizes, reverse=True) and "." in sysinfo["db_tables"][0]["name"]
    assert sysinfo["migration_head"] == sysinfo["migration_latest"] and "components" in sysinfo["status"]
    assert client.get("/api/v1/admin/signup", headers=h(op)).json()["mode"] in ("open", "invite")
    mail = client.get("/api/v1/admin/mail", headers=h(op)).json()
    assert len(mail["days"]) == 14 and mail["today_by_kind"].get("invitation", 0) >= 1
    assert all(set(r) == {"at", "kind", "n"} for r in mail["recent"])  # never addresses or bodies


def test_cancel_a_waiting_job_and_revoke_sessions(people, monkeypatch):
    op, make = people
    owner = make()
    tid = workspace(owner)
    queued, failed = new_job(tid), new_job(tid, state="FAILED")
    assert client.get(f"/api/v1/admin/jobs/{queued}", headers=h(op)).json()["cancellable"] is True
    r = client.post(f"/api/v1/admin/jobs/{failed}/cancel", headers=h(op), json={"reason": "x"})
    assert r.json()["error_code"] == "STATE.INVALID_TRANSITION"  # FAILED is terminal: no retry or cancel
    assert client.post(f"/api/v1/admin/jobs/{queued}/cancel", headers=h(op), json={"reason": "멈춤"}).json() == {"state": "CANCELLED"}
    hist = client.get(f"/api/v1/admin/jobs/{queued}", headers=h(op)).json()["history"]
    assert hist[0]["to_state"] == "CANCELLED" and hist[0]["actor_id"] == f"operator:{op.id}"
    with tenant_session(tid) as s:
        assert s.execute(text("select count(*) from audit.audit_events where action = 'job.cancelled'")).scalar() == 1

    assert client.get("/api/v1/me", headers=h(owner)).status_code == 200
    sid = owner._sid
    r = client.post(f"/api/v1/admin/members/{owner.id}/revoke-sessions", headers=h(op), json={"reason": "도용 의심"})
    assert r.status_code == 200 and r.json()["revoked"] >= 1
    assert client.get("/api/v1/me", headers={"Cookie": f"{session.SID_COOKIE}={sid}"}).status_code == 401
    assert client.post(f"/api/v1/admin/members/{op.id}/revoke-sessions", headers=h(op), json={"reason": "x"}).status_code == 422
    assert "member.listed" not in [a for a, _ in _ops(op)]
    client.get("/api/v1/admin/members", headers=h(op))
    assert ("member.listed", None) in _ops(op)  # a bulk read of emails is recorded too
    before, live = _ops(op), make()
    live.token()
    monkeypatch.setattr(platform_admin, "audit_in", lambda *a: (_ for _ in ()).throw(RuntimeError("trail down")))
    r = client.post(f"/api/v1/admin/members/{live.id}/revoke-sessions", headers=h(op), json={"reason": "x"})
    assert r.status_code == 500 and client.get("/api/v1/me", headers=h(live)).status_code == 200  # nothing unrecorded
    monkeypatch.undo()
    assert _ops(op) == before
    assert ("job.cancelled", str(queued)) in _ops(op) and ("member.sessions_revoked", owner.id) in _ops(op)


def test_non_admin_routes_still_see_one_workspace_only(people):
    _, make = people
    a, b = make(), make()
    ta, tb = workspace(a), workspace(b)
    me = client.get("/api/v1/me", headers=h(a)).json()
    assert [m["tenant_id"] for m in me["memberships"]] == [ta]
    assert client.get("/api/v1/tenants/current", headers=h(a, tb)).json()["error_code"] == "PERM.DENIED"
    with pytest.raises(DBAPIError, match="tenant context missing"), engine.connect() as c:
        c.execute(text("select count(*) from platform.jobs"))  # udcp_app outside a tenant: tables closed, only 0038 opens


def test_suspend_and_resume_from_the_console(people):
    op, make = people
    owner = make()
    tid = workspace(owner)
    url = f"/api/v1/admin/workspaces/{tid}/state"
    assert client.post(url, headers=h(op), json={"state": "SUSPENDED", "reason": ""}).status_code == 422
    assert client.post(url, headers=h(op), json={"state": "SUSPENDED", "reason": "스팸"}).json() == {"state": "SUSPENDED"}
    assert client.get("/api/v1/audit-events", headers=h(owner, tid)).json()["error_code"] == "TENANT.SUSPENDED"
    assert client.post(url, headers=h(op), json={"state": "ACTIVE", "reason": "소명"}).json() == {"state": "ACTIVE"}
    with tenant_session(tid) as s:
        acts = s.execute(text("select action, actor_sub from audit.audit_events where action in ('tenant.suspended', 'tenant.resumed') "
                              "order by seq")).all()
    assert [tuple(x) for x in acts] == [("tenant.suspended", f"operator:{op.id}"), ("tenant.resumed", f"operator:{op.id}")]
    assert ("workspace.suspended", tid) in _ops(op) and ("workspace.resumed", tid) in _ops(op)


def test_neon_usage_is_cached_and_never_faked(monkeypatch):
    kv, calls, _neon = platform_admin._kv(), [], lambda: platform_admin._neon(1234)
    monkeypatch.delenv("NEON_API_KEY", raising=False)
    off = _neon()
    assert off["status"] == "off" and [u["counter"] for u in off["usage"]] == ["neon_storage_bytes"]  # no key: size only
    monkeypatch.setenv("NEON_API_KEY", "test-key")
    monkeypatch.setenv("NEON_PROJECT_ID", "p1")
    reply = {"code": 200}

    def get(url, **kw):
        calls.append(url)
        assert kw["headers"]["Authorization"] == "Bearer test-key"
        return httpx.Response(reply["code"], request=httpx.Request("GET", url),
                              json={"project": {"compute_time_seconds": 7200, "data_transfer_bytes": 5, "synthetic_storage_size": 0}})
    monkeypatch.setattr(httpx, "get", get)
    kv.delete("udcp:neon:usage")
    try:
        got = {u["counter"]: u["used"] for u in _neon()["usage"]}
        assert got["neon_compute_seconds"] == 7200 and got["neon_transfer_bytes"] == 5 and got["neon_storage_bytes"] > 0
        _neon()
        assert len(calls) == 1  # the second read came from the cache
        kv.delete("udcp:neon:usage")
        reply["code"] = 401
        bad = _neon()
        assert bad["status"] == "error" and [u["counter"] for u in bad["usage"]] == ["neon_storage_bytes"]
    finally:
        kv.delete("udcp:neon:usage")


def _broken_trail(monkeypatch):
    monkeypatch.setattr(platform_admin, "audit_in", lambda *a: (_ for _ in ()).throw(RuntimeError("trail down")))


def test_an_unrecorded_suspend_or_cancel_does_not_happen(people, monkeypatch):
    op, make = people
    tid = workspace(make())
    jid, url = new_job(tid), f"/api/v1/admin/workspaces/{tid}/state"
    with monkeypatch.context() as m:
        _broken_trail(m)
        assert client.post(url, headers=h(op), json={"state": "SUSPENDED", "reason": "x"}).status_code == 500
        assert client.post(f"/api/v1/admin/jobs/{jid}/cancel", headers=h(op), json={"reason": "x"}).status_code == 500
        assert client.get("/api/v1/admin/members", headers=h(op)).status_code == 500  # no unrecorded read either
    with tenant_session(tid) as s:
        assert s.execute(text("select state from platform.tenants")).scalar_one() == "ACTIVE"
        assert s.execute(text("select state from platform.jobs where id = :j"), {"j": jid}).scalar_one() == "QUEUED"
        assert s.execute(text("select count(*) from audit.audit_events where action in ('tenant.suspended', 'job.cancelled')")).scalar_one() == 0
    assert client.post(url, headers=h(op), json={"state": "ACTIVE", "reason": "x"}).json() == {"state": "ACTIVE"}
    assert _ops(op) == []  # already ACTIVE: nothing changed, so no trail row


def test_trail_lists_record_filters_not_the_search_text(people):
    op, _ = people
    client.get("/api/v1/admin/members?q=secret-name&since=2026-12-01&page=2", headers=h(op))
    client.get("/api/v1/admin/workspaces?state=ACTIVE", headers=h(op))
    acts = client.get("/api/v1/admin/operator-log?size=200", headers=h(op)).json()
    assert not [r for r in acts["items"] if r["action"].endswith((".listed", ".viewed"))]
    every = client.get("/api/v1/admin/operator-log?acts_only=false&size=200", headers=h(op)).json()
    mine = [r for r in every["items"] if r["operator_sub"] == op.id]
    assert mine[0]["detail"]["filters"] == {"state": True} and mine[0]["trace_id"]
    assert mine[1]["detail"] == {"page": 2, "size": 50, "filters": {"q": True, "since": True}}
    assert "secret-name" not in json.dumps(mine)


def test_a_page_past_the_end_and_a_total_that_stopped(people, monkeypatch):
    op, make = people
    tid = workspace(make())
    for _ in range(3):
        new_job(tid)
    url = f"/api/v1/admin/jobs?tenant={tid}"
    past = client.get(url + "&page=9", headers=h(op)).json()
    assert past["items"] == [] and past["total"] == 3 and past["capped"] is False
    monkeypatch.setattr(platform_admin, "TOTAL_CAP", 2)
    r = client.get(url, headers=h(op)).json()
    assert r["total"] == 2 and r["capped"] is True and len(r["items"]) == 3
    # an exact count (window function) is never cut
    assert client.get("/api/v1/admin/members?size=1", headers=h(op)).json()["capped"] is False


def test_jobs_say_the_error_in_korean(people):
    op, make = people
    tid = workspace(make())
    jid = new_job(tid, state="FAILED")
    with tenant_session(tid) as s:
        s.execute(text("""update platform.jobs set result = '{"error_code": "NET.MAIL_FAILED"}' where id = :j"""), {"j": jid})
    from udcp.errors import CATALOG
    want = CATALOG["NET.MAIL_FAILED"]["ko"]
    assert client.get(f"/api/v1/admin/jobs?tenant={tid}", headers=h(op)).json()["items"][0]["error_ko"] == want
    assert client.get(f"/api/v1/admin/jobs/{jid}", headers=h(op)).json()["error_ko"] == want
    assert client.get(f"/api/v1/admin/workspaces/{tid}", headers=h(op)).json()["jobs"][0]["error_ko"] == want
    assert client.get(f"/api/v1/admin/jobs/{new_job(tid)}", headers=h(op)).json()["error_ko"] is None


def _block(sub, email):
    with engine.begin() as c:
        c.execute(text("select platform.account_block(:s, :e, 'operator.manual', null)"), {"s": sub, "e": email})


def _lift(sub):
    with engine.begin() as c:
        c.execute(text("select platform.account_unblock(id, 'test') from platform.account_blocks_list() "
                       "where user_sub = :s and lifted_at is null"), {"s": sub})


def test_member_block_and_sign_in_state(people, monkeypatch):
    op, make = people
    who, other = make(), make()
    workspace(who)
    url = f"/api/v1/admin/members/{who.id}"
    _block(who.id, None)
    try:
        d = client.get(url, headers=h(op)).json()
        assert d["block"]["reason"] == "operator.manual" and d["block"]["by_email"] is None and d["sign_in"] == "blocked"
    finally:
        _lift(who.id)
    _block(other.id, who.email)  # the same address on another account
    try:
        d = client.get(url, headers=h(op)).json()
        assert d["block"]["by_email"] == who.email and d["sign_in"] == "blocked"
        assert any(a["kind"] == "blocks_new" and a["n"] >= 1
                   for a in client.get("/api/v1/admin/overview", headers=h(op)).json()["alerts"])
    finally:
        _lift(other.id)
    session.block(who.id)  # the CLI's block: Valkey only
    try:
        d = client.get(url, headers=h(op)).json()
        assert d["block"] is None and d["sign_in"] == "blocked"
    finally:
        session.unblock(who.id)

    def down(sub):
        raise ConnectionError
    monkeypatch.setattr(session, "_block", down)
    assert platform_admin._sign_in(who.id, False) == "unknown"


def test_a_block_ends_api_tokens(people):
    _, make = people
    who, twin = make(), make()
    tid = workspace(who)

    def token():
        r = client.post("/api/v1/api-tokens", headers=h(who, tid), json={"name": "t", "role": "viewer", "expires_in_days": 1})
        assert r.status_code in (200, 201), r.text
        return r.json()["token"]

    def used(t):
        return client.get("/api/v1/datasets", headers={"Authorization": f"Bearer {t}"}).status_code
    first = token()
    assert used(first) == 200
    _block(twin.id, who.email)  # blocked by address: the token itself stays, the lookup refuses it
    try:
        with tenant_session(tid) as s:
            before = s.execute(text("select last_used_at, revoked_at from platform.api_tokens")).one()
            assert before.revoked_at is None
        assert used(first) == 401
    finally:
        _lift(twin.id)
    assert used(first) == 200
    fresh = token()  # never used: a refused lookup must not stamp it
    _block(twin.id, who.email)
    try:
        assert used(fresh) == 401
        with tenant_session(tid) as s:
            assert s.execute(text("select count(*) from platform.api_tokens where last_used_at is null")).scalar_one() == 1
    finally:
        _lift(twin.id)
    _block(who.id, None)
    _lift(who.id)
    assert used(first) == 401  # revoked with the block, and lifting does not bring it back


def test_ops_mark_is_for_the_backup_role_only():
    with pytest.raises(DBAPIError, match="permission denied"), engine.begin() as c:
        c.execute(text("select platform.ops_mark('backup')"))
    with pytest.raises(DBAPIError, match="permission denied"), engine.connect() as c:
        c.execute(text("select * from platform.admin_tenants()"))
    with engine.connect() as c:
        assert c.execute(text("select has_function_privilege('udcp_backup', 'platform.ops_mark(text)', 'execute')")).scalar()
    owner = create_engine(config.db_url("migrator"))
    with owner.connect() as c:  # rolled back: the real marks stay
        c.execute(text("set role udcp_owner"))
        c.execute(text("select platform.ops_mark('backup'), platform.ops_mark('restore_check')"))
        assert {r.kind: r.at for r in c.execute(text("select kind, at from platform.admin_ops_marks() where at = now()"))}.keys() \
            == {"backup", "restore_check"}
        with pytest.raises(DBAPIError, match="ops_marks_kind_check"):
            c.execute(text("select platform.ops_mark('other')"))
    owner.dispose()


def test_overview_alerts(people, monkeypatch):
    op, _ = people
    from udcp import main
    real, fake = platform_admin._rows, {}
    monkeypatch.setattr(platform_admin, "_rows", lambda c, sql, **kw: [r | (fake if "backup" in r else {}) for r in real(c, sql, **kw)])
    body = {"status": "DEGRADED", "components": {"api": "UP", "cache": "DOWN", "worker": "DOWN"}, "at": "x"}
    monkeypatch.setitem(main._STATUS, "at", time.monotonic())
    monkeypatch.setitem(main._STATUS, "body", body)
    monkeypatch.setattr(main, "_status_now", lambda: pytest.fail("the overview must not probe"))

    def alerts(**row):
        fake.clear()
        fake.update(row)
        r = client.get("/api/v1/admin/overview", headers=h(op)).json()
        assert r["status"] == body
        return {a["kind"]: a for a in r["alerts"]}
    now = datetime.now(timezone.utc)
    a = alerts(backup=now - timedelta(hours=27), head="0001", blocks=2)
    assert a["component_down"]["component"] == "worker" and "valkey_down" not in a
    assert a["migration_mismatch"] == {"kind": "migration_mismatch", "head": "0001", "latest": platform_admin._migration_latest()}
    assert a["backup_stale"]["at"] and a["blocks_new"]["n"] == 2
    a = alerts(backup=now - timedelta(hours=25), blocks=0)
    assert not {"backup_stale", "migration_mismatch", "blocks_new"} & set(a)
    assert "backup_stale" not in alerts(backup=None)
    headers = h(op)
    monkeypatch.setattr(config, "APP_ENV", "production")
    fake.update(backup=None)
    r = client.get("/api/v1/admin/overview", headers=headers)
    assert {"kind": "backup_stale", "at": None} in r.json()["alerts"]


def test_mail_failures_are_shown(people):
    op, _ = people
    kv, key = platform_admin._kv(), f"udcp:mail:failed:{int(time.time() // 86_400)}"
    old = kv.get(mail.LAST_FAILURE)
    kv.incr(key)
    kv.set(mail.LAST_FAILURE, json.dumps({"at": 1.0, "reason": "brevo HTTP 401"}))
    try:
        m = client.get("/api/v1/admin/mail", headers=h(op)).json()
        assert m["failed_today"] >= 1 and m["days"][-1]["failed"] == m["failed_today"]
        assert m["last_failure"] == {"at": 1.0, "reason": "brevo HTTP 401"}
        got = client.get("/api/v1/admin/overview", headers=h(op)).json()["alerts"]
        assert any(a["kind"] == "mail_failed" and a["n"] >= 1 for a in got)
    finally:
        kv.decr(key)
        kv.set(mail.LAST_FAILURE, old) if old else kv.delete(mail.LAST_FAILURE)


def test_days_are_korean_days(people):
    op, _ = people
    assert platform_admin._day(date(2026, 12, 30)) == datetime(2026, 12, 29, 15, tzinfo=timezone.utc)
    last = client.get("/api/v1/admin/overview", headers=h(op)).json()["signups_daily"][-1]
    assert last["day"] == datetime.now(platform_admin.KST).date().isoformat() and last["n"] >= 1


def test_each_read_uses_one_connection(people):
    op, make = people
    tid = workspace(make())
    headers, opened = h(op), []

    def checkout(*a):
        opened.append(1)
    client.get("/api/v1/admin/overview", headers=headers)  # warms the status cache, whose probe has its own connection
    event.listen(engine, "checkout", checkout)
    try:
        for path in ["/api/v1/admin/overview", "/api/v1/admin/members", "/api/v1/admin/audit", "/api/v1/admin/usage",
                     f"/api/v1/admin/workspaces/{tid}", f"/api/v1/admin/members/{op.id}"]:
            opened.clear()
            assert client.get(path, headers=headers).status_code == 200
            assert len(opened) == 1, path
    finally:
        event.remove(engine, "checkout", checkout)


def test_odd_input_is_refused_and_a_missing_job_leaves_no_trail(people):
    op, make = people
    tid = workspace(make())
    for bad in ["members?until=9999-12-31", "members?since=0002-12-01", "audit?until=9999-12-31", "usage?month=0000-01"]:
        r = client.get(f"/api/v1/admin/{bad}", headers=h(op))
        assert r.status_code == 422 and r.json()["error_code"] == "VAL.INVALID_INPUT", bad
    for odd in ["members?q=%00", "workspaces?q=a%00b", "audit?actor=x%00y"]:
        assert client.get(f"/api/v1/admin/{odd}", headers=h(op)).status_code == 200, odd
    assert client.post(f"/api/v1/admin/workspaces/{tid}/state", headers=h(op), json={"state": "SUSPENDED", "reason": "  "}).status_code == 422
    gone = "00000000-0000-0000-0000-000000000000"
    assert client.get(f"/api/v1/admin/jobs/{gone}", headers=h(op)).status_code == 404
    assert ("job.viewed", gone) not in _ops(op)


def test_the_console_marks_the_operator_and_hides_what_members_typed(people):
    from udcp.audit import record
    op, make = people
    owner = make()
    tid = workspace(owner)
    with tenant_session(tid) as s:
        record(s, tid, owner.id, "connection.sql_executed", "connection", "c1", {"sql": "select secret_col from t", "verb": "select"})
        record(s, tid, owner.id, "dataset.created", "dataset", "d1", {"name": "급여표", "upload": "pay.xlsx"})
    r = client.get(f"/api/v1/admin/audit?tenant={tid}", headers=h(op))
    details = {e["action"]: e["detail"] for e in r.json()["items"]}
    assert details["connection.sql_executed"] == {"sql": "(가림)", "verb": "select"}
    assert details["dataset.created"] == {"name": "(가림)", "upload": "(가림)"}
    assert "secret_col" not in r.text and "급여표" not in r.text
    mine = client.get("/api/v1/audit-events", headers=h(owner, tid)).json()["events"]
    assert any(e["detail"].get("name") == "급여표" for e in mine)  # the workspace's own log is untouched
    assert client.get(f"/api/v1/admin/members/{op.id}", headers=h(op)).json()["self"] is True
    assert client.get(f"/api/v1/admin/members/{owner.id}", headers=h(op)).json()["self"] is False
