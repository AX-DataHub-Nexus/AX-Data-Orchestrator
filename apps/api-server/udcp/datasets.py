"""Briefs (what the user needs) and datasets (data pulled to serve it): steps 4-6 of the flow (docs/architecture/12).

- A dataset is a connection + a GET path (+ where the list sits). Creating or refreshing one queues a
  `dataset.ingest` job; the worker runs `ingest`, which lands the response byte for byte in RAW (immutable), parses
  the records, profiles every row and stores the suggestions with the version.
- Ingest runs under tenant_session (udcp_app, RLS), never on the worker's cross-tenant role.
- HTTP connections are read with a GET path; Postgres-family connections with one read-only query through the same
  guard the agent uses (browse.readonly_query: read-only session, one statement, 5 s timeout), up to DB_ROWS rows.
"""
import atexit
import csv
import gzip
import hashlib
import io
import json
import logging
import math
import os
import re
import shutil
import tempfile
import threading
import uuid
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from contextlib import contextmanager, nullcontext
from functools import cache
from itertools import islice
from typing import BinaryIO, Literal
from urllib.parse import parse_qsl, quote, quote_plus, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from . import egress, filerows, freetier, parquet, profile, ratelimit, research, sample, storage, vault, xlsx
from .audit import record, require_role
from .browse import QUERY_KINDS, readonly_query
from .auth import TenantCtx, tenant
from .config import APP_ENV, CONSOLE_URL
from .connections import EDITORS, _request, classify, plain_key
from .db import tenant_session
from .errors import CATALOG, UdcpError
from .presets import PRESETS
from .state_machine import transition

router = APIRouter(prefix="/api/v1")
_PROD = APP_ENV == "production"  # ADR-0016 §4: one 512 MB process runs the API and the worker
MAX_RAW = int(os.environ.get("UDCP_MAX_RAW_MB", "10" if _PROD else "20")) * 1024 * 1024
_MB = f"{MAX_RAW // (1024 * 1024)} MB"
log = logging.getLogger("udcp.datasets")
PREVIEW_ROWS = 50
MAX_DATASETS, RUNS_PER_DAY = 30, 60  # per workspace: disk on one VM
# Bytes one workspace may keep across all dataset versions (RAW + JSONL); one full workspace must not fill the disk.
STORAGE_QUOTA = int(os.environ.get("UDCP_STORAGE_QUOTA_MB", "250")) * 1024 * 1024
KEEP_VERSIONS = 10  # per dataset; older versions and their objects are deleted after each new one
DB_ROWS = 10_000  # rows one database ingest reads; more is reported as truncated
XLSX_MAX_ROWS = int(os.environ.get("UDCP_XLSX_MAX_ROWS", "15000" if _PROD else "50000"))  # an xlsx is built whole in memory; CSV streams
CSV_BATCH = 1000  # rows per streamed chunk: one yield per row costs more than the rows themselves
UPSTREAM_DEPTH = 5  # how far one new version may ripple through pipeline-backed datasets


class BriefIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(default="", max_length=4000)
    fields: list[str] = Field(default_factory=list, max_length=50)
    proposal_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")  # approving an agent proposal: once only


class DatasetIn(BaseModel):
    connection_id: uuid.UUID | None = None
    pipeline_id: uuid.UUID | None = None  # instead of a connection: the saved pipeline's result (0028)
    name: str = Field(min_length=1, max_length=100)
    path: str = Field(default="", max_length=300, pattern=r"^(/[^\s#]*)?$")  # HTTP connections
    sql: str | None = Field(default=None, max_length=5000)  # database connections: one read-only query
    records_path: str = Field(default="", max_length=100, pattern=r"^[A-Za-z0-9_.-]*$")
    page_param: str = Field(default="", max_length=40, pattern=r"^[A-Za-z0-9_.\[\]-]*$")  # query parameter for paging
    next_path: str = Field(default="", max_length=100, pattern=r"^(@link|[A-Za-z0-9_.-]*)$")  # where the next cursor is; @link: Link header
    max_pages: int = Field(default=1, ge=1, le=50)
    page_size: int = Field(default=100, ge=1, le=1000)  # rows per page when the path pages by range: /{start}/{end}/
    brief_id: uuid.UUID | None = None
    proposal_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")  # approving an agent proposal: once only
    # how a new read becomes a version: replace (default), append to the previous rows, or upsert on key columns
    write_mode: Literal["replace", "append", "upsert"] = "replace"
    key_columns: list[str] = Field(default_factory=list, max_length=10)


def _write_mode(body: DatasetIn) -> dict:
    keys = [k.strip() for k in body.key_columns if k.strip()]
    if (body.write_mode == "upsert") != bool(keys) or any(len(k) > 100 for k in keys):
        raise UdcpError("VAL.INVALID_INPUT", "upsert needs key columns (1-10, each up to 100 characters); other modes take none")
    return {} if body.write_mode == "replace" else {"write_mode": body.write_mode} | ({"key_columns": keys} if keys else {})


def _approved_before(s, tenant_id, scope: str, proposal_id: str | None) -> dict | None:
    """An agent proposal is approved once per workspace (a restored chat or a second tab shows the same card): the
    first approval claims its id in this transaction; a later one gets the first one's result back, nothing new.
    The primary key makes a concurrent second approval wait for the first to commit."""
    if not proposal_id:
        return None
    claimed = s.execute(text("""insert into platform.idempotency_keys (tenant_id, scope, principal_id, key, request_hash)
        values (:t, :sc, 'proposal', :k, '') on conflict do nothing returning key"""),
        {"t": tenant_id, "sc": scope, "k": proposal_id}).scalar()
    if claimed:
        return None
    done = s.execute(text("select response from platform.idempotency_keys where tenant_id = :t and scope = :sc "
                          "and principal_id = 'proposal' and key = :k"), {"t": tenant_id, "sc": scope, "k": proposal_id}).scalar()
    if done is None:
        raise UdcpError("CONFLICT.IDEMPOTENCY_IN_PROGRESS", "proposal approval in progress")
    return done


def _approved_now(s, tenant_id, scope: str, proposal_id: str | None, response: dict) -> None:
    if proposal_id:
        s.execute(text("""update platform.idempotency_keys set status = 'COMPLETED', response = cast(:r as jsonb)
            where tenant_id = :t and scope = :sc and principal_id = 'proposal' and key = :k"""),
            {"t": tenant_id, "sc": scope, "k": proposal_id, "r": json.dumps(response, default=str, ensure_ascii=False)})


# ---- briefs ------------------------------------------------------------------------------------------------------

def create_brief(ctx: TenantCtx, body: BriefIn, source: str, trace: str | None) -> dict:
    fields = [f.strip()[:100] for f in body.fields if f.strip()]
    with tenant_session(ctx.tenant_id) as s:
        if (before := _approved_before(s, ctx.tenant_id, "brief.proposal", body.proposal_id)) is not None:
            return before
        row = s.execute(text("""insert into platform.briefs (tenant_id, title, goal, fields, source, created_by)
            values (:t, :ti, :g, cast(:f as jsonb), :src, :by) returning *"""),
            {"t": ctx.tenant_id, "ti": body.title, "g": body.goal, "f": json.dumps(fields, ensure_ascii=False),
             "src": source, "by": ctx.principal.sub}).mappings().one()
        record(s, ctx.tenant_id, ctx.principal.sub, "brief.created", "brief", str(row["id"]), {"source": source}, trace)
        _approved_now(s, ctx.tenant_id, "brief.proposal", body.proposal_id, dict(row))
        return dict(row)


@router.post("/briefs", status_code=201)
def post_brief(body: BriefIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, EDITORS)
    return create_brief(ctx, body, "form", request.state.trace_id)


@router.get("/briefs")
def list_briefs(ctx: TenantCtx = Depends(tenant)):
    with tenant_session(ctx.tenant_id) as s:
        return [dict(r) for r in s.execute(text("select * from platform.briefs order by created_at desc")).mappings()]


def brief_fields(s, brief_id) -> list[str]:
    if brief_id is None:
        return []
    f = s.execute(text("select fields from platform.briefs where id = :b"), {"b": brief_id}).scalar_one_or_none()
    if f is None:
        raise UdcpError("VAL.NOT_FOUND", "brief not found")
    return f


# ---- datasets ----------------------------------------------------------------------------------------------------

def column_names(rows: Iterable[dict]) -> list[str]:
    """Every key of every row, in first-seen order."""
    out: dict[str, None] = {}
    for r in rows:
        out.update(dict.fromkeys(r))
    return list(out)


