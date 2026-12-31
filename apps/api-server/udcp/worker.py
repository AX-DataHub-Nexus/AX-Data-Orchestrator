"""Background worker (stage 3 foundation, docs/architecture/04 §1).

- Dispatch: claim a due QUEUED job (SKIP LOCKED), take a lease, run its handler, record the outcome. Every write
  while running is fenced on `lease_owner = me and lease_until > now()`, so a worker that lost its lease cannot
  overwrite the result of the worker that took over.
- Heartbeat every 20 s extends the lease to 60 s ahead. The reaper moves jobs whose lease ran out to RETRYING
  (or FAILED when attempts are used up); due RETRYING jobs go back to QUEUED.
- Secret expiry sweep (04: NOT_CONFIGURED [secret.expired]): expired keys are destroyed even if nobody tests them.

Runs as udcp_system (cross-tenant), never inside the API process (AGENTS.md). A worker only claims kinds it has a
handler for, so workers of different versions can share the queue. Run: make worker.
Exception, off by default: UDCP_INPROCESS_WORKER=1 runs the same loops as threads in the API (start_inprocess, ADR-0016
§2, Render free has no worker). Turning it on breaks the AGENTS.md rule above and needs the user's approval first.
"""
import json
import logging
import os
import signal
import socket
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Callable

from sqlalchemy import event, text
from sqlalchemy.orm import Session

from . import alerts, billing, datasets, metrics, notify, ontology_jobs, ratelimit, storage, tracing, vault
from .audit import record
from .config import SWEEP_EVERY
from .errors import CATALOG, UdcpError
from .provisioning import system_engine
from .redact import install as install_redaction
from .state_machine import transition

log = logging.getLogger("udcp.worker")
LEASE, HEARTBEAT, IDLE, MIN_WAIT = 60, 20, 1.0, 5.0
# Set after every app-engine commit (start_inprocess) and every sweep: a slot waiting on it claims a new job at once.
wake = threading.Event()
# shortcut: one per-attempt run limit for every kind; give HANDLERS their own limits when a kind needs longer
DEADLINE = 15 * 60
ME = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
FENCE = "and lease_owner = :me and lease_until > now()"
# kind -> handler(job) -> result dict. Use tenant_session(job.tenant_id) for tenant data; the payload is untrusted. Raise UdcpError for a known failure; its catalog entry decides retry.
HANDLERS: dict[str, Callable[["Job"], dict | None]] = {
    "dataset.ingest": datasets.ingest, "ontology.extract": ontology_jobs.extract, "ontology.validate": ontology_jobs.validate,
    "ontology.bind": ontology_jobs.bind}


@dataclass
class Job:
    id: uuid.UUID
    tenant_id: uuid.UUID
    kind: str
    payload: dict
    attempt: int
    max_attempts: int
    version: int
    trace_id: str | None = None  # of the request that queued it
    owner: str = ME  # the lease this run holds; handlers fence their own writes on it (datasets.ingest)


def _move(s, jid, to: str, version: int, reason: str, *, fenced: bool = True) -> int:
    return transition(s, "job", jid, to, expected_version=version, actor_type="system", actor_id=ME,
                      reason_code=reason, extra_where=FENCE if fenced else "",
                      extra_params={"me": ME} if fenced else None)


def claim(kinds=None) -> Job | None:
    # Fair share: the workspace served least recently goes first, so one workspace's 60 queued ingests do not starve others.
    kinds = list(HANDLERS if kinds is None else kinds)
    if not kinds:
        return None
    with system_engine().begin() as s:
        r = s.execute(text("""select id, tenant_id, kind, payload, attempt, max_attempts, row_version, trace_id from platform.jobs
            where state = 'QUEUED' and next_attempt_at <= now() and not quarantined and kind = any(:k)
              and tenant_id in (select id from platform.tenants where state = 'ACTIVE')
            order by priority, (select max(h.heartbeat_at) from platform.jobs h where h.tenant_id = jobs.tenant_id
                and h.heartbeat_at > now() - interval '1 hour') nulls first, next_attempt_at
            for update skip locked limit 1"""), {"k": kinds}).one_or_none()
        if r is None:
            return None
        v = _move(s, r.id, "INITIALIZING", r.row_version, "dispatch.claimed", fenced=False)
        s.execute(text("update platform.jobs set lease_owner = :me, lease_until = now() + make_interval(secs => :l), "
                       "heartbeat_at = now(), attempt = attempt + 1, deadline_at = now() + make_interval(secs => :d) "
                       "where id = :id"), {"me": ME, "l": LEASE, "d": DEADLINE, "id": r.id})
        return Job(r.id, r.tenant_id, r.kind, r.payload, r.attempt + 1, r.max_attempts, v, r.trace_id)


