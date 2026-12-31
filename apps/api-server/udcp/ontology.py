"""Ontology manager API (ADR-0019): a draft built from proposals, checks, publishing, and reading objects.

- Definitions live in platform.ontology_versions (one open draft, one published per workspace). Rows stay in the object
  store and are read through a local index (objindex) of the dataset version the check approved (ontology_bindings).
- People draft and publish; API tokens (scope 'ontology') only read what is published.
- The jobs (ontology.extract, .validate, .bind) are in ontology_jobs.
"""
import json
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from . import freetier, objindex, ratelimit
from .audit import MANAGERS, record, require_role
from .auth import TenantCtx, tenant
from .config import CONSOLE_URL
from .connections import EDITORS
from .datasets import MAX_DATASETS
from .db import tenant_session
from .errors import CATALOG, UdcpError
from .filerows import MAX_CELLS
from .ontology_model import AI_CALLS, MAX_DEFINITION, Definition, LinkType, ObjectType, Property, Rule, RuleProposal, check, index_columns
from .ontology_sql import View, key_parts
from .state_machine import transition

router = APIRouter(prefix="/api/v1/ontology")
EXTRACTS_PER_DAY, DRAFTS_PER_DAY, CHECKS_PER_DAY = 3, 10, 60  # per workspace
PAGE = 50
QUALITY_ISSUES = 50  # kept per published object type
KEEP_RETIRED, RETIRED_BYTES = 10, 2 * 1024 * 1024  # earlier published versions one workspace may go back to
OPS = ("eq", "ne", "gt", "gte", "lt", "lte", "contains", "empty", "not_empty")
OPEN = "('DRAFT', 'READY')"
_LIVE = "('QUEUED', 'WAITING_APPROVAL', 'INITIALIZING', 'RUNNING', 'RETRYING', 'TIMEOUT')"  # a positive list can use jobs_tenant_state


# ---- answers -----------------------------------------------------------------------------------------------------

class Issue(BaseModel):
    code: str
    message: str  # Korean, ready to show
    target_id: uuid.UUID | None = None  # the object type or link
    property: str | None = None  # api_name
    count: int | None = None  # rows
    rule_id: uuid.UUID | None = None  # GET /objects/{type}?issue=rule:<id> lists them


class LinkCheck(BaseModel):
    link_id: uuid.UUID
    rows: int  # rows with a value in the link columns
    matched: int  # of those, rows that find their object
    verified: bool  # false: one side is cut (or not known to be whole), so these numbers prove nothing


class Quality(BaseModel):
    """The data an object type serves, checked over every row. Empty and repeated keys never get this far: they refuse the
    version. GET /objects/{type}?issue=link:<api_name> lists the objects of a broken link."""
    checked_at: datetime
    issues: list[Issue]
    links: list[LinkCheck]  # that start at this object type


class Binding(BaseModel):
    """What one published object type reads. error_code: the newest data did not pass, so an earlier version is served."""
    object_type_id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_version_id: uuid.UUID
    row_count: int
    data_at: datetime
    truncated: bool | None  # true: rows are missing · null: not known
    newer_data: bool  # a newer dataset version exists that is not served (being checked, or refused)
    error_code: str | None
    error_message: str | None
    checked_at: datetime
    status: Literal["ok", "checking", "refused", "waiting"]  # waiting: newer data nobody is checking (the job died); POST .../check
    issues: list[Issue]  # refused: what is wrong with the newest data
    quality: Quality | None  # of the data that is served; null: not checked since this was added, POST .../check


class VersionOut(BaseModel):
    id: uuid.UUID
    version_no: int
    state: Literal["DRAFT", "READY", "PUBLISHED", "RETIRED", "DISCARDED"]
    object_types: int
    link_types: int
    created_by: str
    created_at: datetime
    published_by: str | None
    published_at: datetime | None


class VersionDetail(VersionOut):
    definition: Definition


class Limits(BaseModel):
    """What this server takes, so a screen need not copy the numbers."""
    dataset_rows: int = objindex.MAX_ROWS
    dataset_cells: int = MAX_CELLS  # rows x columns
    extracts_per_day: int = EXTRACTS_PER_DAY
    checks_per_day: int = CHECKS_PER_DAY
    ai_calls: int = AI_CALLS  # per extraction


class OntologyOut(BaseModel):
    """version is null until something is published."""
    limits: Limits = Limits()
    version: VersionOut | None
    definition: Definition | None
    bindings: list[Binding]


class Validation(BaseModel):
    checked_at: datetime
    ok: bool
    bindings: dict[str, uuid.UUID]  # object type id -> dataset version checked
    errors: list[Issue]  # must be fixed before publishing
    warnings: list[Issue]
    links: list[LinkCheck]


class Evidence(BaseModel):
    """Why it was proposed. Which fields are set depends on the kind."""
    model_config = ConfigDict(extra="allow")
    ai: bool = False  # AI wrote or renamed something here
    dataset: str | None = None
    dataset_version_id: uuid.UUID | None = None
    rows: int | None = None
    truncated: bool | None = None
    key_checked_rows: int | None = None
    other_keys: list[str] | None = None
    not_object: str | None = None  # AI's reason why this table may not be an object (code list, history)
    by: Literal["foreign_key", "name", "values"] | None = None
    matched: int | None = None
    inclusion: float | None = None
    verified: bool | None = None  # false: 미검증, one side is cut
    skipped_columns: list[str] | None = None  # left out of an object proposal: past the 200th, or a name over 300 characters
    broken: int | None = None  # rows that break the proposed rule


class Item(BaseModel):
    id: uuid.UUID
    kind: Literal["object", "link", "rule"]
    origin: Literal["rule", "ai"]
    state: Literal["PROPOSED", "ACCEPTED", "EDITED", "REJECTED", "SUPERSEDED"]
    row_version: int
    proposed: ObjectType | LinkType | RuleProposal
    final: ObjectType | LinkType | RuleProposal | None  # what a person made of it (EDITED)
    evidence: Evidence
    decided_by: str | None
    updated_at: datetime


