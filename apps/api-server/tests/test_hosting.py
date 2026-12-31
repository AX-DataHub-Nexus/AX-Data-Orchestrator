"""ADR-0016 hosting switches: liveness without the DB, the origin lock, the shared memory semaphore, NullPool."""
import os
import subprocess
import sys
import threading
from contextlib import contextmanager

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from udcp import datasets, main
from udcp.main import app

client = TestClient(app, raise_server_exceptions=False)
SECRET = "o" * 40


def test_livez_touches_no_db(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("livez must not touch the DB")
    monkeypatch.setattr(main.engine, "connect", boom)
    r = client.get("/api/v1/livez")
    assert r.status_code == 200 and r.json() == {"status": "UP"}


@pytest.mark.parametrize("headers", [{}, {"X-Origin-Auth": "wrong"}, {"X-Origin-Auth": SECRET[:-1]}])
def test_origin_lock_hides_everything_without_the_secret(monkeypatch, headers):
    monkeypatch.setattr(main, "ORIGIN_SECRET", SECRET.encode())
    r = client.get("/api/v1/meta/state-machines", headers=headers)
    assert r.status_code == 404 and r.json()["error_code"] == "VAL.NOT_FOUND"
    assert client.get("/api/v1/livez", headers=headers).status_code == 200  # the uptime probe stays open


def test_origin_lock_passes_the_right_secret_and_is_off_without_one(monkeypatch):
    assert client.get("/api/v1/meta/state-machines").status_code == 200  # no secret set: no lock
    monkeypatch.setattr(main, "ORIGIN_SECRET", SECRET.encode())
    assert client.get("/api/v1/meta/state-machines", headers={"X-Origin-Auth": SECRET}).status_code == 200


def _seen_client(secret: bytes, headers: list[tuple[bytes, bytes]]):
    import asyncio
    seen = {}

    async def inner(scope, receive, send):
        seen["client"] = scope["client"]
    old = main.ORIGIN_SECRET
    main.ORIGIN_SECRET = secret
    try:
        asyncio.run(main.OriginLock(inner)({"type": "http", "path": "/api/v1/x", "headers": headers,
                                            "client": ("10.0.0.9", 1234)}, None, None))
    finally:
        main.ORIGIN_SECRET = old
    return seen.get("client")


def test_client_ip_is_trusted_only_behind_the_origin_lock():
    auth = (b"x-origin-auth", SECRET.encode())
    assert _seen_client(SECRET.encode(), [auth, (b"x-client-ip", b"203.0.113.5")]) == ("203.0.113.5", 0)
    assert _seen_client(b"", [(b"x-client-ip", b"203.0.113.5")]) == ("10.0.0.9", 1234)  # no lock: header ignored
    assert _seen_client(SECRET.encode(), [auth, (b"x-client-ip", b"not-an-ip")]) == ("10.0.0.9", 1234)


def test_production_refuses_to_start_without_a_strong_origin_secret(monkeypatch):
    monkeypatch.setattr(main, "APP_ENV", "production")
    monkeypatch.delenv("UDCP_SECRET_SOURCE", raising=False)  # no host exception: every production start needs it
    monkeypatch.delenv("RENDER", raising=False)
    for weak in (b"", b"short"):
        monkeypatch.setattr(main, "ORIGIN_SECRET", weak)
        with pytest.raises(RuntimeError, match="UDCP_ORIGIN_SECRET"):
            main.check_origin_lock()
    monkeypatch.setattr(main, "ORIGIN_SECRET", SECRET.encode())
    main.check_origin_lock()
    monkeypatch.setattr(main, "APP_ENV", "development")
    monkeypatch.setattr(main, "ORIGIN_SECRET", b"")
    main.check_origin_lock()  # development starts without one


class _Rows:
    def execute(self, *_a, **_k):
        return self

    def one_or_none(self):  # no version of this job yet
        return None

    def mappings(self):
        return _Dataset()


class _Dataset:
    def one_or_none(self):
        return {"source": {"pipeline_id": "p"}, "brief_id": None}


def test_ingest_waits_for_the_heavy_slot_that_xlsx_export_shares(monkeypatch):
    @contextmanager
    def session(*_a, **_k):
        yield _Rows()
    monkeypatch.setattr(datasets, "tenant_session", session)
    monkeypatch.setattr(datasets, "brief_fields", lambda *_: None)
    monkeypatch.setattr(datasets, "_from_pipeline", lambda *_: ([], b"", False))
    monkeypatch.setattr(datasets, "_store", lambda *_: {"ok": True})
    job = type("J", (), {"payload": {"dataset_id": "00000000-0000-0000-0000-000000000001"}, "tenant_id": None, "id": None})()
    assert datasets._XLSX_SLOT is datasets.HEAVY
    done = threading.Event()
    assert datasets.HEAVY.acquire(blocking=False)  # an xlsx export is being built
    try:
        t = threading.Thread(target=lambda: datasets.ingest(job) and done.set())
        t.start()
        assert not done.wait(0.3)  # the ingest waits instead of parsing beside it
    finally:
        datasets.HEAVY.release()
    assert done.wait(5)
    t.join(5)


def _probe(code: str, **env) -> str:
    return subprocess.run([sys.executable, "-c", code], env={**os.environ, **env}, capture_output=True, text=True,
                          check=True, cwd=os.path.dirname(os.path.dirname(__file__))).stdout.strip()


def test_nullpool_is_chosen_only_by_the_switch():
    code = ("from udcp import db, provisioning; e = provisioning.system_engine(); "
            "print(type(db.engine.pool).__name__, e.pool.size(), e.pool._max_overflow)")
    assert _probe(code, UDCP_DB_NULLPOOL="1") == "NullPool 1 2"
    assert _probe(code, UDCP_DB_NULLPOOL="0").startswith("QueuePool 5 10")


def test_api_process_does_not_load_the_system_role_unless_the_inprocess_worker_is_on():
    code = "import sys, udcp.main; print(sorted(m for m in ('udcp.provisioning', 'udcp.worker') if m in sys.modules))"
    assert _probe(code) == "[]"


def test_only_main_reaches_the_worker_by_name():
    """Review M1: the import contract sees static imports only; no other API module may load the worker or the system
    role through importlib or sys.modules."""
    from pathlib import Path
    allowed = {"main.py", "worker.py", "admin.py", "rekey.py", "notify.py", "provisioning.py"}  # entry points, worker side
    for f in (Path(datasets.__file__).parent).glob("*.py"):
        src = f.read_text()
        if f.name in allowed:
            continue
        assert "import_module" not in src and "__import__" not in src, f.name
        assert not any(f"sys.modules[{q}udcp.{m}" in src for q in "'\"" for m in ("worker", "provisioning")), f.name


def test_livez_skips_the_free_tier_meter_even_with_the_guard_on(monkeypatch):
    """Review H1: the 5-minute uptime probe must not read or charge Postgres, or Neon never suspends."""
    from udcp import freetier

    def no_db(*_a, **_k):
        raise AssertionError("livez reached the free-tier DB")
    monkeypatch.setenv("UDCP_FREE_TIER_GUARD", "on")
    monkeypatch.setattr(freetier, "_db", no_db)
    assert freetier.on()
    r = client.get("/api/v1/livez")
    assert r.status_code == 200 and r.json() == {"status": "UP"}


def test_websockets_are_refused():
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/v1/livez"):
            pass


def test_a_trickling_body_times_out(monkeypatch):
    import asyncio
    monkeypatch.setattr(main, "BODY_SECONDS", 0.2)
    sent = []

    async def receive():
        await asyncio.sleep(1)
        return {"type": "http.request", "body": b"x", "more_body": True}

    async def send(m):
        sent.append(m)

    async def inner(*_):
        raise AssertionError("must not reach the app")
    asyncio.run(main.BodyLimit(inner)({"type": "http", "headers": []}, receive, send))
    assert sent[0]["status"] == 504 and b"TIMEOUT.READ" in sent[1]["body"]


def test_in_flight_limit_refuses_the_app_but_never_livez(monkeypatch):
    monkeypatch.setattr(main, "IN_FLIGHT", 0)  # as if every slot were taken
    r = client.get("/api/v1/meta/state-machines")
    assert r.status_code == 503 and r.json()["error_code"] == "RES.CPU_THROTTLED"
    assert client.get("/api/v1/livez").status_code == 200
    assert main.InFlight.active == 0


def test_slow_bodies_past_the_reading_slots_get_503_and_release_them(monkeypatch):
    import asyncio
    monkeypatch.setattr(main, "READING", 1)
    reached, sent = [], []

    async def inner(scope, receive, send):
        reached.append((await receive())["body"])

    async def send(m):
        sent.append(m)

    def chunks():
        msgs = [{"type": "http.request", "body": b"a", "more_body": True}, {"type": "http.request", "body": b"b"}]

        async def receive():
            await asyncio.sleep(0.05)
            return msgs.pop(0)
        return receive

    async def two():
        mw = main.BodyLimit(inner)
        await asyncio.gather(mw({"type": "http", "headers": []}, chunks(), send),
                             mw({"type": "http", "headers": []}, chunks(), send))
    asyncio.run(two())
    assert reached == [b"ab"] and sent[0]["status"] == 503 and b"RES.CPU_THROTTLED" in sent[1]["body"]
    assert main.BodyLimit.reading == 0


def test_status_worker_verdict_uses_the_inprocess_threads(monkeypatch, caplog):
    dead = threading.Thread(target=lambda: None, name="udcp-slot-0")
    dead.start()
    dead.join()
    alive = threading.Event()
    live = threading.Thread(target=alive.wait, name="udcp-sweeper")
    live.start()
    try:
        monkeypatch.setattr(main, "WORKER_THREADS", [live])
        assert main._worker_alive()
        monkeypatch.setattr(main, "WORKER_THREADS", [live, dead])
        assert not main._worker_alive()
        assert "udcp-slot-0" in caplog.text
    finally:
        alive.set()
        live.join()


def test_lifespan_runs_the_inprocess_worker_only_with_the_flag_and_joins_it(monkeypatch):
    from udcp import worker
    started = []

    def fake(stop):
        t = threading.Thread(target=stop.wait)
        t.start()
        started.append(t)
        return [t]
    monkeypatch.setattr(worker, "start_inprocess", fake)
    monkeypatch.delenv("UDCP_INPROCESS_WORKER", raising=False)
    with TestClient(app):
        assert not started
    monkeypatch.setenv("UDCP_INPROCESS_WORKER", "1")
    with TestClient(app):
        assert started[0].is_alive()
    assert not started[0].is_alive()


@app.post("/api/v1/_test/body-size")
async def body_size(request: Request):
    return {"n": len(await request.body())}


def test_body_limit_by_length_and_for_chunked_bodies():
    assert client.post("/api/v1/_test/body-size", content=b"x" * 1000).json() == {"n": 1000}
    r = client.post("/api/v1/_test/body-size", content=b"x" * (main.MAX_BODY + 1))
    assert r.status_code == 413 and r.json()["error_code"] == "FILE.TOO_LARGE"

    def chunks():  # no Content-Length: counted while reading
        for _ in range(3):
            yield b"x" * (1024 * 1024)
    r = client.post("/api/v1/_test/body-size", content=chunks())
    assert "content-length" not in {k.lower() for k in r.request.headers}
    assert r.status_code == 413 and r.json()["error_code"] == "FILE.TOO_LARGE"


def test_no_slash_redirect_leaks_the_api_host():
    r = client.get("/api/v1/livez/", follow_redirects=False)
    assert r.status_code == 404 and "location" not in r.headers
