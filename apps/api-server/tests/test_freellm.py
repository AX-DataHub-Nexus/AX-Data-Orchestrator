"""FreeLLMAPI router backup target (udcp.freellm): the router's own HTTP contract against the real local object store."""
import os
import uuid

import pytest
from fastapi.testclient import TestClient

from udcp import freellm, main, storage
from udcp.main import app

client = TestClient(app, raise_server_exceptions=False)
TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def backup(monkeypatch):
    monkeypatch.setenv("UDCP_FREELLM_BACKUP_TOKEN", TOKEN)
    key = f"system/freellm/zz_test_{uuid.uuid4().hex}"
    monkeypatch.setattr(freellm, "KEY", key)
    monkeypatch.setattr(freellm, "RATE", 1000)
    yield key
    storage.delete(key)


def test_unset_or_weak_token_hides_the_route(monkeypatch):
    monkeypatch.delenv("UDCP_FREELLM_BACKUP_TOKEN", raising=False)
    assert client.get(freellm.PATH).status_code == 404
    assert client.get(freellm.PATH, headers=AUTH).status_code == 503  # the router must not read it as "no backup"
    monkeypatch.setenv("UDCP_FREELLM_BACKUP_TOKEN", "short")
    assert client.put(freellm.PATH, content=b"x").status_code == 404
    assert client.put(freellm.PATH, headers={"Authorization": "Bearer short"}, content=b"x").status_code == 503


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN},
                                     {"Authorization": f"Bearer {TOKEN[:-1]}"}])
def test_wrong_or_missing_token_is_401(backup, headers):
    assert client.get(freellm.PATH, headers=headers).status_code == 401
    r = client.put(freellm.PATH, headers=headers, content=b"blob")
    assert r.status_code == 401 and r.json()["error_code"] == "AUTH.UNAUTHENTICATED"


def test_roundtrip_and_no_backup_yet(backup):
    assert client.get(freellm.PATH, headers=AUTH).status_code == 404  # the router reads 404 as "no backup yet"
    blob = b"FAPIBK1\0" + os.urandom(4096)
    assert client.put(freellm.PATH, headers=AUTH | {"Content-Type": "application/octet-stream"}, content=blob).status_code == 204
    r = client.get(freellm.PATH, headers=AUTH)
    assert r.status_code == 200 and r.content == blob
    assert client.put(freellm.PATH, headers=AUTH, content=b"newer").status_code == 204  # overwritten in place
    assert client.get(freellm.PATH, headers=AUTH).content == b"newer"


def test_size_cap_and_empty_body(backup, monkeypatch):
    monkeypatch.setattr(freellm, "MAX_BACKUP", 10)
    assert client.put(freellm.PATH, headers=AUTH, content=b"x" * 11).status_code == 413
    assert client.put(freellm.PATH, headers=AUTH, content=b"x" * (main.MAX_BODY + 1)).status_code == 413  # BodyLimit
    assert client.put(freellm.PATH, headers=AUTH, content=b"").status_code == 422


def test_rate_limited(backup, monkeypatch):
    monkeypatch.setattr(freellm, "RATE", 0)
    assert client.get(freellm.PATH, headers=AUTH).status_code == 429


def test_origin_lock_lets_only_the_backup_path_through(backup, monkeypatch):
    monkeypatch.setattr(main, "ORIGIN_SECRET", b"o" * 40)
    assert client.get(freellm.PATH, headers=AUTH).status_code == 404  # reached the route: no backup yet
    assert client.get(freellm.PATH, headers={}).status_code == 401
    assert client.get(freellm.PATH + "/x", headers=AUTH).json()["error_code"] == "VAL.NOT_FOUND"
    assert client.get("/api/v1/meta/state-machines", headers=AUTH).status_code == 404


def test_overwrite_refuses_tenant_keys():
    with pytest.raises(ValueError):
        storage.overwrite(f"raw/{uuid.uuid4()}/x", b"x")


def test_hidden_from_openapi():
    assert freellm.PATH not in app.openapi()["paths"]
