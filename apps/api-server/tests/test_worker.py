"""Worker against the real local Postgres as udcp_system: dispatch, retry, fencing, reaper, secret expiry sweep.
Handlers are test doubles registered under a unique kind per test; the queue, locks and transitions are real."""
import threading
import time
import uuid

import pytest
from sqlalchemy import text

from udcp import vault, worker
from udcp.errors import UdcpError
from udcp.provisioning import system_engine


def job(tid, kind, **cols) -> uuid.UUID:
    with system_engine().begin() as s:
        return s.execute(text("insert into platform.jobs (tenant_id, kind, max_attempts, payload) "
                              "values (:t, :k, :m, cast(:p as jsonb)) returning id"),
                         {"t": tid, "k": kind, "m": cols.get("max_attempts", 3), "p": cols.get("payload", "{}")}).scalar_one()


def row(jid):
    with system_engine().begin() as s:
        return s.execute(text("select * from platform.jobs where id = :id"), {"id": jid}).mappings().one()


def history(jid):
    with system_engine().begin() as s:
        return [tuple(r) for r in s.execute(text("select to_state, reason_code from platform.state_transitions "
                                                 "where entity_id = :id order by id"), {"id": jid})]


@pytest.fixture
def kind(monkeypatch):
    k = "zz_test_" + uuid.uuid4().hex[:8]
    monkeypatch.setattr(worker, "HANDLERS", {})
    return k


def test_success_path_records_every_transition_and_clears_the_lease(tenant, kind):
    worker.HANDLERS[kind] = lambda j: {"rows": j.payload["n"] * 2}
    jid = job(tenant, kind, payload='{"n": 21}')
    j = worker.claim()
    assert j.id == jid and j.attempt == 1 and row(jid)["lease_owner"] == worker.ME
    assert worker.run(j) == "COMPLETED"
    r = row(jid)
    assert r["result"] == {"rows": 42} and r["lease_owner"] is None and r["lease_until"] is None
    assert [s for s, _ in history(jid)] == ["INITIALIZING", "RUNNING", "COMPLETED"]
    assert worker.claim() is None


def test_only_kinds_with_a_handler_are_claimed(tenant, kind):
    job(tenant, kind)
    assert worker.claim() is None  # no handler registered for this kind


def test_retryable_error_backs_off_then_requeues_then_fails_at_max_attempts(tenant, kind):
    def flaky(_):
        raise UdcpError("NET.CONNECT_REFUSED", "source down")
    worker.HANDLERS[kind] = flaky
    jid = job(tenant, kind, max_attempts=2)
    assert worker.run(worker.claim()) == "RETRYING"
    assert row(jid)["result"] == {"error_code": "NET.CONNECT_REFUSED"}
    assert worker.claim() is None  # backing off
    with system_engine().begin() as s:
        s.execute(text("update platform.jobs set next_attempt_at = now() where id = :id"), {"id": jid})
    worker.promote()
    assert row(jid)["state"] == "QUEUED"
    j = worker.claim()
    assert j.attempt == 2 and worker.run(j) == "FAILED"  # attempts used up


@pytest.mark.parametrize("err", [UdcpError("AUTH.INVALID_CREDENTIALS"), ValueError("boom")])
def test_non_retryable_and_unexpected_errors(tenant, kind, err):
    def bad(_):
        raise err
    worker.HANDLERS[kind] = bad
    jid = job(tenant, kind, max_attempts=3)
    to = worker.run(worker.claim())
    assert to == ("FAILED" if isinstance(err, UdcpError) else "RETRYING")
    assert "boom" not in str(row(jid)["result"])  # exception text is never stored


