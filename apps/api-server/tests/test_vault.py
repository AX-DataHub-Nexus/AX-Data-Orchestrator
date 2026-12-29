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


def _k(kid):
    return kid + ":" + base64.b64encode(os.urandom(32)).decode()


def _kek_file(tmp_path, monkeypatch, body, mode=0o400):
    p = tmp_path / "kek"
    p.unlink(missing_ok=True)  # the previous one is 0400
    p.write_text(body)
    p.chmod(mode)
    monkeypatch.setenv("UDCP_KEK_FILE", str(p))
    monkeypatch.delenv("UDCP_VAULT_KEYS_PRODUCTION", raising=False)
    return p


def test_production_keyring_loads_from_the_file_and_old_keys_still_decrypt(tmp_path, monkeypatch):
    """ADR-0015 §4 rotation: a secret sealed under p-k1 still opens after p-k2 becomes current, and rewraps to p-k2."""
    old = _k("p-k1")
    _kek_file(tmp_path, monkeypatch, old + "\n")
    s = vault.seal({"v": "x"}, vault.aad(T, C, 1, env="production"), env="production")
    assert s.kek_id == "p-k1"
    _kek_file(tmp_path, monkeypatch, _k("p-k2") + "," + old)
    vault.keyring.cache_clear()
    assert [k for k, _ in vault.keyring("production")] == ["p-k2", "p-k1"]
    assert vault.unseal(s, vault.aad(T, C, 1, env="production"), env="production") == {"v": "x"}
    r = vault.rewrap(s, vault.aad(T, C, 1, env="production"), env="production")
    assert r.kek_id == "p-k2" and vault.unseal(r, vault.aad(T, C, 1, env="production"), env="production") == {"v": "x"}
    _kek_file(tmp_path, monkeypatch, _k("p-k3"))  # old key retired too early: the old secret no longer opens
    vault.keyring.cache_clear()
    with pytest.raises(vault.VaultError):
        vault.unseal(s, vault.aad(T, C, 1, env="production"), env="production")


def test_production_refuses_a_missing_kek_file(tmp_path, monkeypatch):
    monkeypatch.setenv("UDCP_KEK_FILE", str(tmp_path / "absent"))
    monkeypatch.delenv("UDCP_VAULT_KEYS_PRODUCTION", raising=False)
    with pytest.raises(vault.VaultError, match="missing"):
        vault.keyring("production")


@pytest.mark.parametrize("body,match", [
    ("", "not set"),
    ("dev-k1:" + base64.b64encode(b"k" * 32).decode(), "development key"),
    ("p-k1:not-base64!", "256-bit"),
])
def test_production_refuses_an_empty_dev_or_bad_kek_file(tmp_path, monkeypatch, body, match):
    _kek_file(tmp_path, monkeypatch, body)
    with pytest.raises(vault.VaultError, match=match):
        vault.keyring("production")


def test_production_refuses_a_kek_file_others_can_read(tmp_path, monkeypatch):
    _kek_file(tmp_path, monkeypatch, _k("p-k1"), mode=0o444)
    with pytest.raises(vault.VaultError, match="0400"):
        vault.keyring("production")


def test_production_refuses_the_env_keyring_even_with_a_good_file(tmp_path, monkeypatch):
    _kek_file(tmp_path, monkeypatch, _k("p-k1"))
    monkeypatch.setenv("UDCP_VAULT_KEYS_PRODUCTION", _k("p-k1"))
    with pytest.raises(vault.VaultError, match="UDCP_KEK_FILE"):
        vault.keyring("production")


def test_production_boot_check_passes_with_only_the_file(tmp_path, monkeypatch):
    _kek_file(tmp_path, monkeypatch, _k("p-k1"))
    for e in ("STAGING", "DEVELOPMENT"):
        monkeypatch.delenv(f"UDCP_VAULT_KEYS_{e}", raising=False)
    vault.check_environment("production")


def test_kek_ok_reports_a_keyring_that_does_not_load(monkeypatch):
    assert vault.kek_ok() == 1.0
    monkeypatch.delenv("UDCP_VAULT_KEYS_DEVELOPMENT")
    vault.keyring.cache_clear()
    assert vault.kek_ok() == 0.0