def _heartbeat(jid, stop: threading.Event) -> None:
    while not stop.wait(HEARTBEAT):
        try:  # a transient DB error must not end the heartbeat: the reaper would hand a live job to another worker
            with system_engine().begin() as s:
                n = s.execute(text(f"update platform.jobs set lease_until = now() + make_interval(secs => :l), "
                                   f"heartbeat_at = now() where id = :id and state in ('INITIALIZING', 'RUNNING') {FENCE}"),
                              {"l": LEASE, "id": jid, "me": ME}).rowcount
        except Exception:
            log.exception("heartbeat failed job=%s", jid)
            continue
        if not n:
            log.warning("lease lost or job ended elsewhere job=%s", jid)
            return


def _backoff(attempt: int) -> int:
    return min(300, 5 * 2 ** (attempt - 1))  # 5 s, 10 s, 20 s ... capped at 5 min


def run(job: Job) -> str:
    """Run one claimed job to its next resting state. Returns that state, or 'LEASE_LOST'."""
    stop = threading.Event()
    beat = threading.Thread(target=_heartbeat, args=(job.id, stop), daemon=True)
    beat.start()
    try:
        with system_engine().begin() as s:
            version = _move(s, job.id, "RUNNING", job.version, "run.started")
        try:
            result, to, reason = HANDLERS[job.kind](job) or {}, "COMPLETED", "run.completed"
        except UdcpError as e:
            # catalog code only: exception text can carry hosts or values from the source
            result, reason = {"error_code": e.code}, e.code
            to = "RETRYING" if e.entry["retryable"] else "FAILED"
        except Exception as e:  # unknown failure: retry until attempts run out
            log.exception("job failed job=%s kind=%s", job.id, job.kind)
            result, to, reason = {"error_code": "INTERNAL.UNEXPECTED", "type": type(e).__name__}, "RETRYING", "INTERNAL.UNEXPECTED"
        if to == "RETRYING" and job.attempt >= job.max_attempts:
            to = "FAILED"
        with system_engine().begin() as s:
            _move(s, job.id, to, version, reason)  # fenced: raises if another worker took the job over
            # same transaction as the fenced transition, which holds the row lock; the owner check is belt and braces
            s.execute(text("""update platform.jobs set result = cast(:r as jsonb), lease_owner = null, lease_until = null,
                next_attempt_at = case when :to = 'RETRYING' then now() + make_interval(secs => :b) else next_attempt_at end
                where id = :id and lease_owner = :me"""),
                      {"r": json.dumps(result), "to": to, "b": _backoff(job.attempt), "id": job.id, "me": ME})
        if to == "FAILED" and CATALOG[reason]["status"] == 500:  # out of retries on our own fault, not the source's
            alerts.report(reason, f"job {job.kind}", job.trace_id)
        return to
    except UdcpError as e:
        if e.code != "CONFLICT.STATE_CHANGED":
            raise
        log.warning("lease lost before the result was written job=%s", job.id)
        return "LEASE_LOST"
    finally:
        stop.set()
        beat.join()


def _each(name: str, select: str, act: Callable) -> int:
    """Lock and handle matching rows one per transaction. `select` takes :bad (ids to skip) and returns `id`.
    A row whose handling fails is skipped for the rest of this pass, so it cannot starve the rows behind it."""
    n, bad = 0, []
    while True:
        rid = None
        try:
            with system_engine().begin() as s:
                r = s.execute(text(select), {"bad": bad}).one_or_none()
                if r is None:
                    return n
                rid = r.id
                n += bool(act(s, r) is not False)
        except Exception:
            if rid is None:
                raise
            log.exception("%s failed id=%s", name, rid)
            bad.append(rid)