def test_only_a_final_internal_failure_alerts_the_operator(tenant, kind, monkeypatch):
    got = []
    monkeypatch.setattr(worker.alerts, "report", lambda *a: got.append(a))

    def bad(j):
        raise UdcpError("NET.CONNECT_REFUSED") if j.payload.get("source") else ValueError("boom")
    worker.HANDLERS[kind] = bad
    job(tenant, kind, max_attempts=1, payload='{"source": true}')
    assert worker.run(worker.claim()) == "FAILED" and got == []  # the customer's source is down, not us
    job(tenant, kind, max_attempts=2)
    assert worker.run(worker.claim()) == "RETRYING" and got == []
    job(tenant, kind, max_attempts=1)
    assert worker.run(worker.claim()) == "FAILED"
    assert got == [("INTERNAL.UNEXPECTED", f"job {kind}", None)]


def test_worker_that_lost_its_lease_cannot_write_its_result(tenant, kind):
    def slow(_):
        with system_engine().begin() as s:  # meanwhile the reaper gave the job to someone else
            s.execute(text("update platform.jobs set lease_owner = 'other', lease_until = now() + interval '1 minute' "
                           "where id = :id"), {"id": jid})
        return {"stale": True}
    worker.HANDLERS[kind] = slow
    jid = job(tenant, kind)
    assert worker.run(worker.claim()) == "LEASE_LOST"
    r = row(jid)
    assert r["state"] == "RUNNING" and r["lease_owner"] == "other" and r["result"] is None


def test_reaper_recovers_expired_leases(tenant, kind):
    worker.HANDLERS[kind] = lambda j: None
    retry, done = job(tenant, kind, max_attempts=2), job(tenant, kind, max_attempts=1)
    worker.claim()
    worker.claim()
    with system_engine().begin() as s:  # both workers crashed
        s.execute(text("update platform.jobs set lease_until = now() - interval '1 second' where id = any(:ids)"),
                  {"ids": [retry, done]})
    assert worker.reap() >= 2
    assert (row(retry)["state"], row(done)["state"]) == ("RETRYING", "FAILED")
    assert history(retry)[-1] == ("RETRYING", "RECOVERY.LEASE_EXPIRED") and row(retry)["lease_owner"] is None
    assert row(done)["result"] == {"error_code": "INTERNAL.UNEXPECTED"}  # the console shows a line for the failure
    assert row(retry)["result"] is None


def test_deadline_times_out_running_jobs(tenant, kind):
    worker.HANDLERS[kind] = lambda j: None
    retry, done = job(tenant, kind, max_attempts=2), job(tenant, kind, max_attempts=1)
    claimed = [worker.claim(), worker.claim()]
    assert all(row(j.id)["deadline_at"] is not None for j in claimed)
    with system_engine().begin() as s:  # both handlers hang past their deadline while the heartbeat keeps the lease
        versions = {j.id: worker._move(s, j.id, "RUNNING", j.version, "run.started") for j in claimed}
        s.execute(text("update platform.jobs set deadline_at = now() - interval '1 second' where id = any(:ids)"),
                  {"ids": [retry, done]})
    assert worker.time_out() >= 2
    assert (row(retry)["state"], row(done)["state"]) == ("RETRYING", "FAILED")
    assert history(retry)[-2:] == [("TIMEOUT", "TIMEOUT.JOB_DEADLINE"), ("RETRYING", "TIMEOUT.JOB_DEADLINE")]
    assert row(retry)["result"] == {"error_code": "TIMEOUT.JOB_DEADLINE"} and row(retry)["lease_owner"] is None
    with pytest.raises(UdcpError) as e, system_engine().begin() as s:  # the hung handler finishing late is fenced off
        worker._move(s, retry, "COMPLETED", versions[retry], "run.completed")
    assert e.value.code == "CONFLICT.STATE_CHANGED"


