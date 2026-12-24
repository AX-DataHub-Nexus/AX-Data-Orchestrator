"""Briefs (what the user needs) and datasets (data pulled to serve it): steps 4-6 of the flow (docs/architecture/12).

- A dataset is a connection + a GET path (+ where the list sits). Creating or refreshing one queues a
  `dataset.ingest` job; the worker runs `ingest`, which lands the response byte for byte in RAW (immutable), parses
  the records, profiles every row and stores the suggestions with the version.
- Ingest runs under tenant_session (udcp_app, RLS), never on the worker's cross-tenant role.
- HTTP connections are read with a GET path; Postgres-family connections with one read-only query through the same
  guard the agent uses (browse.readonly_query: read-only session, one statement, 5 s timeout), up to DB_ROWS rows.
"""
import csv
import io
import json
import uuid

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from . import egress, profile, sample, storage, vault
from .audit import record, require_role
from .browse import QUERY_KINDS, readonly_query
from .auth import TenantCtx, tenant
from .connections import EDITORS, _request, classify
from .db import tenant_session
from .errors import CATALOG, UdcpError
from .presets import PRESETS

router = APIRouter(prefix="/api/v1")
MAX_RAW = 20 * 1024 * 1024
PREVIEW_ROWS = 50
DB_ROWS = 10_000  # rows one database ingest reads; more is reported as truncated


class BriefIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(default="", max_length=4000)
    fields: list[str] = Field(default_factory=list, max_length=50)


class DatasetIn(BaseModel):
    connection_id: uuid.UUID
    name: str = Field(min_length=1, max_length=100)
    path: str = Field(default="", max_length=300, pattern=r"^(/[^\s#]*)?$")  # HTTP connections
    sql: str | None = Field(default=None, max_length=5000)  # database connections: one read-only query
    records_path: str = Field(default="", max_length=100, pattern=r"^[A-Za-z0-9_.-]*$")
    brief_id: uuid.UUID | None = None


# ---- briefs ------------------------------------------------------------------------------------------------------

def create_brief(ctx: TenantCtx, body: BriefIn, source: str, trace: str | None) -> dict:
    fields = [f.strip()[:100] for f in body.fields if f.strip()]
    with tenant_session(ctx.tenant_id) as s:
        row = s.execute(text("""insert into platform.briefs (tenant_id, title, goal, fields, source, created_by)
            values (:t, :ti, :g, cast(:f as jsonb), :src, :by) returning *"""),
            {"t": ctx.tenant_id, "ti": body.title, "g": body.goal, "f": json.dumps(fields, ensure_ascii=False),
             "src": source, "by": ctx.principal.sub}).mappings().one()
        record(s, ctx.tenant_id, ctx.principal.sub, "brief.created", "brief", str(row["id"]), {"source": source}, trace)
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

def _queue(s, tenant_id, actor: str, dataset_id, trace: str | None) -> uuid.UUID:
    jid = s.execute(text("""insert into platform.jobs (tenant_id, kind, payload, trace_id)
        values (:t, 'dataset.ingest', cast(:p as jsonb), :tr) returning id"""),
        {"t": tenant_id, "p": json.dumps({"dataset_id": str(dataset_id)}), "tr": trace}).scalar_one()
    record(s, tenant_id, actor, "dataset.ingest_queued", "dataset", str(dataset_id), {"job_id": str(jid)}, trace)
    return jid


def queue_once(s, tenant_id, actor: str, dataset_id, trace: str | None) -> tuple[uuid.UUID, bool]:
    """Queue an ingest unless one is already waiting or running (repeated clicks or ticks do not pile up downloads).
    Returns (job id, already_queued)."""
    s.execute(text("select pg_advisory_xact_lock(hashtext('dataset.ingest:' || :d))"), {"d": str(dataset_id)})
    active = s.execute(text("""select id from platform.jobs where kind = 'dataset.ingest' and payload->>'dataset_id' = :d
        and state not in ('COMPLETED', 'FAILED', 'CANCELLED') limit 1"""), {"d": str(dataset_id)}).scalar_one_or_none()
    if active:
        return active, True
    return _queue(s, tenant_id, actor, dataset_id, trace), False