def cut(*marks: bool | None) -> bool | None:
    """Several truncation marks as one: True if any is cut, else None (not known) if any is unknown, else False."""
    return True if any(marks) else None if None in marks else False


def _active_job(s, dataset_id) -> uuid.UUID | None:
    """The dataset's ingest that is waiting or running, if any."""
    return s.execute(text("""select id from platform.jobs where kind = 'dataset.ingest' and dataset_id = :d
        and state not in ('COMPLETED', 'FAILED', 'CANCELLED') limit 1"""), {"d": str(dataset_id)}).scalar_one_or_none()


def _take_run_slot(tenant_id) -> None:
    freetier.check_db()
    if not ratelimit.take(tenant_id, "dataset_run", RUNS_PER_DAY, 86400):
        raise UdcpError("RATE.DAILY_RUNS", f"{RUNS_PER_DAY} dataset runs a day per workspace")


def _queue(s, tenant_id, actor: str, dataset_id, trace: str | None, extra: dict | None = None) -> uuid.UUID:
    jid = s.execute(text("""insert into platform.jobs (tenant_id, kind, payload, trace_id)
        values (:t, 'dataset.ingest', cast(:p as jsonb), :tr) returning id"""),
        {"t": tenant_id, "p": json.dumps({"dataset_id": str(dataset_id)} | (extra or {})), "tr": trace}).scalar_one()
    record(s, tenant_id, actor, "dataset.ingest_queued", "dataset", str(dataset_id), {"job_id": str(jid)}, trace)
    return jid


def queue_once(s, tenant_id, actor: str, dataset_id, trace: str | None, extra: dict | None = None) -> tuple[uuid.UUID, bool]:
    """Queue an ingest unless one is already waiting or running (repeated clicks or ticks do not pile up downloads).
    Returns (job id, already_queued)."""
    s.execute(text("select pg_advisory_xact_lock(hashtext('dataset.ingest:' || :d))"), {"d": str(dataset_id)})
    active = _active_job(s, dataset_id)
    if active:
        return active, True
    return _queue(s, tenant_id, actor, dataset_id, trace, extra), False


def _queue_dependents(s, tid, did, upstream: list[str]) -> list[str]:
    """Upstream-triggered refresh: every pipeline-backed dataset whose pipeline reads `did` (a source.dataset node)
    gets an ingest job, in the transaction that landed the version (the jobs table is the outbox; the worker moves
    the job through the state machine). `upstream` is the chain so far: a cycle or a long chain stops here."""
    chain = [*upstream, str(did)]
    if len(chain) > UPSTREAM_DEPTH:
        return []
    deps = s.execute(text("""select d.id from platform.datasets d join platform.pipelines p on p.id::text = d.source->>'pipeline_id'
        where exists (select 1 from jsonb_array_elements(p.graph->'nodes') n
                      where n->>'type' = 'source.dataset' and n->'config'->>'dataset_id' = :d)"""), {"d": str(did)}).scalars().all()
    queued = []
    for dep in deps:
        if str(dep) in chain:
            continue
        s.execute(text("select pg_advisory_xact_lock(hashtext('dataset.ingest:' || :d))"), {"d": str(dep)})
        # a running ingest may have read the old version, so only a waiting one covers this change
        if not s.execute(text("""select 1 from platform.jobs where kind = 'dataset.ingest' and dataset_id = :d
                and state in ('QUEUED', 'RETRYING')"""), {"d": str(dep)}).first():
            if not ratelimit.take(tid, "dataset_run", RUNS_PER_DAY, 86400):
                log.warning("dependent refresh skipped, daily runs used up tenant=%s dataset=%s", tid, dep)
                record(s, tid, "system:worker", "dataset.refresh_skipped", "dataset", str(dep),
                       {"reason": "RATE.DAILY_RUNS", "upstream_dataset": str(did)})
                continue
            _queue(s, tid, "system:worker", dep, None, {"upstream": chain})
        queued.append(str(dep))
    return queued


def _lock_ontology(s, tid) -> None:
    from .ontology import lock
    lock(s, tid)


def _queue_bind(s, tid, did, unchanged=None) -> None:
    """Published object types that read this dataset move to its new version once ontology.bind has checked it. A bind
    that already runs may have looked at the version before, so only a waiting one counts.
    unchanged: the version a refresh found again; bound types behind it without a reason had a bind that failed."""
    s.execute(text("""insert into platform.jobs (tenant_id, kind, payload)
        select :t, 'ontology.bind', jsonb_build_object('dataset_id', cast(:d as text))
        where exists (select 1 from platform.ontology_bindings where dataset_id = cast(:d as uuid)
                      and (cast(:v as uuid) is null or dataset_version_id <> :v and last_error_code is null))
          and not exists (select 1 from platform.jobs where kind = 'ontology.bind' and dataset_id = :d and state in ('QUEUED', 'RETRYING'))"""),
        {"t": tid, "d": str(did), "v": unchanged})


def _source_spec(body: DatasetIn, preset: dict) -> dict:
    """What the dataset will read (stored in datasets.source), validated against the connection's preset."""
    if body.pipeline_id:
        return {"pipeline_id": str(body.pipeline_id)}
    if preset.get("kind") in QUERY_KINDS:
        if not (body.sql or "").strip():
            raise UdcpError("VAL.INVALID_INPUT", "a database dataset needs one read-only query")
        return {"sql": body.sql.strip()}
    if preset.get("kind", "http") in ("http", "sample") and not preset.get("method"):  # GraphQL/MCP: not a GET
        if not body.path:
            raise UdcpError("VAL.INVALID_INPUT", "an API dataset needs a GET path")
        if preset.get("key_in_path") and (body.path.count("{key}") != 1 or "/{key}/" not in body.path.split("?")[0] + "/"):
            raise UdcpError("VAL.INVALID_INPUT", "this API takes its key in the path: put {key} where it goes")
        if body.next_path and body.next_path != LINK and not body.page_param:
            raise UdcpError("VAL.INVALID_INPUT", "a cursor needs the query parameter it goes back in")
        source = {"path": body.path, "records_path": body.records_path}
        if body.next_path == LINK and body.max_pages > 1:
            source |= {"next_path": LINK, "max_pages": body.max_pages}
        if ("{start}" in body.path) != ("{end}" in body.path) or (_ranged(body.path) and body.page_param):
            raise UdcpError("VAL.INVALID_INPUT", "range paging needs both {start} and {end} in the path, and no page_param")
        if _ranged(body.path):  # ECOS, 식품안전나라: /{start}/{end}/ in the path, filled per page
            source |= {"page_size": body.page_size, "max_pages": body.max_pages}
        if body.page_param and body.max_pages > 1:
            source |= {"page_param": body.page_param, "next_path": body.next_path, "max_pages": body.max_pages}
        return source
    raise UdcpError("VAL.INVALID_INPUT", "this connection kind cannot be ingested yet")


def create_dataset(ctx: TenantCtx, body: DatasetIn, trace: str | None) -> dict:
    if (body.connection_id is None) == (body.pipeline_id is None):
        raise UdcpError("VAL.INVALID_INPUT", "a dataset reads one connection or one pipeline")
    with tenant_session(ctx.tenant_id) as s:
        if (before := _approved_before(s, ctx.tenant_id, "dataset.proposal", body.proposal_id)) is not None:
            return before
        conn = s.execute(text("select preset from platform.connections where id = :c"),
                         {"c": body.connection_id}).one_or_none() if body.connection_id else None
        if body.pipeline_id:
            if s.execute(text("select 1 from platform.pipelines where id = :p"), {"p": body.pipeline_id}).first() is None:
                raise UdcpError("VAL.NOT_FOUND", "pipeline not found")
        elif conn is None:
            raise UdcpError("VAL.NOT_FOUND", "connection not found")
        source = _source_spec(body, PRESETS[conn.preset] if conn else {}) | _write_mode(body)
        brief_fields(s, body.brief_id)  # must exist in this tenant
        if s.execute(text("select count(*) from platform.datasets")).scalar_one() >= MAX_DATASETS:
            raise UdcpError("RATE.DATASET_LIMIT", f"at most {MAX_DATASETS} datasets per workspace; delete one first")
        _take_run_slot(ctx.tenant_id)
        did = s.execute(text("""insert into platform.datasets (tenant_id, connection_id, brief_id, name, source, created_by)
            values (:t, :c, :b, :n, cast(:src as jsonb), :by) returning id"""),
            {"t": ctx.tenant_id, "c": body.connection_id, "b": body.brief_id, "n": body.name,
             "src": json.dumps(source), "by": ctx.principal.sub}).scalar_one()
        record(s, ctx.tenant_id, ctx.principal.sub, "dataset.created", "dataset", str(did), {"name": body.name}, trace)
        jid = _queue(s, ctx.tenant_id, ctx.principal.sub, did, trace)
        _approved_now(s, ctx.tenant_id, "dataset.proposal", body.proposal_id, {"id": str(did), "job_id": str(jid)})
    return {"id": did, "job_id": jid}


