"""Integration Hub end to end: real BFF sessions, real Postgres, a real local HTTP server for provider
responses, and (when the network allows) real provider endpoints with a deliberately invalid key."""
import json
import logging
import socket
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import idp
from test_members import h, join, workspace
from udcp import egress
from udcp.main import app
from udcp.provisioning import system_engine

pytestmark = pytest.mark.skipif(not idp.reachable(), reason="SKIPPED: Valkey not reachable (make up)")
client = TestClient(app, raise_server_exceptions=False)
GOOD = "good-key-" + "x" * 30
seen: list[dict] = []
TOKEN_CALLS: list[dict] = []
HOOKS: list[dict] = []


class Provider(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        seen.append({"path": self.path, "headers": dict(self.headers)})
        auth = self.headers.get("Authorization", "") + self.headers.get("X-API-Key", "")
        routes = {
            "/ok": (200 if GOOD in auth else 401, b'{"ok":true}'),
            "/forbidden": (403, b"{}"), "/limited": (429, b"{}"), "/boom": (500, b"{}"),
            "/slack": (200, b'{"ok":false,"error":"invalid_auth"}'),
        }
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.end_headers()
            return
        if self.path == "/slow":
            time.sleep(2)
        if self.path == "/drip":  # trickles bytes, each read well inside the per-read timeout
            self.send_response(200)
            self.end_headers()
            for _ in range(20):
                self.wfile.write(b" " * 10)
                self.wfile.flush()
                time.sleep(0.2)
            return
        status, body = routes.get(self.path, (200, b"{}"))
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802 - an OAuth2 token endpoint (client credentials), or a webhook receiver
        import base64
        from urllib.parse import parse_qs
        if self.path.startswith("/hook"):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            HOOKS.append({"body": raw, "sig": self.headers.get("X-Hub-Signature-256"),
                          "ts": self.headers.get("X-Nexus-Timestamp"), "timed": self.headers.get("X-Nexus-Signature-256")})
            self.send_response(500 if self.path == "/hook-down" else 204)
            self.end_headers()
            return
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        cid, _, sec = base64.b64decode(self.headers.get("Authorization", "Basic ")[6:]).decode().partition(":")
        TOKEN_CALLS.append(form)
        ok = self.path == "/token" and form.get("grant_type") == ["client_credentials"] and (cid, sec) == ("app", "s3cret")
        body = json.dumps({"access_token": GOOD, "token_type": "Bearer", "expires_in": 3600} if ok else {"error": "invalid_client"})
        self.send_response(200 if ok else 401)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


@pytest.fixture
def user():
    made = []

    def make():
        u = idp.User()
        made.append(u)
        return u
    yield make
    for u in made:
        u.delete()


@pytest.fixture
def ws(user, server, monkeypatch):
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"127.0.0.1:{server}")
    owner = user()
    return owner, workspace(owner), f"http://127.0.0.1:{server}"


def custom(owner, tid, base, path="/ok", secret=GOOD, **extra):
    body = {"preset": "custom_rest", "name": "c-" + uuid.uuid4().hex[:6], "auth_type": "bearer",
            "config": {"endpoint": base, "test_path": path}, "secret": {"value": secret}} | extra
    r = client.post("/api/v1/connections", headers=h(owner, tid), json=body)
    assert r.status_code == 201, r.text
    return r.json()


def run_test(owner, tid, cid):
    return client.post(f"/api/v1/connections/{cid}/test", headers=h(owner, tid)).json()


def test_presets_listed_without_secrets(user):
    r = client.get("/api/v1/connection-presets", headers=h(user()))
    keys = {p["key"] for p in r.json()}
    assert {"anthropic", "openai", "github", "slack", "custom_rest"} <= keys


def test_create_test_and_secret_is_write_only(ws):
    owner, tid, base = ws
    c = custom(owner, tid, base)
    assert c["state"] == "CONFIGURED" and c["secret_hint"] == "••••xxxx" and GOOD not in json.dumps(c)
    res = run_test(owner, tid, c["id"])
    assert res["result"] == "CONNECTED" and res["http_status"] == 200
    assert seen[-1]["headers"]["Authorization"] == "Bearer " + GOOD
    listed = client.get("/api/v1/connections", headers=h(owner, tid)).text
    assert GOOD not in listed and '"CONNECTED"' in listed