def create_dataset(ctx: TenantCtx, body: DatasetIn, trace: str | None) -> dict:
    with tenant_session(ctx.tenant_id) as s:
        conn = s.execute(text("select preset from platform.connections where id = :c"),
                         {"c": body.connection_id}).one_or_none()
        if conn is None:
            raise UdcpError("VAL.NOT_FOUND", "connection not found")
        preset = PRESETS[conn.preset]
        if preset.get("kind") in QUERY_KINDS:
            if not (body.sql or "").strip():
                raise UdcpError("VAL.INVALID_INPUT", "a database dataset needs one read-only query")
            source = {"sql": body.sql.strip()}
        elif preset.get("kind", "http") in ("http", "sample") and not preset.get("method"):  # GraphQL/MCP: not a GET
            if not body.path:
                raise UdcpError("VAL.INVALID_INPUT", "an API dataset needs a GET path")
            source = {"path": body.path, "records_path": body.records_path}
        else:
            raise UdcpError("VAL.INVALID_INPUT", "this connection kind cannot be ingested yet")
        brief_fields(s, body.brief_id)  # must exist in this tenant
        did = s.execute(text("""insert into platform.datasets (tenant_id, connection_id, brief_id, name, source, created_by)
            values (:t, :c, :b, :n, cast(:src as jsonb), :by) returning id"""),
            {"t": ctx.tenant_id, "c": body.connection_id, "b": body.brief_id, "n": body.name,
             "src": json.dumps(source), "by": ctx.principal.sub}).scalar_one()
        record(s, ctx.tenant_id, ctx.principal.sub, "dataset.created", "dataset", str(did), {"name": body.name}, trace)
        jid = _queue(s, ctx.tenant_id, ctx.principal.sub, did, trace)
    return {"id": did, "job_id": jid}


@router.post("/datasets", status_code=201)
def post_dataset(body: DatasetIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, EDITORS)
    return create_dataset(ctx, body, request.state.trace_id)


