"""Operator console API (ADR-0017): allowlist gating, cross-workspace aggregates through the 0038 functions as
udcp_app, and suspend/resume. Real Postgres and Valkey (tests/idp.py sessions)."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import idp
from conftest import new_job
from test_members import h, join, workspace
from udcp import config
from udcp.db import engine, tenant_session
from udcp.main import app

pytestmark = pytest.mark.skipif(not idp.reachable(), reason="SKIPPED: Valkey not reachable (make up)")
client = TestClient(app, raise_server_exceptions=False)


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


def test_only_listed_people_see_the_console(people):
    op, make = people
    other = make()
    assert client.get("/api/v1/me", headers=h(op)).json()["platform_admin"] is True
    assert client.get("/api/v1/me", headers=h(other)).json()["platform_admin"] is False
    assert client.get("/api/v1/admin/overview", headers=h(op)).status_code == 200
    r = client.get("/api/v1/admin/overview", headers=h(other))
    assert r.status_code == 404 and r.json()["error_code"] == "VAL.NOT_FOUND"  # not 403: the route does not exist for them
    assert client.get("/api/v1/admin/overview").status_code == 401
    r = client.post("/api/v1/admin/workspaces/00000000-0000-0000-0000-000000000000/state", headers=h(other),
                    json={"state": "SUSPENDED", "reason": "x"})
    assert r.status_code == 404


def test_overview_aggregates_across_workspaces(people):
    op, make = people
    a, b, member = make(), make(), make()
    ta, tb = workspace(a), workspace(b)
    join(a, ta, member, "viewer")
    with tenant_session(tb) as s:  # 1234 bytes stored in b only
        did = s.execute(text("""insert into platform.datasets (tenant_id, name, source, created_by)
            values (:t, 'd', '{"upload": {}}', 'x') returning id"""), {"t": tb}).scalar_one()
        s.execute(text("insert into platform.dataset_versions (tenant_id, dataset_id, raw_key, data_key, row_count, bytes) "
                       "values (:t, :d, 'r', 'd', 1, 1234)"), {"t": tb, "d": did})
    new_job(ta, state="FAILED")
    body = client.get("/api/v1/admin/overview", headers=h(op)).json()
    ws = {w["id"]: w for w in body["workspaces"]}
    assert (ws[ta]["members"], ws[ta]["bytes"], ws[ta]["owner_email"]) == (2, 0, a.email)
    assert (ws[tb]["members"], ws[tb]["bytes"], ws[tb]["owner_email"]) == (1, 1234, b.email)
    signed = {s["user_sub"]: s for s in body["signups_7d"]}
    assert signed[a.id]["workspaces"] == 1 and signed[a.id]["email"] == a.email
    assert signed[member.id]["workspaces"] == 0
    assert any(j["kind"] == "test" and j["state"] == "FAILED" for j in body["jobs_24h"]) and body["failures_24h"] >= 1
    assert {u["counter"] for u in body["free_tier"]["usage"]} >= {"egress_bytes", "r2_storage_bytes"}
    assert body["mail"]["cap"] == 300 and body["mail"]["sent_today"] >= 1  # the invitation above was sent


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