@pytest.mark.parametrize("path,state,code", [
    ("/forbidden", "PERMISSION_DENIED", "PERM.DENIED"),
    ("/limited", "RATE_LIMITED", "RATE.LIMITED"),
    ("/boom", "CONNECTION_FAILED", "NET.UNEXPECTED_RESPONSE"),
    ("/redirect", "CONNECTION_FAILED", "NET.UNEXPECTED_RESPONSE"),  # never followed
])
def test_result_codes(ws, path, state, code):
    owner, tid, base = ws
    res = run_test(owner, tid, custom(owner, tid, base, path)["id"])
    assert (res["result"], res["error_code"]) == (state, code)


def test_wrong_key_is_auth_failed_then_rotation_fixes_it(ws):
    owner, tid, base = ws
    c = custom(owner, tid, base, secret="wrong-key")
    assert run_test(owner, tid, c["id"])["result"] == "AUTH_FAILED"
    r = client.put(f"/api/v1/connections/{c['id']}/secret", headers=h(owner, tid), json={"secret": {"value": GOOD}})
    assert r.json()["secret_version"] == 2 and r.json()["state"] == "CONFIGURED"
    assert run_test(owner, tid, c["id"])["result"] == "CONNECTED"
    with system_engine().begin() as s:
        rows = s.execute(text("select version, status from platform.secret_versions where connection_id = :c "
                              "order by version"), {"c": c["id"]}).all()
    assert [tuple(r) for r in rows] == [(1, "superseded"), (2, "current")]


def test_timeout(ws, monkeypatch):
    monkeypatch.setattr(egress, "TIMEOUT", egress.httpx.Timeout(0.5))
    owner, tid, base = ws
    res = run_test(owner, tid, custom(owner, tid, base, "/slow")["id"])
    assert (res["result"], res["error_code"]) == ("TIMEOUT", "TIMEOUT.READ")


def test_slack_style_ok_false_is_auth_failed():
    from udcp.connections import classify
    from udcp.presets import PRESETS
    assert classify(PRESETS["slack"], 200, b'{"ok":false,"error":"invalid_auth"}', None) == \
        ("AUTH_FAILED", "AUTH.INVALID_CREDENTIALS")
    assert classify(PRESETS["slack"], 200, b'{"ok":false,"error":"missing_scope"}', None)[0] == "PERMISSION_DENIED"


# ---- S1: SSRF / egress --------------------------------------------------------------------------------------

@pytest.mark.parametrize("endpoint", [
    "https://169.254.169.254", "https://127.0.0.1", "https://[::1]", "https://[::ffff:127.0.0.1]",
    "https://10.0.0.5", "https://localhost", "http://example.com",  # plain http only for allowlisted hosts
])
def test_ssrf_destinations_blocked(user, endpoint):
    owner = user()
    tid = workspace(owner)
    c = custom(owner, tid, endpoint)
    res = run_test(owner, tid, c["id"])
    assert (res["result"], res["error_code"]) == ("CONNECTION_FAILED", "NET.EGRESS_BLOCKED")
    assert "127.0.0.1" not in json.dumps(res) and "169.254" not in json.dumps(res)  # no resolved IPs leak


def test_mixed_dns_answer_with_a_private_address_is_blocked(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.215.14", 443)),
                                                               (2, 1, 6, "", ("10.0.0.1", 443))])
    with pytest.raises(egress.Blocked):
        egress.resolve("https://rebind.example/")


def test_dns_is_resolved_once_and_the_ip_is_pinned(server, monkeypatch):
    # A rebinding attacker answers differently on the second lookup; we never do a second lookup.
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"rebind.example:{server}")
    calls = []
    real = socket.getaddrinfo

    def fake(host, port, *a, **k):
        calls.append(host)
        return real("127.0.0.1", port, *a, **k) if host == "rebind.example" else real(host, port, *a, **k)
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    r = egress.get(f"http://rebind.example:{server}/ok", {"Authorization": "Bearer " + GOOD})
    assert r.status == 200 and calls.count("rebind.example") == 1
    assert seen[-1]["headers"]["Host"] == f"rebind.example:{server}"


