"""Free-plan hard stops (udcp/freetier.py, ADR-0015 §8) against the real Postgres counters (migration 0032).

Every test counts into its own fake month ('zz...', removed by make test-clean), so real counters are never touched.
"""
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from udcp import freetier, storage
from udcp.errors import UdcpError
from udcp.main import app

client = TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def guard(monkeypatch):
    fake = "zz" + uuid.uuid4().hex[:10]
    monkeypatch.setenv("UDCP_FREE_TIER_GUARD", "on")
    monkeypatch.setattr(freetier, "month", lambda counter: fake)
    for name in ("_level", "_full", "_pending"):
        monkeypatch.setattr(freetier, name, {})
    monkeypatch.setattr(freetier, "_flushed", {"t": -1e9})  # every record() flushes at once
    freetier.reserve.set(False)  # importing backup.py sets it for the thread
    yield fake
    freetier.reserve.set(False)


def used(fake: str, counter: str) -> int:
    return freetier._db("select platform.free_used(:m, :c) as v", m=fake, c=counter).v


def refused(fn, *a, code="RATE.FREE_TIER_REACHED", **kw) -> str:
    with pytest.raises(UdcpError) as e:
        fn(*a, **kw)
    assert e.value.code == code
    return e.value.detail


def test_person_then_workspace_then_global_and_a_refusal_adds_nothing(guard, monkeypatch, tenant, other_tenant):
    monkeypatch.setitem(freetier.SHARES, "r2_class_a", (5, 3))
    monkeypatch.setitem(freetier.GLOBAL, "r2_class_a", 7)
    freetier.charge("r2_class_a", 3, tenant, "alice")
    assert "tenant" in refused(freetier.charge, "r2_class_a", 1, tenant, "alice")
    assert used(guard, "r2_class_a") == 3  # the refused unit was rolled back on every row
    freetier.charge("r2_class_a", 2, other_tenant, "alice")  # a second workspace does not grow alice's share
    assert "person" in refused(freetier.charge, "r2_class_a", 1, other_tenant, "alice")
    freetier.charge("r2_class_a", 2, None, "bob")
    refused(freetier.charge, "r2_class_a", 1, None, "carol")  # global cap (seen locally, or by the database)
    assert used(guard, "r2_class_a") == 7


def test_database_down_fails_closed(guard, monkeypatch):
    def down(*a, **kw):
        raise OperationalError("select", {}, Exception("connection refused"))
    monkeypatch.setattr(freetier, "_db", down)
    assert "unavailable" in refused(freetier.charge, "r2_class_b", code="DB.CONNECTION_FAILED")  # retryable, not "next month"
    assert "unavailable" in refused(freetier.check_storage, uuid.uuid4(), 1, code="DB.CONNECTION_FAILED")


def test_guard_off_counts_nothing(monkeypatch):
    monkeypatch.setenv("UDCP_FREE_TIER_GUARD", "off")
    monkeypatch.setattr(freetier, "_db", lambda *a, **kw: pytest.fail("guard off must not touch the counters"))
    freetier.charge("r2_class_a", 10 ** 12)
    freetier.check_storage(uuid.uuid4(), 10 ** 15)


def test_storage_refuses_before_calling_r2(guard, monkeypatch):
    monkeypatch.setattr(httpx, "request", lambda *a, **kw: pytest.fail("R2 must not be called at the cap"))
    freetier._level["r2_class_b"] = (guard, freetier.CLASS_B)  # the HEAD of put() is a class B operation
    refused(storage.put, f"raw/{uuid.uuid4()}/d/v.json", b"x")
    freetier._level["r2_class_a"] = (guard, freetier.CLASS_A)
    refused(storage.keys, "raw/")
    storage_delete_is_free = freetier.S3_CLASS.get("DELETE") is None
    assert storage_delete_is_free


