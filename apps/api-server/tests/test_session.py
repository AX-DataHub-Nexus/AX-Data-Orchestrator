"""BFF session (udcp/session.py, ADR-0015 §3) against real Valkey and a local OIDC issuer started in this process.

The issuer is a stdlib HTTP server with its own RSA key (discovery, JWKS, authorize, token). It stands in for Google
through UDCP_OIDC_DEV_ISSUER, which only development reads. Results are "local issuer PASS"; a real Google sign-in
stays SKIPPED until an operator checks it once (rule 1).
"""
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

import idp
from udcp import session
from udcp.main import app

pytestmark = pytest.mark.skipif(not idp.reachable(), reason="SKIPPED: Valkey not reachable (make up)")
W = {"X-CSRF": "1"}
CLIENT_ID, CLIENT_SECRET = "test-client.apps.example", "test-secret"


class Issuer:
    """A minimal OIDC provider. `claims` overrides id_token claims for the next code; `kid`/`alg` break the signature."""

    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.claims: dict = {}
        self.kid, self.alg, self.sub = "k1", "RS256", "g-" + uuid.uuid4().hex[:12]
        self.codes: dict = {}
        issuer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, body, status=200):
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):  # noqa: N802
                u = urlsplit(self.path)
                if u.path == "/.well-known/openid-configuration":
                    return self._json({"issuer": issuer.url, "authorization_endpoint": f"{issuer.url}/authorize",
                                       "token_endpoint": f"{issuer.url}/token", "jwks_uri": f"{issuer.url}/jwks"})
                if u.path == "/jwks":
                    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(issuer.key.public_key()))
                    return self._json({"keys": [jwk | {"kid": "k1", "alg": "RS256", "use": "sig"}]})
                if u.path == "/authorize":  # consent at once; the code remembers the nonce
                    q = {k: v[0] for k, v in parse_qs(u.query).items()}
                    code = uuid.uuid4().hex
                    issuer.codes[code] = q
                    self.send_response(302)
                    self.send_header("Location", f"{q['redirect_uri']}?{urlencode({'code': code, 'state': q['state']})}")
                    self.end_headers()
                    return None
                return self._json({}, 404)

            def do_POST(self):  # noqa: N802
                form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
                q = issuer.codes.pop(form.get("code"), None)
                import base64
                import hashlib
                ok = q and form.get("client_secret") == CLIENT_SECRET and form.get("redirect_uri") == q["redirect_uri"] \
                    and base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode() \
                    == q["code_challenge"]
                if not ok:
                    return self._json({"error": "invalid_grant"}, 400)
                now = int(time.time())
                claims = {"iss": issuer.url, "aud": CLIENT_ID, "azp": CLIENT_ID, "sub": issuer.sub, "iat": now,
                          "exp": now + 300, "nonce": q["nonce"], "email": f"{issuer.sub}@example.com",
                          "email_verified": True, "name": "Local"} | issuer.claims
                claims = {k: v for k, v in claims.items() if v is not None}
                key = "s" * 32 if issuer.alg == "HS256" else issuer.key
                return self._json({"id_token": jwt.encode(claims, key, algorithm=issuer.alg, headers={"kid": issuer.kid}),
                                   "access_token": "unused", "token_type": "Bearer", "expires_in": 300})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture(autouse=True)
def no_login_limit(monkeypatch):
    """Back-to-back runs share the 10-minute login windows; only the rate-limit test turns the limit back on."""
    monkeypatch.setattr(session, "LOGIN_RATE", 10**6)
    monkeypatch.setattr(session, "LOGIN_RATE_ALL", 10**6)


@pytest.fixture
def issuer(monkeypatch):
    i = Issuer()
    monkeypatch.setenv("UDCP_OIDC_DEV_ISSUER", i.url)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", CLIENT_SECRET)
    yield i
    i.server.shutdown()
    session.end_all(f"dev:{i.sub}")


def sign_in(issuer, c: TestClient | None = None, next_="/app/data"):
    """Login -> local issuer authorize -> callback, like a browser. -> (client, callback response)."""
    import httpx
    c = c or TestClient(app)
    r = c.get("/api/v1/auth/login", params={"next": next_}, follow_redirects=False)
    assert r.status_code == 302, r.text
    back = httpx.get(r.headers["location"], follow_redirects=False)
    q = parse_qs(urlsplit(back.headers["location"]).query)
    return c, c.get("/api/v1/auth/callback", params={"code": q["code"][0], "state": q["state"][0]},
                    follow_redirects=False), q