def test_concurrent_claims_never_take_the_same_job(tenant, kind):
    worker.HANDLERS[kind] = lambda j: None
    ids = {job(tenant, kind) for _ in range(6)}
    got, lock = [], threading.Lock()

    def take():
        while (j := worker.claim()) is not None:
            with lock:
                got.append(j.id)
    ts = [threading.Thread(target=take) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(got) == sorted(ids)


def test_expiry_sweep_destroys_expired_keys_without_a_test_call(tenant):
    with system_engine().begin() as s:
        cid = s.execute(text("insert into platform.connections (tenant_id, preset, name, auth_type, created_by) "
                             "values (:t, 'custom_rest', 'exp', 'bearer', 'test') returning id"), {"t": tenant}).scalar_one()
        sealed = vault.seal({"value": "k" * 40}, vault.aad(tenant, cid, 1))
        s.execute(text("""insert into platform.secret_versions (tenant_id, connection_id, version, status, environment,
            kek_id, wrapped_dek, ciphertext, created_by)
            values (:t, :c, 1, 'current', 'development', :k, :w, :ct, 'test')"""),
                  {"t": tenant, "c": cid, "k": sealed.kek_id, "w": sealed.wrapped_dek, "ct": sealed.ciphertext})
        worker.transition(s, "connection", cid, "CONFIGURED", expected_version=1, actor_type="system", reason_code="test")
        s.execute(text("update platform.secret_versions set expires_at = created_at + interval '1 millisecond' "
                       "where connection_id = :c"), {"c": cid})
    assert worker.expire_secrets() >= 1
    with system_engine().begin() as s:
        state = s.execute(text("select state from platform.connections where id = :c"), {"c": cid}).scalar_one()
        v = s.execute(text("select status, ciphertext from platform.secret_versions where connection_id = :c"),
                      {"c": cid}).one()
        actions = s.execute(text("select action, actor_sub from audit.audit_events where target_id = :c"),
                            {"c": str(cid)}).all()
    assert state == "NOT_CONFIGURED" and v.status == "destroyed" and v.ciphertext is None
    assert ("secret.expired", "system:worker") in [tuple(a) for a in actions]


def test_expiry_sweep_spares_a_key_rotated_after_the_scan(tenant):
    """Review H4: the select saw an expired current key, but a rotation committed before the lock was granted."""
    with system_engine().begin() as s:
        cid = s.execute(text("insert into platform.connections (tenant_id, preset, name, auth_type, created_by) "
                             "values (:t, 'custom_rest', 'rot', 'bearer', 'test') returning id"), {"t": tenant}).scalar_one()
        for v, status in ((1, "superseded"), (2, "current")):  # version 1 expired, then version 2 replaced it
            sealed = vault.seal({"value": "k" * 40}, vault.aad(tenant, cid, v))
            s.execute(text("""insert into platform.secret_versions (tenant_id, connection_id, version, status, environment,
                kek_id, wrapped_dek, ciphertext, created_by) values (:t, :c, :v, :st, 'development', :k, :w, :ct, 'test')"""),
                      {"t": tenant, "c": cid, "v": v, "st": status, "k": sealed.kek_id, "w": sealed.wrapped_dek,
                       "ct": sealed.ciphertext})
        stale = s.execute(text("select id, tenant_id from platform.connections where id = :c"), {"c": cid}).one()
        assert worker._expire_one(s, type("R", (), {"id": stale.id, "tenant_id": stale.tenant_id, "version": 1})) is False
        left = s.execute(text("select version, status from platform.secret_versions where connection_id = :c "
                              "order by version"), {"c": cid}).all()
    assert [tuple(x) for x in left] == [(1, "superseded"), (2, "current")]


def test_heartbeat_survives_a_transient_db_error(monkeypatch):
    calls = []

    class Boom:
        def begin(self):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("db blip")
            raise SystemExit  # second tick reached: the thread kept going
    monkeypatch.setattr(worker, "system_engine", lambda: Boom())
    monkeypatch.setattr(worker, "HEARTBEAT", 0.01)
    with pytest.raises(SystemExit):
        worker._heartbeat(uuid.uuid4(), threading.Event())
    assert len(calls) == 2


def test_retention_prunes_old_finished_jobs_but_keeps_referenced_ones(tenant, kind):
    import os

    from sqlalchemy import create_engine
    worker.HANDLERS[kind] = lambda j: {}
    old, target, fresh = (job(tenant, kind) for _ in range(3))
    for _ in range(3):
        assert worker.run(worker.claim()) == "COMPLETED"
    retry = job(tenant, kind)
    e = os.environ  # superuser stands in for time passing
    admin = create_engine(f"postgresql+psycopg://{e['PG_ADMIN_USER']}:{e['PG_ADMIN_PASSWORD']}@127.0.0.1:{e['PG_PORT']}/{e['PG_DATABASE']}")
    with admin.begin() as c:
        c.execute(text("update platform.jobs set retry_of = :t where id = :r"), {"t": target, "r": retry})
        c.execute(text("update platform.jobs set updated_at = now() - interval '91 days' where id in (:a, :b)"), {"a": old, "b": target})
        c.execute(text("update platform.state_transitions set created_at = now() - interval '731 days' where entity_id = :a"), {"a": old})
    admin.dispose()
    assert worker.prune_tables() >= 4  # the job and its three transitions
    with system_engine().connect() as s:
        left = set(s.execute(text("select id from platform.jobs where id in (:a, :b, :c)"), {"a": old, "b": target, "c": fresh}).scalars())
        assert left == {target, fresh}  # target: a retry points at it
        assert history(old) == []
        assert len(history(target)) == 3


def test_claim_serves_the_least_recently_served_workspace_first(tenant, other_tenant, kind):
    worker.HANDLERS[kind] = lambda j: {}
    first, second = job(tenant, kind), job(tenant, kind)
    theirs = job(other_tenant, kind)  # queued last
    assert worker.claim().id == first
    assert worker.claim().id == theirs  # not the first workspace's second job
    assert worker.claim().id == second


def test_inprocess_worker_sleeps_until_an_app_commit_wakes_it_and_stops_cleanly(tenant, monkeypatch):
    """ADR-0016 §2: idle slots do not poll; a committed app session (a request queuing a job) wakes them."""
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from udcp.db import tenant_session
    claims = []
    monkeypatch.setattr(worker, "claim", lambda: claims.append(1))
    monkeypatch.setattr(worker, "sweep", lambda: None)
    monkeypatch.setattr(worker, "next_wait", lambda: 3600)
    monkeypatch.setattr(worker, "SWEEP_EVERY", 3600)
    stop = threading.Event()
    threads = worker.start_inprocess(stop)
    try:
        assert all(t.daemon and t.is_alive() for t in threads) and len(threads) == 2  # sweeper + one slot
        deadline = time.monotonic() + 5
        while len(claims) < 1 and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.3)
        settled = len(claims)
        assert settled in (1, 2)  # first claim, plus at most one after the first sweep's wake
        time.sleep(0.5)
        assert len(claims) == settled  # idle: no polling
        with tenant_session(tenant) as s:
            s.execute(text("select 1"))
        deadline = time.monotonic() + 5
        while len(claims) == settled and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(claims) == settled + 1
    finally:
        stop.set()
        worker.wake.set()
        for t in threads:
            t.join(5)
        event.remove(Session, "after_commit", worker._on_commit)
    assert not any(t.is_alive() for t in threads)


