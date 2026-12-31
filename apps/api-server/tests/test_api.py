import logging

import pytest
from fastapi.testclient import TestClient

from udcp.main import app


@app.get("/api/v1/_test/boom")
def boom():
    raise RuntimeError("db password=hunter2 at postgresql://u:hunter2@h/db")


@app.get("/api/v1/_test/no-tenant")
def no_tenant():
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from udcp.db import engine
    with Session(engine) as s, s.begin():  # deliberately skips tenant_session
        s.execute(text("select count(*) from platform.jobs"))


@app.get("/api/v1/_test/db/{what}")
def db_down(what: str):
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import QueuePool

    from udcp.db import engine
    if what == "refused":
        create_engine("postgresql+psycopg://u:hunter2@127.0.0.1:1/x").connect()
    if what == "pool":
        e = create_engine(engine.url, poolclass=QueuePool, pool_size=1, max_overflow=0, pool_timeout=0.05)
        with e.connect():
            e.connect()
    with engine.connect() as c:
        if what == "slow":
            c.execute(text("set statement_timeout = 50"))
            c.execute(text("select pg_sleep(2)"))
        c.execute(text("select cast(:v as jsonb)"), {"v": '{"a": "\\u0000"}'})  # what == "nul"


client = TestClient(app, raise_server_exceptions=False)
TRACE = "0af7651916cd43dd8448eb211c80319c"


def test_health_uses_real_db():
    r = client.get("/api/v1/health")
    assert r.status_code == 200 and r.json()["components"]["postgres"] == "HEALTHY"
    assert len(r.headers["x-trace-id"]) == 32


def test_health_caches_the_db_verdict(monkeypatch):
    """Anonymous probes must not wake Neon on every call (review H3): one DB check per HEALTH_TTL."""
    from udcp import main

    class Down:
        def connect(self):
            raise ConnectionError("db down")
    monkeypatch.setattr(main, "_HEALTH", {"at": float("-inf"), "err": None})  # restored afterwards
    assert client.get("/api/v1/health").status_code == 200
    monkeypatch.setattr(main, "engine", Down())
    assert client.get("/api/v1/health").status_code == 200  # cached verdict: the DB is not touched
    main._HEALTH["at"] = float("-inf")
    assert client.get("/api/v1/health").json()["error_code"] == "DB.CONNECTION_FAILED"


def test_traceparent_is_propagated():
    r = client.get("/api/v1/health", headers={"traceparent": f"00-{TRACE}-b7ad6b7169203331-01"})
    assert r.headers["x-trace-id"] == TRACE


def test_openapi_served_and_framework_errors_use_common_model():
    assert client.get("/api/v1/openapi.json").status_code == 200
    r = client.get("/api/v1/nope")
    assert r.status_code == 404 and r.json()["error_code"] == "VAL.NOT_FOUND"
    assert r.headers["content-type"].startswith("application/problem+json")
    r = client.post("/api/v1/health")
    assert r.status_code == 405 and r.json()["error_code"] == "VAL.METHOD_NOT_ALLOWED"


def test_unexpected_error_does_not_leak(caplog):
    with caplog.at_level(logging.ERROR, logger="udcp"):
        r = client.get("/api/v1/_test/boom", headers={"traceparent": f"00-{TRACE}-b7ad6b7169203331-01"})
    assert r.status_code == 500
    assert r.headers["content-type"].startswith("application/problem+json")
    body = r.json()
    assert body["error_code"] == "INTERNAL.UNEXPECTED" and body["trace_id"] == TRACE
    assert r.headers["x-trace-id"] == TRACE
    assert body["technical_detail"] is None
    assert "hunter2" not in r.text
    assert "hunter2" not in caplog.text and "[REDACTED]" in caplog.text


@pytest.mark.parametrize("what,code,status", [("refused", "DB.CONNECTION_FAILED", 502), ("pool", "DB.CONNECTION_FAILED", 502),
                                              ("slow", "TIMEOUT.READ", 504), ("nul", "VAL.INVALID_INPUT", 422)])
def test_database_trouble_is_named_and_is_no_internal_error(what, code, status, caplog):
    """A sleeping or busy database, or a value it cannot hold, was INTERNAL.UNEXPECTED and mailed the operators."""
    r = client.get(f"/api/v1/_test/db/{what}")
    assert (r.status_code, r.json()["error_code"]) == (status, code)
    assert "hunter2" not in r.text + caplog.text


def test_state_machine_meta():
    assert client.get("/api/v1/meta/state-machines").json()["job"]["initial"] == "QUEUED"


def test_missing_tenant_context_maps_to_common_error():
    # RLS evaluates current_tenant() only when a row is checked; an empty table returns 0 rows without error.
    from conftest import make_tenant, new_job
    new_job(make_tenant())
    r = client.get("/api/v1/_test/no-tenant")
    assert r.status_code == 500 and r.json()["error_code"] == "TENANT.CONTEXT_MISSING"
    assert r.json()["error_message"].startswith("워크스페이스")


def test_egress_ips_are_public_and_parsed_strictly(monkeypatch):
    import pytest
    from udcp import config, main
    assert config.parse_ips("203.0.113.10, 198.51.100.0/29") == ["203.0.113.10", "198.51.100.0/29"]
    with pytest.raises(ValueError):
        config.parse_ips("203.0.113.300")  # a typo fails at start-up instead of misleading customers
    monkeypatch.setattr(main, "EGRESS_IPS", ["203.0.113.10"])
    assert client.get("/api/v1/meta/egress").json() == {"ips": ["203.0.113.10"]}


def test_upload_limit_is_the_servers_own():
    from udcp.datasets import MAX_RAW
    assert client.get("/api/v1/meta/limits").json() == {"upload_bytes": MAX_RAW}


def test_public_status_names_components_only(monkeypatch):
    from udcp import main, worker
    monkeypatch.setattr(main, "_STATUS", {"at": 0.0, "body": None})  # an earlier test's answer is kept for 5 minutes
    worker.alive()
    r = client.get("/api/v1/status")
    assert r.status_code == 200
    body = r.json()
    assert set(body["components"]) == {"api", "database", "cache", "storage", "worker"}
    assert set(body["components"].values()) <= {"UP", "DOWN"} and body["status"] in ("UP", "DEGRADED")
    assert body["components"]["database"] == "UP" and body["components"]["worker"] == "UP"
    assert "environment" not in body and "error" not in r.text.lower()


@pytest.mark.parametrize("code,word", [(200, "UP"), (404, "UP"), (403, "DOWN"), (500, "DOWN")])
def test_storage_is_up_only_when_the_bucket_answers_our_key(monkeypatch, code, word):
    import httpx

    from udcp import main
    monkeypatch.setattr(main, "_STATUS", dict(main._STATUS))  # do not leave the fake verdict in the cache
    monkeypatch.setattr(main.storage, "_call", lambda *a: httpx.Response(code))
    assert main._status_now()["components"]["storage"] == word