def test_r2_write_is_charged_to_the_workspace_in_its_key(guard, monkeypatch, tenant):
    monkeypatch.setitem(freetier.SHARES, "r2_class_a", (None, 1))
    monkeypatch.setattr(httpx, "request", lambda *a, **kw: httpx.Response(200))
    storage._call("PUT", f"raw/{tenant}/d/1.json", b"x")
    assert "tenant" in refused(storage._call, "PUT", f"data/{tenant}/d/2.jsonl.gz", b"x")


def test_outbound_requests_are_charged_and_stop_at_the_cap(guard, monkeypatch):
    assert freetier._external("example.com") and freetier._external("8.8.8.8")
    assert not any(map(freetier._external, ("valkey", "otel-collector", "10.0.0.5", "127.0.0.1", "metadata.google.internal")))
    freetier._level["egress_bytes"] = (guard, freetier.EGRESS_HARD)
    refused(httpx.get, "https://example.com/")  # refused before any socket is opened
    freetier.reserve.set(True)  # backups and login may still use the reserve
    try:
        monkeypatch.setattr(freetier, "_level", {})
        req = httpx.Request("POST", "https://example.com/v1/metrics", content=b"x" * 1000)
        assert 1000 + freetier.OVERHEAD < freetier._request_bytes(req) < 1000 + freetier.OVERHEAD + 500
    finally:
        freetier.reserve.set(False)


def test_a_full_database_refuses_new_data_and_reads_the_size_once_a_minute(guard, monkeypatch, tenant):
    from udcp import datasets
    monkeypatch.setattr(freetier, "_db_size", {"v": 0, "at": -1e9})
    freetier.check_db()
    size = freetier._db_size["v"]
    assert size > 1_000_000  # the real size of the real database
    monkeypatch.setattr(freetier, "DB_CAP", size)
    assert "database" in refused(freetier.check_db, code=freetier.FULL)
    assert "database" in refused(datasets._take_run_slot, tenant, code=freetier.FULL)
    monkeypatch.setattr(freetier, "_db", lambda *a, **k: 1 / 0)
    assert "database" in refused(freetier.check_db, code=freetier.FULL)  # the cached size, no second read
    freetier._db_size["at"] = -1e9
    refused(freetier.check_db, code=freetier.STORE_DOWN)


def test_storage_cap_counts_the_creator_and_the_platform(guard, monkeypatch, tenant):
    total = freetier._db("select total from platform.stored_bytes_of(null)").total
    monkeypatch.setattr(freetier, "STORAGE_CAP", total + 100)
    freetier.check_storage(tenant, 100)
    assert "r2 storage" in refused(freetier.check_storage, tenant, 101, code=freetier.FULL)
    monkeypatch.setattr(freetier, "STORAGE_PERSON", 10)
    assert "person" in refused(freetier.check_storage, tenant, 11, code="RATE.STORAGE_FULL")


def test_api_responses_are_counted_and_stop_at_soft_and_hard_caps(guard):
    assert client.get("/api/v1/meta/state-machines").status_code == 200
    assert used(guard, "egress_bytes") > 1000  # the state-machine document, counted at the flush
    freetier._level["egress_bytes"] = (guard, freetier.EGRESS_SOFT)
    assert client.get(f"/api/v1/datasets/{uuid.uuid4()}/export.csv").status_code == 503
    assert client.get("/api/v1/meta/egress", headers={"Authorization": "Bearer nx_x"}).status_code == 503
    assert client.get("/api/v1/meta/egress").status_code == 200
    freetier._level["egress_bytes"] = (guard, freetier.EGRESS_HARD)
    r = client.get("/api/v1/meta/egress")
    assert r.status_code == 503 and r.json()["error_code"] == "RATE.FREE_TIER_REACHED"
    assert "다음 달 1일" in r.json()["error_message"]
    assert client.get("/api/v1/health").status_code == 200


async def _person_app(scope, receive, send):
    scope.setdefault("state", {})["free_sub"] = "heavy-user"
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"x" * 4000})


