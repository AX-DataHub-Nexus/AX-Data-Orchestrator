"""BFF session (udcp/session.py) against the real Keycloak and Valkey: cookie login, CSRF, refresh, logout."""
import json
import time
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

import kc
from udcp import session
from udcp.main import app

pytestmark = pytest.mark.skipif(not kc.reachable(), reason="SKIPPED: Keycloak not reachable (make up)")
W = {"X-CSRF": "1"}


@pytest.fixture
def browser():
    """A signed-in cookie client. With dev login off (Google configured), the session is started from a test user's
    password grant on the test client: the same _start/_set_sid path the callback uses, minus the Google redirect."""
    c = TestClient(app)
    r = c.post("/api/v1/auth/dev-login", headers=W)
    if r.status_code != 404:
        assert r.status_code == 204, r.text
        c.email = session.DEV_EMAIL
        yield c
        return
    u = kc.User()
    try:
        t = session._token({"grant_type": "password", "username": u.email, "password": u.password,
                            "scope": "openid email profile"}, "udcp-dev-tests")
        c.cookies.set(session.SID_COOKIE, session._start(t, "udcp-dev-tests"))
        c.email = u.email
        yield c
    finally:
        u.delete()


def sid(c) -> str:
    return c.cookies[session.SID_COOKIE]


def test_cookie_session_signs_in_without_a_token_in_the_browser(browser):
    from fastapi import Response
    resp = Response()
    session._set_sid(resp, "x")
    cookie = resp.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    me = browser.get("/api/v1/auth/session").json()
    assert me["authenticated"] and me["email"] == browser.email
    assert browser.get("/api/v1/me").status_code == 200
    blob = session._kv().get(f"bff:sess:{session._h(sid(browser))}")
    assert blob and b"eyJ" not in blob  # sealed: no JWT readable from a Valkey dump


def test_cookie_writes_need_the_csrf_header(browser):
    body = {"slug": "zz_test_" + uuid.uuid4().hex[:12], "name": "쿠키"}
    r = browser.post("/api/v1/tenants", json=body)
    assert r.status_code == 403 and r.json()["error_code"] == "PERM.DENIED"
    r = browser.post("/api/v1/tenants", json=body, headers=W | {"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert browser.post("/api/v1/tenants", json=body, headers=W | {"Sec-Fetch-Site": "same-origin"}).status_code == 201


def test_refresh_near_expiry_and_logout_end_the_session(browser):
    s = sid(browser)
    kv = session._kv()
    data = session._load(kv, s)
    old = data["access"]
    session._save(kv, s, data | {"exp": time.time() + 5})  # about to expire: the next request refreshes
    assert browser.get("/api/v1/me").status_code == 200
    assert session._load(kv, s)["access"] != old
    assert browser.post("/api/v1/auth/logout", headers=W).status_code == 204
    assert browser.get("/api/v1/auth/session").json() == {"authenticated": False}
    assert browser.get("/api/v1/me").status_code == 401
    assert session._load(kv, s) is None


def test_ending_the_keycloak_session_ends_ours(browser):
    devices = browser.get("/api/v1/me/devices")
    assert devices.status_code == 200, devices.text  # the Account API accepts the BFF session's token
    kcsid = session._load(session._kv(), sid(browser))["kcsid"]
    assert kcsid
    session.end_kc_session(kcsid)
    assert browser.get("/api/v1/me").status_code == 401


def test_login_binds_state_to_the_browser_and_rejects_foreign_next():
    c = TestClient(app)
    r = c.get("/api/v1/auth/login", params={"next": "//evil.example/x"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["cache-control"] == "no-store"
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["client_id"] == ["udcp-bff"] and q["code_challenge_method"] == ["S256"] and q["kc_idp_hint"] == ["google"]
    assert q["redirect_uri"] == [session.CALLBACK]  # from CONSOLE_URL, never the request Host
    pending = json.loads(session._kv().get(f"bff:login:{session._h(c.cookies[session.LOGIN_COOKIE])}"))
    assert pending["next"] == "/app" and pending["state"] == q["state"][0]
    # the same state from a browser without the pre-auth cookie (a planted link) is refused and signs nobody in
    stranger = TestClient(app)
    r = stranger.get("/api/v1/auth/callback", params={"code": "x", "state": q["state"][0]}, follow_redirects=False)
    assert r.status_code == 302 and session.SID_COOKIE not in stranger.cookies
    r = c.get("/api/v1/auth/callback", params={"code": "x", "state": "wrong"}, follow_redirects=False)
    assert r.status_code == 302 and session.SID_COOKIE not in c.cookies
    for bad in ("https://evil.example", "/\\evil", "//x", "/a\nb", None, "app"):
        assert session.safe_next(bad) == "/app"
    assert session.safe_next("/app/data?x=1") == "/app/data?x=1"


def test_backchannel_logout_rejects_forged_tokens():
    r = TestClient(app).post("/api/v1/auth/backchannel-logout", data={"logout_token": "a.b.c"})
    assert r.status_code == 401


def test_full_code_flow_through_keycloak_creates_a_session():
    """Real authorization-code flow: login page, Keycloak form (development), callback with code exchange and id token."""
    import re
    import httpx
    u = kc.User()
    try:
        api = TestClient(app)
        r = api.get("/api/v1/auth/login", params={"next": "/app/data"}, follow_redirects=False)
        with httpx.Client(follow_redirects=False, timeout=10) as browser:
            page = browser.get(r.headers["location"])
            if "kc-form-login" not in page.text:
                pytest.skip("SKIPPED: Keycloak shows no password form (Google-only realm)")
            action = re.search(r'id="kc-form-login"[^>]*action="([^"]+)"', page.text).group(1).replace("&amp;", "&")
            jar = "; ".join(f"{c.name}={c.value}" for c in browser.cookies.jar)  # Keycloak marks them Secure even on http
            back = browser.post(action, data={"username": u.email, "password": u.password, "credentialId": ""},
                                headers={"Cookie": jar})
        loc = back.headers["location"]
        assert loc.startswith(session.CALLBACK), loc
        q = parse_qs(urlsplit(loc).query)
        done = api.get("/api/v1/auth/callback", params={"code": q["code"][0], "state": q["state"][0]}, follow_redirects=False)
        assert done.status_code == 302 and done.headers["location"].endswith("/app/data")
        assert session.LOGIN_COOKIE not in api.cookies and session.SID_COOKIE in api.cookies
        assert api.get("/api/v1/auth/session").json()["email"] == u.email
        again = api.get("/api/v1/auth/callback", params={"code": q["code"][0], "state": q["state"][0]}, follow_redirects=False)
        assert session.SID_COOKIE not in again.headers.get("set-cookie", "") or "Max-Age=0" in again.headers["set-cookie"]
    finally:
        u.delete()


def test_login_is_rate_limited_per_client_address(monkeypatch):
    monkeypatch.setattr(session, "LOGIN_RATE", 2)
    ip = f"203.0.113.{uuid.uuid4().int % 250 + 1}"  # a fresh address: other tests share "testclient"
    c, other = TestClient(app, client=(ip, 1)), TestClient(app, client=("198.51.100.7" + ip[-1], 1))
    assert [c.get("/api/v1/auth/login", follow_redirects=False).status_code for _ in range(3)] == [302, 302, 429]
    assert c.get("/api/v1/auth/login", follow_redirects=False).json()["error_code"] == "RATE.LIMITED"
    assert other.get("/api/v1/auth/login", follow_redirects=False).status_code == 302  # only that address