def test_a_retry_is_not_held_until_the_next_sweep_and_an_idle_worker_leaves_the_db_alone(tenant, kind, monkeypatch):
    """Hourly sweeps (production): a 5 s backoff must not wait an hour. The end of a job wakes the sweeper, nothing else."""
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from udcp.db import tenant_session
    monkeypatch.setattr(worker, "SWEEP_EVERY", 3600)
    sweeps, queries, real = [], [], worker.sweep
    monkeypatch.setattr(worker, "sweep", lambda: (real(), sweeps.append(1)))

    def flaky(j):
        if j.attempt == 1:
            raise UdcpError("NET.CONNECT_REFUSED")
    worker.HANDLERS[kind] = flaky

    def count(*_):
        queries.append(1)
    with system_engine().begin() as s:  # leftovers of other tests would be real work for the sweeper: not due today
        mine = "in (select id from platform.tenants where slug like 'zz_test_%')"
        s.execute(text(f"""update platform.jobs set next_attempt_at = now() + interval '1 day', lease_until = lease_until + interval '1 day',
            deadline_at = deadline_at + interval '1 day' where state in ('RETRYING', 'INITIALIZING', 'RUNNING') and tenant_id {mine}"""))
        s.execute(text(f"update platform.datasets set next_sync_at = now() + interval '1 day' where next_sync_at is not null and tenant_id {mine}"))
    event.listen(system_engine(), "before_cursor_execute", count)
    stop = threading.Event()
    threads = worker.start_inprocess(stop)

    def quiet() -> bool:
        time.sleep(1.5)
        before = len(queries)
        time.sleep(worker.MIN_WAIT + 1.5)  # longer than the shortest wait: a poll would show
        return len(queries) == before
    try:
        assert quiet() and len(sweeps) == 1
        with tenant_session(tenant) as s:
            jid = s.execute(text("insert into platform.jobs (tenant_id, kind) values (:t, :k) returning id"),
                            {"t": tenant, "k": kind}).scalar_one()
        start = time.monotonic()
        while row(jid)["state"] != "COMPLETED" and time.monotonic() - start < 15:
            time.sleep(0.2)
        assert row(jid)["state"] == "COMPLETED" and time.monotonic() - start < 11
        assert quiet() and len(sweeps) == 4  # start, first run ended, retry due, second run ended
        start = time.monotonic()
    finally:
        stop.set()
        worker.wake.set()  # what main.lifespan does
        for t in threads:
            t.join(5)
        event.remove(system_engine(), "before_cursor_execute", count)
        event.remove(Session, "after_commit", worker._on_commit)
    assert not any(t.is_alive() for t in threads) and time.monotonic() - start < 2