class DraftOut(BaseModel):
    id: uuid.UUID
    version_no: int
    state: Literal["DRAFT", "READY"]  # READY: checked, can be published
    row_version: int
    definition: Definition  # accepted so far
    validation: Validation | None  # of the definition as it is now, else null
    items: list[Item]  # proposals, superseded ones left out


class DraftRef(BaseModel):
    id: uuid.UUID
    state: Literal["DRAFT", "READY"]
    row_version: int


class ItemResult(BaseModel):
    item: Item
    draft: DraftRef
    reopened: list[uuid.UUID]  # items that depended on it and went back to PROPOSED


class JobOut(BaseModel):
    job_id: uuid.UUID
    already_queued: bool


class RunOut(BaseModel):
    id: uuid.UUID
    kind: Literal["ontology.extract", "ontology.validate", "ontology.bind"]
    state: str
    created_at: datetime
    updated_at: datetime
    error_code: str | None
    error_message: str | None
    result: dict[str, Any] | None  # extract: {proposed, superseded, skipped[{name, error_code, error_message}], ai{calls, dropped, error_code, not_sent[]}}


class Violation(BaseModel):
    rule_id: uuid.UUID
    label: str
    severity: Literal["info", "warn", "block"]


class ObjectOut(BaseModel):
    key: str  # use it as {key} in the URL as it is (percent-encoded); several key columns are joined with |
    title: str  # the title property, or the key as people write it
    properties: dict[str, Any]
    violations: list[Violation]


class ObjectPage(BaseModel):
    object_type: str
    items: list[ObjectOut]
    total: int
    next_cursor: str | None
    ontology_version: int
    dataset_version_id: uuid.UUID
    truncated: bool | None  # true: the source had more rows than were read, so objects may be missing


class LinkRef(BaseModel):
    link: str
    label: str
    direction: Literal["to", "from"]
    object_type: str  # at the other end
    many: bool


class ObjectDetail(ObjectOut):
    object_type: str
    links: list[LinkRef]
    ontology_version: int
    dataset_version_id: uuid.UUID
    truncated: bool | None


class LinkedPage(ObjectPage):
    link: str
    direction: Literal["to", "from"]
    verified: bool  # false: 미검증, one side is cut, so a linked object may be missing


# ---- shared ------------------------------------------------------------------------------------------------------

def person(ctx: TenantCtx) -> None:
    if ctx.principal.grant:
        raise UdcpError("PERM.DENIED", "drafts and publishing are for people, not api tokens")


def _editor(ctx: TenantCtx) -> None:
    person(ctx)
    require_role(ctx, EDITORS)


def lock(s, tid) -> None:
    """One change to a workspace's draft, publication or bindings at a time. datasets takes the same lock when it prunes
    or deletes versions, so a version cannot go while it is being bound."""
    s.execute(text("select pg_advisory_xact_lock(hashtextextended('ontology:' || cast(:t as text), 0))"), {"t": tid})


def open_draft(s):
    return s.execute(text(f"select * from platform.ontology_versions where state in {OPEN}")).one_or_none()


def published_row(s):
    return s.execute(text("select * from platform.ontology_versions where state = 'PUBLISHED'")).one_or_none()


def tidy(s) -> None:
    """Under the lock: finished proposals and drafts go at once; of the earlier published versions the newest stay, up to
    KEEP_RETIRED and RETIRED_BYTES. The worker's sweep stays as a backstop."""
    s.execute(text("""delete from platform.ontology_proposal_items where ontology_version_id in (select id from platform.ontology_versions)
        and (state = 'SUPERSEDED' or ontology_version_id in (select id from platform.ontology_versions where state in ('DISCARDED', 'RETIRED')))"""))
    s.execute(text("""delete from platform.ontology_versions where state = 'DISCARDED' or id in (select id from (
        select id, row_number() over w as n, sum(octet_length(definition::text)) over w as size
        from platform.ontology_versions where state = 'RETIRED' window w as (order by version_no desc)) x where n > :n or size > :b)"""),
        {"n": KEEP_RETIRED, "b": RETIRED_BYTES})


def new_draft(s, tid, by: str, d: Definition, trace=None):
    freetier.check_db()
    if not ratelimit.take(tid, "ontology_draft", DRAFTS_PER_DAY, 86400):  # each may hold MAX_DEFINITION of the 0.5 GB all workspaces share
        raise UdcpError("RATE.DAILY_ONTOLOGY", f"{DRAFTS_PER_DAY} new drafts a day")
    r = s.execute(text("""insert into platform.ontology_versions (tenant_id, version_no, definition, created_by)
        select :t, coalesce(max(version_no), 0) + 1, cast(:d as jsonb), :by from platform.ontology_versions returning *"""),
        {"t": tid, "d": dump(d), "by": by}).one()
    record(s, tid, by, "ontology.draft_created", "ontology_version", str(r.id), {"version_no": r.version_no}, trace)
    return r


def dump(d: BaseModel) -> str:
    out = json.dumps(d.model_dump(mode="json"), ensure_ascii=False)
    if len(out.encode()) > MAX_DEFINITION:
        raise UdcpError("VAL.ONTOLOGY_TOO_BIG", f"definition over {MAX_DEFINITION} bytes")
    return out


def _take_draft(s, tid, row_version: int | None = None):
    lock(s, tid)
    v = open_draft(s)
    if v is None:
        raise UdcpError("VAL.NOT_FOUND", "no open draft")
    if row_version is not None and v.row_version != row_version:
        raise UdcpError("CONFLICT.CONCURRENT_UPDATE", f"draft row_version {v.row_version}, not {row_version}")
    return v


def _save(s, ctx: TenantCtx, v, d: Definition, trace) -> DraftRef:
    """Store an edited definition. Whatever a check said about the old one no longer holds: back to DRAFT."""
    pub = published_row(s)
    check(d, Definition.model_validate(pub.definition) if pub else None)
    if v.state == "READY":
        transition(s, "ontology_version", v.id, "DRAFT", expected_version=v.row_version, actor_type="user",
                   actor_id=ctx.principal.sub, reason_code="user.edited", trace_id=trace)
    n = s.execute(text("""update platform.ontology_versions set definition = cast(:d as jsonb), validation = null,
        row_version = row_version + 1, updated_at = now() where id = :i returning row_version"""),
        {"d": dump(d), "i": v.id}).scalar_one()
    return DraftRef(id=v.id, state="DRAFT", row_version=n)