def _reap_one(s, r) -> None:
    to = "RETRYING" if r.attempt < r.max_attempts else "FAILED"
    _move(s, r.id, to, r.row_version, "RECOVERY.LEASE_EXPIRED", fenced=False)
    s.execute(text("update platform.jobs set lease_owner = null, lease_until = null, "
                   "result = coalesce(cast(:r as jsonb), result), "
                   "next_attempt_at = now() + make_interval(secs => :b) where id = :id"),
              {"b": _backoff(r.attempt), "id": r.id,  # without a reason the console shows no line for the failure
               "r": '{"error_code": "INTERNAL.UNEXPECTED"}' if to == "FAILED" else None})
    if to == "FAILED":  # every attempt lost its worker (crash, out of memory)
        alerts.report("INTERNAL.UNEXPECTED", f"job {r.kind}", r.trace_id)


def reap() -> int:
    """Jobs whose lease ran out (worker crashed or hung) -> RETRYING, or FAILED when no attempts are left."""
    return _each("reap", """select id, kind, trace_id, row_version, attempt, max_attempts from platform.jobs
        where state in ('INITIALIZING', 'RUNNING') and lease_until < now() and id <> all(cast(:bad as uuid[]))
        order by lease_until for update skip locked limit 1""", _reap_one)


def _time_out_one(s, r) -> None:
    # Unfenced like the reaper: the worker still running it loses its fenced result write (LEASE_LOST).
    v = _move(s, r.id, "TIMEOUT", r.row_version, "TIMEOUT.JOB_DEADLINE", fenced=False)
    to = "RETRYING" if r.attempt < r.max_attempts else "FAILED"
    _move(s, r.id, to, v, "TIMEOUT.JOB_DEADLINE", fenced=False)
    s.execute(text("""update platform.jobs set lease_owner = null, lease_until = null,
        result = '{"error_code": "TIMEOUT.JOB_DEADLINE"}', next_attempt_at = now() + make_interval(secs => :b)
        where id = :id"""), {"b": _backoff(r.attempt), "id": r.id})


def time_out() -> int:
    """RUNNING jobs past their deadline -> TIMEOUT -> RETRYING, or FAILED when no attempts are left (04 §2.4)."""
    return _each("time_out", """select id, row_version, attempt, max_attempts from platform.jobs
        where state = 'RUNNING' and deadline_at < now() and id <> all(cast(:bad as uuid[]))
        order by deadline_at for update skip locked limit 1""", _time_out_one)


def promote() -> int:
    """Due RETRYING jobs -> QUEUED (the job machine has no RETRYING -> INITIALIZING edge)."""
    return _each("promote", """select id, row_version from platform.jobs
        where state = 'RETRYING' and next_attempt_at <= now() and id <> all(cast(:bad as uuid[]))
        order by next_attempt_at for update skip locked limit 1""",
                 lambda s, r: _move(s, r.id, "QUEUED", r.row_version, "retry.due", fenced=False))


def _expire_one(s, r):
    # Re-check under the connection lock: a rotation that committed after the select above must not lose its new key.
    if s.execute(text("select 1 from platform.secret_versions where connection_id = :c and version = :v "
                      "and status = 'current' and expires_at <= now()"), {"c": r.id, "v": r.version}).first() is None:
        return False
    s.execute(text("""update platform.secret_versions set status = 'destroyed', ciphertext = null, wrapped_dek = null,
        kek_id = null, destroyed_at = now() where connection_id = :c and status <> 'destroyed' and version <= :v"""),
              {"c": r.id, "v": r.version})
    state, version = s.execute(text("select state, row_version from platform.connections where id = :c"), {"c": r.id}).one()
    if state != "NOT_CONFIGURED":
        transition(s, "connection", r.id, "NOT_CONFIGURED", expected_version=version, actor_type="system",
                   actor_id=ME, reason_code="secret.expired")
    record(s, r.tenant_id, "system:worker", "secret.expired", "connection", str(r.id), {"version": r.version})