@router.post("/datasets", status_code=201)
def post_dataset(body: DatasetIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, EDITORS)
    return create_dataset(ctx, body, request.state.trace_id)


def _staged(tid, did) -> str:
    return f"raw/{tid}/{did}/upload"  # under raw/<tenant>/: the workspace purge removes it by prefix


UPLOAD_PART = 1536 * 1024  # under main.MAX_BODY (2 MB, also the Pages proxy cap): bigger files come in parts
UPLOAD_PARTS_PER_DAY = int(os.environ.get("UDCP_UPLOAD_PARTS_PER_DAY", "40"))  # one person, one workspace
UPLOAD_PARTS_SERVICE_PER_DAY = int(os.environ.get("UDCP_UPLOAD_PARTS_SERVICE_PER_DAY", "300"))  # ~450 MB, all of Nexus


@router.post("/datasets/upload", status_code=201)
async def upload_dataset(request: Request, ctx: TenantCtx = Depends(tenant),
                         name: str = Query(min_length=1, max_length=100), filename: str = Query(min_length=1, max_length=200),
                         entry: str = Query(default="", max_length=300),
                         records_path: str = Query(default="", max_length=100, pattern=r"^[A-Za-z0-9_.-]*$"),
                         upload_id: uuid.UUID | None = None, part: int = Query(default=0, ge=0, le=99),
                         parts: int = Query(default=1, ge=1, le=100)):
    """The file is the request body (application/octet-stream), at most UDCP_MAX_RAW_MB, sent in parts of at most
    UPLOAD_PART bytes (upload_id, part 0..parts-1, in order). Each part but the last is staged and answered 202; the
    last assembles the file, stages it and queues the read, so the same job, report and processing follow."""
    from fastapi.responses import JSONResponse
    from starlette.concurrency import run_in_threadpool
    require_role(ctx, EDITORS)
    filerows.kind(filename)
    if parts * UPLOAD_PART > MAX_RAW + UPLOAD_PART or part >= parts or (parts > 1 and upload_id is None):
        raise UdcpError("VAL.FILE_TOO_LARGE" if parts * UPLOAD_PART > MAX_RAW + UPLOAD_PART else "VAL.INVALID_INPUT", "bad parts")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > UPLOAD_PART:
            raise UdcpError("VAL.FILE_TOO_LARGE", f"a part is at most {UPLOAD_PART} bytes")
    tid = ctx.tenant_id
    if part == 0 and parts > 1:  # refuse before the rest is sent, not after
        await run_in_threadpool(_check_room, tid, (parts - 1) * UPLOAD_PART)
    # Every part is a PUT to R2 before any quota check runs on the assembled file: cap parts per person and for the
    # whole service each day. shortcut: fixed daily counts (40 parts ~ 60 MB a person), tune with real sign-up numbers.
    if not (ratelimit.take(tid, f"upload_part:{ctx.principal.sub}", UPLOAD_PARTS_PER_DAY, 86_400)
            and ratelimit.take("service", "upload_part", UPLOAD_PARTS_SERVICE_PER_DAY, 86_400)):
        raise UdcpError("RATE.DAILY_UPLOADS", "upload parts per day reached")
    if part < parts - 1:
        await run_in_threadpool(freetier.check_storage, tid, len(buf))
        await run_in_threadpool(_stage, _staging(tid, upload_id, part), bytes(buf))
        return JSONResponse({"part": part, "received": len(buf)}, status_code=202)
    try:
        data = await run_in_threadpool(_assemble, tid, upload_id, parts, bytes(buf))
        if not data:
            raise UdcpError("DATA.NO_RECORDS", "empty file")
        if filename.lower().endswith(".zip"):  # refuse a bomb or an empty archive now; the full read happens in the worker
            found = filerows.entries(data, MAX_RAW)
            if not found:
                raise UdcpError("VAL.UNSUPPORTED_FILE", "no table file in zip")
            if entry and entry not in found:
                raise UdcpError("VAL.NOT_FOUND", "entry not in zip")
        out = await run_in_threadpool(_create_upload, ctx, data, name, filename.rsplit("/", 1)[-1], entry, records_path,
                                      request.state.trace_id)
    except UdcpError as e:
        if e.code.startswith(("VAL.", "DATA.")):  # the file itself is refused; otherwise the last part can be sent again
            await run_in_threadpool(_drop_staged, tid, upload_id, parts)
        raise
    await run_in_threadpool(_drop_staged, tid, upload_id, parts)
    return out


def _staging(tid, upload_id, part: int) -> str:
    """Outside raw/: the offsite backup copies raw/ and data/, never half-sent uploads. The workspace purge removes it."""
    return f"staging/{tid}/{upload_id}/{part}"


def _stage(key: str, body: bytes) -> None:
    """A part sent again after a dropped reply is fine when it is the same bytes."""
    try:
        storage.put(key, body)
    except UdcpError as e:
        if e.code != "CONFLICT.ALREADY_EXISTS" or storage.get(key) != body:
            raise


def _assemble(tid, upload_id, parts: int, last: bytes) -> bytes:
    """Staged parts in order, then the last."""
    try:
        data = b"".join(storage.get(_staging(tid, upload_id, n)) for n in range(parts - 1)) + last
    except UdcpError as e:
        raise UdcpError("VAL.INVALID_INPUT", "a part is missing; send the file again") if e.code == "VAL.NOT_FOUND" else e from None
    if len(data) > MAX_RAW:
        raise UdcpError("VAL.FILE_TOO_LARGE", f"over {_MB}")
    return data


def _drop_staged(tid, upload_id, parts: int) -> None:
    """shortcut: parts of an abandoned upload stay until the workspace purge (staging/<tenant>/ prefix); add a sweep of
    staging/ older than a day if they pile up."""
    for n in range(parts - 1):
        try:
            storage.delete(_staging(tid, upload_id, n))
        except UdcpError:
            log.warning("staged part delete failed tenant=%s", tid)


def _check_room(tid, size: int) -> None:
    with tenant_session(tid) as s:
        if s.execute(text("select count(*) from platform.datasets")).scalar_one() >= MAX_DATASETS:
            raise UdcpError("RATE.DATASET_LIMIT", f"at most {MAX_DATASETS} datasets per workspace; delete one first")
        used = s.execute(text("select coalesce(sum(bytes), 0) from platform.dataset_versions")).scalar()
    if used + size > STORAGE_QUOTA:
        raise UdcpError("RATE.STORAGE_FULL", f"storage quota: {used + size} of {STORAGE_QUOTA} bytes")
    freetier.check_storage(tid, size)


def _create_upload(ctx: TenantCtx, data: bytes, name: str, filename: str, entry: str, records_path: str, trace) -> dict:
    tid, did = ctx.tenant_id, uuid.uuid4()
    _check_room(tid, len(data))
    _take_run_slot(tid)
    key = storage.put(_staged(tid, did), data)
    source = {"upload": {"filename": filename, "entry": entry, "bytes": len(data)}, "records_path": records_path}
    try:
        with tenant_session(tid) as s:
            s.execute(text("""insert into platform.datasets (id, tenant_id, connection_id, name, source, created_by)
                values (:id, :t, null, :n, cast(:src as jsonb), :by)"""),
                {"id": did, "t": tid, "n": name, "src": json.dumps(source), "by": ctx.principal.sub})
            record(s, tid, ctx.principal.sub, "dataset.created", "dataset", str(did), {"name": name, "upload": filename}, trace)
            jid = _queue(s, tid, ctx.principal.sub, did, trace)
    except Exception:
        storage.delete(key)  # no row points at it
        raise
    return {"id": did, "job_id": jid}


def _from_upload(tid, ds) -> tuple[list[dict], object, bytes, bool]:
    """The staged file; after the first landing it is gone and the latest version's RAW (the same bytes) is read."""
    up = ds["source"]["upload"]
    try:
        data = storage.get(_staged(tid, ds["id"]))
    except UdcpError:
        with tenant_session(tid) as s:
            raw = s.execute(text("select raw_key from platform.dataset_versions where dataset_id = :d "
                                 "order by created_at desc limit 1"), {"d": ds["id"]}).scalar()
        if raw is None:
            raise
        data = storage.get(raw)
    rows_, doc, _, truncated = filerows.rows(up["filename"], data, MAX_RAW, up.get("entry") or "",
                                             ds["source"].get("records_path") or "")
    return rows_, doc, data, truncated