def test_a_keyless_connection_stays_usable_after_its_address_changes(ws):
    owner, tid, base = ws
    c = client.post("/api/v1/connections", headers=h(owner, tid), json={
        "preset": "custom_rest", "name": "open", "auth_type": "none", "config": {"endpoint": "https://old.example", "test_path": "/ok"}}).json()
    r = client.patch(f"/api/v1/connections/{c['id']}", headers=h(owner, tid),
                     json={"name": "open 2", "config": {**c["config"], "endpoint": base}}).json()
    assert r["state"] == "CONFIGURED" and r["name"] == "open 2"  # no key to enter again, so it is only tested again
    assert client.post(f"/api/v1/connections/{c['id']}/test", headers=h(owner, tid)).status_code == 200


def test_changing_the_destination_destroys_the_secret(ws):
    owner, tid, base = ws
    c = custom(owner, tid, base)
    r = client.patch(f"/api/v1/connections/{c['id']}", headers=h(owner, tid),
                     json={"config": {"endpoint": "https://attacker.example", "test_path": "/ok"}})
    assert r.json()["state"] == "NOT_CONFIGURED" and r.json()["secret_hint"] is None
    r = client.post(f"/api/v1/connections/{c['id']}/test", headers=h(owner, tid))
    assert r.status_code == 409 and r.json()["error_code"] == "VAL.SECRET_REQUIRED"
    with system_engine().begin() as s:
        left = s.execute(text("select count(*) from platform.secret_versions where connection_id = :c and "
                              "(ciphertext is not null or wrapped_dek is not null)"), {"c": c["id"]}).scalar()
    assert left == 0


def test_credential_headers_rejected_in_config(ws):  # S7
    owner, tid, base = ws
    r = client.post("/api/v1/connections", headers=h(owner, tid), json={
        "preset": "custom_rest", "name": "x", "auth_type": "none",
        "config": {"endpoint": base, "test_path": "/ok", "headers": {"Authorization": "Bearer leaked"}}})
    assert r.status_code == 422 and "leaked" not in r.text


def test_preset_settings_cannot_be_overridden(user):
    owner = user()
    tid = workspace(owner)
    r = client.post("/api/v1/connections", headers=h(owner, tid), json={
        "preset": "openai", "name": "o", "config": {"endpoint": "https://attacker.example"}, "secret": {"value": "k"}})
    assert r.status_code == 422


# ---- permissions and isolation -----------------------------------------------------------------------------

def test_viewer_reads_but_cannot_change_and_other_tenants_see_nothing(ws, user):
    owner, tid, base = ws
    c = custom(owner, tid, base)
    viewer = user()
    join(owner, tid, viewer, "viewer")
    assert client.get("/api/v1/connections", headers=h(viewer, tid)).status_code == 200
    assert client.post(f"/api/v1/connections/{c['id']}/test", headers=h(viewer, tid)).status_code == 403
    assert client.put(f"/api/v1/connections/{c['id']}/secret", headers=h(viewer, tid),
                      json={"secret": {"value": "x"}}).status_code == 403
    stranger = user()
    other = workspace(stranger)
    assert client.get("/api/v1/connections", headers=h(stranger, other)).json() == []
    r = client.post(f"/api/v1/connections/{c['id']}/test", headers=h(stranger, other))
    assert r.status_code == 404


def test_delete_shreds_and_is_audited(ws):
    owner, tid, base = ws
    c = custom(owner, tid, base)
    assert client.delete(f"/api/v1/connections/{c['id']}", headers=h(owner, tid)).status_code == 204
    actions = [e["action"] for e in client.get("/api/v1/audit-events", headers=h(owner, tid)).json()["events"]]
    assert "connection.deleted" in actions and "connection.created" in actions
    with system_engine().begin() as s:
        assert s.execute(text("select count(*) from platform.secret_versions where connection_id = :c"),
                         {"c": c["id"]}).scalar() == 0


# ---- S5: the secret never shows up anywhere ------------------------------------------------------------------