def expire_secrets() -> int:
    """Destroy every expired current key and drop its connection to NOT_CONFIGURED, across tenants."""
    return _each("expire_secrets", """select c.id, c.tenant_id, v.version
        from platform.secret_versions v join platform.connections c on c.id = v.connection_id
        where v.status = 'current' and v.expires_at <= now() and c.id <> all(cast(:bad as uuid[]))
        order by v.expires_at for update of c skip locked limit 1""", _expire_one)


# Deleted with the workspace, children first. Kept by law or for evidence: payments, top-ups and the credit ledger and
# balance (billing records), audit events, state history, AI usage. The tenants row stays as an anonymised DELETED tombstone.
PURGE_TABLES = ("conversation_messages", "conversations", "ontology_bindings", "ontology_proposal_items", "ontology_versions", "dataset_versions", "datasets", "briefs", "jobs", "idempotency_keys", "outbox",
                "secret_versions", "webhook_events", "connections", "ai_keys", "api_tokens", "pipelines", "invitations", "memberships")


def _purge_one(s, r) -> None:
    # by prefix, not by row: objects whose row never landed (lost lease, failed delete) go too; idempotent on retry
    keys = storage.keys(f"raw/{r.id}/") + storage.keys(f"data/{r.id}/") + storage.keys(f"staging/{r.id}/")
    for k in keys:
        storage.delete(k)
        datasets._forget(k)  # copies in this process's temp directory
    for table in PURGE_TABLES:
        s.execute(text(f"delete from platform.{table} where tenant_id = :t"), {"t": r.id})
    schemas = s.execute(text("select platform.drop_tenant_schemas(:s)"), {"s": r.slug}).scalar_one()  # ADR-0007 data layers
    transition(s, "tenant", r.id, "DELETED", expected_version=r.row_version, actor_type="system", actor_id=ME,
               reason_code="tenant.purged")
    s.execute(text("update platform.tenants set name = '삭제된 워크스페이스', delete_after = null, created_by = null, "
                   "slug = 'zdel_' || left(replace(id::text, '-', ''), 30) where id = :t"), {"t": r.id})
    record(s, r.id, "system:worker", "tenant.purged", "tenant", str(r.id), {"objects": len(keys), "schemas": schemas})


def purge_tenants() -> int:
    """Workspaces past their deletion grace period: delete their data and leave a DELETED tombstone."""
    return _each("purge_tenants", """select id, slug, row_version from platform.tenants
        where state = 'DELETION_SCHEDULED' and delete_after <= now() and id <> all(cast(:bad as uuid[]))
        order by delete_after for update skip locked limit 1""", _purge_one)


KEEP_AUDIT = "730 days"  # PIPA access-log minimum is 1-2 years; older events (member ids, emails) are pruned (0021)


def prune_audit(only=None) -> int:
    """Audit events past KEEP_AUDIT, per tenant. The last pruned event becomes the anchor the chain is verified from."""
    pruned = 0
    with system_engine().begin() as s:
        due = s.execute(text(f"""select tenant_id, max(seq) as seq from audit.audit_events
            where occurred_at < now() - interval '{KEEP_AUDIT}' and (cast(:only as uuid) is null or tenant_id = :only)
            group by tenant_id limit 100"""), {"only": only}).all()
        for t, upto in due:
            s.execute(text("select pg_advisory_xact_lock(hashtextextended('audit:' || cast(:t as text), 0))"), {"t": t})
            h = s.execute(text("select hash from audit.audit_events where tenant_id = :t and seq = :q"), {"t": t, "q": upto}).scalar_one()
            s.execute(text("""insert into audit.chain_anchors (tenant_id, seq, hash) values (:t, :q, :h)
                on conflict (tenant_id) do update set seq = excluded.seq, hash = excluded.hash, pruned_at = now()"""),
                      {"t": t, "q": upto, "h": h})
            pruned += s.execute(text("delete from audit.audit_events where tenant_id = :t and seq <= :q"), {"t": t, "q": upto}).rowcount
    return pruned


KEEP_CONVERSATIONS = "30 days"  # since the last message; answers can quote connected data: not kept forever


BATCH = 5000  # rows per table per sweep: a backlog drains over sweeps instead of one long transaction