def queue(s, tid, kind: str, payload: dict, trace=None) -> uuid.UUID:
    return s.execute(text("""insert into platform.jobs (tenant_id, kind, payload, trace_id)
        values (:t, :k, cast(:p as jsonb), :tr) returning id"""),
        {"t": tid, "k": kind, "p": json.dumps(payload), "tr": trace}).scalar_one()


def _active(s, kind: str, payload: dict | None = None):
    return s.execute(text(f"""select id from platform.jobs where kind = :k and state in {_LIVE}
        and payload @> cast(:p as jsonb) limit 1"""), {"k": kind, "p": json.dumps(payload or {})}).scalar()


def _version_out(r) -> dict:
    d = r.definition
    return {"id": r.id, "version_no": r.version_no, "state": r.state, "object_types": len(d["object_types"]),
            "link_types": len(d["link_types"]), "created_by": r.created_by, "created_at": r.created_at,
            "published_by": r.published_by, "published_at": r.published_at}


def _item_out(r) -> Item:
    model = {"object": ObjectType, "link": LinkType, "rule": RuleProposal}[r.kind]
    return Item(id=r.id, kind=r.kind, origin=r.origin, state=r.state, row_version=r.row_version,
                proposed=model.model_validate(r.proposed), final=model.model_validate(r.final) if r.final else None,
                evidence=Evidence.model_validate(r.evidence), decided_by=r.decided_by, updated_at=r.updated_at)


# ---- published ontology ------------------------------------------------------------------------------------------

BOUND = f"""select b.object_type_id, b.dataset_id, b.dataset_version_id, b.last_error_code, b.checked_at, b.issues, b.quality, v.row_count, v.truncated, v.created_at as data_at,
                  exists (select 1 from platform.dataset_versions n where n.dataset_id = b.dataset_id
                          and n.created_at > v.created_at) as newer_data,
                  exists (select 1 from platform.jobs j where j.kind = 'ontology.bind' and j.state in {_LIVE}
                          and j.dataset_id = cast(b.dataset_id as text)) as checking
           from platform.ontology_bindings b join platform.dataset_versions v on v.id = b.dataset_version_id"""


@router.get("", response_model=OntologyOut)
def get_ontology(ctx: TenantCtx = Depends(tenant)):
    with tenant_session(ctx.tenant_id) as s:
        r = published_row(s)
        bound = s.execute(text(BOUND)).mappings().all()
    if r is None:
        return {"version": None, "definition": None, "bindings": []}
    return {"version": _version_out(r), "definition": r.definition, "bindings": [
        {**b, "error_code": b["last_error_code"], "error_message": CATALOG[b["last_error_code"]]["ko"] if b["last_error_code"] else None,
         "issues": b["issues"] or [],
         "status": "checking" if b["checking"] else "refused" if b["last_error_code"] else "waiting" if b["newer_data"] else "ok"}
        for b in bound]}


@router.post("/bindings/{dataset_id}/check", status_code=202, response_model=JobOut)
def check_binding(dataset_id: uuid.UUID, request: Request, ctx: TenantCtx = Depends(tenant)):
    """Check the newest data of a dataset that published object types read, again: after a job that died, or to count
    problems in what is served. It moves to that data only if it passes."""
    _editor(ctx)
    with tenant_session(ctx.tenant_id) as s:
        lock(s, ctx.tenant_id)
        if s.execute(text("select 1 from platform.ontology_bindings where dataset_id = :d limit 1"), {"d": dataset_id}).first() is None:
            raise UdcpError("VAL.NOT_FOUND", "no published object type reads this dataset")
        if job := _active(s, "ontology.bind", {"dataset_id": str(dataset_id)}):
            return {"job_id": job, "already_queued": True}
        if not ratelimit.take(ctx.tenant_id, "ontology_check", CHECKS_PER_DAY, 86400):
            raise UdcpError("RATE.DAILY_ONTOLOGY", f"{CHECKS_PER_DAY} checks a day")
        return {"job_id": queue(s, ctx.tenant_id, "ontology.bind", {"dataset_id": str(dataset_id), "again": True}, request.state.trace_id),
                "already_queued": False}


@router.get("/versions", response_model=list[VersionOut])
def list_versions(ctx: TenantCtx = Depends(tenant)):
    person(ctx)
    with tenant_session(ctx.tenant_id) as s:
        return [dict(r) for r in s.execute(text("""select id, version_no, state, created_by, created_at, published_by, published_at,
            jsonb_array_length(definition->'object_types') as object_types, jsonb_array_length(definition->'link_types') as link_types
            from platform.ontology_versions where state <> 'DISCARDED' order by version_no desc limit 50""")).mappings()]


@router.get("/versions/{vid}", response_model=VersionDetail)
def get_version(vid: uuid.UUID, ctx: TenantCtx = Depends(tenant)):
    person(ctx)
    with tenant_session(ctx.tenant_id) as s:
        r = s.execute(text("select * from platform.ontology_versions where id = :i"), {"i": vid}).one_or_none()
    if r is None:
        raise UdcpError("VAL.NOT_FOUND", "ontology version")
    return _version_out(r) | {"definition": r.definition}


# ---- draft -------------------------------------------------------------------------------------------------------

class DraftIn(BaseModel):
    from_version_id: uuid.UUID | None = None  # copy this earlier version; default: the published one, or empty


class DefinitionIn(BaseModel):
    row_version: int
    definition: Definition


class RowVersion(BaseModel):
    row_version: int


class FinalIn(BaseModel):
    row_version: int  # of the item
    final: ObjectType | LinkType | RuleProposal


class ExtractIn(BaseModel):
    dataset_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=MAX_DATASETS)  # default: all
    ai: bool = True  # names and business rules by AI (at most 4 calls); false or a failure keeps the rule-based result