@router.post("/datasets/{did}/refresh", status_code=202)
def refresh(did: uuid.UUID, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, EDITORS)
    with tenant_session(ctx.tenant_id) as s:
        if s.execute(text("select 1 from platform.datasets where id = :d"), {"d": did}).first() is None:
            raise UdcpError("VAL.NOT_FOUND", "dataset not found")
        _take_run_slot(ctx.tenant_id)
        jid, already = queue_once(s, ctx.tenant_id, ctx.principal.sub, did, request.state.trace_id)
        return {"job_id": jid, "already_queued": already}


class ScheduleIn(BaseModel):
    every_hours: int | None = None  # 1, 6 or 24; null turns automatic refresh off


@router.put("/datasets/{did}/schedule")
def put_schedule(did: uuid.UUID, body: ScheduleIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, EDITORS)
    if body.every_hours not in (None, 1, 6, 24):
        raise UdcpError("VAL.INVALID_INPUT", "every_hours must be 1, 6, 24 or null")
    with tenant_session(ctx.tenant_id) as s:
        r = s.execute(text("""update platform.datasets set sync_every_hours = cast(:h as int),
            next_sync_at = now() + make_interval(hours => cast(:h as int))
            where id = :d returning next_sync_at"""), {"h": body.every_hours, "d": did}).one_or_none()
        if r is None:
            raise UdcpError("VAL.NOT_FOUND", "dataset not found")
        record(s, ctx.tenant_id, ctx.principal.sub, "dataset.schedule_changed", "dataset", str(did),
               {"every_hours": body.every_hours}, request.state.trace_id)
    return {"every_hours": body.every_hours, "next_sync_at": r.next_sync_at}


LIST = """select d.*, v.id as version_id, v.row_count, v.created_at as version_at, v.suggestions,
                 j.state as job_state, j.result as job_result
          from platform.datasets d
          left join lateral (select * from platform.dataset_versions where dataset_id = d.id
                             order by created_at desc limit 1) v on true
          left join lateral (select state, result from platform.jobs where kind = 'dataset.ingest'
                             and dataset_id = d.id::text order by created_at desc limit 1) j on true"""


def _summary(r) -> dict:
    out = {k: r[k] for k in ("id", "name", "connection_id", "brief_id", "source", "created_at", "version_id",
                             "row_count", "version_at", "job_state", "sync_every_hours", "next_sync_at")}
    out["job_error"] = (r["job_result"] or {}).get("error_code") if r["job_state"] in ("FAILED", "RETRYING") else None
    out["job_error_message"] = CATALOG[out["job_error"]]["ko"] if out["job_error"] in CATALOG else None
    out["warnings"] = sum(x["level"] == "warn" for x in (r["suggestions"] or []))
    return out


@router.get("/datasets")
def list_datasets(ctx: TenantCtx = Depends(tenant)):
    with tenant_session(ctx.tenant_id) as s:
        return [_summary(r) for r in s.execute(text(LIST + " order by d.created_at desc")).mappings()]


def get_dataset(ctx: TenantCtx, did) -> dict:
    with tenant_session(ctx.tenant_id) as s:
        # the latest version's detail rides on the same query: the console polls this, one round trip less
        r = s.execute(text(LIST.replace("v.suggestions,", "v.suggestions, v.fields, v.profile, v.truncated,") + " where d.id = :d"),
                      {"d": did}).mappings().one_or_none()
        if r is None:
            raise UdcpError("VAL.NOT_FOUND", "dataset not found")
        history = s.execute(text("select id, row_count, created_at from platform.dataset_versions where dataset_id = :d "
                                 "order by created_at desc limit 20"), {"d": did}).mappings().all()
    latest = {"id": r["version_id"], "created_at": r["version_at"]} | \
        {k: r[k] for k in ("row_count", "fields", "profile", "suggestions", "truncated")} if r["version_id"] else None
    return _summary(r) | {"latest": latest, "versions": [dict(h) for h in history]}


@router.get("/datasets/{did}")
def dataset(did: uuid.UUID, ctx: TenantCtx = Depends(tenant)):
    return get_dataset(ctx, did)


def _version(ctx: TenantCtx, did, version=None):
    """(id, data_key, row_count, fields, truncated) of the latest version, or of `version` when it belongs to this dataset."""
    with tenant_session(ctx.tenant_id) as s:
        v = s.execute(text("select id, data_key, row_count, fields, truncated from platform.dataset_versions where dataset_id = :d "
                           + ("and id = :v " if version else "") + "order by created_at desc limit 1"),
                      {"d": did, "v": version}).one_or_none()
    if v is None:
        raise UdcpError("VAL.NOT_FOUND", "no such version" if version else "no data yet")
    if not v.data_key.startswith(f"data/{ctx.tenant_id}/"):  # belt and braces: keys are tenant-prefixed by construction
        raise UdcpError("PERM.DENIED", "object outside tenant")
    return v


CACHE_BYTES = int(os.environ.get("UDCP_JSONL_CACHE_MB", "16" if _PROD else "64")) * 1024 * 1024
_cache: OrderedDict[str, bytes] = OrderedDict()
_cache_lock = threading.Lock()
# Versions too big for the memory LRU are kept decompressed in temp files, so a page does not download and gunzip the
# whole object again. shortcut: assumes the temp dir is disk (on tmpfs this is memory: set UDCP_JSONL_DISK_MB=0).
DISK_BYTES = int(os.environ.get("UDCP_JSONL_DISK_MB", "64" if _PROD else "256")) * 1024 * 1024
_disk: OrderedDict[str, tuple[str, int]] = OrderedDict()  # key -> (path, size)


@cache
def _disk_dir() -> str:
    d = tempfile.mkdtemp(prefix="udcp-jsonl-")  # 0700, per process
    atexit.register(shutil.rmtree, d, True)
    return d


def _unlink(path: str) -> None:
    try:
        os.unlink(path)  # an already open reader keeps its data
    except OSError:
        pass


def _spill(key: str, data: bytes) -> None:
    path = None
    try:
        with tempfile.NamedTemporaryFile(dir=_disk_dir(), delete=False) as f:
            path = f.name
            f.write(data)
    except OSError as e:  # a full or missing temp dir only costs speed
        log.warning("jsonl disk cache unavailable (%s)", type(e).__name__)
        if path:
            _unlink(path)
        return
    with _cache_lock:
        if old := _disk.pop(key, None):
            _unlink(old[0])
        _disk[key] = (path, len(data))
        while sum(size for _, size in _disk.values()) > DISK_BYTES:
            _unlink(_disk.popitem(last=False)[1][0])


def _forget(key: str) -> None:
    from . import objindex  # it imports this module
    objindex.forget(key)
    with _cache_lock:
        _cache.pop(key, None)
        if old := _disk.pop(key, None):
            _unlink(old[0])


def _open(key: str) -> BinaryIO:
    """The JSONL of one version, decompressed, to read line by line. Objects are write-once, so a key's bytes never
    change: an LRU bounded by total bytes (memory, or disk for big ones) saves re-downloading it for every page."""
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return io.BytesIO(_cache[key])  # shares the bytes, no copy
        if key in _disk:
            try:
                f = open(_disk[key][0], "rb")
                _disk.move_to_end(key)
                return f
            except OSError:  # removed under us
                del _disk[key]
    raw = storage.get(key)
    data = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw  # gzip since 0031; older versions are plain
    if len(data) <= CACHE_BYTES // 4:  # one big version must not evict everything else
        with _cache_lock:
            _cache[key] = data
            while sum(map(len, _cache.values())) > CACHE_BYTES:
                _cache.popitem(last=False)
    elif len(data) <= DISK_BYTES:
        _spill(key, data)
    return io.BytesIO(data)


def _jsonl(key: str) -> bytes:
    with _open(key) as f:
        return f.read()


def _eq_text(v) -> str:
    """A cell as the text an equals filter compares with: null is empty, booleans are true/false."""
    return "" if v is None else ("true" if v else "false") if isinstance(v, bool) else str(v)