def test_a_person_at_their_share_gets_503_others_do_not(guard, monkeypatch):
    monkeypatch.setitem(freetier.SHARES, "egress_bytes", (3000, None))
    meter = TestClient(freetier.EgressMeter(_person_app))
    assert meter.get("/x").status_code == 200  # this one pushes heavy-user past 3000 bytes
    assert freetier.is_full("egress_bytes", "person", "heavy-user")
    assert meter.get("/x").status_code == 503
    assert not freetier.is_full("egress_bytes", "person", "someone-else")


def test_usage_lists_every_counter(guard):
    names = set(freetier.usage())
    assert {"r2_class_a", "r2_class_b", "egress_bytes", "r2_storage_bytes"} <= names


def test_backup_stops_before_an_upload_that_does_not_fit(guard, monkeypatch):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("backup_guarded", Path(__file__).parents[3] / "scripts/backup.py")
    backup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backup)  # GUARD is read at import: on here (the guard fixture set it)
    assert backup.GUARD
    monkeypatch.setattr(httpx, "request", lambda *a, **kw: pytest.fail("nothing may be sent past a cap"))
    t = {"name": "local", "endpoint": "https://acct.r2.cloudflarestorage.com", "bucket": "b", "access": "a",
         "secret": "s", "region": "auto"}
    total = freetier._db("select total from platform.stored_bytes_of(null)").total
    monkeypatch.setattr(freetier, "STORAGE_CAP", total + 10)
    assert "r2 storage" in refused(backup.s3, t, "PUT", "pg/udcp/x.dump.enc", b"y" * 11, code=freetier.FULL)  # size check first
    freetier._level["r2_class_b"] = (guard, freetier.CLASS_B)
    refused(backup.s3, t, "GET", "pg/udcp/x.dump.enc")


def test_otlp_exporters_are_charged_and_dropped_at_the_cap(guard, monkeypatch):
    import requests
    sent = []
    monkeypatch.setattr(requests.Session, "send", lambda self, req, **kw: sent.append(req) or requests.Response())
    s = freetier.metered_session()
    s.post("https://otlp.example.com/v1/traces", data=b"x" * 2000)
    assert len(sent) == 1 and used(guard, "egress_bytes") > 2000 + freetier.OVERHEAD
    s.post("http://otel-collector:4318/v1/logs", data=b"x")  # compose-internal collector: not egress
    assert len(sent) == 2
    freetier._level["egress_bytes"] = (guard, freetier.EGRESS_HARD)
    assert s.post("https://otlp.example.com/v1/logs", data=b"x").status_code == 400 and len(sent) == 2


async def _token_app(scope, receive, send):
    scope.setdefault("state", {})["free_tenant"] = scope["headers"] and dict(scope["headers"]).get(b"x-t", b"").decode()
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


def test_a_token_over_the_creator_share_closes_only_its_own_workspace(guard, tenant, other_tenant):
    """Review C-1: a token has no sub; the person over the share is the workspace's creator."""
    from types import SimpleNamespace
    freetier._apply("egress_bytes", SimpleNamespace(over="person", total=1), tenant, None, guard)
    assert freetier.is_full("egress_bytes", "tenant", tenant)
    assert not freetier.is_full("egress_bytes", "person", None) and not freetier.is_full("egress_bytes", "person", "")
    meter = TestClient(freetier.EgressMeter(_token_app))
    tok = {"Authorization": "Bearer nx_x"}
    assert meter.get("/x", headers={**tok, "x-t": str(tenant)}).status_code == 503
    assert meter.get("/x", headers={**tok, "x-t": str(other_tenant)}).status_code == 200
    assert meter.get("/x").status_code == 200  # anonymous