@pytest.mark.parametrize("bad", ["{k}", "{k}:p-k1"])  # no kid, or kid and key swapped
def test_a_malformed_entry_never_echoes_the_key(tmp_path, monkeypatch, bad):
    k = base64.b64encode(os.urandom(32)).decode()
    _kek_file(tmp_path, monkeypatch, _k("p-k0") + "," + bad.format(k=k))
    with pytest.raises(vault.VaultError, match="#2") as e:
        vault.keyring("production")
    assert k not in str(e.value) and k[:8] not in str(e.value)


def test_production_refuses_a_symlinked_or_binary_kek_file(tmp_path, monkeypatch):
    real = _kek_file(tmp_path, monkeypatch, _k("p-k1"))
    link = tmp_path / "link"
    link.symlink_to(real)
    monkeypatch.setenv("UDCP_KEK_FILE", str(link))
    with pytest.raises(vault.VaultError, match="missing"):
        vault.keyring("production")
    real.unlink()
    real.write_bytes(b"\xff\xfe" + os.urandom(16))
    real.chmod(0o400)
    monkeypatch.setenv("UDCP_KEK_FILE", str(real))
    with pytest.raises(vault.VaultError, match="text") as e:
        vault.keyring("production")
    assert "\\x" not in str(e.value)


@pytest.fixture
def render(tmp_path, monkeypatch):
    """ADR-0016 §6: Render's /etc/secrets is tmp_path; the file looks owned by another user (Render writes it)."""
    monkeypatch.setattr(vault, "RENDER_SECRETS", str(tmp_path.resolve()) + "/")
    monkeypatch.setattr(vault, "APP_ENV", "production")
    monkeypatch.setenv("UDCP_SECRET_SOURCE", "render")
    uid = os.geteuid()
    monkeypatch.setattr(vault.os, "geteuid", lambda: uid + 1)

    def put(name="udcp_kek", mode=0o440, where=tmp_path):
        p = where / name
        p.write_text("s3cret")
        p.chmod(mode)
        return str(p)
    return put


def test_render_secret_file_group_readable_and_foreign_owned_passes_only_in_render_mode(render, monkeypatch):
    p = render()
    assert vault.read_secret_file(p, "UDCP_KEK_FILE") == b"s3cret"
    monkeypatch.delenv("UDCP_SECRET_SOURCE")  # same file without the render switch: the strict checks
    with pytest.raises(vault.VaultError, match="0400"):
        vault.read_secret_file(p, "UDCP_KEK_FILE")
    monkeypatch.setenv("UDCP_SECRET_SOURCE", "render")
    monkeypatch.setattr(vault, "APP_ENV", "staging")  # render switch outside production: strict
    with pytest.raises(vault.VaultError, match="0400"):
        vault.read_secret_file(p, "UDCP_KEK_FILE")


@pytest.mark.parametrize("mode", [0o444, 0o460, 0o404, 0o640 | 0o002])
def test_render_secret_file_open_to_others_or_group_writable_is_refused(render, mode):
    with pytest.raises(vault.VaultError, match="0440"):
        vault.read_secret_file(render(mode=mode), "UDCP_KEK_FILE")


def test_render_secret_file_outside_the_secrets_dir_is_strict(render, tmp_path_factory):
    p = render(where=tmp_path_factory.mktemp("elsewhere"))
    with pytest.raises(vault.VaultError, match="0400"):
        vault.read_secret_file(p, "UDCP_KEK_FILE")


def test_render_symlink_is_followed_only_inside_the_secrets_dir(render, tmp_path, tmp_path_factory):
    inside = tmp_path / "link"
    inside.symlink_to(render("real"))
    assert vault.read_secret_file(str(inside), "UDCP_KEK_FILE") == b"s3cret"
    outside = tmp_path / "out"
    outside.symlink_to(render(where=tmp_path_factory.mktemp("elsewhere")))
    with pytest.raises(vault.VaultError, match="missing"):  # strict path: O_NOFOLLOW refuses the link
        vault.read_secret_file(str(outside), "UDCP_KEK_FILE")
    with pytest.raises(vault.VaultError, match="missing"):  # ../ out of the dir is not "under" it
        vault.read_secret_file(str(tmp_path / ".." / "x"), "UDCP_KEK_FILE")


def test_render_mode_still_refuses_the_env_keyring(render, monkeypatch):
    monkeypatch.setenv("UDCP_KEK_FILE", render())
    monkeypatch.setenv("UDCP_VAULT_KEYS_PRODUCTION", _k("p-k1"))
    with pytest.raises(vault.VaultError, match="not an environment variable"):
        vault.keyring("production")