def _draft_out(s, v) -> dict:
    items = s.execute(text("""select * from platform.ontology_proposal_items where ontology_version_id = :v
        and state <> 'SUPERSEDED' order by array_position(array['object', 'link', 'rule'], kind), created_at, id"""), {"v": v.id}).all()
    return {"id": v.id, "version_no": v.version_no, "state": v.state, "row_version": v.row_version, "definition": v.definition,
            "validation": v.validation, "items": [_item_out(i) for i in items]}


@router.get("/draft", response_model=DraftOut | None)
def get_draft(ctx: TenantCtx = Depends(tenant)):
    """The open draft with its proposals, or null."""
    person(ctx)
    with tenant_session(ctx.tenant_id) as s:
        v = open_draft(s)
        return _draft_out(s, v) if v else None


@router.post("/draft", status_code=201, response_model=DraftOut)
def create_draft(body: DraftIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    _editor(ctx)
    with tenant_session(ctx.tenant_id) as s:
        lock(s, ctx.tenant_id)
        if open_draft(s):
            raise UdcpError("CONFLICT.DRAFT_EXISTS", "publish or discard the open draft first")
        src = published_row(s)
        if body.from_version_id:
            src = s.execute(text("select definition from platform.ontology_versions where id = :i"), {"i": body.from_version_id}).one_or_none()
            if src is None:
                raise UdcpError("VAL.NOT_FOUND", "ontology version")
        d = Definition.model_validate(src.definition) if src else Definition()
        return _draft_out(s, new_draft(s, ctx.tenant_id, ctx.principal.sub, d, request.state.trace_id))


@router.put("/draft", response_model=DraftRef)
def put_draft(body: DefinitionIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    """Replace the whole definition (rename, add or remove by hand)."""
    _editor(ctx)
    with tenant_session(ctx.tenant_id) as s:
        return _save(s, ctx, _take_draft(s, ctx.tenant_id, body.row_version), body.definition, request.state.trace_id)


@router.delete("/draft", status_code=204)
def discard_draft(request: Request, ctx: TenantCtx = Depends(tenant)):
    _editor(ctx)
    with tenant_session(ctx.tenant_id) as s:
        v = _take_draft(s, ctx.tenant_id)
        transition(s, "ontology_version", v.id, "DISCARDED", expected_version=v.row_version, actor_type="user",
                   actor_id=ctx.principal.sub, reason_code="user.discarded", trace_id=request.state.trace_id)
        record(s, ctx.tenant_id, ctx.principal.sub, "ontology.draft_discarded", "ontology_version", str(v.id), None, request.state.trace_id)
        tidy(s)


@router.post("/extract", status_code=202, response_model=JobOut)
def extract(body: ExtractIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    """Draft proposals from datasets in the background; GET /runs shows progress, GET /draft the result."""
    _editor(ctx)
    ids = sorted({str(d) for d in body.dataset_ids or []})
    with tenant_session(ctx.tenant_id) as s:
        lock(s, ctx.tenant_id)
        if job := _active(s, "ontology.extract"):
            return {"job_id": job, "already_queued": True}
        n = s.execute(text("""select count(distinct dataset_id) from platform.dataset_versions
            where cast(:all as boolean) or dataset_id = any(cast(:d as uuid[]))"""), {"all": not ids, "d": ids}).scalar_one()
        if n < max(1, len(ids)):
            raise UdcpError("VAL.NOT_FOUND", "a dataset is missing or has no data yet")
        if not ratelimit.take(ctx.tenant_id, "ontology_extract", EXTRACTS_PER_DAY, 86400):
            raise UdcpError("RATE.DAILY_ONTOLOGY", f"{EXTRACTS_PER_DAY} extractions a day")
        job = queue(s, ctx.tenant_id, "ontology.extract", {"dataset_ids": ids, "ai": body.ai, "by": ctx.principal.sub}, request.state.trace_id)
        record(s, ctx.tenant_id, ctx.principal.sub, "ontology.extract_queued", "job", str(job), {"datasets": n, "ai": body.ai}, request.state.trace_id)
    return {"job_id": job, "already_queued": False}


@router.get("/runs", response_model=list[RunOut])
def list_runs(ctx: TenantCtx = Depends(tenant)):
    """The last 20 background jobs of the ontology, newest first."""
    person(ctx)
    with tenant_session(ctx.tenant_id) as s:
        rows = s.execute(text("""select id, kind, state, created_at, updated_at, result from platform.jobs
            where kind in ('ontology.extract', 'ontology.validate', 'ontology.bind') order by created_at desc limit 20""")).mappings().all()
    out = []
    for r in rows:
        code = (r["result"] or {}).get("error_code")
        for x in (r["result"] or {}).get("skipped") or []:
            x["error_message"] = CATALOG[x["error_code"]]["ko"]
        out.append({**r, "error_code": code, "error_message": CATALOG[code]["ko"] if code in CATALOG else None})
    return out


def _put(d: Definition, value) -> None:
    """Add to the definition, or replace what has the same id."""
    if isinstance(value, RuleProposal):
        o = d.object(value.object_type_id)
        if o is None:
            raise UdcpError("VAL.ONTOLOGY_LINK_TARGET", "the rule's object type is not accepted")
        o.rules = [r for r in o.rules if r.id != value.rule.id] + [value.rule]
        return
    into = d.object_types if isinstance(value, ObjectType) else d.link_types
    at = next((i for i, x in enumerate(into) if x.id == value.id), None)
    if at is None:
        into.append(value)
    else:
        into[at] = value


def _remove(s, ctx: TenantCtx, d: Definition, value, trace) -> list[uuid.UUID]:
    """Take it out of the definition with what depends on it: an object's links and separately accepted rules, whose
    items go back to PROPOSED (returned)."""
    if isinstance(value, RuleProposal):
        if o := d.object(value.object_type_id):
            o.rules = [r for r in o.rules if r.id != value.rule.id]
        return []
    if isinstance(value, LinkType):
        d.link_types = [x for x in d.link_types if x.id != value.id]
        return []
    d.object_types = [o for o in d.object_types if o.id != value.id]
    d.link_types = [x for x in d.link_types if value.id not in (x.from_id, x.to_id)]
    rows = s.execute(text(f"""select i.* from platform.ontology_proposal_items i join platform.ontology_versions v on v.id = i.ontology_version_id
        where v.state in {OPEN} and i.state in ('ACCEPTED', 'EDITED') and i.kind <> 'object'
          and :o in (coalesce(i.final, i.proposed)->>'from_id', coalesce(i.final, i.proposed)->>'to_id', i.proposed->>'object_type_id')"""),
        {"o": str(value.id)}).all()
    for r in rows:
        _move_item(s, ctx, r, "PROPOSED", None, trace)
    return [r.id for r in rows]


def _move_item(s, ctx: TenantCtx, r, to: str, final, trace) -> None:
    n = r.row_version
    for step in ([to] if to == "PROPOSED" or r.state == "PROPOSED" else ["PROPOSED", to]):  # a new decision undoes the old one first
        n = transition(s, "ontology_proposal_item", r.id, step, expected_version=n, actor_type="user", actor_id=ctx.principal.sub,
                       reason_code="user.decided", trace_id=trace)
    s.execute(text("update platform.ontology_proposal_items set decided_by = :by, final = cast(:f as jsonb) where id = :i"),
              {"by": None if to == "PROPOSED" else ctx.principal.sub, "f": dump(final) if final else None, "i": r.id})
    # the draft holds each accepted one, but PUT /draft can take them out again: together they get one definition's room
    if final and s.execute(text("select sum(octet_length(final::text)) from platform.ontology_proposal_items where ontology_version_id = :v"),
                           {"v": r.ontology_version_id}).scalar_one() > MAX_DEFINITION:
        raise UdcpError("VAL.ONTOLOGY_TOO_BIG", f"edited proposals over {MAX_DEFINITION} bytes")


def _identity(x) -> tuple:
    return (type(x), x.object_type_id, x.rule.id) if isinstance(x, RuleProposal) else (type(x), x.id)


def _decide(ctx: TenantCtx, item_id: uuid.UUID, row_version: int, to: str, trace, final=None) -> dict:
    _editor(ctx)
    with tenant_session(ctx.tenant_id) as s:
        v = _take_draft(s, ctx.tenant_id)
        r = s.execute(text("select * from platform.ontology_proposal_items where id = :i and ontology_version_id = :v"),
                      {"i": item_id, "v": v.id}).one_or_none()
        if r is None:
            raise UdcpError("VAL.NOT_FOUND", "proposal of the open draft")
        if r.row_version != row_version:
            raise UdcpError("CONFLICT.CONCURRENT_UPDATE", f"item row_version {r.row_version}, not {row_version}")
        before = _item_out(r)
        d, reopened = Definition.model_validate(v.definition), []
        if to in ("ACCEPTED", "EDITED"):
            value = final or before.proposed
            if _identity(value) != _identity(before.proposed):
                raise UdcpError("VAL.INVALID_INPUT", "final must keep the kind and id of the proposal")
            _put(d, value)
        elif r.state in ("ACCEPTED", "EDITED"):
            reopened = _remove(s, ctx, d, before.final or before.proposed, trace)
        if to != r.state or to == "EDITED":
            _move_item(s, ctx, r, to, final, trace)
        changed = d != Definition.model_validate(v.definition)
        ref = _save(s, ctx, v, d, trace) if changed else DraftRef(id=v.id, state=v.state, row_version=v.row_version)
        record(s, ctx.tenant_id, ctx.principal.sub, "ontology.item_" + to.lower(), "ontology_proposal_item", str(item_id), {"kind": r.kind}, trace)
        now = s.execute(text("select * from platform.ontology_proposal_items where id = :i"), {"i": item_id}).one()
        return {"item": _item_out(now), "draft": ref, "reopened": reopened}


@router.post("/draft/items/{item_id}/accept", response_model=ItemResult)
def accept_item(item_id: uuid.UUID, body: RowVersion, request: Request, ctx: TenantCtx = Depends(tenant)):
    """Take the proposal as it is into the draft."""
    return _decide(ctx, item_id, body.row_version, "ACCEPTED", request.state.trace_id)


@router.put("/draft/items/{item_id}", response_model=ItemResult)
def edit_item(item_id: uuid.UUID, body: FinalIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    """Accept with changes: `final` is the whole object, link or rule."""
    return _decide(ctx, item_id, body.row_version, "EDITED", request.state.trace_id, body.final)


@router.post("/draft/items/{item_id}/reject", response_model=ItemResult)
def reject_item(item_id: uuid.UUID, body: RowVersion, request: Request, ctx: TenantCtx = Depends(tenant)):
    return _decide(ctx, item_id, body.row_version, "REJECTED", request.state.trace_id)


@router.post("/draft/items/{item_id}/reset", response_model=ItemResult)
def reset_item(item_id: uuid.UUID, body: RowVersion, request: Request, ctx: TenantCtx = Depends(tenant)):
    """Undo the decision: back to PROPOSED, and out of the draft."""
    return _decide(ctx, item_id, body.row_version, "PROPOSED", request.state.trace_id)


@router.post("/draft/validate", status_code=202, response_model=JobOut)
def validate_draft(request: Request, ctx: TenantCtx = Depends(tenant)):
    """Check the draft against every row of the newest data. Passing makes it READY; GET /draft shows `validation`."""
    _editor(ctx)
    with tenant_session(ctx.tenant_id) as s:
        v = _take_draft(s, ctx.tenant_id)
        payload = {"version_id": str(v.id), "row_version": v.row_version}
        if job := _active(s, "ontology.validate", payload):
            return {"job_id": job, "already_queued": True}
        if not ratelimit.take(ctx.tenant_id, "ontology_check", CHECKS_PER_DAY, 86400):
            raise UdcpError("RATE.DAILY_ONTOLOGY", f"{CHECKS_PER_DAY} checks a day")
        return {"job_id": queue(s, ctx.tenant_id, "ontology.validate", payload, request.state.trace_id), "already_queued": False}


def most(issues: list[dict], limit: int) -> list[dict]:
    more = len(issues) - limit
    return issues if more <= 0 else [*issues[:limit], {"code": issues[limit]["code"], "message": f"그 밖에 {more:,}개가 더 있어요."}]


def quality(d: Definition, o: ObjectType, found: dict) -> str:
    """The part of a check's answer {checked_at, warnings, links} that is about one object type and the links that start
    at it. The tail 'and N more' has no target and goes to all: some of them may be its own."""
    links = {str(x.id) for x in d.link_types if x.from_id == o.id}
    return json.dumps({"checked_at": found["checked_at"], "links": [x for x in found["links"] if x["link_id"] in links],
                       "issues": most([w for w in found["warnings"] if w.get("target_id") in (None, str(o.id), *links)], QUALITY_ISSUES)},
                      ensure_ascii=False)


@router.post("/draft/publish", response_model=OntologyOut)
def publish(body: RowVersion, request: Request, ctx: TenantCtx = Depends(tenant)):
    """Owners and admins, once the check passed (READY). Objects read exactly the dataset versions that were checked."""
    person(ctx)
    require_role(ctx, MANAGERS)
    trace, me = request.state.trace_id, ctx.principal.sub
    with tenant_session(ctx.tenant_id) as s:
        v = _take_draft(s, ctx.tenant_id, body.row_version)
        checked = (v.validation or {}).get("bindings") or {}
        d = Definition.model_validate(v.definition)
        if v.state != "READY" or not (v.validation or {}).get("ok") or {str(o.id) for o in d.object_types} != set(checked):
            raise UdcpError("VAL.ONTOLOGY_NOT_CHECKED", "run the check first")
        kept = s.execute(text("select id from platform.dataset_versions where id = any(cast(:v as uuid[])) for key share"),
                         {"v": sorted(set(checked.values()))}).all()
        if len(kept) != len(set(checked.values())):
            raise UdcpError("VAL.ONTOLOGY_NOT_CHECKED", "a checked dataset version is gone; check again")
        old = published_row(s)
        check(d, Definition.model_validate(old.definition) if old else None)  # names published once stay
        if old:
            transition(s, "ontology_version", old.id, "RETIRED", expected_version=old.row_version, actor_type="user",
                       actor_id=me, reason_code="user.replaced", trace_id=trace)
            s.execute(text("update platform.ontology_versions set validation = null where id = :i"), {"i": old.id})  # never read again
        transition(s, "ontology_version", v.id, "PUBLISHED", expected_version=v.row_version, actor_type="user",
                   actor_id=me, reason_code="user.published", trace_id=trace)
        s.execute(text("update platform.ontology_versions set published_by = :by, published_at = now() where id = :i"), {"by": me, "i": v.id})
        s.execute(text("delete from platform.ontology_bindings where tenant_id = :t"), {"t": ctx.tenant_id})
        s.execute(text("""insert into platform.ontology_bindings (tenant_id, object_type_id, dataset_id, dataset_version_id, quality)
            values (:t, :o, :d, :v, cast(:q as jsonb))"""), [{"t": ctx.tenant_id, "o": o.id, "d": o.dataset_id, "v": checked[str(o.id)],
                                                             "q": quality(d, o, v.validation)} for o in d.object_types])
        tidy(s)
        for did in s.execute(text(f"select distinct dataset_id from ({BOUND}) x where newer_data")).scalars().all():
            queue(s, ctx.tenant_id, "ontology.bind", {"dataset_id": str(did)}, trace)
        record(s, ctx.tenant_id, me, "ontology.published", "ontology_version", str(v.id),
               {"version_no": v.version_no, "object_types": len(d.object_types), "link_types": len(d.link_types)}, trace)
    return get_ontology(ctx)


# ---- objects -----------------------------------------------------------------------------------------------------

def index_of(tid, v, columns=(), wait: float | None = objindex.WAIT) -> str:
    """The index file of a dataset version row (data_key, row_count, fields), read under this tenant's RLS."""
    if not v.data_key.startswith(f"data/{tid}/"):  # belt and braces, as datasets._version
        raise UdcpError("PERM.DENIED", "object outside tenant")
    return objindex.path_of(v.data_key, v.row_count, [f["name"] for f in v.fields or []], columns, wait)


@lru_cache(maxsize=4)  # up to about 10 MB each as objects
def _parsed(tid: uuid.UUID, vid: uuid.UUID) -> Definition:
    """A published definition never changes, so it is read from the database once."""
    with tenant_session(tid) as s:
        return Definition.model_validate_json(s.execute(text("select definition::text from platform.ontology_versions where id = :i"),
                                                        {"i": vid}).scalar_one())


@dataclass
class Live:
    """The published ontology as one request sees it."""
    tid: uuid.UUID
    version_no: int
    version_id: uuid.UUID
    d: Definition
    bound: dict

    def object(self, name: str) -> ObjectType:
        o = next((o for o in self.d.object_types if o.api_name == name), None)
        if o is None:
            raise UdcpError("VAL.NOT_FOUND", "object type")
        return o

    def open(self, o: ObjectType):
        """(connection to close, View) over the bound version."""
        v = self.bound[o.id]
        return closing(objindex.connect(index_of(self.tid, v, index_columns(self.d, o)))), View(o, self.columns(o))

    def columns(self, o: ObjectType) -> list[str]:
        return [f["name"] for f in self.bound[o.id].fields or []]

    def whole(self, o: ObjectType) -> bool:
        return self.bound[o.id].truncated is False

    def other_end(self, o: ObjectType, name: str, direction: str | None = None) -> tuple[ObjectType, list[str], list[str], str]:
        """(object type at the other end of a link, o's link columns, the other's, the way taken: to | from)"""
        x = next((x for x in self.d.link_types if x.api_name == name and o.id in (x.from_id, x.to_id)), None)
        if x is None:
            raise UdcpError("VAL.NOT_FOUND", "link of this object type")
        way = direction or ("to" if x.from_id == o.id else "from")
        if o.id != (x.from_id if way == "to" else x.to_id):
            raise UdcpError("VAL.INVALID_INPUT", f"this link does not go {way} from here")
        mine, theirs = [c.from_column for c in x.on], [c.to_column for c in x.on]
        return (self.d.object(x.to_id), mine, theirs, way) if way == "to" else (self.d.object(x.from_id), theirs, mine, way)

    def stamp(self, o: ObjectType) -> dict:
        v = self.bound[o.id]
        return {"object_type": o.api_name, "ontology_version": self.version_no, "dataset_version_id": v.dataset_version_id,
                "truncated": v.truncated}

    def pin(self, o: ObjectType) -> str:
        return f"{self.version_id.hex[:12]}{self.bound[o.id].dataset_version_id.hex[:12]}"

    def offset(self, o: ObjectType, cursor: str | None) -> int:
        """A cursor is an offset that only means something in the same definition and data."""
        if not cursor:
            return 0
        n, _, pin = cursor.partition(".")
        if not n.isascii() or not n.isdigit() or len(n) > 9:
            raise UdcpError("VAL.INVALID_INPUT", "cursor")
        if pin != self.pin(o):
            raise UdcpError("CONFLICT.CURSOR_EXPIRED", "the data or the ontology changed")
        return int(n)

    def page(self, o: ObjectType, items: list, total: int, offset: int) -> dict:
        end = offset + len(items)
        return {**self.stamp(o), "items": items, "total": total, "next_cursor": f"{end}.{self.pin(o)}" if items and end < total else None}


def _live(ctx: TenantCtx) -> Live:
    with tenant_session(ctx.tenant_id) as s:  # RLS decides what exists before any file is opened
        # one statement: a publish between two reads must not pair one definition with the other's bindings
        rows = s.execute(text("""select p.id, p.version_no, b.object_type_id, b.dataset_version_id, v.data_key, v.row_count, v.truncated,
                (select jsonb_agg(jsonb_build_object('name', f->'name') order by n)
                 from jsonb_array_elements(v.fields) with ordinality x(f, n)) as fields
            from platform.ontology_versions p left join platform.ontology_bindings b on b.tenant_id = p.tenant_id
            left join platform.dataset_versions v on v.id = b.dataset_version_id where p.state = 'PUBLISHED'""")).all()
    if not rows:
        raise UdcpError("VAL.NOT_FOUND", "nothing is published yet")
    return Live(ctx.tenant_id, rows[0].version_no, rows[0].id, _parsed(ctx.tenant_id, rows[0].id), {b.object_type_id: b for b in rows})


def _key(o: ObjectType, key: str) -> list[tuple[str, str]]:
    return list(zip(o.key, key_parts(key, len(o.key))))


@router.get("/objects/{object_type}", response_model=ObjectPage)
def list_objects(object_type: str, where: list[str] = Query([], max_length=10), sort: str | None = Query(None, max_length=61),
                 issue: str | None = Query(None, max_length=70, pattern="^(rule|link):"),
                 limit: int = Query(PAGE, ge=1, le=500), cursor: str | None = Query(None, max_length=60),
                 ctx: TenantCtx = Depends(tenant)):
    """where=property:operator:value (repeatable, all must hold; operators eq ne gt gte lt lte contains empty not_empty,
    the last two take no value). sort=property or -property. issue=rule:<rule id> keeps the objects that break a rule,
    issue=link:<name> those that name an object which is not there."""
    live = _live(ctx)
    o = live.object(object_type)
    tests = []
    for w in where:
        name, _, rest = w.partition(":")
        op, _, value = rest.partition(":")
        if op not in OPS or len(value) > 1000:
            raise UdcpError("VAL.INVALID_INPUT", "where takes property:operator:value")
        tests.append((name, op, value))
    offset = live.offset(o, cursor)
    kind, _, name = (issue or "").partition(":")
    rule = next((r for r in o.rules if kind == "rule" and str(r.id) == name), None)
    link = next((x for x in live.d.link_types if kind == "link" and x.api_name == name and x.from_id == o.id), None)
    if issue and rule is None and link is None:
        raise UdcpError("VAL.NOT_FOUND", "rule or link of this object type")
    if link:
        target = live.d.object(link.to_id)
        there, columns = index_of(live.tid, live.bound[target.id], index_columns(live.d, target)), live.columns(target)
    opened, view = live.open(o)
    with opened as con:
        if link:
            objindex.attach(con, there)
        only = view.violates(rule) if rule else view.unlinked(link, columns) if link else None
        items, total = view.fetch(con, where=tests, only=only, sort=sort, limit=limit, offset=offset)
    return live.page(o, items, total, offset)


@router.get("/objects/{object_type}/{key}", response_model=ObjectDetail)
def get_object(object_type: str, key: str, ctx: TenantCtx = Depends(tenant)):
    live = _live(ctx)
    o = live.object(object_type)
    opened, view = live.open(o)
    with opened as con:
        found, _ = view.fetch(con, eq=_key(o, key), limit=1)
    if not found:
        raise UdcpError("VAL.NOT_FOUND", "object")
    links = [{"link": x.api_name, "label": x.label, "direction": side, "object_type": live.d.object(other).api_name,
              "many": side == "from" and x.cardinality == "N:1"}
             for x in live.d.link_types for side, mine, other in (("to", x.from_id, x.to_id), ("from", x.to_id, x.from_id)) if mine == o.id]
    return {**found[0], **live.stamp(o), "links": links}


@router.get("/objects/{object_type}/{key}/links/{link}", response_model=LinkedPage)
def follow_link(object_type: str, key: str, link: str, direction: Literal["to", "from"] | None = None,
                limit: int = Query(PAGE, ge=1, le=500), cursor: str | None = Query(None, max_length=60), ctx: TenantCtx = Depends(tenant)):
    """Objects at the other end. direction=to follows the link as it is defined, from goes back (고객 -> 그 고객의 주문);
    left out, it is worked out from the object type (needed only for a link inside one type)."""
    live = _live(ctx)
    o = live.object(object_type)
    other, mine, theirs, way = live.other_end(o, link, direction)
    offset = live.offset(other, cursor)
    opened, view = live.open(o)
    with opened as con:
        values = view.raw(con, _key(o, key), mine)
    if values is None:
        raise UdcpError("VAL.NOT_FOUND", "object")
    items, total = [], 0
    if None not in values:
        opened, view = live.open(other)
        with opened as con:
            items, total = view.fetch(con, eq=list(zip(theirs, values)), limit=limit, offset=offset)
    return {**live.page(other, items, total, offset), "link": link, "direction": way, "verified": live.whole(o) and live.whole(other)}


# ---- OpenAPI for apps and scripts ----------------------------------------------------------------------------------

_JSON_TYPE = {"date": {"type": ["string", "null"], "format": "date"}, "datetime": {"type": ["string", "null"]},
              "enum": {"type": ["string", "null"]}, "json": {}}


def _prop_schema(p: Property, rules: list[Rule]) -> dict:
    out = {**_JSON_TYPE.get(p.type, {"type": [p.type, "null"]}), "title": p.label}
    about = " ".join(x for x in (p.description, f"단위: {p.unit}" if p.unit else "", "개인정보" if p.pii else "") if x)
    values = next((r.values for r in rules if r.kind == "allowed" and r.property == p.api_name), None)
    return out | ({"description": about} if about else {}) | ({"examples": values[:5]} if values and not p.pii else {})


@router.get("/openapi.json")
def ontology_openapi(ctx: TenantCtx = Depends(tenant)) -> dict[str, Any]:
    """An OpenAPI 3.1 document of the published ontology, typed per object type, for an API token with the 'ontology' scope."""
    live = _live(ctx)

    def q(name: str, about: str, schema: dict, where: str = "query") -> dict:
        return {"name": name, "in": where, "required": where == "path", "description": about, "schema": schema}
    ref = {"$ref": "#/components/parameters/tenant"}
    paging = [q("limit", "한 쪽의 객체 수", {"type": "integer", "minimum": 1, "maximum": 500, "default": PAGE}),
              q("cursor", "앞 응답의 next_cursor", {"type": "string"})]
    errors = {"401": {"description": "토큰 없음 또는 만료"}, "403": {"description": "권한 없음"}, "404": {"description": "없는 객체 종류, 객체 또는 관계"},
              "409": {"description": "읽는 사이 데이터가 바뀜: 처음부터 다시"}, "503": {"description": "잠시 바쁨: 다시 시도"}}
    key = q("key", "객체의 key 값(URL 인코딩)", {"type": "string"}, "path")
    violations = {"type": "array", "items": {"type": "object", "properties": {
        "rule_id": {"type": "string"}, "label": {"type": "string"}, "severity": {"enum": ["info", "warn", "block"]}}}}
    stamp = {"object_type": {"type": "string"}, "ontology_version": {"type": "integer"},
             "dataset_version_id": {"type": "string", "format": "uuid"}, "truncated": {"type": ["boolean", "null"]}}
    schemas, paths = {}, {}

    def ok(schema: dict, about: str) -> dict:
        return {"200": {"description": about, "content": {"application/json": {"schema": schema}}}, **errors}

    def page(name: str, more: dict | None = None) -> dict:
        return {"type": "object", "properties": {"items": {"type": "array", "items": {"$ref": f"#/components/schemas/{name}"}},
                "total": {"type": "integer"}, "next_cursor": {"type": ["string", "null"]}, **stamp, **(more or {})}}
    for o in live.d.object_types:
        name = o.api_name
        schemas[name] = {"type": "object", "title": o.label, "description": o.description, "properties": {
            "key": {"type": "string"}, "title": {"type": "string"}, "violations": violations,
            "properties": {"type": "object", "properties": {p.api_name: _prop_schema(p, o.rules) for p in o.properties}}}}
        paths[f"/ontology/objects/{name}"] = {"get": {
            "operationId": f"list_{name}", "summary": f"{o.label} 찾기", "parameters": [
                ref, {**q("where", "속성:연산자:값. 여러 번 쓰면 모두 맞는 것만. 연산자: " + ", ".join(OPS),
                          {"type": "array", "maxItems": 10, "items": {"type": "string"}}), "style": "form", "explode": True},
                q("sort", "속성 또는 -속성(내림차순)", {"enum": [m + p.api_name for p in o.properties for m in ("", "-")]}),
                q("issue", "rule:규칙id는 그 규칙에 맞지 않는 것만, link:관계이름은 가리키는 대상이 없는 것만", {"type": "string"}), *paging],
            "responses": ok(page(name), "객체 한 쪽")}}
        paths[f"/ontology/objects/{name}/{{key}}"] = {"get": {
            "operationId": f"get_{name}", "summary": f"{o.label} 하나", "parameters": [ref, key],
            "responses": ok({"allOf": [{"$ref": f"#/components/schemas/{name}"}, {"type": "object", "properties": stamp}]}, "객체")}}
        for x in live.d.link_types:
            if o.id not in (x.from_id, x.to_id):
                continue
            both = x.from_id == x.to_id  # inside one type: one path, both directions
            to = live.d.object(x.to_id if x.from_id == o.id else x.from_id)
            paths[f"/ontology/objects/{name}/{{key}}/links/{x.api_name}"] = {"get": {
                "operationId": f"{name}__{x.api_name}", "summary": f"{x.label}: {o.label} → {to.label}", "description": x.description,
                "parameters": [ref, key, *([q("direction", "to: 정의된 방향, from: 반대 방향", {"enum": ["to", "from"], "default": "to"})] if both else []), *paging],
                "responses": ok(page(to.api_name, {"link": {"type": "string"}, "direction": {"enum": ["to", "from"]},
                                                   "verified": {"type": "boolean"}}), "이어진 객체. verified가 false면 미검증(데이터가 잘림)")}}
    return {
        "openapi": "3.1.0",
        "info": {"title": "Nexus 온톨로지", "version": str(live.version_no),
                 "description": "게시된 온톨로지의 객체를 읽습니다. 'ontology' 범위의 API 토큰이 필요합니다."},
        "servers": [{"url": CONSOLE_URL.rstrip("/") + "/api/v1"}], "security": [{"token": []}],
        "components": {"securitySchemes": {"token": {"type": "http", "scheme": "bearer", "description": "워크스페이스 API 토큰"}},
                       "parameters": {"tenant": {"name": "X-Tenant-Id", "in": "header", "required": True,
                                                 "schema": {"type": "string", "const": str(ctx.tenant_id)}}},
                       "schemas": schemas},
        "paths": paths}