def test_heavy_requests_are_limited_per_process_and_streams_count_as_they_go(guard, monkeypatch):
    seen = []

    async def slow_export(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        for _ in range(3):
            await send({"type": "http.response.body", "body": b"x" * freetier.STREAM_FLUSH, "more_body": True})
            seen.append(used(guard, "egress_bytes"))
        await send({"type": "http.response.body", "body": b""})
    assert TestClient(freetier.EgressMeter(slow_export)).get("/api/v1/datasets/d/export.csv").status_code == 200
    assert seen[0] > 0 and seen[0] < seen[1] < seen[2]  # recorded while streaming, not only at the end
    freetier._heavy["n"] = freetier.HEAVY_SLOTS  # two downloads already running in this process
    try:
        r = TestClient(freetier.EgressMeter(slow_export)).get("/api/v1/datasets/d/export.csv")
        assert r.status_code == 429 and r.json()["error_code"] == "RATE.LIMITED"
    finally:
        freetier._heavy["n"] = 0


def test_a_restarted_process_reads_the_level_and_refuses_if_it_cannot(guard, monkeypatch):
    freetier._db("select * from platform.free_charge(:m, 'egress_bytes', :n, false, null, null, null, null, null)",
                 m=guard, n=freetier.EGRESS_HARD)
    monkeypatch.setattr(freetier, "_level", {})  # fresh process: nothing cached
    monkeypatch.setattr(freetier, "_level_at", {})
    assert client.get("/api/v1/meta/egress").status_code == 503
    assert client.get("/api/v1/health").status_code == 200

    def down(*a, **kw):
        raise OperationalError("select", {}, Exception("down"))
    monkeypatch.setattr(freetier, "_db", down)
    monkeypatch.setattr(freetier, "_level_at", {})
    assert client.get("/api/v1/meta/egress").status_code == 502  # level unreadable: refuse, "try again", not "next month"


def test_anonymous_cheap_calls_are_limited_per_ip(guard, monkeypatch):
    monkeypatch.setattr(freetier, "IP_RATE", 2)
    monkeypatch.setattr(freetier, "_ip_ok", lambda scope, n=iter(range(10)): next(n) < 2)
    codes = [client.get("/api/v1/health").status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_class_b_has_a_workspace_share(guard, monkeypatch, tenant):
    monkeypatch.setitem(freetier.SHARES, "r2_class_b", (None, 2))
    freetier.charge_s3("GET", tenant)
    freetier.charge_s3("GET", tenant)
    assert "tenant" in refused(freetier.charge_s3, "GET", tenant)


def test_connection_tests_are_limited_per_person(monkeypatch):
    from udcp import connections, ratelimit
    calls = []
    monkeypatch.setattr(ratelimit, "take", lambda key, name, limit, window: calls.append(str(key)) or not str(key).startswith("person:"))
    with pytest.raises(UdcpError) as e:
        connections._take_test_slot(uuid.uuid4(), "alice")
    assert e.value.code == "RATE.TEST_LIMITED" and calls[-1] == "person:alice"


def test_render_defaults_and_utc_month():
    from datetime import datetime, timezone
    assert (freetier.EGRESS_SOFT, freetier.EGRESS_HARD, freetier.EGRESS_RESERVE) == (3000 * freetier.MB, 3500 * freetier.MB, 4000 * freetier.MB)
    assert freetier.SHARES["egress_bytes"] == (200 * freetier.MB, 200 * freetier.MB)
    assert freetier.month("egress_bytes") == freetier.month("r2_class_a") == datetime.now(timezone.utc).strftime("%Y%m")


def test_metrics_push_never_reads_postgres(guard, monkeypatch):
    from udcp import metrics
    freetier._level["egress_bytes"] = (guard, freetier.EGRESS_HARD // 2)
    monkeypatch.setattr(freetier, "_db", lambda *a, **kw: pytest.fail("a push must let Neon sleep"))
    gauges = {m["name"]: m["gauge"]["dataPoints"][0]["asDouble"] for m in metrics.worker() if "gauge" in m}
    assert gauges["udcp_free_egress_bytes_ratio"] == 0.5
