"""Briefs (what the user needs) and datasets (data pulled to serve it): steps 4-6 of the flow (docs/architecture/12).

- A dataset is a connection + a GET path (+ where the list sits). Creating or refreshing one queues a
  `dataset.ingest` job; the worker runs `ingest`, which lands the response byte for byte in RAW (immutable), parses
  the records, profiles every row and stores the suggestions with the version.
- Ingest runs under tenant_session (udcp_app, RLS), never on the worker's cross-tenant role.
- HTTP connections are read with a GET path; Postgres-family connections with one read-only query through the same
  guard the agent uses (browse.readonly_query: read-only session, one statement, 5 s timeout), up to DB_ROWS rows.
"""
import csv
import hashlib
import io
import json
import logging
import re
import uuid
from collections.abc import Sequence
from typing import Literal
from urllib.parse import parse_qsl, quote, quote_plus, unquote, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import text

from . import egress, profile, ratelimit, sample, storage, vault, xlsx
from .audit import record, require_role
from .browse import QUERY_KINDS, readonly_query
from .auth import TenantCtx, tenant
from .connections import EDITORS, _request, classify
from .db import tenant_session
from .errors import CATALOG, UdcpError
from .presets import PRESETS
from .state_machine import transition

router = APIRouter(prefix="/api/v1")
MAX_RAW = 20 * 1024 * 1024
log = logging.getLogger("udcp.datasets")
PREVIEW_ROWS = 50
MAX_DATASETS, RUNS_PER_DAY = 30, 60  # per workspace: disk on one VM (shortcut: count caps; add a byte quota if needed)
KEEP_VERSIONS = 10  # per dataset; older versions and their objects are deleted after each new one
DB_ROWS = 10_000  # rows one database ingest reads; more is reported as truncated


class BriefIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(default="", max_length=4000)
    fields: list[str] = Field(default_factory=list, max_length=50)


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
    active = s.execute(text("""select id from platform.jobs where kind = 'dataset.ingest' and dataset_id = :d
        and state not in ('COMPLETED', 'FAILED', 'CANCELLED') limit 1"""), {"d": str(dataset_id)}).scalar_one_or_none()
    if active:
        return active, True
    return _queue(s, tenant_id, actor, dataset_id, trace), False


def create_dataset(ctx: TenantCtx, body: DatasetIn, trace: str | None) -> dict:
    if (body.connection_id is None) == (body.pipeline_id is None):
        raise UdcpError("VAL.INVALID_INPUT", "a dataset reads one connection or one pipeline")
    with tenant_session(ctx.tenant_id) as s:
        conn = s.execute(text("select preset from platform.connections where id = :c"),
                         {"c": body.connection_id}).one_or_none() if body.connection_id else None
        if body.pipeline_id:
            if s.execute(text("select 1 from platform.pipelines where id = :p"), {"p": body.pipeline_id}).first() is None:
                raise UdcpError("VAL.NOT_FOUND", "pipeline not found")
        elif conn is None:
            raise UdcpError("VAL.NOT_FOUND", "connection not found")
        preset = PRESETS[conn.preset] if conn else {"kind": "pipeline"}
        if body.pipeline_id:
            source = {"pipeline_id": str(body.pipeline_id)}
        elif preset.get("kind") in QUERY_KINDS:
            if not (body.sql or "").strip():
                raise UdcpError("VAL.INVALID_INPUT", "a database dataset needs one read-only query")
            source = {"sql": body.sql.strip()}
        elif preset.get("kind", "http") in ("http", "sample") and not preset.get("method"):  # GraphQL/MCP: not a GET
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
        else:
            raise UdcpError("VAL.INVALID_INPUT", "this connection kind cannot be ingested yet")
        brief_fields(s, body.brief_id)  # must exist in this tenant
        if s.execute(text("select count(*) from platform.datasets")).scalar_one() >= MAX_DATASETS:
            raise UdcpError("RATE.QUOTA_EXCEEDED", f"at most {MAX_DATASETS} datasets per workspace; delete one first")
        if not ratelimit.take(ctx.tenant_id, "dataset_run", RUNS_PER_DAY, 86400):
            raise UdcpError("RATE.LIMITED", f"{RUNS_PER_DAY} dataset runs a day per workspace")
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
        if not ratelimit.take(ctx.tenant_id, "dataset_run", RUNS_PER_DAY, 86400):
            raise UdcpError("RATE.LIMITED", f"{RUNS_PER_DAY} dataset runs a day per workspace")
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


