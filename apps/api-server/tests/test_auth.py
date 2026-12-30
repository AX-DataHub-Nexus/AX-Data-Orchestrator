"""Authentication + workspace flows: real BFF sessions (tests/idp.py), real Valkey and Postgres (no mocks)."""
import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

import idp
from test_members import h, join
from udcp.main import app

pytestmark = pytest.mark.skipif(not idp.reachable(), reason="SKIPPED: Valkey not reachable (make up)")
client = TestClient(app, raise_server_exceptions=False)
PUBLIC = {"/api/v1/health", "/api/v1/livez", "/api/v1/meta/state-machines", "/api/v1/meta/egress", "/api/v1/meta/limits", "/api/v1/auth/login",
          "/api/v1/auth/callback", "/api/v1/auth/session", "/api/v1/auth/logout",
          "/api/v1/auth/dev-login", "/api/v1/status", "/api/v1/hooks/{cid}"}  # status: public page; hooks: HMAC-signed


@pytest.fixture
def user():
    users = []

    def make(verified=True):
        u = idp.User(verified)
        users.append(u)
        return u
    yield make
    for u in users:
        u.delete()


def auth(u, tenant=None):
    return h(u, tenant)


def slug():
    return "zz_test_" + uuid.uuid4().hex[:12]


def test_every_non_public_route_requires_a_token():
    for path, ops in app.openapi()["paths"].items():
        if path in PUBLIC or path.startswith("/api/v1/_test/"):  # routes added by other test modules
            continue
        for method in ops:
            r = client.request(method.upper(), path.replace("{", "").replace("}", ""))
            assert r.status_code == 401 and r.json()["error_code"] == "AUTH.UNAUTHENTICATED", (method, path)


@pytest.mark.parametrize("token", ["garbage", "a.b.c"])
def test_malformed_token_rejected(token):
    r = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401 and r.json()["error_code"] == "AUTH.UNAUTHENTICATED"


def test_any_bearer_but_an_api_token_is_refused():
    """Review H4: no person Bearer path at all. A JWT, even well formed and validly signed, is 401, and a Bearer never
    falls back to the session cookie."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = int(time.time())
    for claims in ({"iss": "https://accounts.google.com", "aud": "x", "sub": "attacker", "email_verified": True},
                   {"sub": "x"}):
        forged = jwt.encode(claims | {"iat": now, "exp": now + 300}, key, algorithm="RS256", headers={"kid": "forged"})
        r = client.get("/api/v1/me", headers={"Authorization": f"Bearer {forged}"})
        assert r.status_code == 401 and r.json()["error_code"] == "AUTH.UNAUTHENTICATED"
    hs = jwt.encode({"sub": "x", "iat": now, "exp": now + 300}, "k" * 32)
    assert client.get("/api/v1/me", headers={"Authorization": f"Bearer {hs}"}).status_code == 401


def test_bearer_does_not_fall_back_to_the_cookie(user):
    r = client.get("/api/v1/me", headers=auth(user()) | {"Authorization": "Bearer eyJ.x.y"})
    assert r.status_code == 401


def test_signup_to_workspace_flow(user):
    u = user()
    assert client.get("/api/v1/me", headers=auth(u)).json()["memberships"] == []
    r = client.get("/api/v1/tenants/current", headers=auth(u))
    assert r.status_code == 400 and r.json()["error_code"] == "TENANT.SELECTION_REQUIRED"

    s = slug()
    r = client.post("/api/v1/tenants", headers=auth(u), json={"slug": s, "name": "첫 워크스페이스"})
    assert r.status_code == 201 and r.json()["role"] == "owner"
    tid = r.json()["id"]
    me = client.get("/api/v1/me", headers=auth(u)).json()
    assert [(m["tenant_id"], m["role"]) for m in me["memberships"]] == [(tid, "owner")]
    cur = client.get("/api/v1/tenants/current", headers=auth(u)).json()
    assert cur["slug"] == s and cur["name"] == "첫 워크스페이스" and cur["role"] == "owner"

    r = client.post("/api/v1/tenants", headers=auth(u), json={"slug": s, "name": "dup"})
    assert r.status_code == 409 and r.json()["error_code"] == "CONFLICT.ALREADY_EXISTS"


def test_user_cannot_enter_another_users_workspace(user):
    a, b = user(), user()
    tid = client.post("/api/v1/tenants", headers=auth(a), json={"slug": slug(), "name": "A"}).json()["id"]
    r = client.get("/api/v1/tenants/current", headers=auth(b, tenant=tid))
    assert r.status_code == 403 and r.json()["error_code"] == "PERM.DENIED"
    assert client.get("/api/v1/tenants/current", headers=auth(a, tenant=tid)).json()["id"] == tid


def test_multiple_workspaces_need_explicit_selection(user):
    u = user()
    t1 = client.post("/api/v1/tenants", headers=auth(u), json={"slug": slug(), "name": "1"}).json()["id"]
    client.post("/api/v1/tenants", headers=auth(u), json={"slug": slug(), "name": "2"})
    assert client.get("/api/v1/tenants/current", headers=auth(u)).json()["error_code"] == "TENANT.SELECTION_REQUIRED"
    assert client.get("/api/v1/tenants/current", headers=auth(u, tenant=t1)).json()["id"] == t1


def test_invalid_input_does_not_echo_submitted_values(user):
    secret = "sk-ant-" + "Z" * 30
    r = client.post("/api/v1/tenants", headers=auth(user()), json={"slug": secret, "name": "x"})
    assert r.status_code == 422 and r.json()["error_code"] == "VAL.INVALID_INPUT"
    assert secret not in r.text


def test_removed_member_loses_access_with_the_same_token(user):
    # the session stays signed in, but workspace access is checked against the DB on every request
    owner, member = user(), user()
    s = slug()
    tid = client.post("/api/v1/tenants", headers=auth(owner), json={"slug": s, "name": "R"}).json()["id"]
    join(owner, tid, member, "viewer")
    token = auth(member, tid)
    assert client.get("/api/v1/tenants/current", headers=token).status_code == 200
    sub = client.get("/api/v1/me", headers=token).json()["sub"]
    assert client.delete(f"/api/v1/members/{sub}", headers=auth(owner, tid)).status_code == 204
    assert client.get("/api/v1/tenants/current", headers=token).status_code == 403
