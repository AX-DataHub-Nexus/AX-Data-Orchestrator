"""Secrets Vault envelope encryption (docs/security §3). Pure crypto; no mocks of the cipher."""
import base64
import os
import uuid

import pytest

from udcp import vault

T, C = uuid.uuid4(), uuid.uuid4()


@pytest.fixture(autouse=True)
def fresh_keyring():
    vault.keyring.cache_clear()
    yield
    vault.keyring.cache_clear()


def test_round_trip_and_nothing_plain_in_the_sealed_parts():
    s = vault.seal({"value": "sk-ant-canary-123"}, vault.aad(T, C, 1))
    assert vault.unseal(s, vault.aad(T, C, 1)) == {"value": "sk-ant-canary-123"}
    assert b"canary" not in s.ciphertext and b"canary" not in s.wrapped_dek
    kek = vault.keyring()[0][1]
    assert kek not in s.wrapped_dek and kek not in s.ciphertext


@pytest.mark.parametrize("other", [
    lambda: vault.aad(uuid.uuid4(), C, 1),          # copied to another tenant
    lambda: vault.aad(T, uuid.uuid4(), 1),          # moved to another connection
    lambda: vault.aad(T, C, 2),                     # replayed as another version
    lambda: vault.aad(T, C, 1, env="staging"),      # carried to another environment
])
def test_sealed_secret_is_bound_to_its_context(other):
    s = vault.seal({"value": "x"}, vault.aad(T, C, 1))
    with pytest.raises(vault.VaultError):
        vault.unseal(s, other())


def test_other_environment_cannot_open_development_secrets(monkeypatch):
    monkeypatch.setenv("UDCP_VAULT_KEYS_STAGING", "stg-k1:" + base64.b64encode(os.urandom(32)).decode())
    s = vault.seal({"value": "x"}, vault.aad(T, C, 1))
    with pytest.raises(vault.VaultError):
        vault.unseal(s, vault.aad(T, C, 1), env="staging")


def test_production_refuses_an_environment_keyring(monkeypatch):
    monkeypatch.setenv("UDCP_VAULT_KEYS_PRODUCTION", "prod-k1:" + base64.b64encode(os.urandom(32)).decode())
    with pytest.raises(vault.VaultError):
        vault.keyring("production")


def test_bad_keyring_entries_rejected(monkeypatch):
    monkeypatch.setenv("UDCP_VAULT_KEYS_STAGING", "short:" + base64.b64encode(b"x" * 16).decode())
    with pytest.raises(vault.VaultError):
        vault.keyring("staging")


def test_kek_rotation_rewraps_only_the_dek(monkeypatch):
    s = vault.seal({"value": "x"}, vault.aad(T, C, 1))
    old = os.environ["UDCP_VAULT_KEYS_DEVELOPMENT"]
    monkeypatch.setenv("UDCP_VAULT_KEYS_DEVELOPMENT", "new-k2:" + base64.b64encode(os.urandom(32)).decode() + "," + old)
    vault.keyring.cache_clear()
    r = vault.rewrap(s, vault.aad(T, C, 1))
    assert r.kek_id == "new-k2" and r.ciphertext == s.ciphertext and r.wrapped_dek != s.wrapped_dek
    assert vault.unseal(r, vault.aad(T, C, 1)) == {"value": "x"}


def test_hint_masks_short_values_fully():
    assert vault.hint({"value": "short-key"}) == "••••••••"
    assert vault.hint({"value": "k" * 28 + "WXYZ"}) == "••••WXYZ"
    assert vault.hint({"username": "me", "password": "pw"}) == "••••••••"


def test_startup_check_passes_with_only_this_environment_keyring(monkeypatch):
    for e in ("STAGING", "PRODUCTION"):
        monkeypatch.delenv(f"UDCP_VAULT_KEYS_{e}", raising=False)
    vault.check_environment("development")


@pytest.mark.parametrize("foreign", ["STAGING", "PRODUCTION"])
def test_startup_check_refuses_another_environment_keyring(monkeypatch, foreign):
    monkeypatch.setenv(f"UDCP_VAULT_KEYS_{foreign}", "x-k1:" + base64.b64encode(os.urandom(32)).decode())
    with pytest.raises(vault.VaultError, match=foreign.lower()):
        vault.check_environment("development")


def test_startup_check_refuses_a_missing_keyring(monkeypatch):
    for e in ("STAGING", "DEVELOPMENT", "PRODUCTION"):
        monkeypatch.delenv(f"UDCP_VAULT_KEYS_{e}", raising=False)
    with pytest.raises(vault.VaultError, match="not set"):
        vault.check_environment("staging")