def test_full_code_flow_through_the_local_issuer(issuer):
    c, done, q = sign_in(issuer)
    assert done.status_code == 302 and done.headers["location"].endswith("/app/data")
    assert session.LOGIN_COOKIE not in c.cookies and session.SID_COOKIE in c.cookies
    me = c.get("/api/v1/auth/session").json()
    assert me["authenticated"] and me["sub"] == f"dev:{issuer.sub}" and me["email"] == f"{issuer.sub}@example.com"
    assert c.get("/api/v1/me").status_code == 200
    blob = session._kv().get(f"bff:sess:{session._h(c.cookies[session.SID_COOKIE])}")
    assert blob and issuer.sub.encode() not in blob and b"example.com" not in blob  # sealed
    # the same state again (replay): the pre-auth entry was used once, nobody is signed in by it
    again = TestClient(app).get("/api/v1/auth/callback", params={"code": "x", "state": q["state"][0]}, follow_redirects=False)
    assert again.status_code == 302 and session.SID_COOKIE not in again.cookies


@pytest.mark.parametrize("bad", [
    {"iss": "https://evil.example"}, {"aud": "someone-else"}, {"aud": [CLIENT_ID, "other"]}, {"azp": "other"},
    {"nonce": "wrong"}, {"exp": int(time.time()) - 3600}, {"iat": int(time.time()) - 3600},
    {"email_verified": False}, {"email_verified": "true"}, {"nonce": None}, {"sub": None},
    "alg", "kid",
])
def test_id_token_negatives_sign_nobody_in(issuer, bad):
    if bad == "alg":
        issuer.alg = "HS256"
    elif bad == "kid":
        issuer.kid = "unknown"
    else:
        issuer.claims = bad
    c = TestClient(app, raise_server_exceptions=False)
    _, done, _ = sign_in(issuer, c)
    assert done.status_code in (401, 403), (bad, done.status_code)
    assert done.json()["error_code"] in ("AUTH.UNAUTHENTICATED", "PERM.DENIED")
    assert session.SID_COOKIE not in c.cookies


def test_a_failed_sign_in_shows_the_login_page_not_json(issuer):
    issuer.claims = {"aud": "someone-else"}
    c = TestClient(app, headers={"Accept": "text/html,*/*"})  # a browser opening the page
    _, done, _ = sign_in(issuer, c)
    assert done.status_code == 302 and done.headers["location"].endswith("/login?failed=1")
    assert session.SID_COOKIE not in c.cookies


def test_callback_from_another_browser_is_refused(issuer):
    import httpx
    c = TestClient(app)
    r = c.get("/api/v1/auth/login", follow_redirects=False)
    q = parse_qs(urlsplit(httpx.get(r.headers["location"], follow_redirects=False).headers["location"]).query)
    stranger = TestClient(app)  # a planted link: no pre-auth cookie, or another one
    stranger.cookies.set(session.LOGIN_COOKIE, "other")
    r = stranger.get("/api/v1/auth/callback", params={"code": q["code"][0], "state": q["state"][0]}, follow_redirects=False)
    assert r.status_code == 302 and session.SID_COOKIE not in stranger.cookies
    r = c.get("/api/v1/auth/callback", params={"code": q["code"][0], "state": "wrong-é"}, follow_redirects=False)
    assert r.status_code == 302 and session.SID_COOKIE not in c.cookies  # non-ASCII state: no 500 (bytes compare)