def _read(ctx: TenantCtx, did, limit: int | None = None, offset: int = 0, version=None,
          where: dict[str, str] | None = None) -> tuple[list[dict], int, uuid.UUID]:
    """(rows, total, version id). With limit only that many lines are parsed (a 50-row preview of a large version
    does not decode all of it). `where` (column -> value, equals) filters in memory over the version's own columns,
    and total counts the matches: no SQL is built from it."""
    v = _version(ctx, did, version)
    if where:
        unknown = set(where) - {f.get("name") for f in v.fields or []}
        if unknown:
            raise UdcpError("VAL.INVALID_INPUT", f"unknown column {sorted(unknown)[0][:100]!r}")
        out, total = [], 0  # only the page is kept; every match is counted
        with _open(v.data_key) as f:
            for r in map(json.loads, f):
                if all(_eq_text(r.get(c)) == x for c, x in where.items()):
                    if total >= offset and (limit is None or len(out) < limit):
                        out.append(r)
                    total += 1
        return out, total, v.id
    with _open(v.data_key) as f:  # one JSON line per row, no blank lines; skipped rows are not parsed
        lines = islice(f, offset, None if limit is None else offset + limit)
        return [json.loads(line) for line in lines], v.row_count, v.id


def _latest(ctx: TenantCtx, did, limit: int | None = None, offset: int = 0) -> tuple[list[dict], int]:
    return _read(ctx, did, limit, offset)[:2]


def _latest_rows(ctx: TenantCtx, did, limit: int | None = None) -> list[dict]:
    return _latest(ctx, did, limit)[0]


@router.get("/datasets/{did}/rows")
def rows(did: uuid.UUID, limit: int = Query(PREVIEW_ROWS, ge=1, le=500), offset: int = Query(0, ge=0, le=10_000_000),
         version: uuid.UUID | None = None, where: list[str] = Query([], max_length=10),
         ctx: TenantCtx = Depends(tenant)):
    """A page of the latest version (or of `version`, so a script paging a large dataset is not switched to a newer
    version halfway): rows offset..offset+limit, total and the version id (API tokens, scripts).
    where=column=value (repeatable, all must hold) keeps rows whose column equals the value; total counts matches."""
    filters: dict[str, str] = {}
    for w in where:
        col, eq, val = w.partition("=")
        if not eq or not col or len(col) > 100 or len(val) > 1000:
            raise UdcpError("VAL.INVALID_INPUT", "where takes column=value")
        filters[col] = val
    data, total, vid = _read(ctx, did, limit, offset, version, filters)
    return {"rows": data, "total": total, "offset": offset, "version_id": vid}


@router.get("/datasets/{did}/openapi.json")
def dataset_openapi(did: uuid.UUID, request: Request, ctx: TenantCtx = Depends(tenant)):
    """An OpenAPI 3.1 document for this one dataset's rows endpoint, typed from its latest profile, so the result can
    be used from any OpenAPI client with an API token. Members only, like the data itself."""
    d = get_dataset(ctx, did)
    fields = (d.get("latest") or {}).get("fields") or []
    props = {f["name"]: {"type": [f["type"], "null"]} | ({"format": "date"} if f.get("format") == "date" else {})
             for f in fields if f.get("type") in ("string", "integer", "number", "boolean", "array", "object")}
    return {
        "openapi": "3.1.0",
        "info": {"title": f"Nexus 데이터셋: {d['name']}", "version": str((d.get("latest") or {}).get("id") or "none"),
                 "description": "최신 버전의 행을 페이지로 읽습니다. 데이터셋 읽기 권한이 있는 API 토큰이 필요합니다."},
        "servers": [{"url": CONSOLE_URL.rstrip("/") + "/api/v1"}],  # behind the proxy base_url is the Render host
        "security": [{"token": []}],
        "components": {"securitySchemes": {"token": {"type": "http", "scheme": "bearer", "description": "워크스페이스 API 토큰"}},
                       "schemas": {"Row": {"type": "object", "properties": props}}},
        "paths": {f"/datasets/{did}/rows": {"get": {
            "operationId": "listRows", "summary": d["name"],
            "parameters": [
                {"name": "X-Tenant-Id", "in": "header", "required": True, "schema": {"type": "string", "const": str(ctx.tenant_id)}},
                {"name": "limit", "in": "query", "schema": {"type": "integer", "minimum": 1, "maximum": 500, "default": PREVIEW_ROWS}},
                {"name": "offset", "in": "query", "schema": {"type": "integer", "minimum": 0, "default": 0}},
                {"name": "version", "in": "query", "description": "이 버전으로 고정해 읽습니다(첫 응답의 version_id). 없으면 최신 버전",
                 "schema": {"type": "string", "format": "uuid"}},
                {"name": "where", "in": "query", "description": "열=값(같음). 여러 번 쓰면 모두 맞는 행만. total은 맞는 행 수",
                 "schema": {"type": "array", "maxItems": 10, "items": {"type": "string"}}, "style": "form", "explode": True}],
            "responses": {"200": {"description": "행 한 페이지", "content": {"application/json": {"schema": {
                "type": "object", "required": ["rows", "total", "offset", "version_id"],
                "properties": {"rows": {"type": "array", "items": {"$ref": "#/components/schemas/Row"}},
                               "total": {"type": "integer"}, "offset": {"type": "integer"},
                               "version_id": {"type": "string", "format": "uuid"}}}}}},
                          "401": {"description": "토큰 없음 또는 만료"}, "403": {"description": "권한 없음"},
                          "404": {"description": "데이터셋, 데이터 또는 그 버전 없음"}}}}},
    }


RUNS = 20
WAITING = ("QUEUED", "RETRYING")  # a run that has not started can be cancelled; a running one finishes (no safe stop)


@router.get("/datasets/{did}/runs")
def runs(did: uuid.UUID, ctx: TenantCtx = Depends(tenant)):
    """The last RUNS ingest runs, newest first: state, attempts, outcome (catalog code and Korean message only)."""
    with tenant_session(ctx.tenant_id) as s:
        rows = s.execute(text("""select id, state, attempt, max_attempts, created_at, updated_at, result
            from platform.jobs where kind = 'dataset.ingest' and dataset_id = :d order by created_at desc limit :n"""),
            {"d": str(did), "n": RUNS}).mappings().all()
    out = []
    for r in rows:
        res = r["result"] or {}
        code = res.get("error_code")
        out.append({"id": r["id"], "state": r["state"], "attempt": r["attempt"], "max_attempts": r["max_attempts"],
                    "created_at": r["created_at"], "updated_at": r["updated_at"], "rows": res.get("rows"),
                    "unchanged": bool(res.get("unchanged")), "truncated": bool(res.get("truncated")),
                    "error_code": code, "error_message": CATALOG[code]["ko"] if code in CATALOG else None,
                    "cancellable": r["state"] in WAITING})
    return out


@router.post("/datasets/{did}/runs/{jid}/cancel")
def cancel_run(did: uuid.UUID, jid: uuid.UUID, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, EDITORS)
    with tenant_session(ctx.tenant_id) as s:
        # the row lock keeps the worker's claim (FOR UPDATE SKIP LOCKED) from taking it while we cancel
        j = s.execute(text("""select state, row_version from platform.jobs where id = :j and kind = 'dataset.ingest'
            and dataset_id = :d for update"""), {"j": jid, "d": str(did)}).one_or_none()
        if j is None:
            raise UdcpError("VAL.NOT_FOUND", "run not found")
        if j.state not in WAITING:
            raise UdcpError("STATE.INVALID_TRANSITION", f"{j.state} cannot be cancelled here")
        transition(s, "job", jid, "CANCELLED", expected_version=j.row_version, actor_type="user",
                   actor_id=ctx.principal.sub, reason_code="user.cancelled", trace_id=request.state.trace_id)
        record(s, ctx.tenant_id, ctx.principal.sub, "dataset.run_cancelled", "dataset", str(did), {"job": str(jid)},
               request.state.trace_id)
    return {"state": "CANCELLED"}


@router.delete("/datasets/{did}", status_code=204)
def delete_dataset(did: uuid.UUID, request: Request, ctx: TenantCtx = Depends(tenant)):
    """Deletes the dataset, every version and their stored objects. Refused while an ingest is waiting or running, so
    no run lands a version on a dataset that is gone. Pipelines that read it fail on their next run (not found)."""
    require_role(ctx, EDITORS)
    with tenant_session(ctx.tenant_id) as s:
        _lock_ontology(s, ctx.tenant_id)  # before the row: publish takes them in this order
        d = s.execute(text("select name from platform.datasets where id = :d for update"), {"d": did}).one_or_none()
        if d is None:
            raise UdcpError("VAL.NOT_FOUND", "dataset not found")
        if _active_job(s, did):
            raise UdcpError("CONFLICT.DATASET_BUSY", "an ingest is waiting or running")
        if s.execute(text("select 1 from platform.ontology_bindings where dataset_id = :d limit 1"), {"d": did}).first():
            raise UdcpError("CONFLICT.USED_BY_ONTOLOGY", "a published object type reads this dataset")
        keys = s.execute(text("delete from platform.dataset_versions where dataset_id = :d returning raw_key, data_key"),
                         {"d": did}).all()
        s.execute(text("delete from platform.datasets where id = :d"), {"d": did})
        record(s, ctx.tenant_id, ctx.principal.sub, "dataset.deleted", "dataset", str(did),
               {"name": d.name, "versions": len(keys)}, request.state.trace_id)
    _drop_objects(ctx.tenant_id, [*keys, (_staged(ctx.tenant_id, did),)])  # an upload's staged file, if no run took it