def test_wake_fires_after_the_commit_not_before(tenant):
    """Review M3: a slot woken before COMMIT could miss the new job and sleep for SWEEP_EVERY."""
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from udcp.db import tenant_session
    worker.listen_commits()
    try:
        worker.wake.clear()
        with tenant_session(tenant) as s:
            jid = s.execute(text("insert into platform.jobs (tenant_id, kind) values (:t, 'zz_test_wake') returning id"),
                            {"t": tenant}).scalar_one()
            s.flush()
            assert not worker.wake.is_set()
        assert worker.wake.is_set() and row(jid)["state"] == "QUEUED"  # visible to the woken claimer
    finally:
        event.remove(Session, "after_commit", worker._on_commit)


def test_next_wait_counts_a_crashed_workers_lease(tenant, monkeypatch):
    monkeypatch.setattr(worker, "SWEEP_EVERY", 3600)
    with system_engine().begin() as s:
        s.execute(text("insert into platform.jobs (tenant_id, kind, state, lease_owner, lease_until) "
                       "values (:t, 'zz_test_lease', 'RUNNING', 'gone', now() + interval '40 seconds')"), {"t": tenant})
    assert worker.MIN_WAIT <= worker.next_wait() <= 40


def test_next_wait_is_the_next_due_retry_clamped(tenant, monkeypatch):
    monkeypatch.setattr(worker, "SWEEP_EVERY", 3600)
    with system_engine().begin() as s:
        s.execute(text("insert into platform.jobs (tenant_id, kind, state, next_attempt_at) "
                       "values (:t, 'zz_test_wait', 'RETRYING', now() + interval '100 seconds')"), {"t": tenant})
    assert worker.MIN_WAIT <= worker.next_wait() <= 100
    monkeypatch.setattr(worker, "SWEEP_EVERY", 7)
    assert worker.MIN_WAIT <= worker.next_wait() <= 7
