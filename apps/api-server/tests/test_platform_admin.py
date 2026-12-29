"""Operator console API (ADR-0017): allowlist gating, cross-workspace aggregates through the 0038 functions as
udcp_app, and suspend/resume. Real Postgres and Valkey (tests/idp.py sessions)."""
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import idp
from conftest import new_job
from test_members import h, join, workspace
from udcp import config, platform_admin, session
from udcp.db import engine, tenant_session
from udcp.main import app

pytestmark = pytest.mark.skipif(not idp.reachable(), reason="SKIPPED: Valkey not reachable (make up)")
client = TestClient(app, raise_server_exceptions=False)
ADMIN_GETS = ["/api/v1/admin/overview", "/api/v1/admin/members", "/api/v1/admin/workspaces", "/api/v1/admin/usage",
              "/api/v1/admin/usage?format=csv", "/api/v1/admin/jobs", "/api/v1/admin/mail", "/api/v1/admin/audit",
              "/api/v1/admin/operator-log", "/api/v1/admin/system", "/api/v1/admin/signup"]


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
        return [tuple(r) for r in c.execute(text("select action, target_id from platform.admin_actions_list(200, 0) "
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
    assert ("member.viewed", member.id) in _ops(op) and ("workspace.viewed", ta) in _ops(op)

    u = client.get("/api/v1/admin/usage?sort=bytes&size=200", headers=h(op)).json()
    assert {x["id"]: x for x in u["items"]}[tb]["bytes"] == 1234 and u["month"] == u["month"][:7]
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
    kv, calls = platform_admin._kv(), []
    monkeypatch.delenv("NEON_API_KEY", raising=False)
    off = platform_admin._neon()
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
        got = {u["counter"]: u["used"] for u in platform_admin._neon()["usage"]}
        assert got["neon_compute_seconds"] == 7200 and got["neon_transfer_bytes"] == 5 and got["neon_storage_bytes"] > 0
        platform_admin._neon()
        assert len(calls) == 1  # the second read came from the cache
        kv.delete("udcp:neon:usage")
        reply["code"] = 401
        bad = platform_admin._neon()
        assert bad["status"] == "error" and [u["counter"] for u in bad["usage"]] == ["neon_storage_bytes"]
    finally:
        kv.delete("udcp:neon:usage")