def _drop_objects(tenant_id, keys) -> None:
    """After the rows are gone (committed): an object left by a failed delete is unreachable, never dangling."""
    for k in (k for pair in keys for k in pair):
        _forget(k)
        if k.startswith((f"raw/{tenant_id}/", f"data/{tenant_id}/")):
            try:
                storage.delete(k)
            except UdcpError:  # shortcut: logged orphan, no retry queue; add a sweep if it ever happens in practice
                log.warning("object delete failed tenant=%s", tenant_id)


def _cell(v) -> str:
    if v is None or isinstance(v, (bool, int, float)):  # numbers stay numbers (-5 is not a formula)
        return "" if v is None else str(v)
    s = json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s  # spreadsheet formula injection (CSV export)


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# The two memory peaks (an xlsx built whole, an ingest parsing RAW) never overlap in one process (ADR-0016 §4):
# a busy xlsx export is refused, an ingest waits.
HEAVY = threading.Semaphore(1)
_XLSX_SLOT = HEAVY


@contextmanager
def _xlsx_slot():
    """Taken before rows are read or parsed for an xlsx; a busy one is refused, not queued in memory."""
    if not _XLSX_SLOT.acquire(blocking=False):
        raise UdcpError("RATE.LIMITED", "another xlsx export is being built")
    try:
        yield
    finally:
        _XLSX_SLOT.release()


def _xlsx_cap(rows: int) -> None:
    if rows > XLSX_MAX_ROWS:
        raise UdcpError("VAL.EXPORT_TOO_LARGE", f"{rows} rows; xlsx export takes up to {XLSX_MAX_ROWS}")


def _table(cols: list[str], data: Iterable[dict], fmt: str, name: str) -> Response:
    """For xlsx the caller holds _xlsx_slot."""
    if fmt == "xlsx":
        return Response(xlsx.build(cols, data), media_type=XLSX,
                        headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})
    if fmt == "parquet":
        return _parquet(cols, lambda: data, name)
    return StreamingResponse(_csv_lines(cols, data), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


def _parquet(cols: list[str], open_rows, name: str) -> Response:
    """Streamed row group by row group: no row cap and no slot, like CSV."""
    return StreamingResponse(parquet.stream(cols, open_rows), media_type="application/vnd.apache.parquet",
                             headers={"Content-Disposition": f'attachment; filename="{name}.parquet"'})


def table_file(cols: list[str], data: list[dict], fmt: str, name: str) -> Response:
    """CSV (UTF-8 BOM, formula-safe cells), a one-sheet xlsx or Parquet."""
    if fmt == "xlsx":
        _xlsx_cap(len(data))
    with _xlsx_slot() if fmt == "xlsx" else nullcontext():
        return _table(cols, data, fmt, name)


def _csv_lines(cols: list[str], data):
    """CSV in chunks of CSV_BATCH rows; `data` may be a generator, so a large version is never held as dicts and text."""
    buf = io.StringIO()
    w = csv.writer(buf)
    buf.write("\ufeff")
    w.writerow([_cell(c) for c in cols])
    for i, r in enumerate(data, 1):
        w.writerow([_cell(r.get(c)) for c in cols])
        if i % CSV_BATCH == 0:
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate()
    if buf.tell():
        yield buf.getvalue()


@router.get("/datasets/{did}/export.{fmt}")
def export(did: uuid.UUID, fmt: Literal["csv", "xlsx", "parquet"], request: Request, ctx: TenantCtx = Depends(tenant)):
    v = _version(ctx, did)
    if fmt == "xlsx":
        _xlsx_cap(v.row_count)
    with _xlsx_slot() if fmt == "xlsx" else nullcontext():
        f = _open(v.data_key)  # rows are parsed one at a time from here, never held as a list
        with tenant_session(ctx.tenant_id) as s:
            record(s, ctx.tenant_id, ctx.principal.sub, "dataset.exported", "dataset", str(did),
                   {"rows": v.row_count, "format": fmt}, request.state.trace_id)
        cols = [c["name"] for c in v.fields or []]  # first-seen order, as profile.analyze wrote them
        if not cols or len(cols) >= profile.MAX_FIELDS:  # the profile stops there: read the names from the rows
            cols = column_names(map(json.loads, f))
            f.seek(0)

        def rows():  # from the start again: parquet reads the file twice
            f.seek(0)
            return map(json.loads, f)

        if fmt == "parquet":
            return _parquet(cols, rows, f"dataset-{did}")
        return _table(cols, rows(), fmt, f"dataset-{did}")


# ---- ingest (worker) ---------------------------------------------------------------------------------------------

def _ranged(path: str) -> bool:
    return "{start}" in path and "{end}" in path


def _with_param(url: str, name: str, value) -> str:
    u = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if k != name] + [(name, str(value))]
    return urlunsplit(u._replace(query=urlencode(q)))


def _next_url(url: str, nxt: str) -> str:
    """A next-page URL from the response. Only on the connection's own origin (scheme, host, port): another host would
    be a request the egress allowlist and the user never agreed to. Query values it leaves out (a key) are carried over."""
    a, b = urlsplit(url), urlsplit(nxt)
    if (a.scheme, a.hostname, a.port) != (b.scheme, b.hostname, b.port):
        raise UdcpError("NET.EGRESS_BLOCKED", "next page URL on another host")
    q = parse_qsl(b.query, keep_blank_values=True)
    have = {k for k, _ in q}
    q += [(k, v) for k, v in parse_qsl(a.query, keep_blank_values=True) if k not in have]
    return urlunsplit(b._replace(query=urlencode(q)))


def _dig(doc, path: str):
    for part in path.split("."):
        doc = doc.get(part) if isinstance(doc, dict) else None
    return doc if isinstance(doc, (str, int)) and not isinstance(doc, bool) else None


LINK = "@link"
_LINK_NEXT = re.compile(r'<([^>]+)>\s*;[^,]*\brel="?next"?', re.IGNORECASE)


def _get(preset: dict, url: str, headers: dict, budget: int) -> tuple[bytes, str | None]:
    """(body, the Link header's rel="next" URL if any)."""
    if preset.get("robots"):  # web pages: the site's robots.txt decides, before any page is read
        from . import webtable
        if not webtable.allowed(url):
            raise UdcpError("DATA.ROBOTS_DISALLOWED", "robots.txt disallows this page")
    try:
        reply = egress.get(url, headers, max_body=budget)
    except Exception as e:  # classified to a catalog code; the message may carry hosts or IPs
        raise UdcpError(classify(preset, None, b"", e)[1], type(e).__name__) from None
    state, code = classify(preset, reply.status, reply.body, None)
    if state != "CONNECTED":
        raise UdcpError(code or "NET.UNEXPECTED_RESPONSE", f"HTTP {reply.status}")
    if len(reply.body) >= budget:
        raise UdcpError("VAL.INVALID_INPUT", f"response larger than {_MB}; narrow the request")
    m = _LINK_NEXT.search(reply.headers.get("link", ""))
    return reply.body, m.group(1) if m else None


def _scrub(secret: dict | None) -> list[bytes]:
    """The key as an API might echo it back (plain, path-quoted, form-encoded), to blank out of response bodies before
    anything is stored or shown: open-data APIs carry it in the URL, and some echo the request URL."""
    out: set[bytes] = set()
    for k in ("value", "password", "username", "client_secret"):  # pair presets (KAMIS) send both halves in the URL
        v = (secret or {}).get(k) or ""
        for v in {v, plain_key(v)}:
            forms = (v, quote(v, safe=""), quote_plus(v), v.replace("/", "\\/"),  # JSON may escape / as \/
                     re.sub(r"%[0-9A-F]{2}", lambda m: m.group().lower(), quote(v, safe="")))  # %2b as well as %2B
            out |= {x.encode() for x in forms if len(x) >= 8}
    return sorted(out, key=len, reverse=True)