def _prune(table: str, where: str) -> int:
    with system_engine().begin() as s:
        return s.execute(text(f"""delete from platform.{table} where ctid = any(array(
            select ctid from platform.{table} where {where} limit {BATCH}))""")).rowcount


def expire_conversations() -> int:
    """Agent conversations nobody continued for KEEP_CONVERSATIONS (their messages go by FK cascade)."""
    return _prune("conversations", f"updated_at < now() - interval '{KEEP_CONVERSATIONS}'")


def expire_webhook_events() -> int:
    from .webhooks import KEEP
    return _prune("webhook_events", f"received_at < now() - interval '{KEEP}'")


# Retention of operational rows (0024). Not here: audit events (prune_audit keeps the chain), billing records.
PRUNE = {
    # up to 0.5 MB each in a database all workspaces share: discarded drafts, and published ones past the newest 10
    "ontology_proposal_items": """updated_at < now() - interval '1 day' and (state = 'SUPERSEDED' or exists (
        select 1 from platform.ontology_versions v where v.id = ontology_version_id and v.state in ('DISCARDED', 'RETIRED')))""",
    "ontology_versions": """updated_at < now() - interval '1 day' and not exists (
        select 1 from platform.ontology_proposal_items i where i.ontology_version_id = ontology_versions.id)
        and (state = 'DISCARDED' or state = 'RETIRED' and (select count(*) from platform.ontology_versions n
             where n.tenant_id = ontology_versions.tenant_id and n.state = 'RETIRED' and n.version_no > ontology_versions.version_no) >= 10)""",
    "waitlist": "created_at < now() - interval '90 days'",  # M4: refused sign-ups kept 90 days
    "outbox": "published_at < now() - interval '7 days'",
    "idempotency_keys": "expires_at < now() - interval '1 day'",
    # a job's history goes with the job (90 days below): it is most of this table
    "state_transitions": f"created_at < now() - interval '{KEEP_AUDIT}' or entity_type = 'job' and created_at < now() - interval '90 days'",
    # a dataset's latest ingest stays: the dataset page shows its state and error
    "jobs": """state in ('COMPLETED', 'FAILED', 'CANCELLED') and updated_at < now() - interval '90 days'
        and not exists (select 1 from platform.dataset_versions v where v.job_id = jobs.id)
        and not exists (select 1 from platform.jobs r where r.retry_of = jobs.id)
        and (kind <> 'dataset.ingest' or exists (select 1 from platform.jobs n where n.kind = 'dataset.ingest'
             and n.dataset_id = jobs.dataset_id and n.created_at > jobs.created_at))""",
}


def prune_tables() -> int:
    n = 0
    for table, where in PRUNE.items():
        try:
            n += _prune(table, where)
        except Exception:  # one table must not stop the others
            log.exception("prune %s failed", table)
            metrics.sweep_errors["n"] += 1
    return n


PAUSE_AFTER = 3  # consecutive ingests that failed for a cause only a person can fix, before the schedule turns itself off


def _passes(code: str) -> bool:
    """A failure that ends without anyone's help (a source that is down, a limit that reopens): not a reason to pause."""
    return code.startswith("RATE.") or CATALOG.get(code, CATALOG["INTERNAL.UNEXPECTED"])["retryable"]