def _latest(ctx: TenantCtx, did, limit: int | None = None, offset: int = 0) -> tuple[list[dict], int]:
    """(rows, total) of the latest version. With limit only that many lines are parsed (a 50-row preview of a large
    version does not decode all of it)."""
    with tenant_session(ctx.tenant_id) as s:
        v = s.execute(text("select data_key, row_count from platform.dataset_versions where dataset_id = :d "
                           "order by created_at desc limit 1"), {"d": did}).one_or_none()
    if v is None:
        raise UdcpError("VAL.NOT_FOUND", "no data yet")
    if not v.data_key.startswith(f"data/{ctx.tenant_id}/"):  # belt and braces: keys are tenant-prefixed by construction
        raise UdcpError("PERM.DENIED", "object outside tenant")
    out = []
    for line in storage.get(v.data_key).splitlines()[offset:]:  # one JSON line per row, no blank lines
        if limit is not None and len(out) >= limit:
            break
        if line:
            out.append(json.loads(line))
    return out, v.row_count


def _latest_rows(ctx: TenantCtx, did, limit: int | None = None) -> list[dict]:
    return _latest(ctx, did, limit)[0]


@router.get("/datasets/{did}/rows")
def rows(did: uuid.UUID, limit: int = Query(PREVIEW_ROWS, ge=1, le=500), offset: int = Query(0, ge=0, le=10_000_000),
         ctx: TenantCtx = Depends(tenant)):
    """A page of the latest version: rows offset..offset+limit, and total to page through it (API tokens, scripts)."""
    data, total = _latest(ctx, did, limit, offset)
    return {"rows": data, "total": total, "offset": offset}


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
        "servers": [{"url": str(request.base_url).rstrip("/") + "/api/v1"}],
        "security": [{"token": []}],
        "components": {"securitySchemes": {"token": {"type": "http", "scheme": "bearer", "description": "워크스페이스 API 토큰"}},
                       "schemas": {"Row": {"type": "object", "properties": props}}},
        "paths": {f"/datasets/{did}/rows": {"get": {
            "operationId": "listRows", "summary": d["name"],
            "parameters": [
                {"name": "X-Tenant-Id", "in": "header", "required": True, "schema": {"type": "string", "const": str(ctx.tenant_id)}},
                {"name": "limit", "in": "query", "schema": {"type": "integer", "minimum": 1, "maximum": 500, "default": PREVIEW_ROWS}},
                {"name": "offset", "in": "query", "schema": {"type": "integer", "minimum": 0, "default": 0}}],
            "responses": {"200": {"description": "행 한 페이지", "content": {"application/json": {"schema": {
                "type": "object", "required": ["rows", "total", "offset"],
                "properties": {"rows": {"type": "array", "items": {"$ref": "#/components/schemas/Row"}},
                               "total": {"type": "integer"}, "offset": {"type": "integer"}}}}}},
                          "401": {"description": "토큰 없음 또는 만료"}, "403": {"description": "권한 없음"},
                          "404": {"description": "데이터셋 또는 데이터 없음"}}}}},
    }


RUNS = 20
WAITING =("QUEUED", "RETRYING")  # a run that has not started can be cancelled; a running one finishes (no safe stop)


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
        d = s.execute(text("select name from platform.datasets where id = :d for update"), {"d": did}).one_or_none()
        if d is None:
            raise UdcpError("VAL.NOT_FOUND", "dataset not found")
        if s.execute(text("""select 1 from platform.jobs where kind = 'dataset.ingest' and dataset_id = :d
                and state not in ('COMPLETED', 'FAILED', 'CANCELLED') limit 1"""), {"d": str(did)}).first():
            raise UdcpError("CONFLICT.IN_USE", "an ingest is waiting or running")
        keys = s.execute(text("delete from platform.dataset_versions where dataset_id = :d returning raw_key, data_key"),
                         {"d": did}).all()
        s.execute(text("delete from platform.datasets where id = :d"), {"d": did})
        record(s, ctx.tenant_id, ctx.principal.sub, "dataset.deleted", "dataset", str(did),
               {"name": d.name, "versions": len(keys)}, request.state.trace_id)
    _drop_objects(ctx.tenant_id, keys)


def _drop_objects(tenant_id, keys) -> None:
    """After the rows are gone (committed): an object left by a failed delete is unreachable, never dangling."""
    for k in (k for pair in keys for k in pair):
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