def _fetch_http(preset: dict, req: tuple[str, dict] | None, ds, scrub: Sequence[bytes] = ()) -> tuple[list[dict], object, bytes, bool]:
    """req is (url, headers) built by the caller, which drops the secret before any network call; None for sample.
    Range paging: {start} and {end} in the path become 1..page_size, then the next range, up to max_pages.
    Paging (source.page_param, max_pages > 1): with next_path, the cursor found there goes back as page_param;
    without, page_param counts 1, 2, 3... It stops at an empty page, a missing or repeated cursor, max_pages, or
    MAX_RAW over all pages. RAW is then a JSON array of the page bodies as read."""
    src = ds["source"]
    rp = src.get("records_path") or None
    if req is None:  # built-in synthetic rows: no network, one page
        raw = sample.body(src["path"])
        if raw is None:
            raise UdcpError("VAL.NOT_FOUND", "example data has /orders and /customers only")
        rows_, doc = profile.rows_from(raw, rp)
        return rows_, doc, raw, False
    url, headers = req
    ranged, size = _ranged(url), src.get("page_size", 100)
    param, nxt = src.get("page_param"), src.get("next_path")
    link = nxt == LINK  # the next page's URL is in the Link header (RFC 8288 rel="next"), e.g. GitHub
    portal_file = not rp and research.FILE_PAGE.fullmatch(url)  # its file, the newest one now; with table.N, the page itself
    pages = src.get("max_pages", 1) if (param or ranged or link) and not portal_file else 1
    link_next = None
    bodies, rows_, seen, doc, token, used = [], [], set(), None, None, 2  # used: RAW bytes so far, with [ , ]
    capped = False  # more rows may exist than were read: reported as truncated
    try:
        for n in range(1, pages + 1):
            if ranged:  # 1-based inclusive ranges: 1..size, size+1..2*size
                page_url = url.replace("{start}", str((n - 1) * size + 1)).replace("{end}", str(n * size))
            elif n > 1 and nxt and isinstance(token, str) and token.startswith(("http://", "https://")):
                try:  # the API hands back the whole next URL (same origin only)
                    page_url = _next_url(url, token)
                except UdcpError:
                    capped = True
                    break
            elif not param or (nxt and n == 1):
                page_url = url
            else:
                page_url = _with_param(url, param, token if nxt else n)
            try:
                body, link_next = (research.data_go_kr_file(url, MAX_RAW), None) if portal_file else \
                    _get(preset, page_url, headers, MAX_RAW - used)
            except UdcpError as e:
                if not bodies or e.entry["retryable"]:  # a timeout or 429 is not the end: retry, never store a fragment
                    raise
                capped = True  # a later page failed (e.g. a provider's page limit): keep the pages already read
                break
            for k in scrub:
                body = body.replace(k, b"[REDACTED]")
            try:
                got, doc = profile.rows_from(body, rp, MAX_RAW)
                if scrub and body[:2] == b"PK" and filerows.holds(body, scrub, got, MAX_RAW):
                    raise UdcpError("VAL.UNSUPPORTED_FILE", "the packed file repeats the key; not stored")
                capped |= doc is None and filerows.full(got)
            except UdcpError as e:
                if not bodies:
                    raise
                # past the last page data.go.kr sends an empty items or NODATA (03): the end. Anything else is a cut
                capped |= not re.search(r"^no list at|with no rows$|=0?3$", e.detail or "")
                break
            bodies.append(body)
            used += len(body) + 1
            rows_ += got
            if not got or len(rows_) >= profile.MAX_ROWS or (ranged and len(got) < size):  # a short page is the last
                break
            if nxt:
                token = link_next if link else _dig(doc, nxt)
                if token in (None, "", False) or str(token) in seen:
                    break
                seen.add(str(token))
        else:
            # stopped at max_pages with rows still coming; a single page says itself whether more follow
            capped |= pages > 1 or ranged or bool(link_next) or profile._more_pages(doc, len(rows_))
    finally:
        headers.clear()
    full = capped or len(rows_) >= profile.MAX_ROWS  # rows_from also stops at MAX_ROWS: more may have been there
    if len(bodies) == 1:
        return rows_, doc, bodies[0], full
    return rows_[:profile.MAX_ROWS], doc, b"[" + b",".join(bodies) + b"]", full


def _from_pipeline(tid, ds) -> tuple[list[dict], bytes, bool | None]:
    """Run the dataset's pipeline as the person who made the dataset, with their current role (one who left the
    workspace stops it). AI steps reuse their saved plan and never call the AI here, like the CSV export."""
    from .auth import Principal
    from .pipelines import NODE_ROWS, Graph, _get, result_of, run_graph
    with tenant_session(tid) as s:
        role = s.execute(text("select role from platform.memberships where user_sub = :u"), {"u": ds["created_by"]}).scalar()
    if role is None:
        raise UdcpError("PERM.DENIED", "the dataset's creator is no longer in the workspace")
    ctx = TenantCtx(tid, role, Principal(ds["created_by"], None))
    p = _get(ctx, uuid.UUID(ds["source"]["pipeline_id"]))
    out = run_graph(ctx, Graph.model_validate(p["graph"]), preview=NODE_ROWS, ai=False)
    result = result_of(out)
    rows_ = result["rows"]
    truncated = cut(out["nodes"][out["target"]]["truncated"], result["total"] > len(rows_))
    body = json.dumps({"pipeline_id": str(p["id"]), "graph": p["graph"], "rows": rows_}, ensure_ascii=False, default=str).encode()
    if len(body) >= MAX_RAW:
        raise UdcpError("VAL.INVALID_INPUT", f"result larger than {_MB}; add a limit or select step")
    return rows_, body, truncated


def ingest(job) -> dict:
    """dataset.ingest handler: GET the source, land RAW, parse, profile, store a version. Raises UdcpError."""
    did = uuid.UUID(str(job.payload.get("dataset_id")))
    tid = job.tenant_id  # from the job row, never from the payload
    with tenant_session(tid) as s:
        ds = s.execute(text("select * from platform.datasets where id = :d"), {"d": did}).mappings().one_or_none()
        if ds is None:
            raise UdcpError("VAL.NOT_FOUND", "dataset not found")
        wanted = brief_fields(s, ds["brief_id"])
        # a retry of a job that already landed (process or database lost before COMPLETED): appending again doubles rows
        done = s.execute(text("select id, row_count, truncated from platform.dataset_versions where job_id = :j"),
                         {"j": job.id}).one_or_none()
    if done:
        out = {"version_id": str(done.id), "rows": done.row_count, "truncated": done.truncated}
    else:
        with HEAVY:  # waits for a running xlsx export or ingest; the lease heartbeat keeps going meanwhile
            if "pipeline_id" in ds["source"]:
                rows_, body, truncated = _from_pipeline(tid, ds)
                doc = None
            elif "upload" in ds["source"]:
                rows_, doc, body, truncated = _from_upload(tid, ds)
            else:
                rows_, doc, body, truncated = _from_source(tid, ds)
            out = _store(job, tid, did, rows_, doc, body, truncated, wanted, ds["source"])
    if "upload" in ds["source"]:  # the version's RAW now holds the file: drop the staged copy (a failed delete is retried next read)
        try:
            storage.delete(_staged(tid, did))
        except UdcpError:
            log.warning("staged upload delete failed tenant=%s", tid)
    return out


def _from_source(tid, ds) -> tuple[list[dict], object, bytes, bool]:
    with tenant_session(tid) as s:
        conn = s.execute(text("select * from platform.connections where id = :c"), {"c": ds["connection_id"]}).mappings().one()
        if conn["state"] in ("NOT_CONFIGURED", "DISABLED"):
            raise UdcpError("VAL.SECRET_REQUIRED", f"connection is {conn['state']}")
        secret = None
        if conn["auth_type"] != "none":
            v = s.execute(text("select version, kek_id, wrapped_dek, ciphertext, expires_at <= now() as expired "
                               "from platform.secret_versions where connection_id = :c and status = 'current'"),
                          {"c": conn["id"]}).one_or_none()
            if v is None:
                raise UdcpError("VAL.SECRET_REQUIRED", "no current secret")
            if v.expired:  # the worker's expiry sweep destroys it; never use it meanwhile
                raise UdcpError("AUTH.EXPIRED", "secret expired")
            secret = vault.unseal(vault.Sealed(v.kek_id, bytes(v.wrapped_dek), bytes(v.ciphertext)),
                                  vault.aad(tid, conn["id"], v.version))
    preset = PRESETS[conn["preset"]]
    truncated = False
    if "sql" in ds["source"]:  # database: rows come back already shaped; RAW keeps the query and the rows as read
        try:
            out = readonly_query(conn, secret, ds["source"]["sql"], DB_ROWS, full=True, max_bytes=MAX_RAW)
        finally:
            del secret
        rows_, doc, truncated = out["rows"], None, out["truncated"]
        body = json.dumps({"sql": ds["source"]["sql"], "columns": out["columns"], "rows": rows_, "truncated": truncated},
                          ensure_ascii=False, default=str).encode()
        if len(body) >= MAX_RAW:
            raise UdcpError("VAL.INVALID_INPUT", f"result larger than {_MB}; select fewer columns or rows")
    else:
        req = None if preset.get("kind") == "sample" else _request(conn, secret, ds["source"]["path"])
        scrub = _scrub(secret)
        del secret
        try:
            rows_, doc, body, truncated = _fetch_http(preset, req, ds, scrub)
        except UdcpError as e:  # a key that has worked is not the problem: this API's approval is
            if e.code == "AUTH.KEY_OR_APPROVAL" and conn["state"] == "CONNECTED":
                raise UdcpError("PERM.NOT_APPROVED", e.detail) from None
            raise
        rows_ = profile.coerce(rows_)
    return rows_, doc, body, truncated