def _sync_one(s, r) -> None:
    # A schedule that cannot succeed stops instead of failing every slot: the connection has no usable key, or the
    # last PAUSE_AFTER runs all failed and none of them would pass by itself. notify._paused_mail tells the managers.
    unusable = s.execute(text("select state in ('NOT_CONFIGURED', 'DISABLED') from platform.datasets d "
                              "join platform.connections c on c.id = d.connection_id where d.id = :d"), {"d": r.id}).scalar()
    last = s.execute(text("""select state, coalesce(result->>'error_code', 'INTERNAL.UNEXPECTED') as code, created_at
        from platform.jobs where kind = 'dataset.ingest' and dataset_id = :d
        order by created_at desc limit :n"""), {"d": str(r.id), "n": PAUSE_AFTER}).all()
    stuck = len(last) == PAUSE_AFTER and all(x.state == "FAILED" and not _passes(x.code) for x in last)
    # switched on again after a pause: failures from before that pause do not count twice
    if stuck and not unusable and s.execute(text("""select 1 from audit.audit_events where tenant_id = :t and target_id = :d
            and action = 'dataset.schedule_paused' and occurred_at > :since limit 1"""),
                                            {"t": r.tenant_id, "d": str(r.id), "since": last[-1].created_at}).first():
        stuck = False
    if unusable or stuck:
        code = "VAL.SECRET_REQUIRED" if unusable else last[0].code
        s.execute(text("update platform.datasets set sync_every_hours = null, next_sync_at = null where id = :d"), {"d": r.id})
        record(s, r.tenant_id, "system:scheduler", "dataset.schedule_paused", "dataset", str(r.id),
               {"reason": "connection_unusable" if unusable else "repeated_failures", "error_code": code})
        s.execute(text("""insert into platform.outbox (tenant_id, aggregate_type, aggregate_id, event_type, payload)
            values (:t, 'dataset', :d, 'udcp.dataset.schedule_paused', cast(:p as jsonb))"""),
                  {"t": r.tenant_id, "d": r.id, "p": json.dumps({"event": "dataset.schedule_paused", "error_code": code})})
        return
    try:  # scheduled runs share the workspace's daily runs: thirty hourly datasets must not fill the one job slot
        datasets._take_run_slot(r.tenant_id)
        datasets.queue_once(s, r.tenant_id, "system:scheduler", r.id, None)
    except UdcpError as e:
        if not e.code.startswith("RATE."):
            raise
        log.warning("scheduled refresh skipped tenant=%s dataset=%s (%s)", r.tenant_id, r.id, e.code)
    # From now, not from the missed slot: a worker that was down queues one refresh, not a backlog.
    s.execute(text("update platform.datasets set next_sync_at = now() + make_interval(hours => sync_every_hours) "
                   "where id = :d"), {"d": r.id})


def sync_datasets() -> int:
    """Datasets whose scheduled refresh is due, in ACTIVE workspaces: queue one ingest each."""
    return _each("sync_datasets", """select d.id, d.tenant_id from platform.datasets d
        join platform.tenants t on t.id = d.tenant_id and t.state = 'ACTIVE'
        where d.next_sync_at <= now() and d.id <> all(cast(:bad as uuid[]))
        order by d.next_sync_at for update of d skip locked limit 1""", _sync_one)


ALIVE = "udcp:worker:alive"


def reconcile_topups() -> int:
    return billing.reconcile_topups(system_engine())


def alive() -> int:
    """For the public status page: the worker's sweeper is turning (the key outlives three missed sweeps)."""
    ratelimit._client().set(ALIVE, "1", ex=3 * SWEEP_EVERY)
    return 0


def sweep() -> None:
    for task in (alive, reap, time_out, promote, expire_secrets, purge_tenants, sync_datasets, expire_conversations, expire_webhook_events, prune_tables, prune_audit, reconcile_topups, notify.relay, notify.warn_expiring, alerts.flush):
        try:
            if done := task():
                log.info("%s: %d", task.__name__, done)
        except Exception:  # one failing task must not stop the others
            log.exception("%s failed", task.__name__)
            metrics.sweep_errors["n"] += 1


def next_wait() -> float:
    """Seconds until the sweeper has work: a retry falls due, a scheduled refresh is due, a job's deadline or lease
    (a crashed worker's) passes.
    Clamped to [MIN_WAIT, SWEEP_EVERY]. One query, so an idle worker touches the DB once per wait."""
    try:
        with system_engine().connect() as c:
            s = c.execute(text("""select extract(epoch from least(
                (select min(next_attempt_at) from platform.jobs where state = 'RETRYING'),
                (select min(d.next_sync_at) from platform.datasets d
                   join platform.tenants t on t.id = d.tenant_id and t.state = 'ACTIVE'),
                (select min(deadline_at) from platform.jobs where state = 'RUNNING'),
                (select min(lease_until) from platform.jobs where state in ('INITIALIZING', 'RUNNING'))) - now())""")).scalar()
    except Exception:  # DB down: try again soon, the sweep logs its own errors
        log.exception("next_wait failed")
        return min(60.0, SWEEP_EVERY)
    # shortcut: a schedule set while the sweeper sleeps is seen at the next sweep (up to SWEEP_EVERY late);
    # wake the sweeper from the dataset API if hourly schedules must start on the minute.
    waits = [float(x) for x in (s, notify.retry_at and notify.retry_at - time.time()) if x is not None]
    return min(max(min(waits), MIN_WAIT), SWEEP_EVERY) if waits else SWEEP_EVERY