def table_file(cols: list[str], data: list[dict], fmt: str, name: str) -> Response:
    """CSV (UTF-8 BOM, formula-safe cells) or a one-sheet xlsx."""
    if fmt == "xlsx":
        return Response(xlsx.build(cols, data), media_type=XLSX,
                        headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([_cell(c) for c in cols])
    for r in data:
        w.writerow([_cell(r.get(c)) for c in cols])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


@router.get("/datasets/{did}/export.{fmt}")
def export(did: uuid.UUID, fmt: Literal["csv", "xlsx"], request: Request, ctx: TenantCtx = Depends(tenant)):
    data = _latest_rows(ctx, did)
    cols: list[str] = []
    for r in data:
        cols += [k for k in r if k not in cols]
    with tenant_session(ctx.tenant_id) as s:
        record(s, ctx.tenant_id, ctx.principal.sub, "dataset.exported", "dataset", str(did), {"rows": len(data), "format": fmt},
               request.state.trace_id)
    return table_file(cols, data, fmt, f"dataset-{did}")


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
        raise UdcpError("VAL.INVALID_INPUT", "response larger than 20 MB; narrow the request")
    m = _LINK_NEXT.search(reply.headers.get("link", ""))
    return reply.body, m.group(1) if m else None


def _scrub(secret: dict | None) -> list[bytes]:
    """The key as an API might echo it back (plain, path-quoted, form-encoded), to blank out of response bodies before
    anything is stored or shown: open-data APIs carry it in the URL, and some echo the request URL."""
    v = (secret or {}).get("value") or ""
    v = unquote(v) if "%" in v else v
    forms = (v, quote(v, safe=""), quote_plus(v), v.replace("/", "\\/"),
             re.sub(r"%[0-9A-F]{2}", lambda m: m.group().lower(), quote(v, safe="")))  # %2b as well as %2B  # JSON may escape / as \/
    return sorted({x.encode() for x in forms if len(x) >= 8}, key=len, reverse=True)


def _fetch_http(preset: dict, req: tuple[str, dict] | None, ds, scrub: Sequence[bytes] = ()) -> tuple[list[dict], object, bytes, bool]:
    """req is (url, headers) built by the caller, which drops the secret before any network call; None for sample.
    Range paging: {start} and {end} in the path become 1..page_size, then the next range, up to max_pages.
    Paging (source.page_param, max_pages > 1): with next_path, the cursor found there goes back as page_param;
    without, page_param counts 1, 2, 3... It stops at an empty page, a missing or repeated cursor, max_pages, or
    20 MB over all pages. RAW is then a JSON array of the page bodies as read."""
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
    pages = src.get("max_pages", 1) if param or ranged or link else 1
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
                body, link_next = _get(preset, page_url, headers, MAX_RAW - used)
            except UdcpError:
                if not bodies:
                    raise
                capped = True  # a later page failed (e.g. a provider's page limit): keep the pages already read
                break
            for k in scrub:
                body = body.replace(k, b"[REDACTED]")
            got, doc = profile.rows_from(body, rp)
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
            capped = pages > 1  # stopped at max_pages with rows still coming
    finally:
        headers.clear()
    full = capped or len(rows_) >= profile.MAX_ROWS  # rows_from also stops at MAX_ROWS: more may have been there
    if len(bodies) == 1:
        return rows_, doc, bodies[0], full
    return rows_[:profile.MAX_ROWS], doc, b"[" + b",".join(bodies) + b"]", full


def _from_pipeline(tid, ds) -> tuple[list[dict], bytes, bool]:
    """Run the dataset's pipeline as the person who made the dataset, with their current role (one who left the
    workspace stops it). AI steps reuse their saved plan and never call the AI here, like the CSV export."""
    from .auth import Principal
    from .pipelines import NODE_ROWS, Graph, _get, run_graph
    with tenant_session(tid) as s:
        role = s.execute(text("select role from platform.memberships where user_sub = :u"), {"u": ds["created_by"]}).scalar()
    if role is None:
        raise UdcpError("PERM.DENIED", "the dataset's creator is no longer in the workspace")
    ctx = TenantCtx(tid, role, Principal(ds["created_by"], None))
    p = _get(ctx, uuid.UUID(ds["source"]["pipeline_id"]))
    out = run_graph(ctx, Graph.model_validate(p["graph"]), preview=NODE_ROWS, ai=False)
    if out["result"] is None:
        bad = next((v for v in out["nodes"].values() if v["state"] == "error"), None)
        raise UdcpError(bad["code"] if bad else "VAL.INVALID_INPUT", "pipeline did not produce a result")
    rows_ = out["result"]["rows"]
    truncated = out["result"].get("total", len(rows_)) > len(rows_)
    body = json.dumps({"pipeline_id": str(p["id"]), "graph": p["graph"], "rows": rows_}, ensure_ascii=False, default=str).encode()
    if len(body) >= MAX_RAW:
        raise UdcpError("VAL.INVALID_INPUT", "result larger than 20 MB; add a limit or select step")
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
    if "pipeline_id" in ds["source"]:
        rows_, body, truncated = _from_pipeline(tid, ds)
        doc = None
    else:
        rows_, doc, body, truncated = _from_source(tid, ds)
    return _store(job, tid, did, rows_, doc, body, truncated, wanted)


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
            raise UdcpError("VAL.INVALID_INPUT", "result larger than 20 MB; select fewer columns or rows")
    else:
        req = None if preset.get("kind") == "sample" else _request(conn, secret, ds["source"]["path"])
        scrub = _scrub(secret)
        del secret
        rows_, doc, body, truncated = _fetch_http(preset, req, ds, scrub)
        rows_ = profile.coerce(rows_)
    return rows_, doc, body, truncated


def _store(job, tid, did, rows_: list[dict], doc, body: bytes, truncated: bool, wanted) -> dict:
    """Profile the rows and land a version (RAW + JSONL), fenced by the job's lease; prune old versions."""
    data = "\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in rows_).encode()
    digest = hashlib.sha256(data).digest()
    with tenant_session(tid) as s:
        last = s.execute(text("select id, content_sha256, fields, row_count from platform.dataset_versions "
                              "where dataset_id = :d order by created_at desc limit 1"), {"d": did}).one_or_none()
    if not rows_ and last is not None and last.row_count:  # an empty reply must not replace good data (and prune it)
        raise UdcpError("DATA.NO_RECORDS", "the source returned no rows; the previous version is kept")
    if last is not None and last.content_sha256 == digest:  # same rows as the latest version: nothing new to keep
        return {"version_id": str(last.id), "rows": len(rows_), "truncated": truncated, "unchanged": True}
    fields, prof, suggestions = profile.analyze(rows_, doc, wanted)
    suggestions += profile.drift(last.fields if last else None, fields)
    version = uuid.uuid4()
    raw_key = storage.put(f"raw/{tid}/{did}/{version}.json", body)
    data_key = storage.put(f"data/{tid}/{did}/{version}.jsonl", data)
    with tenant_session(tid) as s:
        # fenced like the worker's transitions: a run that lost its lease (reaper, deadline) must not land a version
        landed = s.execute(text("""insert into platform.dataset_versions (id, tenant_id, dataset_id, job_id, raw_key,
            data_key, row_count, fields, profile, suggestions, content_sha256)
            select :id, :t, :d, :j, :rk, :dk, :n, cast(:f as jsonb), cast(:p as jsonb), cast(:sg as jsonb), :h
            where exists (select 1 from platform.jobs where id = :j and lease_owner = :me and lease_until > now())"""),
            {"id": version, "t": tid, "d": did, "j": job.id, "rk": raw_key, "dk": data_key, "n": len(rows_),
             "f": json.dumps(fields, ensure_ascii=False, default=str), "p": json.dumps(prof),
             "sg": json.dumps(suggestions, ensure_ascii=False), "h": digest, "me": job.owner}).rowcount
        if landed:
            record(s, tid, "system:worker", "dataset.ingested", "dataset", str(did), {"version": str(version), "rows": len(rows_)})
            old = s.execute(text("""delete from platform.dataset_versions where id in (select id from platform.dataset_versions
                where dataset_id = :d order by created_at desc offset :k) returning raw_key, data_key"""),
                {"d": did, "k": KEEP_VERSIONS}).all()
    if not landed:
        _drop_objects(tid, [(raw_key, data_key)])
        raise UdcpError("CONFLICT.STATE_CHANGED", "lease lost before the version was stored")
    _drop_objects(tid, old)
    return {"version_id": str(version), "rows": len(rows_), "truncated": truncated,
            "warnings": sum(x["level"] == "warn" for x in suggestions)}
