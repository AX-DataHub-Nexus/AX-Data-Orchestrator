"""Workspace API tokens (0020) against real Postgres and test identities (tests/idp.py)."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import idp
from test_members import h, workspace
from udcp.main import app
from udcp.provisioning import system_engine

client = TestClient(app)
# answer without any sign-in (test_auth.PUBLIC checks those), or check a signature of their own
PUBLIC = {"GET /livez", "GET /health", "GET /status", "GET /auth/login", "GET /auth/callback", "GET /auth/session", "POST /auth/logout",
          "POST /auth/dev-login", "POST /hooks/{cid}", "GET /meta/egress", "GET /meta/limits", "GET /meta/state-machines"}


@pytest.fixture
def team():
    if not idp.reachable():
        pytest.skip("SKIPPED: Valkey not reachable (make up)")
    owner, admin = idp.User(), idp.User()
    tid = workspace(owner)
    with system_engine().begin() as s:
        s.execute(text("insert into platform.memberships (tenant_id, user_sub, email, role) values (:t, :u, :e, 'admin')"),
                  {"t": tid, "u": admin.id, "e": admin.email})
    yield owner, admin, tid
    owner.delete()
    admin.delete()


def bearer(token, tid=None):
    return {"Authorization": f"Bearer {token}"} | ({"X-Tenant-Id": str(tid)} if tid else {})


def test_token_acts_in_its_workspace_only_and_dies_with_revoke_or_its_creator(team):
    owner, admin, tid = team
    r = client.post("/api/v1/api-tokens", headers=h(admin, tid), json={"name": "nightly\njob"})
    assert r.status_code == 422  # control characters never reach a name
    viewer = client.post("/api/v1/api-tokens", headers=h(admin, tid), json={"name": "대시보드", "days": 30}).json()
    editor = client.post("/api/v1/api-tokens", headers=h(owner, tid), json={"name": "적재", "role": "editor"}).json()
    assert viewer["token"].startswith("nx_") and viewer["role"] == "viewer" and viewer["prefix"] == viewer["token"][:10]

    assert client.get("/api/v1/connections", headers=bearer(viewer["token"])).status_code == 200  # no tenant header needed
    other = workspace(owner)
    assert client.get("/api/v1/connections", headers=bearer(viewer["token"], other)).status_code == 403
    assert client.post("/api/v1/briefs", headers=bearer(viewer["token"]), json={"title": "x"}).status_code == 403
    assert client.post("/api/v1/briefs", headers=bearer(editor["token"]), json={"title": "x"}).status_code == 201
    # people-only routes and manager routes refuse tokens
    assert client.get("/api/v1/me", headers=bearer(editor["token"])).status_code == 403
    assert client.post("/api/v1/tenants", headers=bearer(editor["token"]), json={"slug": "zz_test_tok", "name": "x"}).status_code == 403
    assert client.post("/api/v1/api-tokens", headers=bearer(editor["token"]), json={"name": "y"}).status_code == 403
    assert client.get("/api/v1/connections", headers=bearer("nx_" + "A" * 43)).status_code == 401

    with system_engine().connect() as s:
        assert s.execute(text("select count(*) from platform.api_tokens where prefix = :p and token_hash is not null"),
                         {"p": viewer["prefix"]}).scalar() == 1
        assert s.execute(text("select count(*) from audit.audit_events where tenant_id = :t and actor_sub = :a"),
                         {"t": tid, "a": f"token:{editor['id']}"}).scalar() >= 1  # the brief it made is audited as the token
    listed = client.get("/api/v1/api-tokens", headers=h(owner, tid)).json()
    assert {t["name"] for t in listed} == {"대시보드", "적재"} and all("token" not in t and "token_hash" not in t for t in listed)

    assert client.delete(f"/api/v1/api-tokens/{editor['id']}", headers=h(owner, tid)).status_code == 204
    assert client.get("/api/v1/connections", headers=bearer(editor["token"])).status_code == 401
    assert client.delete(f"/api/v1/members/{admin.id}", headers=h(owner, tid)).status_code == 204
    assert client.get("/api/v1/connections", headers=bearer(viewer["token"])).status_code == 401  # its creator left


def test_each_token_has_its_own_request_rate(team, monkeypatch):
    from udcp import auth
    owner, _, tid = team
    a = client.post("/api/v1/api-tokens", headers=h(owner, tid), json={"name": "a"}).json()["token"]
    b = client.post("/api/v1/api-tokens", headers=h(owner, tid), json={"name": "b"}).json()["token"]
    monkeypatch.setattr(auth, "TOKEN_RATE", 2)
    assert [client.get("/api/v1/connections", headers=bearer(a)).status_code for _ in range(3)] == [200, 200, 429]
    assert client.get("/api/v1/connections", headers=bearer(b)).status_code == 200  # another token is not held back
    assert client.get("/api/v1/connections", headers=h(owner, tid)).status_code == 200  # nor the people


def test_a_scoped_token_reaches_only_its_areas(team):
    owner, _, tid = team
    t = client.post("/api/v1/api-tokens", headers=h(owner, tid), json={"name": "s", "scopes": ["datasets"]}).json()
    assert t["scopes"] == ["datasets"]
    assert client.get("/api/v1/datasets", headers=bearer(t["token"])).status_code == 200
    assert client.get("/api/v1/connections", headers=bearer(t["token"])).status_code == 403
    assert client.post("/api/v1/api-tokens", headers=h(owner, tid), json={"name": "x", "scopes": ["billing"]}).status_code == 422


def test_tokens_cannot_reach_data_through_the_assistant_or_a_pipeline_outside_their_scopes(team):
    owner, _, tid = team
    assert client.post("/api/v1/api-tokens", headers=h(owner, tid), json={"name": "a", "scopes": ["assistant"]}).status_code == 422
    ai = client.post("/api/v1/api-tokens", headers=h(owner, tid), json={"name": "a"}).json()
    r = client.post("/api/v1/assistant/messages", headers=bearer(ai["token"]), json={"message": "데이터셋 보여 줘"})
    assert r.status_code == 403 and r.json()["error_code"] == "PERM.DENIED"  # the assistant is for people only
    assert client.get("/api/v1/assistant/conversations", headers=bearer(ai["token"])).status_code == 403
    pl = client.post("/api/v1/api-tokens", headers=h(owner, tid), json={"name": "p", "scopes": ["pipelines"]}).json()
    graph = {"nodes": [{"id": "s", "type": "source.dataset", "config": {"dataset_id": "00000000-0000-0000-0000-000000000000"}},
                       {"id": "o", "type": "output"}], "edges": [{"source": "s", "target": "o"}]}
    r = client.post("/api/v1/pipelines/run", headers=bearer(pl["token"]), json={"graph": graph})
    assert r.status_code == 403 and r.json()["error_code"] == "PERM.DENIED"  # no 'datasets' scope: no dataset source
    both = client.post("/api/v1/api-tokens", headers=h(owner, tid), json={"name": "b", "scopes": ["pipelines", "datasets"]}).json()
    r = client.post("/api/v1/pipelines/run", headers=bearer(both["token"]), json={"graph": graph})
    assert r.status_code == 200 and r.json()["nodes"]["s"]["code"] == "VAL.NOT_FOUND"  # allowed; the dataset is just missing


def test_a_route_is_closed_to_tokens_until_it_is_listed(team, monkeypatch):
    """G-1: every route of the API, with the strongest token there is. A new route fails here only if it lets tokens in."""
    from udcp import auth
    owner, _, tid = team
    t = client.post("/api/v1/api-tokens", headers=h(owner, tid), json={"name": "all", "role": "editor"}).json()["token"]
    monkeypatch.setattr(auth, "TOKEN_RATE", 10_000)
    known, reached = set(), set()
    for path, ops in app.openapi()["paths"].items():
        if not path.startswith("/api/v1/") or path.startswith("/api/v1/_test/"):
            continue
        for method in ops:
            route = f"{method.upper()} {path.removeprefix('/api/v1')}"
            known.add(route)
            if route in PUBLIC:
                continue
            r = client.request(method.upper(), path.replace("{fmt}", "csv").replace("{", "").replace("}", ""), headers=bearer(t))
            if r.status_code not in (401, 403):
                reached.add(route)
    assert reached == auth.TOKEN_ROUTES and auth.TOKEN_ROUTES <= known