def _loops(stopping: threading.Event, idle: Callable[[], object]) -> tuple[Callable[[], None], Callable[[], None]]:
    """The sweeper and one job slot, shared by main() and start_inprocess(). `idle` is how a slot waits when the
    queue is empty."""
    # Set when a job ends (its retry, mail and webhook are due sooner than the sweeper planned) and when a slot stops.
    # Never by a mere commit: an idle Neon database stays asleep.
    ended = threading.Event()

    def sweeper() -> None:  # own thread: a long job must not hold back lease recovery or key expiry
        while True:
            sweep()
            metrics.beat["t"] = time.time()
            wake.set()  # promote may have queued retries
            ended.wait(next_wait())
            ended.clear()  # before the check: a slot sets it after `stopping`
            if stopping.is_set():
                return

    def slot() -> None:
        while not stopping.is_set():
            try:
                wake.clear()  # before claim: a commit during the claim still wakes the wait below
                job = claim()
                if job is None:
                    idle()
                    continue
                try:
                    with tracing.job_span(f"job {job.kind}", job.trace_id):
                        log.info("job %s kind=%s attempt=%d -> %s", job.id, job.kind, job.attempt, run(job))
                finally:
                    ended.set()
            except Exception:  # DB outage or a bug: keep the worker alive, back off; the reaper recovers a claimed job
                log.exception("worker loop error")
                stopping.wait(5)
        ended.set()  # stop the sweeper too
    return sweeper, slot


def _slots() -> int:
    return max(1, int(os.environ.get("UDCP_WORKER_SLOTS", "1")))


def _on_commit(_session) -> None:
    wake.set()


def listen_commits() -> None:
    """Wake on every committed app Session (tenant_session; every job insert goes through one). after_commit, not the
    engine's commit event: that fires before COMMIT, so a slot could claim before the new job is visible."""
    if not event.contains(Session, "after_commit", _on_commit):
        event.listen(Session, "after_commit", _on_commit)


def start_inprocess(stop: threading.Event) -> list[threading.Thread]:
    """Run the worker as daemon threads in this (API) process; returns them for join(). To stop: stop.set() then
    wake.set(). Idle slots sleep on `wake`, set by every committed app session (a request that queued a job), so an
    idle process does not poll the DB and Neon can suspend."""
    listen_commits()
    sweeper, slot = _loops(stop, lambda: wake.wait(SWEEP_EVERY))
    threads = [threading.Thread(target=sweeper, name="udcp-sweeper", daemon=True)]
    threads += [threading.Thread(target=slot, name=f"udcp-slot-{i}", daemon=True) for i in range(_slots())]
    for t in threads:
        t.start()
    log.info("in-process worker %s started, kinds=%s", ME, sorted(HANDLERS) or "none")
    return threads


def main() -> None:
    install_redaction()  # same log redaction as the API, before the first record
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    vault.check_environment()  # same boot check as the API (review M3)
    stopping = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopping.set())  # finish the current job, then exit
    log.info("worker %s started, kinds=%s", ME, sorted(HANDLERS) or "none")
    # a separate process sees no API commits: idle slots poll every IDLE seconds
    sweeper, slot = _loops(stopping, lambda: stopping.wait(IDLE))
    threading.Thread(target=sweeper, daemon=True).start()
    metrics.start("udcp-worker", metrics.worker)
    tracing.setup("udcp-worker")
    # Several slots so one slow source cannot hold every tenant's jobs: claims skip locked rows and every write is
    # fenced on (ME, job id), so slots in one process never share a job.
    extra = [threading.Thread(target=slot) for _ in range(_slots() - 1)]
    for t in extra:
        t.start()
    slot()
    for t in extra:
        t.join()  # finish their current jobs too before exiting


if __name__ == "__main__":
    main()