def test_app_boot_runs_the_check(monkeypatch):
    from fastapi.testclient import TestClient
    from udcp.main import app
    monkeypatch.setenv("UDCP_VAULT_KEYS_PRODUCTION", "p-k1:" + base64.b64encode(os.urandom(32)).decode())
    with pytest.raises(vault.VaultError):
        with TestClient(app):
            pass


def test_transit_wraps_deks_and_keeps_the_aad_binding(monkeypatch):
    """MOCK Transit server (same HTTP API as OpenBao/Vault Transit). A real OpenBao/KMS run is SKIPPED until one exists."""
    import base64
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    kek, calls = AESGCM.generate_key(bit_length=256), []

    class Transit(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, self.headers.get("X-Vault-Token")))
            ad = base64.b64decode(body["associated_data"])
            try:
                if "/encrypt/" in self.path:
                    n = os.urandom(12)
                    out = {"ciphertext": "vault:v1:" + base64.b64encode(n + AESGCM(kek).encrypt(n, base64.b64decode(body["plaintext"]), ad)).decode()}
                else:
                    blob = base64.b64decode(body["ciphertext"].removeprefix("vault:v1:"))
                    out = {"plaintext": base64.b64encode(AESGCM(kek).decrypt(blob[:12], blob[12:], ad)).decode()}
                code, data = 200, json.dumps({"data": out}).encode()
            except Exception:
                code, data = 400, b'{"errors":["cipher: message authentication failed"]}'
            self.send_response(code)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Transit)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("UDCP_TRANSIT_ADDR", f"http://127.0.0.1:{srv.server_address[1]}")
        monkeypatch.setenv("UDCP_TRANSIT_TOKEN", "mock-token")
        monkeypatch.setenv("UDCP_TRANSIT_KEY", "udcp-kek")
        old = vault.seal({"password": "before"}, b"t:c:development:1")  # an env-keyring secret, migrated below
        s = vault.seal({"password": "pw"}, b"t:c:production:1", env="production")
        assert s.kek_id == "transit:udcp-kek" and s.wrapped_dek.startswith(b"vault:v1:")
        assert vault.unseal(s, b"t:c:production:1", env="production") == {"password": "pw"}
        with pytest.raises(vault.VaultError):
            vault.unseal(s, b"other:c:production:1", env="production")  # AAD still binds tenant/connection/version
        assert vault.unseal(vault.rewrap(old, b"t:c:development:1"), b"t:c:development:1") == {"password": "before"}
        monkeypatch.delenv("UDCP_VAULT_KEYS_DEVELOPMENT")
        vault.check_environment("production")  # production boots with Transit and no env keyring
        assert all(tok == "mock-token" for _, tok in calls)
        monkeypatch.setenv("UDCP_TRANSIT_ADDR", "http://kms.example.com")
        with pytest.raises(vault.VaultError, match="https"):
            vault.seal({}, b"x")
    finally:
        srv.shutdown()


def test_real_openbao_transit_wraps_and_binds_aad(monkeypatch):
    """REAL OpenBao (make fixtures: openbao-fixture). SKIPPED when it is not running."""
    import httpx
    port, token = os.environ.get("OPENBAO_FIXTURE_PORT", "18200"), os.environ.get("OPENBAO_FIXTURE_TOKEN")
    addr = f"http://127.0.0.1:{port}"
    try:
        httpx.get(f"{addr}/v1/sys/health", timeout=2).raise_for_status()
    except httpx.HTTPError:
        pytest.skip("SKIPPED: OpenBao fixture not running (make fixtures)")
    if not token:
        pytest.skip("SKIPPED: OPENBAO_FIXTURE_TOKEN missing (make env)")
    h = {"X-Vault-Token": token}
    httpx.post(f"{addr}/v1/sys/mounts/transit", json={"type": "transit"}, headers=h)  # 400 when already mounted
    key = "udcp-kek-" + os.urandom(4).hex()
    httpx.post(f"{addr}/v1/transit/keys/{key}", json={"type": "aes256-gcm96"}, headers=h).raise_for_status()
    monkeypatch.setenv("UDCP_TRANSIT_ADDR", addr)
    monkeypatch.setenv("UDCP_TRANSIT_TOKEN", token)
    monkeypatch.setenv("UDCP_TRANSIT_KEY", key)
    old = vault.seal({"password": "before"}, b"t:c:development:1")  # env keyring secret, moved to Transit below
    s = vault.seal({"password": "pw"}, b"t:c:production:1", env="production")
    assert s.kek_id == f"transit:{key}" and s.wrapped_dek.startswith(b"vault:v1:")
    assert vault.unseal(s, b"t:c:production:1", env="production") == {"password": "pw"}
    with pytest.raises(vault.VaultError):
        vault.unseal(s, b"other:c:production:1", env="production")  # the real server enforces the AAD binding
    moved = vault.rewrap(old, b"t:c:development:1")
    assert moved.kek_id == f"transit:{key}" and vault.unseal(moved, b"t:c:development:1") == {"password": "before"}
    monkeypatch.setenv("UDCP_TRANSIT_TOKEN", "wrong-token")
    with pytest.raises(vault.VaultError):
        vault.unseal(s, b"t:c:production:1", env="production")  # a bad token cannot unwrap