def _merge(last_key: str, new: list[dict], source: dict) -> tuple[list[dict], bool]:
    """append: the previous version's rows, then the new ones. upsert: previous rows by key columns, a new row with
    the same key replaces it in place, other new rows go last. Over profile.MAX_ROWS the oldest rows drop (truncated)."""
    old = [json.loads(line) for line in _jsonl(last_key).splitlines() if line]
    if source.get("write_mode") == "append":
        rows_ = old + new
    else:
        keys = source["key_columns"]
        if any(r.get(c) in (None, "") for r in new for c in keys):
            raise UdcpError("DATA.REQUIRED_MISSING", f"upsert key columns {keys} must be present in every new row")
        merged: dict = {}
        for i, r in enumerate(old):  # an old row without its key cannot be matched: it is kept as it is
            k = tuple(json.dumps(r.get(c), default=str) for c in keys)
            merged[k if all(r.get(c) not in (None, "") for c in keys) else ("#old", i)] = r
        for r in new:
            merged[tuple(json.dumps(r.get(c), default=str) for c in keys)] = r
        rows_ = list(merged.values())
    return rows_[-profile.MAX_ROWS:], len(rows_) > profile.MAX_ROWS


def _upstream(job) -> list[str]:
    return [str(x) for x in (getattr(job, "payload", None) or {}).get("upstream") or []][:UPSTREAM_DEPTH]


def _clean(v, depth: int = 0):
    """The value as Postgres and JSON can hold it: no NaN/Infinity, NUL or lone surrogates. shortcut: nesting past
    20 levels is kept as its JSON text, raise it if a source really nests deeper."""
    if isinstance(v, str):
        return v if v.isascii() and "\x00" not in v else v.replace("\x00", "").encode("utf-8", "replace").decode()
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, (list, dict)):
        if depth > 20:
            return json.dumps(v, default=str).replace("\\u0000", "")
        if isinstance(v, list):
            return [_clean(x, depth + 1) for x in v]
        return {_clean(k, depth): _clean(x, depth + 1) for k, x in v.items()}
    return v


def _store(job, tid, did, rows_: list[dict], doc, body: bytes, truncated: bool | None, wanted, source: dict | None = None) -> dict:
    """Profile the rows and land a version (RAW + JSONL), fenced by the job's lease; prune old versions.
    RAW always keeps what this read returned; the version holds the rows after the dataset's write mode."""
    source = source or {}
    rows_, doc = _clean(rows_), _clean(doc)
    with tenant_session(tid) as s:
        last = s.execute(text("select id, content_sha256, fields, row_count, data_key, truncated from platform.dataset_versions "
                              "where dataset_id = :d order by created_at desc limit 1"), {"d": did}).one_or_none()
    if not rows_ and last is not None and last.row_count:  # an empty reply must not replace good data (and prune it)
        raise UdcpError("DATA.NO_RECORDS", "the source returned no rows; the previous version is kept")
    if source.get("write_mode") in ("append", "upsert") and last is not None:
        rows_, dropped = _merge(last.data_key, rows_, source)
        truncated = cut(truncated, dropped, last.truncated)  # rows missing from an earlier read are still missing
    data = "\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in rows_).encode()
    digest = hashlib.sha256(data).digest()
    if last is not None and last.content_sha256 == digest:  # same rows as the latest version: nothing new to keep
        # but the source may have grown past a limit, or come back under it: only the mark changes
        with tenant_session(tid) as s:
            _lock_ontology(s, tid)
            _queue_bind(s, tid, did, unchanged=last.id)
            changed = s.execute(text("""update platform.dataset_versions set truncated = :c where id = :v and truncated is distinct from :c
                and exists (select 1 from platform.jobs where id = :j and lease_owner = :me and lease_until > now())"""),
                {"c": truncated, "v": last.id, "j": job.id, "me": job.owner}).rowcount
            if changed:  # datasets computed from this one carry its mark
                _queue_dependents(s, tid, did, _upstream(job))
        return {"version_id": str(last.id), "rows": len(rows_), "truncated": truncated, "unchanged": True}
    stored = gzip.compress(data, 6)  # read back by _jsonl, which also takes the plain JSONL of older versions
    size = len(body) + len(stored)
    with tenant_session(tid) as s:  # versions this landing prunes do not count: a full workspace can still refresh
        used = s.execute(text("""select coalesce(sum(bytes), 0) from platform.dataset_versions where id not in (
            select id from platform.dataset_versions where dataset_id = :d order by created_at desc offset :k)
            or id in (select dataset_version_id from platform.ontology_bindings where dataset_id = :d)"""),
            {"d": did, "k": KEEP_VERSIONS - 1}).scalar()
    freetier.check_storage(tid, size)  # person share and the R2 free plan (ADR-0015 §8)
    if used + size > STORAGE_QUOTA:
        raise UdcpError("RATE.STORAGE_FULL", f"storage quota: {used + size} of {STORAGE_QUOTA} bytes")
    fields, prof, suggestions = profile.analyze(rows_, doc, wanted)
    suggestions += profile.drift(last.fields if last else None, fields)
    version = uuid.uuid4()
    raw_key = storage.put(f"raw/{tid}/{did}/{version}.json", body)
    try:
        data_key = storage.put(f"data/{tid}/{did}/{version}.jsonl.gz", stored)
    except UdcpError:  # the retry writes under a new version id: do not leave the raw copy behind
        _drop_objects(tid, [(raw_key,)])
        raise
    with tenant_session(tid) as s:
        # before the insert, whose FK locks the dataset row (delete_dataset), and before pruning: a publish may be
        # binding the oldest version right now
        _lock_ontology(s, tid)
        # fenced like the worker's transitions: a run that lost its lease (reaper, deadline) must not land a version
        landed = s.execute(text("""insert into platform.dataset_versions (id, tenant_id, dataset_id, job_id, raw_key,
            data_key, row_count, fields, profile, suggestions, content_sha256, bytes, truncated)
            select :id, :t, :d, :j, :rk, :dk, :n, cast(:f as jsonb), cast(:p as jsonb), cast(:sg as jsonb), :h, :b, :cut
            where exists (select 1 from platform.jobs where id = :j and lease_owner = :me and lease_until > now())"""),
            {"id": version, "t": tid, "d": did, "j": job.id, "rk": raw_key, "dk": data_key, "n": len(rows_),
             "f": json.dumps(fields, ensure_ascii=False, default=str), "p": json.dumps(prof),
             "sg": json.dumps(suggestions, ensure_ascii=False), "h": digest, "b": size, "me": job.owner,
             "cut": truncated}).rowcount
        if landed:
            record(s, tid, "system:worker", "dataset.ingested", "dataset", str(did), {"version": str(version), "rows": len(rows_)})
            old = s.execute(text("""delete from platform.dataset_versions where id in (select id from platform.dataset_versions
                where dataset_id = :d order by created_at desc offset :k)
                and id not in (select dataset_version_id from platform.ontology_bindings where dataset_id = :d)
                returning raw_key, data_key"""), {"d": did, "k": KEEP_VERSIONS}).all()
            _queue_bind(s, tid, did)
            dependents = _queue_dependents(s, tid, did, _upstream(job))
    if not landed:
        _drop_objects(tid, [(raw_key, data_key)])
        raise UdcpError("CONFLICT.STATE_CHANGED", "lease lost before the version was stored")
    _drop_objects(tid, old)
    return {"version_id": str(version), "rows": len(rows_), "truncated": truncated,
            "warnings": sum(x["level"] == "warn" for x in suggestions)} | ({"refreshed": dependents} if dependents else {})