@router.post("/datasets/{did}/refresh", status_code=202)
def refresh(did: uuid.UUID, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, EDITORS)
    with tenant_session(ctx.tenant_id) as s:
        if s.execute(text("select 1 from platform.datasets where id = :d"), {"d": did}).first() is None:
            raise UdcpError("VAL.NOT_FOUND", "dataset not found")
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
                             and payload->>'dataset_id' = d.id::text order by created_at desc limit 1) j on true"""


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
        r = s.execute(text(LIST + " where d.id = :d"), {"d": did}).mappings().one_or_none()
        if r is None:
            raise UdcpError("VAL.NOT_FOUND", "dataset not found")
        v = s.execute(text("select id, row_count, fields, profile, suggestions, created_at from platform.dataset_versions "
                           "where dataset_id = :d order by created_at desc limit 1"), {"d": did}).mappings().one_or_none()
        history = s.execute(text("select id, row_count, created_at from platform.dataset_versions where dataset_id = :d "
                                 "order by created_at desc limit 20"), {"d": did}).mappings().all()
    return _summary(r) | {"latest": dict(v) if v else None, "versions": [dict(h) for h in history]}


@router.get("/datasets/{did}")
def dataset(did: uuid.UUID, ctx: TenantCtx = Depends(tenant)):
    return get_dataset(ctx, did)


def _latest_rows(ctx: TenantCtx, did) -> list[dict]:
    with tenant_session(ctx.tenant_id) as s:
        key = s.execute(text("select data_key from platform.dataset_versions where dataset_id = :d "
                             "order by created_at desc limit 1"), {"d": did}).scalar_one_or_none()
    if key is None:
        raise UdcpError("VAL.NOT_FOUND", "no data yet")
    if not key.startswith(f"data/{ctx.tenant_id}/"):  # belt and braces: keys are tenant-prefixed by construction
        raise UdcpError("PERM.DENIED", "object outside tenant")
    return [json.loads(line) for line in storage.get(key).splitlines() if line]


@router.get("/datasets/{did}/rows")
def rows(did: uuid.UUID, limit: int = Query(PREVIEW_ROWS, ge=1, le=500), ctx: TenantCtx = Depends(tenant)):
    data = _latest_rows(ctx, did)
    return {"rows": data[:limit], "total": len(data)}


def _cell(v) -> str:
    if v is None or isinstance(v, (bool, int, float)):  # numbers stay numbers (-5 is not a formula)
        return "" if v is None else str(v)
    s = json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s  # spreadsheet formula injection (CSV export)


@router.get("/datasets/{did}/export.csv")
def export_csv(did: uuid.UUID, request: Request, ctx: TenantCtx = Depends(tenant)):
    data = _latest_rows(ctx, did)
    cols: list[str] = []
    for r in data:
        cols += [k for k in r if k not in cols]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([_cell(c) for c in cols])
    for r in data:
        w.writerow([_cell(r.get(c)) for c in cols])
    with tenant_session(ctx.tenant_id) as s:
        record(s, ctx.tenant_id, ctx.principal.sub, "dataset.exported", "dataset", str(did), {"rows": len(data)},
               request.state.trace_id)
    return StreamingResponse(iter(["\ufeff" + buf.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="dataset-{did}.csv"'})


# ---- ingest (worker) ---------------------------------------------------------------------------------------------

def _fetch_http(preset: dict, req: tuple[str, dict] | None, ds) -> tuple[list[dict], object, bytes]:
    """req is (url, headers) built by the caller, which drops the secret before any network call; None for sample."""
    if req is None:  # built-in synthetic rows: no network
        raw = sample.body(ds["source"]["path"])
        if raw is None:
            raise UdcpError("VAL.NOT_FOUND", "example data has /orders and /customers only")
        reply = egress.Reply(200, raw, {})
    else:
        url, headers = req
        try:
            reply = egress.get(url, headers, max_body=MAX_RAW)
        except Exception as e:  # classified to a catalog code; the message may carry hosts or IPs
            raise UdcpError(classify(preset, None, b"", e)[1], type(e).__name__) from None
        finally:
            headers.clear()
    state, code = classify(preset, reply.status, reply.body, None)
    if state != "CONNECTED":
        raise UdcpError(code or "NET.UNEXPECTED_RESPONSE", f"HTTP {reply.status}")
    if len(reply.body) >= MAX_RAW:
        raise UdcpError("VAL.INVALID_INPUT", "response larger than 20 MB; narrow the request")
    rows_, doc = profile.rows_from(reply.body, ds["source"].get("records_path") or None)
    return rows_, doc, reply.body


def ingest(job) -> dict:
    """dataset.ingest handler: GET the source, land RAW, parse, profile, store a version. Raises UdcpError."""
    did = uuid.UUID(str(job.payload.get("dataset_id")))
    tid = job.tenant_id  # from the job row, never from the payload
    with tenant_session(tid) as s:
        ds = s.execute(text("select * from platform.datasets where id = :d"), {"d": did}).mappings().one_or_none()
        if ds is None:
            raise UdcpError("VAL.NOT_FOUND", "dataset not found")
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
        wanted = brief_fields(s, ds["brief_id"])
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
            raise UdcpError("VAL.INVALID_INPUT", "result larger than 20 MB; select fewer columns or rows")
    else:
        req = None if preset.get("kind") == "sample" else _request(conn, secret, ds["source"]["path"])
        del secret
        rows_, doc, body = _fetch_http(preset, req, ds)
    fields, prof, suggestions = profile.analyze(rows_, doc, wanted)
    version = uuid.uuid4()
    raw_key = storage.put(f"raw/{tid}/{did}/{version}.json", body)
    data_key = storage.put(f"data/{tid}/{did}/{version}.jsonl",
                           "\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in rows_).encode())
    with tenant_session(tid) as s:
        s.execute(text("""insert into platform.dataset_versions (id, tenant_id, dataset_id, job_id, raw_key, data_key,
            row_count, fields, profile, suggestions) values (:id, :t, :d, :j, :rk, :dk, :n, cast(:f as jsonb),
            cast(:p as jsonb), cast(:sg as jsonb))"""),
            {"id": version, "t": tid, "d": did, "j": job.id, "rk": raw_key, "dk": data_key, "n": len(rows_),
             "f": json.dumps(fields, ensure_ascii=False, default=str), "p": json.dumps(prof),
             "sg": json.dumps(suggestions, ensure_ascii=False)})
        record(s, tid, "system:worker", "dataset.ingested", "dataset", str(did), {"version": str(version), "rows": len(rows_)})
    return {"version_id": str(version), "rows": len(rows_), "truncated": truncated,
            "warnings": sum(x["level"] == "warn" for x in suggestions)}