def test_login_parameters_and_safe_next(issuer):
    c = TestClient(app)
    r = c.get("/api/v1/auth/login", params={"next": "//evil.example/x"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["cache-control"] == "no-store"
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["client_id"] == [CLIENT_ID] and q["code_challenge_method"] == ["S256"] and "kc_idp_hint" not in q
    assert q["redirect_uri"] == [session.CALLBACK]  # from CONSOLE_URL, never the request Host
    pending = json.loads(session._kv().get(f"bff:login:{session._h(c.cookies[session.LOGIN_COOKIE])}"))
    assert pending["next"] == "/app" and pending["state"] == q["state"][0]
    for bad in ("https://evil.example", "/\\evil", "//x", "/a\nb", "/app\n", None, "app"):
        assert session.safe_next(bad) == "/app"
    assert session.safe_next("/app/data?x=1") == "/app/data?x=1"


def test_google_is_the_constant_provider_without_the_dev_issuer(monkeypatch):
    monkeypatch.delenv("UDCP_OIDC_DEV_ISSUER", raising=False)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", CLIENT_SECRET)
    r = TestClient(app).get("/api/v1/auth/login", follow_redirects=False)
    assert r.headers["location"].startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    monkeypatch.setattr(session, "APP_ENV", "production")  # the dev issuer is ignored outside development
    monkeypatch.setenv("UDCP_OIDC_DEV_ISSUER", "http://127.0.0.1:1")
    assert session._provider()["name"] == "google"


def test_production_refuses_dev_values(monkeypatch, tmp_path):
    secret = tmp_path / "s"
    secret.write_bytes(b"x" * 48)
    secret.chmod(0o400)
    monkeypatch.setattr(session, "APP_ENV", "production")
    monkeypatch.setattr(session, "CONSOLE_URL", "https://nexus.example")
    session._server_secret.cache_clear()
    good = {"GOOGLE_CLIENT_ID": "c", "GOOGLE_CLIENT_SECRET": "s", "UDCP_SESSION_SECRET_FILE": str(secret)}
    try:
        for k, v in good.items():
            monkeypatch.setenv(k, v)
        monkeypatch.delenv("UDCP_OIDC_DEV_ISSUER", raising=False)
        monkeypatch.delenv("DEV_LOGIN_PASSWORD", raising=False)
        session.check_environment()
        for name, value in (("UDCP_OIDC_DEV_ISSUER", "http://x"), ("DEV_LOGIN_PASSWORD", "x")):
            monkeypatch.setenv(name, value)
            with pytest.raises(RuntimeError, match=name):
                session.check_environment()
            monkeypatch.delenv(name)
        for name in good:
            monkeypatch.delenv(name)
            with pytest.raises(RuntimeError, match=name):
                session.check_environment()
            monkeypatch.setenv(name, good[name])
        monkeypatch.setattr(session, "CONSOLE_URL", "http://nexus.example")
        with pytest.raises(RuntimeError, match="https"):
            session.check_environment()
    finally:
        session._server_secret.cache_clear()


@pytest.mark.parametrize("case", ["open", "link", "short", "dev"])
def test_session_secret_file_is_checked_like_the_kek(monkeypatch, tmp_path, case):
    from udcp import vault
    secret = tmp_path / "s"
    secret.write_bytes({"short": b"y" * 31, "dev": session.DEV_SECRET}.get(case, b"x" * 48))
    secret.chmod(0o444 if case == "open" else 0o400)
    path = secret
    if case == "link":
        path = tmp_path / "l"
        path.symlink_to(secret)
    monkeypatch.setattr(session, "APP_ENV", "production")
    monkeypatch.setenv("UDCP_SESSION_SECRET_FILE", str(path))
    session._server_secret.cache_clear()
    try:
        with pytest.raises((vault.VaultError, RuntimeError)) as e:
            session._server_secret()
        assert b"x" * 8 not in str(e.value).encode() and "udcp-development" not in str(e.value)
    finally:
        session._server_secret.cache_clear()


def test_session_key_needs_the_server_secret(monkeypatch):
    """Review H2: a blob made with the sid alone (Valkey write access) does not open as a session."""
    u = idp.User()
    try:
        sid = u.token()
        kv = session._kv()
        assert session._load(kv, sid) is not None
        monkeypatch.setattr(session, "_server_secret", lambda: b"another-server-secret-of-32-bytes!!")
        assert session._load(kv, sid) is None
    finally:
        u.delete()


def test_cookie_writes_need_the_csrf_header():
    u = idp.User()
    c = TestClient(app)
    c.cookies.set(session.SID_COOKIE, u.token())
    try:
        body = {"slug": "zz_test_" + uuid.uuid4().hex[:12], "name": "쿠키"}
        r = c.post("/api/v1/tenants", json=body)
        assert r.status_code == 403 and r.json()["error_code"] == "PERM.DENIED"
        assert c.post("/api/v1/tenants", json=body, headers=W | {"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert c.post("/api/v1/tenants", json=body, headers=W | {"Sec-Fetch-Site": "same-origin"}).status_code == 201
        assert c.post("/api/v1/auth/logout").status_code == 403  # logout needs it too
    finally:
        u.delete()


def test_idle_and_max_age_end_the_session():
    u = idp.User()
    try:
        sid, kv = u.token(), session._kv()
        s = session._load(kv, sid)
        session._write(kv, sid, s | {"seen": time.time() - session.IDLE - 1}, new=False)
        assert session._load(kv, sid) is None  # idle past 30 minutes
        sid = session.start({"sub": u.id, "email": u.email})
        s = session._load(kv, sid)
        kv.set(f"bff:sess:{session._h(sid)}", __import__("udcp.vault", fromlist=["_seal"])._seal(
            session._key(sid), json.dumps(s | {"created": time.time() - session.MAX_AGE - 1}).encode(),
            session._h(sid).encode()))
        assert session._load(kv, sid) is None  # 10 h cap from `created`, whatever the TTL says
    finally:
        u.delete()


def test_touch_after_logout_does_not_revive_the_session():
    """Review H5: the idle refresh is SET XX, so a request racing a logout cannot write the session back."""
    u = idp.User()
    try:
        sid, kv = u.token(), session._kv()
        s = session._load(kv, sid)
        c = TestClient(app)
        c.cookies.set(session.SID_COOKIE, sid)
        assert c.post("/api/v1/auth/logout", headers=W).status_code == 204
        assert session._write(kv, sid, s | {"seen": time.time()}, new=False) is False
        assert kv.get(f"bff:sess:{session._h(sid)}") is None
        assert c.get("/api/v1/auth/session").json() == {"authenticated": False}
    finally:
        u.delete()


def test_a_session_missing_from_the_user_index_is_dead():
    u = idp.User()
    try:
        sid, kv = u.token(), session._kv()
        kv.hdel(f"bff:user:{session._h(u.id)}", session._h(sid))
        assert session._load(kv, sid) is None and kv.get(f"bff:sess:{session._h(sid)}") is None
    finally:
        u.delete()


def test_session_cap_evicts_the_oldest(monkeypatch):
    monkeypatch.setattr(session, "MAX_SESSIONS", 2)
    u = idp.User()
    try:
        kv = session._kv()
        oldest = session.start({"sub": u.id})
        time.sleep(0.01)
        second = session.start({"sub": u.id})
        newest = session.start({"sub": u.id})
        assert session._load(kv, oldest) is None
        assert session._load(kv, second) is not None and session._load(kv, newest) is not None
    finally:
        u.delete()


def test_operator_block_refuses_sign_in_until_unblocked(capsys):
    from udcp import admin
    from udcp.errors import UdcpError
    u = idp.User()
    try:
        sid = u.token()
        assert admin.main(["--by", "ops", "block", u.id]) == 0
        assert session._load(session._kv(), sid) is None  # current sessions end at once
        with pytest.raises(UdcpError) as e:
            session.start({"sub": u.id})
        assert e.value.code == "AUTH.ACCOUNT_BLOCKED"  # the database record, not only Valkey
        assert session._kv().ttl(f"bff:block:{session._h(u.id)}") == -1  # no expiry
        assert admin.main(["--by", "ops", "unblock", u.id]) == 0
        assert session.start({"sub": u.id})
    finally:
        session.unblock(u.id)
        u.delete()


def test_logout_keeps_the_cookie_when_the_store_fails(monkeypatch):
    """Review M-1: a logout that cannot reach Valkey is an error the user can retry, never a fake 204."""
    import redis
    u = idp.User()
    try:
        sid = u.token()
        c = TestClient(app, raise_server_exceptions=False)
        c.cookies.set(session.SID_COOKIE, sid)

        def down():
            raise session.UdcpError("AUTH.PROVIDER_UNAVAILABLE", "test")
        monkeypatch.setattr(session, "_kv", down)
        r = c.post("/api/v1/auth/logout", headers=W)
        assert r.status_code == 503 and r.json()["error_code"] == "AUTH.PROVIDER_UNAVAILABLE"
        assert "set-cookie" not in r.headers
        monkeypatch.undo()

        class Broken:
            def __getattr__(self, name):
                def fail(*a, **k):
                    raise redis.ConnectionError("x")
                return fail
        monkeypatch.setattr(session, "_kv", lambda: Broken())
        r = c.post("/api/v1/auth/logout", headers=W)
        assert r.json()["error_code"] == "AUTH.PROVIDER_UNAVAILABLE" and "set-cookie" not in r.headers
        monkeypatch.undo()
        assert session._load(session._kv(), sid) is not None  # still signed in: the retry can end it
    finally:
        u.delete()


def test_a_cross_site_callback_does_not_sign_anyone_out():
    """Review M-2: GET /auth/callback without a pending login leaves the current session alone."""
    u = idp.User()
    try:
        c = TestClient(app)
        c.cookies.set(session.SID_COOKIE, u.token())
        r = c.get("/api/v1/auth/callback", params={"code": "x", "state": "y"}, follow_redirects=False)
        assert r.status_code == 302 and "udcp_sid=" not in r.headers.get("set-cookie", "")
        assert c.get("/api/v1/auth/session").json()["authenticated"] is True
    finally:
        u.delete()


def test_polls_do_not_extend_the_idle_timer():
    """Review M-4: requests marked X-Poll: 1 (console polling) leave `seen` as it was."""
    u = idp.User()
    try:
        sid, kv = u.token(), session._kv()
        old = time.time() - 120
        session._write(kv, sid, session._load(kv, sid) | {"seen": old}, new=False)
        c = TestClient(app)
        c.cookies.set(session.SID_COOKIE, sid)
        assert c.get("/api/v1/me", headers={"X-Poll": "1"}).status_code == 200
        assert session._load(kv, sid)["seen"] == old
        assert c.get("/api/v1/me").status_code == 200
        assert session._load(kv, sid)["seen"] > old
    finally:
        u.delete()


def test_dev_login_needs_csrf_and_loopback(monkeypatch):
    from fastapi import FastAPI
    from udcp.errors import UdcpError
    dev = FastAPI()
    dev.include_router(session.dev_router)
    monkeypatch.setattr(session, "APP_ENV", "development")
    monkeypatch.setenv("CONSOLE_URL", "http://127.0.0.1:5173")
    c = TestClient(dev)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret")
    with pytest.raises(UdcpError) as e:  # Google configured: the console falls through to the real sign-in
        c.post("/api/v1/auth/dev-login", headers=W)
    assert e.value.code == "VAL.NOT_FOUND"
    monkeypatch.delenv("GOOGLE_CLIENT_ID")
    with pytest.raises(UdcpError) as e:
        c.post("/api/v1/auth/dev-login")
    assert e.value.code == "PERM.DENIED"
    with pytest.raises(UdcpError) as e:
        TestClient(dev, client=("203.0.113.9", 1)).post("/api/v1/auth/dev-login", headers=W)
    assert e.value.code == "VAL.NOT_FOUND"
    try:
        r = c.post("/api/v1/auth/dev-login", headers=W)
        assert r.status_code == 204 and session.SID_COOKIE in c.cookies
    finally:
        session.end_all(session.DEV_SUB)


def test_ipv6_clients_share_one_login_window_per_64():
    from types import SimpleNamespace
    net = lambda h: session._client_net(SimpleNamespace(client=SimpleNamespace(host=h)))  # noqa: E731
    assert net("2001:db8:1:2::1") == net("2001:db8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert net("2001:db8:1:3::1") != net("2001:db8:1:2::1")
    assert net("203.0.113.5") == "203.0.113.5"


def test_login_is_rate_limited_per_client_address(issuer, monkeypatch):
    monkeypatch.setattr(session, "LOGIN_RATE", 2)
    ip = f"203.0.113.{uuid.uuid4().int % 250 + 1}"  # a fresh address: other tests share "testclient"
    c, other = TestClient(app, client=(ip, 1)), TestClient(app, client=("198.51.100.7" + ip[-1], 1))
    assert [c.get("/api/v1/auth/login", follow_redirects=False).status_code for _ in range(3)] == [302, 302, 429]
    assert c.get("/api/v1/auth/login", follow_redirects=False).json()["error_code"] == "RATE.LIMITED"
    assert other.get("/api/v1/auth/login", follow_redirects=False).status_code == 302  # only that address