def test_canary_secret_never_leaves_the_vault(ws, caplog):
    owner, tid, base = ws
    canary = "canary-" + uuid.uuid4().hex + "-zz"
    caplog.set_level(logging.DEBUG)
    bodies = []
    c = custom(owner, tid, base, path="/forbidden", secret=canary)
    bodies.append(json.dumps(c))
    bodies.append(json.dumps(run_test(owner, tid, c["id"])))
    bodies.append(client.get("/api/v1/connections", headers=h(owner, tid)).text)
    bodies.append(client.get("/api/v1/audit-events", headers=h(owner, tid)).text)
    r = client.put(f"/api/v1/connections/{c['id']}/secret", headers=h(owner, tid), json={"secret": {"value": canary + "2"}})
    bodies.append(r.text)
    assert seen[-1]["headers"]["Authorization"] == "Bearer " + canary  # it did reach the provider
    assert not any(canary in b for b in bodies)
    assert canary not in caplog.text
    with system_engine().begin() as s:
        hits = s.execute(text("""
          select (select count(*) from platform.connections where tenant_id = :t and (config::text || coalesce(last_test::text, '')) like :p)
               + (select count(*) from platform.secret_versions where tenant_id = :t
                    and (coalesce(hint, '') like :p or position(convert_to(:c, 'UTF8') in coalesce(ciphertext, ''::bytea)) > 0))
               + (select count(*) from audit.audit_events where tenant_id = :t and detail::text like :p)
               + (select count(*) from platform.state_transitions where tenant_id = :t
                    and (coalesce(reason_text, '') || coalesce(reason_code, '')) like :p)
               + (select count(*) from platform.outbox where tenant_id = :t and payload::text like :p)"""),
            {"t": tid, "p": f"%{canary}%", "c": canary}).scalar()
    assert hits == 0


# ---- real providers ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("preset", ["anthropic", "openai", "github"])
def test_real_provider_rejects_an_invalid_key(user, preset):
    """Real outbound call with a deliberately invalid key. SKIPPED when this network cannot reach the provider."""
    owner = user()
    tid = workspace(owner)
    r = client.post("/api/v1/connections", headers=h(owner, tid),
                    json={"preset": preset, "name": preset, "secret": {"value": "invalid-udcp-test-key-0000"}})
    res = run_test(owner, tid, r.json()["id"])
    if res["result"] in ("TIMEOUT", "CONNECTION_FAILED") and res["error_code"] != "NET.UNEXPECTED_RESPONSE":
        pytest.skip(f"SKIPPED: {preset} not reachable from this network ({res['error_code']})")
    assert res["result"] == "AUTH_FAILED", res


# ---- review fixes (2026-12-16 (8)) ---------------------------------------------------------------------------

@pytest.mark.parametrize("cfg", [{"headers": {"host": "internal.example"}}, {"headers": {"Transfer-Encoding": "x"}},
                                 {"header_name": "Host"}])
def test_transport_headers_cannot_be_configured(ws, cfg):
    owner, tid, base = ws
    r = client.post("/api/v1/connections", headers=h(owner, tid), json={
        "preset": "custom_rest", "name": "x", "auth_type": "api_key", "secret": {"value": "k"},
        "config": {"endpoint": base, "test_path": "/ok"} | cfg})
    assert r.status_code == 422


@pytest.mark.parametrize("ip", ["64:ff9b::7f00:1", "64:ff9b::a9fe:a9fe", "::127.0.0.1", "2002:7f00:1::1",
                                "2001:0:4136:e378:8000:63bf:3fff:fdd2", "::ffff:10.0.0.1", "::ffff:0:a00:1", "0.0.0.0", "100.64.0.1"])