def test_rewrap_job_moves_stored_keys_to_the_new_kek(monkeypatch):
    """Real DB: a connection secret and an AI key sealed under the old KEK move to the new one; contents unchanged."""

    from sqlalchemy import text

    from udcp import rekey
    from udcp.assistant import _aad
    from udcp.db import tenant_session

    from conftest import make_tenant
    tid, kid = make_tenant(), uuid.uuid4()
    with tenant_session(tid) as s:
        cid = s.execute(text("insert into platform.connections (tenant_id, preset, name, auth_type, config, created_by) "
                             "values (:t, 'postgres', 'rk', 'basic', '{}'::jsonb, 'test') returning id"), {"t": tid}).scalar_one()
        a = vault.seal({"password": "pw"}, vault.aad(tid, cid, 1))
        s.execute(text("insert into platform.secret_versions (tenant_id, connection_id, version, status, environment, kek_id, "
                       "wrapped_dek, ciphertext, created_by) values (:t, :c, 1, 'current', 'development', :k, :w, :ct, 'test')"),
                  {"t": tid, "c": cid, "k": a.kek_id, "w": a.wrapped_dek, "ct": a.ciphertext})
        b = vault.seal({"key": "sk-x"}, _aad(tid, "openai", kid))
        s.execute(text("insert into platform.ai_keys (tenant_id, provider, key_id, kek_id, wrapped_dek, ciphertext, hint, created_by) "
                       "values (:t, 'openai', :v, :k, :w, :ct, '…x', 'test')"),
                  {"t": tid, "v": kid, "k": b.kek_id, "w": b.wrapped_dek, "ct": b.ciphertext})
    old = os.environ["UDCP_VAULT_KEYS_DEVELOPMENT"]
    monkeypatch.setenv("UDCP_VAULT_KEYS_DEVELOPMENT", "rot-k9:" + base64.b64encode(os.urandom(32)).decode() + "," + old)
    vault.keyring.cache_clear()
    try:
        assert rekey.rewrap_tenant(tid) == (2, 0) and rekey.rewrap_tenant(tid) == (0, 0)  # a second run has nothing left
        with tenant_session(tid) as s:
            v = s.execute(text("select kek_id, wrapped_dek, ciphertext from platform.secret_versions where connection_id = :c"), {"c": cid}).one()
            k = s.execute(text("select kek_id, wrapped_dek, ciphertext from platform.ai_keys")).one()
        assert v.kek_id == k.kek_id == "rot-k9"
        assert vault.unseal(vault.Sealed(v.kek_id, bytes(v.wrapped_dek), bytes(v.ciphertext)), vault.aad(tid, cid, 1)) == {"password": "pw"}
        assert vault.unseal(vault.Sealed(k.kek_id, bytes(k.wrapped_dek), bytes(k.ciphertext)), _aad(tid, "openai", kid)) == {"key": "sk-x"}
    finally:
        monkeypatch.setenv("UDCP_VAULT_KEYS_DEVELOPMENT", old)
        vault.keyring.cache_clear()


def test_transit_health_renews_the_token_and_reports_a_sealed_kms(monkeypatch):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    state = {"sealed": False, "renewals": 0, "token_ok": True}

    class Bao(BaseHTTPRequestHandler):  # MOCK OpenBao: renew-self and seal-status only
        def _send(self, code, body):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            state["renewals"] += self.headers["X-Vault-Token"] == "mock-token"
            self._send(200 if state["token_ok"] else 403, {})

        def do_GET(self):
            self._send(200, {"sealed": state["sealed"]})

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Bao)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert vault.transit_ok() is None  # no Transit: nothing to report
        monkeypatch.setenv("UDCP_TRANSIT_ADDR", f"http://127.0.0.1:{srv.server_address[1]}")
        monkeypatch.setenv("UDCP_TRANSIT_TOKEN", "mock-token")
        monkeypatch.setenv("UDCP_TRANSIT_KEY", "udcp-kek")
        monkeypatch.setattr(vault, "_renewed", [0.0])
        assert vault.transit_ok() == 1.0 and state["renewals"] == 1
        assert vault.transit_ok() == 1.0 and state["renewals"] == 1  # once an hour, not every push
        state["sealed"] = True
        assert vault.transit_ok() == 0.0
        state["sealed"], state["token_ok"] = False, False
        monkeypatch.setattr(vault, "_renewed", [0.0])
        assert vault.transit_ok() == 0.0  # a token that no longer renews alerts before it expires
    finally:
        srv.shutdown()