def test_tunnelled_and_special_addresses_are_not_global(ip):
    import ipaddress
    assert not egress._global(ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", ["64:ff9b::14c8:f5f5", "64:ff9b::808:808"])  # DNS64 answers for public IPv4
def test_nat64_answers_for_public_ipv4_are_allowed(ip):
    import ipaddress
    assert egress._global(ipaddress.ip_address(ip))


def test_trickling_server_hits_the_overall_deadline(ws, monkeypatch):
    monkeypatch.setattr(egress, "DEADLINE", 1.0)
    owner, tid, base = ws
    res = run_test(owner, tid, custom(owner, tid, base, "/drip")["id"])
    assert (res["result"], res["error_code"]) == ("TIMEOUT", "TIMEOUT.READ")


def test_result_of_a_test_on_a_rotated_key_is_not_applied(ws, monkeypatch):
    owner, tid, base = ws
    c = custom(owner, tid, base)
    real = egress.get

    def rotate_meanwhile(url, headers, **kw):
        r = real(url, headers, **kw)
        client.put(f"/api/v1/connections/{c['id']}/secret", headers=h(owner, tid), json={"secret": {"value": "new-unverified"}})
        return r
    monkeypatch.setattr(egress, "get", rotate_meanwhile)
    res = run_test(owner, tid, c["id"])
    assert res["result"] == "CONNECTED" and res["superseded"] is True
    state = [x for x in client.get("/api/v1/connections", headers=h(owner, tid)).json() if x["id"] == c["id"]][0]
    assert state["state"] == "CONFIGURED" and state["secret_version"] == 2  # the new key is not marked verified


def test_app_role_cannot_touch_key_material_or_state_directly(ws):
    from sqlalchemy.exc import DBAPIError
    from udcp.db import tenant_session
    owner, tid, base = ws
    custom(owner, tid, base)
    for sql in ("update platform.secret_versions set ciphertext = null",
                "delete from platform.secret_versions",
                "delete from platform.connections",
                "update platform.connections set state = 'CONNECTED'"):  # bypassing transition(): trigger UT004
        with pytest.raises(DBAPIError):
            with tenant_session(tid) as s:
                s.execute(text(sql))
    assert [x["state"] for x in client.get("/api/v1/connections", headers=h(owner, tid)).json()] == ["CONFIGURED"]


def test_tests_are_rate_limited_per_workspace(ws, user, monkeypatch):
    from udcp import connections
    monkeypatch.setattr(connections, "TEST_LIMIT", 2)
    owner, tid, base = ws
    cid = custom(owner, tid, base)["id"]
    assert run_test(owner, tid, cid)["result"] == "CONNECTED"
    assert run_test(owner, tid, cid)["result"] == "CONNECTED"
    r = client.post(f"/api/v1/connections/{cid}/test", headers=h(owner, tid))
    assert r.status_code == 429 and r.json()["error_code"] == "RATE.TEST_LIMITED"
    other = user()  # another workspace keeps its own budget
    tid2 = workspace(other)
    assert run_test(other, tid2, custom(other, tid2, base)["id"])["result"] == "CONNECTED"


# ---- secret expiry ------------------------------------------------------------------------------------------

def test_expiry_is_stored_listed_and_kept_out_of_the_sealed_secret(ws):
    owner, tid, base = ws
    when = "2030-01-31T00:00:00+00:00"
    body = {"preset": "custom_rest", "name": "exp-" + uuid.uuid4().hex[:6], "auth_type": "bearer",
            "config": {"endpoint": base, "test_path": "/ok"}, "secret": {"value": GOOD, "expires_at": when}}
    c = client.post("/api/v1/connections", headers=h(owner, tid), json=body).json()
    assert c["secret_expires_at"].startswith("2030-01-31")
    assert run_test(owner, tid, c["id"])["result"] == "CONNECTED"
    r = client.put(f"/api/v1/connections/{c['id']}/secret", headers=h(owner, tid), json={"secret": {"value": GOOD}})
    assert r.json()["secret_expires_at"] is None  # a new version carries its own expiry


@pytest.mark.parametrize("when", ["2020-01-01T00:00:00+00:00", "2030-01-01T00:00:00", "2999-01-01T00:00:00+00:00"])
def test_expiry_must_be_future_zoned_and_bounded(ws, when):
    owner, tid, base = ws
    c = custom(owner, tid, base)
    r = client.put(f"/api/v1/connections/{c['id']}/secret", headers=h(owner, tid),
                   json={"secret": {"value": GOOD, "expires_at": when}})
    assert r.json()["error_code"] == "VAL.INVALID_INPUT"


def test_expired_key_is_never_used_and_is_destroyed(ws):
    owner, tid, base = ws
    c = custom(owner, tid, base)
    assert run_test(owner, tid, c["id"])["result"] == "CONNECTED"  # expiry applies from a tested state too
    with system_engine().begin() as s:  # the API refuses past dates, so age the row directly
        s.execute(text("update platform.secret_versions set expires_at = created_at + interval '1 millisecond' "
                       "where connection_id = :c"), {"c": c["id"]})
    calls = len(seen)
    r = client.post(f"/api/v1/connections/{c['id']}/test", headers=h(owner, tid))
    assert r.status_code == 401 and r.json()["error_code"] == "AUTH.EXPIRED"
    assert len(seen) == calls  # no outbound call with the expired key
    got = client.get("/api/v1/connections", headers=h(owner, tid)).json()
    mine = next(x for x in got if x["id"] == c["id"])
    assert mine["state"] == "NOT_CONFIGURED" and mine["secret_hint"] is None
    with system_engine().begin() as s:
        row = s.execute(text("select status, ciphertext from platform.secret_versions where connection_id = :c"),
                        {"c": c["id"]}).one()
        events = s.execute(text("select action from audit.audit_events where target_id = :c"),
                           {"c": c["id"]}).scalars().all()
    assert row.status == "destroyed" and row.ciphertext is None and "secret.expired" in events


def test_concurrent_tests_of_an_expired_key_do_not_deadlock(ws):
    owner, tid, base = ws
    c = custom(owner, tid, base)
    with system_engine().begin() as s:
        s.execute(text("update platform.secret_versions set expires_at = created_at + interval '1 millisecond' "
                       "where connection_id = :c"), {"c": c["id"]})
    codes = []
    ts = [threading.Thread(target=lambda: codes.append(client.post(
        f"/api/v1/connections/{c['id']}/test", headers=h(owner, tid)).json()["error_code"])) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    # one shreds and reports the expiry; the other then finds the connection NOT_CONFIGURED
    assert sorted(codes) == ["AUTH.EXPIRED", "VAL.SECRET_REQUIRED"]


def test_oauth2_client_credentials_fetches_a_token_and_reuses_it(ws):
    owner, tid, base = ws
    body = {"preset": "custom_rest", "name": "o-" + uuid.uuid4().hex[:6], "auth_type": "oauth2",
            "config": {"endpoint": base, "test_path": "/ok", "token_url": base + "/token", "scope": "read"},
            "secret": {"username": "app", "password": "s3cret"}}
    c = client.post("/api/v1/connections", headers=h(owner, tid), json=body).json()
    TOKEN_CALLS.clear()
    assert run_test(owner, tid, c["id"])["result"] == "CONNECTED"
    assert run_test(owner, tid, c["id"])["result"] == "CONNECTED"
    assert len(TOKEN_CALLS) == 1 and TOKEN_CALLS[0]["scope"] == ["read"]  # the token is reused until it expires
    bad = client.post("/api/v1/connections", headers=h(owner, tid), json=body | {
        "name": "o2-" + uuid.uuid4().hex[:6], "secret": {"username": "app", "password": "wrong"}}).json()
    r = run_test(owner, tid, bad["id"])
    assert r["result"] == "AUTH_FAILED" and r["error_code"] == "AUTH.INVALID_CREDENTIALS"
    assert client.post("/api/v1/connections", headers=h(owner, tid), json=body | {
        "config": {"endpoint": base, "test_path": "/ok"}}).status_code == 422  # oauth2 without a token_url


def test_an_outgoing_webhook_is_signed_and_tells_about_finished_refreshes(ws):
    from udcp import notify
    from udcp.provisioning import system_engine
    from udcp.webhooks import signature
    owner, tid, base = ws
    key = "hook-secret-" + "y" * 20
    body = {"preset": "webhook_out", "name": "w-" + uuid.uuid4().hex[:6], "auth_type": "api_key",
            "config": {"endpoint": base + "/hook"}, "secret": {"value": key}}
    assert client.post("/api/v1/connections", headers=h(owner, tid), json=body | {"secret": {"value": "short"}}).status_code == 422
    c = client.post("/api/v1/connections", headers=h(owner, tid), json=body).json()
    HOOKS.clear()
    assert run_test(owner, tid, c["id"])["result"] == "CONNECTED"
    assert HOOKS[0]["sig"] == signature(key, HOOKS[0]["body"]) and json.loads(HOOKS[0]["body"])["event"] == "ping"
    assert client.post(f"/api/v1/connections/{c['id']}/catalog", headers=h(owner, tid)).status_code == 422

    def finish(done):
        did = str(uuid.uuid4())
        with system_engine().begin() as s:
            jid = s.execute(text("""insert into platform.jobs (tenant_id, kind, state, payload, result) values (:t, 'dataset.ingest',
                'COMPLETED', cast(:p as jsonb), '{"version_id": "v1", "rows": 3}') returning id"""),
                            {"t": tid, "p": json.dumps({"dataset_id": did})}).scalar_one()
            oid = s.execute(text("""insert into platform.outbox (tenant_id, aggregate_type, aggregate_id, event_type, payload)
                values (:t, 'job', :j, 'udcp.state.changed', '{"to": "COMPLETED"}') returning id"""), {"t": tid, "j": jid}).scalar_one()
        for _ in range(20):  # other workspaces' events may be queued ahead
            notify.relay()
            if done():
                break
        return did, oid

    for bad in ("http://169.254.169.254/x", "https://169.254.169.254/x", "https://127.0.0.1/x", "https://[::ffff:127.0.0.1]/x", "http://hooks.example.com/x"):
        r = client.post("/api/v1/connections", headers=h(owner, tid), json=body | {"name": "bad", "config": {"endpoint": bad}})
        assert r.json()["error_code"] == "NET.EGRESS_BLOCKED", bad
        r = client.patch(f"/api/v1/connections/{c['id']}", headers=h(owner, tid), json={"config": {"endpoint": bad}})
        assert r.json()["error_code"] == "NET.EGRESS_BLOCKED", bad
    x = HOOKS[0]
    assert abs(int(x["ts"]) - time.time()) < 60 and x["timed"] == signature(key, x["ts"].encode() + b"." + x["body"])
    assert x["timed"] != signature(key, b"1." + x["body"])  # another time does not verify

    HOOKS.clear()
    did, _ = finish(lambda: HOOKS)
    got = [json.loads(x["body"]) for x in HOOKS]
    assert got == [{"id": got[0]["id"], "event": "dataset.refreshed", "dataset_id": did, "version_id": "v1", "rows": 3,
                    "unchanged": False, "at": got[0]["at"]}] and HOOKS[0]["sig"] == signature(key, HOOKS[0]["body"])

    with system_engine().begin() as s:  # the receiver is down: the event is reopened for the next sweep
        s.execute(text("update platform.connections set config = cast(:c as jsonb) where id = :id"),
                  {"c": json.dumps({"endpoint": base + "/hook-down"}), "id": c["id"]})
    HOOKS.clear()
    _, oid = finish(lambda: HOOKS)
    with system_engine().connect() as s:
        assert HOOKS and s.execute(text("select published_at from platform.outbox where id = :o"), {"o": oid}).scalar() is None
        s.execute(text("update platform.outbox set published_at = now() where id = :o"), {"o": oid})
        s.commit()


def test_a_paired_key_goes_in_two_headers_and_not_basic_auth():
    from udcp.connections import _request
    url, headers = _request({"preset": "naver_search", "config": {}, "auth_type": "basic"},
                            {"username": "cid", "password": "csecret"})
    assert url.startswith("https://openapi.naver.com/v1/search/news.json?")
    assert headers["X-Naver-Client-Id"] == "cid" and headers["X-Naver-Client-Secret"] == "csecret"
    assert "Authorization" not in headers


def test_a_directory_source_is_tested_with_the_request_the_import_makes(user, monkeypatch):
    """MOCK provider: one key opens one API of data.go.kr and not the next, so the test asks for the wanted one."""
    asked = []
    monkeypatch.setattr(egress, "get", lambda url, *a, **k: asked.append(url) or egress.Reply(200, b'{"response": {}}'))
    owner = user()
    tid = workspace(owner)
    mk = lambda **b: client.post("/api/v1/connections", headers=h(owner, tid), json=b).json()["id"]  # noqa: E731
    run = lambda cid, path: client.post(f"/api/v1/connections/{cid}/test", headers=h(owner, tid), params={"path": path})  # noqa: E731
    cid = mk(preset="data_go_kr", name="d", secret={"value": "k1234567890abcdefghi"})
    assert run(cid, "/1/Svc/op?a=1").json()["result"] == "CONNECTED" and asked[-1].startswith("https://apis.data.go.kr/1/Svc/op?a=1&serviceKey=")
    assert run(cid, "no-slash").status_code == 422
    # a path without the key's place falls back to the fixed one; other presets keep their own test path
    ecos = mk(preset="bok_ecos", name="e", secret={"value": "k-1234567890"})
    run(ecos, "/StatisticSearch/x")
    assert "StatisticSearch/x" not in asked[-1] and "k-1234567890" in asked[-1]
    own = mk(preset="custom_rest", name="c", auth_type="none", config={"endpoint": "https://api.example.org", "test_path": "/ok"})
    run(own, "/other")
    assert asked[-1] == "https://api.example.org/ok"
