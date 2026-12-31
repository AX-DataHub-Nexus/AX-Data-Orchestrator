"""Integration Hub: connections, write-only secrets (Vault), and real connection tests (stage 2a).

Roles: owner/admin/editor manage connections and secrets; viewers read. Secrets are write-only through the API:
no endpoint returns a secret, only a masked hint. Every change is audited without secret values.
State changes go through state_machine.transition() (hard rule 4).
"""
import base64
import hmac
import logging
import json
import re
import ssl
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal
from urllib.parse import quote, unquote, urlencode, urlsplit

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import dbprobe, egress, mongoprobe, mssqlprobe, oracleprobe, ratelimit, s3probe, sshtunnel, vault
from .audit import MANAGERS, record, require_role
from .auth import Principal, TenantCtx, principal, tenant
from .config import APP_ENV
from .db import tenant_session
from .errors import UdcpError
from .presets import PRESETS, SLACK_ERRORS, public
from .sources import SOURCES
from .state_machine import transition

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1")
EDITORS = {"owner", "admin", "editor"}
AuthType = Literal["api_key", "bearer", "basic", "oauth2", "none"]  # oauth2: client credentials grant
SENSITIVE = ("authorization", "cookie", "proxy-authorization", "x-api-key", "api-key", "apikey", "token", "secret",
             "password", "key", "auth")
# Transport headers a user must never set: they would let a request reach another virtual host or smuggle data.
FORBIDDEN = {"host", "content-length", "transfer-encoding", "connection", "te", "upgrade", "trailer", "expect",
             "keep-alive", "proxy-connection"}
# Changing any of these sends the stored secret somewhere else, so the secret must be entered again (S1).
SECRET_BOUND = ("endpoint", "header_name", "host", "port", "sslmode", "ca_pem", "srv", "ssh")
DB_PORTS = {"postgres": 5432, "mysql": 3306, "redis": 6379, "clickhouse": 8443, "mongodb": 27017, "sqlserver": 1433, "oracle": 1521}


class SshIn(BaseModel):
    host: str = Field(max_length=253, pattern=r"^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")
    port: int = Field(default=22, ge=1, le=65535)
    user: str = Field(max_length=32, pattern=r"^[a-z_][a-z0-9_.-]*$")


class Config(BaseModel):
    endpoint: str | None = Field(default=None, max_length=500)
    test_path: str | None = Field(default=None, max_length=300, pattern=r"^/[^\s#]*$")
    header_name: str | None = Field(default=None, max_length=60, pattern=r"^[A-Za-z0-9-]+$")
    token_url: str | None = Field(default=None, max_length=300)  # oauth2: the provider's token endpoint (https)
    scope: str | None = Field(default=None, max_length=200, pattern=r"^[A-Za-z0-9_.:/ -]*$")
    headers: dict[str, str] = Field(default_factory=dict, max_length=10)
    host: str | None = Field(default=None, max_length=253, pattern=r"^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str | None = Field(default=None, min_length=1, max_length=63)
    sslmode: Literal["verify-full", "require", "disable"] | None = None
    bucket: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
    region: str | None = Field(default=None, pattern=r"^[a-z0-9-]{2,30}$")
    ca_pem: str | None = Field(default=None, max_length=6000)  # a private CA for DB TLS (public data, not a secret)
    srv: bool | None = None  # MongoDB mongodb+srv: host is the SRV name, the port comes from DNS
    ssh: SshIn | None = None  # reach a private PostgreSQL through the customer's bastion (ADR-0012 §1)


class SecretIn(BaseModel):
    value: str | None = Field(default=None, min_length=1, max_length=4096)
    username: str | None = Field(default=None, min_length=1, max_length=256)
    password: str | None = Field(default=None, min_length=1, max_length=4096)
    expires_at: datetime | None = None  # the provider's expiry date for this key (metadata, never sealed)


class ConnectionIn(BaseModel):
    preset: str = Field(max_length=40)
    name: str = Field(min_length=1, max_length=100)
    auth_type: AuthType | None = None
    config: Config = Field(default_factory=Config)
    secret: SecretIn | None = None


class ConnectionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    config: Config | None = None


class SecretPut(BaseModel):
    secret: SecretIn


def _secret_dict(auth_type: str, s: SecretIn) -> dict:
    if auth_type == "basic":
        if not (s.username and s.password):
            raise UdcpError("VAL.INVALID_INPUT", "basic auth needs username and password")
        return {"username": s.username, "password": s.password}
    if auth_type == "oauth2":  # the form's username/password fields carry the client id and secret
        if not (s.username and s.password):
            raise UdcpError("VAL.INVALID_INPUT", "oauth2 needs a client id and client secret")
        return {"client_id": s.username, "client_secret": s.password}
    if auth_type in ("api_key", "bearer"):
        if not s.value:
            raise UdcpError("VAL.INVALID_INPUT", "secret value required")
        return {"value": s.value}
    raise UdcpError("VAL.INVALID_INPUT", "this connection takes no secret")


def _check_hook_secret(preset: dict, secret: dict | None) -> None:
    if preset.get("kind") in ("webhook", "webhook_out") and (not secret or len(secret.get("value", "")) < 24):
        raise UdcpError("VAL.INVALID_INPUT", "a webhook signing secret needs at least 24 characters")


def _expiry(s: SecretIn) -> datetime | None:
    e = s.expires_at
    if e is None:
        return None
    if e.tzinfo is None:
        raise UdcpError("VAL.INVALID_INPUT", "expires_at needs a time zone")
    now = datetime.now(timezone.utc)
    if not now + timedelta(minutes=5) < e < now + timedelta(days=3660):  # lead time: the save is tested right away
        raise UdcpError("VAL.INVALID_INPUT", "expires_at must be at least 5 minutes ahead and within 10 years")
    return e


def _config(preset: dict, auth_type: str, c: Config) -> dict:
    out: dict = {}
    if c.ssh and preset.get("kind") != "postgres":  # shortcut: PostgreSQL family only; widen when a customer needs it
        raise UdcpError("VAL.INVALID_INPUT", "an SSH tunnel is available for PostgreSQL connections only")
    d = preset.get("defaults", {})
    if preset.get("kind") == "s3":
        if not c.bucket:
            raise UdcpError("VAL.INVALID_INPUT", "bucket is required")
        if c.test_path or c.header_name or c.headers or c.host or c.database or c.sslmode or c.ca_pem:
            raise UdcpError("VAL.INVALID_INPUT", "S3 connections take endpoint, bucket and region only")
        out = {"bucket": c.bucket, "region": c.region or d.get("region") or "us-east-1", "endpoint": None}
        endpoint = c.endpoint or d.get("endpoint")
        if endpoint:  # S3-compatible service (a base path such as Supabase's /storage/v1/s3 is allowed); empty = AWS
            u = urlsplit(endpoint)
            if u.scheme not in ("https", "http") or not u.hostname or u.username or u.password \
                    or "?" in endpoint or "#" in endpoint or re.search(r"\.\.|%|\\|\s", u.path):
                raise UdcpError("VAL.INVALID_INPUT", "endpoint must be an http(s) URL without credentials or query")
            out["endpoint"] = endpoint.rstrip("/")
        return out
    kind = preset.get("kind")
    if kind in ("webhook", "sample"):
        if c.model_dump(exclude_defaults=True):
            raise UdcpError("VAL.INVALID_INPUT", "this connection takes no settings")
        return {}
    if kind in DB_PORTS:
        mysql = kind == "mysql"
        if not c.host or (kind in ("postgres", "mysql", "oracle") and not c.database):
            raise UdcpError("VAL.INVALID_INPUT", "host and database are required")
        if c.endpoint or c.test_path or c.header_name or c.headers or c.bucket or c.region or (kind == "redis" and c.database) \
                or (kind != "mongodb" and c.srv):
            raise UdcpError("VAL.INVALID_INPUT", "database connections take host, port, database and sslmode only")
        sslmode = c.sslmode or d.get("sslmode") or "verify-full"
        if kind != "postgres" and sslmode not in dbprobe.TLS_ONLY_SSLMODES:
            raise UdcpError("VAL.INVALID_INPUT", "MySQL supports sslmode verify-full or disable" if mysql
                            else "this service supports sslmode verify-full or disable")
        srv = bool(c.srv if c.srv is not None else d.get("srv"))
        if srv and (c.port or c.host.count(".") < 2):  # the SRV spec needs a name with a parent domain
            raise UdcpError("VAL.INVALID_INPUT", "an SRV address takes a cluster host name and no port")
        if d.get("port") == 0 and not c.port and not srv:  # services such as Aiven give every database its own port
            raise UdcpError("VAL.INVALID_INPUT", "port is required for this service")
        port = c.port or d.get("port") or DB_PORTS[kind]
        out = {"host": c.host.lower(), "port": port, "sslmode": sslmode}
        if kind == "mongodb":  # database is the authentication database here
            out |= {"database": c.database or "admin", "srv": srv}
        elif kind == "sqlserver":
            out["database"] = c.database or "master"
        elif kind != "redis":
            out["database"] = c.database or "default"  # only ClickHouse can get here without one
        if c.ca_pem and kind == "clickhouse":  # HTTPS through the shared egress client trusts the system roots only
            raise UdcpError("VAL.INVALID_INPUT", "ClickHouse connections use the system CA list")
        if c.ca_pem:
            pem = c.ca_pem.strip()
            try:
                if not pem.startswith("-----BEGIN CERTIFICATE-----"):
                    raise ValueError
                ssl.create_default_context(cadata=pem)
            except (ValueError, ssl.SSLError):
                raise UdcpError("VAL.INVALID_INPUT", "ca_pem must be PEM certificate(s)") from None
            if sslmode == "disable":
                raise UdcpError("VAL.INVALID_INPUT", "a CA certificate needs an encrypted connection")
            out["ca_pem"] = pem
        if c.ssh:
            out["ssh"] = {"host": c.ssh.host.lower(), "port": c.ssh.port, "user": c.ssh.user}
        return out
    if preset.get("endpoint_only"):  # GraphQL, Elasticsearch, MCP: the address only; the test is fixed by the preset
        u = urlsplit(c.endpoint or "")
        if u.scheme not in ("https", "http") or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise UdcpError("VAL.INVALID_INPUT", "endpoint must be an http(s) URL without credentials or query")
        if c.model_dump(exclude_defaults=True).keys() - {"endpoint"}:
            raise UdcpError("VAL.INVALID_INPUT", "this connection takes its address only")
        if preset.get("kind") == "webhook_out":  # nobody watches a delivery: refuse an address it may never call now
            try:
                egress.resolve(c.endpoint)
            except egress.Blocked:
                raise UdcpError("NET.EGRESS_BLOCKED", "destination not allowed") from None
            except OSError:  # DNS may be down just now; the test and every send check again
                pass
        return out | {"endpoint": c.endpoint.rstrip("/")}
    if preset["endpoint"] is None:  # custom_rest: user supplies endpoint and test path
        if not c.endpoint or not c.test_path:
            raise UdcpError("VAL.INVALID_INPUT", "endpoint and test_path are required")
        u = urlsplit(c.endpoint)
        if u.scheme not in ("https", "http") or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise UdcpError("VAL.INVALID_INPUT", "endpoint must be an http(s) URL without credentials or query")
        out |= {"endpoint": c.endpoint.rstrip("/"), "test_path": c.test_path}
        if auth_type == "oauth2":
            t = urlsplit(c.token_url or "")
            # plain http is refused by the egress guard except for allowlisted local test servers, as for endpoints
            if t.scheme not in ("https", "http") or not t.hostname or t.username or t.password or t.fragment:
                raise UdcpError("VAL.INVALID_INPUT", "oauth2 needs an http(s) token_url without credentials")
            out |= {"token_url": c.token_url, "scope": (c.scope or "").strip()}
        elif c.token_url or c.scope:
            raise UdcpError("VAL.INVALID_INPUT", "token_url is for oauth2 only")
        if auth_type == "api_key":
            out["header_name"] = c.header_name or "X-API-Key"
            if out["header_name"].lower() in FORBIDDEN:
                raise UdcpError("VAL.INVALID_INPUT", "header_name is a transport header")
        for h in c.headers:
            if h.lower() in FORBIDDEN:
                raise UdcpError("VAL.INVALID_INPUT", f"header {h} cannot be set")
            if any(w in h.lower() for w in SENSITIVE):  # S7: credentials belong in the Vault, not in config
                raise UdcpError("VAL.INVALID_INPUT", f"header {h} looks like a credential; use the secret field")
        out["headers"] = c.headers
    elif c.model_dump(exclude_defaults=True):
        raise UdcpError("VAL.INVALID_INPUT", "preset connections have fixed settings")
    return out


def _row(s: Session, cid: uuid.UUID, lock: bool = False):
    row = s.execute(text("select * from platform.connections where id = :id" + (" for update" if lock else "")),
                    {"id": cid}).mappings().one_or_none()
    if row is None:
        raise UdcpError("VAL.NOT_FOUND", "connection not found")
    return row


def _store_secret(s: Session, ctx: TenantCtx, conn, secret: dict, expires_at: datetime | None = None) -> int:
    """Caller holds the connection row lock (FOR UPDATE), so concurrent rotations serialize (review M5)."""
    version = s.execute(text("select coalesce(max(version), 0) + 1 from platform.secret_versions "
                             "where connection_id = :c"), {"c": conn["id"]}).scalar_one()
    sealed = vault.seal(secret, vault.aad(ctx.tenant_id, conn["id"], version))
    s.execute(text("update platform.secret_versions set status = 'superseded' "
                   "where connection_id = :c and status = 'current'"), {"c": conn["id"]})
    s.execute(text("""insert into platform.secret_versions (tenant_id, connection_id, version, status, environment,
        kek_id, wrapped_dek, ciphertext, hint, created_by, expires_at)
        values (:t, :c, :v, 'current', :env, :k, :w, :ct, :h, :by, :e)"""),
        {"t": ctx.tenant_id, "c": conn["id"], "v": version, "env": APP_ENV, "k": sealed.kek_id,
         "w": sealed.wrapped_dek, "ct": sealed.ciphertext, "h": vault.hint(secret), "by": ctx.principal.sub,
         "e": expires_at})
    return version


def _current_ssh_key(s: Session, ctx: TenantCtx, conn) -> str | None:
    v = s.execute(text("select version, kek_id, wrapped_dek, ciphertext from platform.secret_versions "
                       "where connection_id = :c and status = 'current' and ciphertext is not null"),
                  {"c": conn["id"]}).one_or_none()
    if v is None or not conn["config"]["ssh"].get("public_key"):
        return None
    old = vault.unseal(vault.Sealed(v.kek_id, bytes(v.wrapped_dek), bytes(v.ciphertext)),
                       vault.aad(ctx.tenant_id, conn["id"], v.version))
    return old.get("ssh_key")


def _shred(s: Session, cid) -> int:
    """Crypto-shred: drop ciphertext and wrapped DEKs of every version. Rows stay as an audit trail."""
    return s.execute(text("select platform.shred_secrets(:c)"), {"c": cid}).scalar_one()  # SECURITY DEFINER (0006)


def _move(s: Session, ctx: TenantCtx, conn, to: str, reason: str, trace: str) -> None:
    transition(s, "connection", conn["id"], to, expected_version=conn["row_version"], actor_type="user",
               actor_id=ctx.principal.sub, reason_code=reason, trace_id=trace)


def _out(r) -> dict:
    return {k: r[k] for k in ("id", "preset", "name", "auth_type", "config", "state", "last_test", "created_at",
                              "updated_at")} | {"secret_hint": r.get("hint"), "secret_version": r.get("version"),
                                "secret_expires_at": r.get("expires_at")}


LIST = """select c.*, v.hint, v.version, v.expires_at from platform.connections c
          left join platform.secret_versions v on v.connection_id = c.id and v.status = 'current'"""


@router.get("/connection-presets")
def presets(_: Principal = Depends(principal)):
    return [public(k, p) for k, p in PRESETS.items()]


@router.get("/connections")
def list_connections(ctx: TenantCtx = Depends(tenant)):
    with tenant_session(ctx.tenant_id) as s:
        return [_out(r) for r in s.execute(text(LIST + " order by c.created_at desc")).mappings()]


@router.post("/connections", status_code=201)
def create(body: ConnectionIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, EDITORS)
    preset = PRESETS.get(body.preset)
    if preset is None:
        raise UdcpError("VAL.INVALID_INPUT", "unknown preset")
    auth_type = body.auth_type or preset["auth"][0]
    if auth_type not in preset["auth"]:
        raise UdcpError("VAL.INVALID_INPUT", "auth type not supported by this preset")
    config = _config(preset, auth_type, body.config)
    secret = _secret_dict(auth_type, body.secret) if body.secret else None
    _check_hook_secret(preset, secret)
    if secret and config.get("ssh"):
        secret["ssh_key"], config["ssh"]["public_key"] = sshtunnel.keypair()
    expires_at = _expiry(body.secret) if body.secret else None
    trace = request.state.trace_id
    with tenant_session(ctx.tenant_id) as s:
        cid = s.execute(text("""insert into platform.connections (tenant_id, preset, name, auth_type, config, created_by)
            values (:t, :p, :n, :a, cast(:c as jsonb), :by) returning id"""),
            {"t": ctx.tenant_id, "p": body.preset, "n": body.name, "a": auth_type, "c": json.dumps(config),
             "by": ctx.principal.sub}).scalar_one()
        conn = _row(s, cid, lock=True)
        version = _store_secret(s, ctx, conn, secret, expires_at) if secret else None
        if secret or auth_type == "none":
            _move(s, ctx, conn, "CONFIGURED", "secret.stored" if secret else "no_auth", trace)
        record(s, ctx.tenant_id, ctx.principal.sub, "connection.created", "connection", str(cid),
               {"preset": body.preset, "name": body.name, "secret_version": version}, trace)
        return _out(s.execute(text(LIST + " where c.id = :id"), {"id": cid}).mappings().one())


@router.patch("/connections/{cid}")
def update(cid: uuid.UUID, body: ConnectionPatch, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, EDITORS)
    trace = request.state.trace_id
    with tenant_session(ctx.tenant_id) as s:
        conn = _row(s, cid, lock=True)
        changes: dict = {}
        if body.name is not None and body.name != conn["name"]:
            changes["name"] = body.name
        rebound = False
        if body.config is not None:
            new = _config(PRESETS[conn["preset"]], conn["auth_type"], body.config)
            old_ssh = conn["config"].get("ssh") or {}
            if new.get("ssh") and all(new["ssh"][k] == old_ssh.get(k) for k in ("host", "port", "user")):
                new["ssh"] = old_ssh  # same bastion: keep its pinned host key and our public key
            if new != conn["config"]:
                changes["config"] = new
                rebound = any(new.get(k) != conn["config"].get(k) for k in SECRET_BOUND)
                if PRESETS[conn["preset"]].get("kind") == "s3" and not new.get("endpoint"):  # on AWS, bucket and region pick the host
                    rebound |= any(new.get(k) != conn["config"].get(k) for k in ("bucket", "region"))
        if not changes:
            return _out(s.execute(text(LIST + " where c.id = :id"), {"id": cid}).mappings().one())
        s.execute(text("update platform.connections set name = coalesce(:n, name), "
                       "config = coalesce(cast(:c as jsonb), config), updated_at = now(), "
                       # a new destination makes the cached catalog someone else's list
                       "catalog = case when cast(:c as jsonb) is null then catalog end, "
                       "catalog_at = case when cast(:c as jsonb) is null then catalog_at end where id = :id"),
                  {"n": changes.get("name"), "c": json.dumps(changes["config"]) if "config" in changes else None,
                   "id": cid})
        if rebound:  # S1: the stored key would now go to a different destination; destroy it
            _shred(s, cid)
            if changes["config"].get("ssh", {}).pop("public_key", None):  # its private half was just destroyed
                s.execute(text("update platform.connections set config = cast(:c as jsonb) where id = :id"),
                          {"c": json.dumps(changes["config"]), "id": cid})
            # without a key there is nothing to enter again: it only has to be tested again
            _move(s, ctx, conn, "CONFIGURED" if conn["auth_type"] == "none" else "NOT_CONFIGURED", "destination.changed", trace)
        record(s, ctx.tenant_id, ctx.principal.sub, "connection.updated", "connection", str(cid),
               {"fields": sorted(changes), "secret_destroyed": rebound}, trace)
        return _out(s.execute(text(LIST + " where c.id = :id"), {"id": cid}).mappings().one())


@router.put("/connections/{cid}/secret")
def put_secret(cid: uuid.UUID, body: SecretPut, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, EDITORS)
    trace = request.state.trace_id
    with tenant_session(ctx.tenant_id) as s:
        conn = _row(s, cid, lock=True)
        secret = _secret_dict(conn["auth_type"], body.secret)
        _check_hook_secret(PRESETS[conn["preset"]], secret)
        if conn["config"].get("ssh"):  # a password rotation keeps the key the customer already authorized
            secret["ssh_key"] = _current_ssh_key(s, ctx, conn)
            if not secret["ssh_key"]:
                secret["ssh_key"], public = sshtunnel.keypair()
                s.execute(text("update platform.connections set config = jsonb_set(config, '{ssh,public_key}', "
                               "to_jsonb(cast(:k as text))) where id = :id"), {"k": public, "id": cid})
        version = _store_secret(s, ctx, conn, secret, _expiry(body.secret))
        _move(s, ctx, conn, "CONFIGURED", "secret.rotated", trace)
        record(s, ctx.tenant_id, ctx.principal.sub, "secret.rotated", "connection", str(cid), {"version": version}, trace)
        return _out(s.execute(text(LIST + " where c.id = :id"), {"id": cid}).mappings().one())


@router.delete("/connections/{cid}", status_code=204)
def delete(cid: uuid.UUID, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, EDITORS)
    with tenant_session(ctx.tenant_id) as s:
        conn = _row(s, cid, lock=True)
        used = s.execute(text("select count(*) from platform.datasets where connection_id = :c"), {"c": cid}).scalar_one()
        if used:  # the key stays: a dataset's refresh would otherwise fail on every schedule
            raise UdcpError("CONFLICT.IN_USE", f"{used} datasets use this connection")
        shredded = s.execute(text("select platform.delete_connection(:c)"), {"c": cid}).scalar_one()
        record(s, ctx.tenant_id, ctx.principal.sub, "connection.deleted", "connection", str(cid),
               {"name": conn["name"], "secrets_destroyed": shredded}, request.state.trace_id)


# ---- connection test -------------------------------------------------------------------------------------------

# Each test makes an outbound call chosen by the tenant, so tests are capped per workspace (abuse, port-scan oracle).
TEST_LIMIT, TEST_WINDOW = 10, 60  # per workspace across all API processes (udcp.ratelimit, Valkey)


def _take_test_slot(tenant_id, sub: str | None = None) -> None:
    if not ratelimit.take(tenant_id, "test", TEST_LIMIT, TEST_WINDOW):
        raise UdcpError("RATE.TEST_LIMITED", f"{TEST_LIMIT} tests per {TEST_WINDOW}s per workspace")
    # per person too: more workspaces must not mean more outbound tests (free egress, review M-3)
    if sub and not ratelimit.take(f"person:{sub}", "test", TEST_LIMIT, TEST_WINDOW):
        raise UdcpError("RATE.TEST_LIMITED", f"{TEST_LIMIT} tests per {TEST_WINDOW}s per person")

KST = timezone(timedelta(hours=9))


def fill_dates(path: str, now: datetime | None = None) -> str:
    """Date placeholders in a path, filled at each request so tests and scheduled refreshes keep moving (Korean
    open APIs reject old base dates): {today} {yesterday} {today-N} as YYYYMMDD, {today_iso} {yesterday_iso} as
    YYYY-MM-DD, {this_month} {last_month} as YYYYMM, {hour_ago_date}+{hour_ago} for the last full hour (date, HH00). Korean time."""
    now = (now or datetime.now(timezone.utc)).astimezone(KST)
    h = now - timedelta(hours=1)
    path = re.sub(r"\{today-(\d{1,3})\}", lambda m: (now - timedelta(days=int(m.group(1)))).strftime("%Y%m%d"), path)
    for k, v in (("{today}", now.strftime("%Y%m%d")), ("{yesterday}", (now - timedelta(days=1)).strftime("%Y%m%d")),
                 ("{today_iso}", now.strftime("%Y-%m-%d")), ("{yesterday_iso}", (now - timedelta(days=1)).strftime("%Y-%m-%d")),
                 ("{this_month}", now.strftime("%Y%m")), ("{last_month}", (now.replace(day=1) - timedelta(days=1)).strftime("%Y%m")),
                 ("{hour_ago_date}", h.strftime("%Y%m%d")), ("{hour_ago}", h.strftime("%H00"))):
        path = path.replace(k, v)
    return path


def _request(conn, secret: dict | None, path: str | None = None) -> tuple[str, dict[str, str]]:
    """URL and headers for a GET on an HTTP connection: the test path, or `path` (dataset ingest)."""
    p = PRESETS[conn["preset"]]
    cfg = conn["config"]
    url = (p["endpoint"] or cfg["endpoint"]) + fill_dates(
        path or (p["test_path"] if p["test_path"] is not None else cfg["test_path"]))
    headers = {"Accept": "application/json", "User-Agent": "UDCP-connection-test/1"} | p.get("headers", {}) \
        | cfg.get("headers", {})
    a = conn["auth_type"]
    if a == "api_key" and (p.get("key_query") or p.get("key_in_path")):
        v = plain_key(secret["value"])
        if p.get("key_pattern") and not re.fullmatch(p["key_pattern"], v):
            raise UdcpError("AUTH.KEY_FORMAT", "the key cannot be one this source issues")  # not sent
        if p.get("key_in_path"):  # e.g. ECOS, Seoul: /api/{key}/json/...; only these presets fill the placeholder
            url = url.replace("{key}", quote(v, safe=""))
        else:
            url += ("&" if urlsplit(url).query else "?") + urlencode({p["key_query"]: v})
    elif a == "api_key":
        headers[p.get("key_header") or cfg["header_name"]] = p.get("key_prefix", "") + secret["value"]
    elif a == "bearer":
        headers["Authorization"] = "Bearer " + secret["value"]
    elif a == "basic" and p.get("pair_query"):  # e.g. KAMIS: the ID and the key as two query parameters
        url += ("&" if urlsplit(url).query else "?") + urlencode(dict(zip(p["pair_query"], (secret["username"], secret["password"]))))
    elif a == "basic" and p.get("pair_headers"):  # e.g. Naver: the ID and the secret in two headers of their own
        headers[p["pair_headers"][0]], headers[p["pair_headers"][1]] = secret["username"], secret["password"]
    elif a == "basic":
        headers["Authorization"] = "Basic " + base64.b64encode(
            f"{secret['username']}:{secret['password']}".encode()).decode()
    elif a == "oauth2":
        headers["Authorization"] = "Bearer " + oauth_token(cfg, secret)
    return url, headers


def post_event(conn, secret: dict, event: dict) -> egress.Reply:
    """One signed delivery to a webhook_out connection. X-Hub-Signature-256 signs the body (GitHub's format, as inbound
    hooks); X-Nexus-Signature-256 signs "<X-Nexus-Timestamp>.<body>", so a receiver can refuse an old, replayed delivery."""
    import hashlib
    body = json.dumps(event, ensure_ascii=False, default=str).encode()
    ts = str(int(time.time()))
    sig, timed = ("sha256=" + hmac.new(secret["value"].encode(), x, hashlib.sha256).hexdigest() for x in (body, f"{ts}.".encode() + body))
    return egress.get(conn["config"]["endpoint"], {"Content-Type": "application/json", "User-Agent": "UDCP-webhook/1",
                                                   "X-Hub-Signature-256": sig, "X-Nexus-Timestamp": ts,
                                                   "X-Nexus-Signature-256": timed, "X-Nexus-Event": event["event"]},
                      max_body=4096, method="POST", content=body)


_TOKENS: dict[bytes, tuple[str, float]] = {}  # access tokens by (token url, client, secret) hash, until 60 s before expiry


def oauth_token(cfg: dict, secret: dict) -> str:
    """OAuth 2.0 client credentials (RFC 6749 §4.4): the client id and secret go to the token endpoint through the
    egress guard (HTTP Basic, form body); the access token is kept in memory only, never stored or logged."""
    import hashlib
    k = hashlib.sha256(json.dumps([cfg["token_url"], cfg.get("scope"), secret["client_id"], secret["client_secret"]]).encode()).digest()
    if (hit := _TOKENS.get(k)) and hit[1] > time.time():
        return hit[0]
    form = {"grant_type": "client_credentials"} | ({"scope": cfg["scope"]} if cfg.get("scope") else {})
    basic = base64.b64encode(f"{quote(secret['client_id'], safe='')}:{quote(secret['client_secret'], safe='')}".encode()).decode()
    try:
        r = egress.get(cfg["token_url"], {"Authorization": "Basic " + basic, "Accept": "application/json",
                                          "Content-Type": "application/x-www-form-urlencoded"},
                       max_body=65536, method="POST", content=urlencode(form).encode())
    except egress.Blocked:
        raise UdcpError("NET.EGRESS_BLOCKED", "token_url") from None
    if r.status in (400, 401, 403):
        raise UdcpError("AUTH.INVALID_CREDENTIALS", f"token endpoint {r.status}")
    try:
        d = json.loads(r.body)
        token, ttl = str(d["access_token"]), int(d.get("expires_in") or 3600)
    except (ValueError, KeyError, TypeError):
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", f"token endpoint {r.status}") from None
    if len(_TOKENS) > 1000:
        _TOKENS.clear()
    _TOKENS[k] = (token, time.time() + max(ttl - 60, 30))
    return token


def plain_key(v: str) -> str:
    """The key as issued: data.go.kr hands out the same key plain and URL-encoded, and a copied one may be encoded twice."""
    for _ in range(2):
        v = unquote(v) if re.search("%[0-9A-Fa-f]{2}", v) else v
    return v.strip()


_STATE_CODE = {"AUTH_FAILED": "AUTH.INVALID_CREDENTIALS", "PERMISSION_DENIED": "PERM.DENIED",
               "RATE_LIMITED": "RATE.LIMITED"}


def classify(preset: dict, status: int | None, body: bytes, exc: Exception | None) -> tuple[str, str | None]:
    """(connection state, error code). The 7 test outcomes: CONNECTED, AUTH_FAILED, PERMISSION_DENIED,
    RATE_LIMITED, TIMEOUT, CONNECTION_FAILED (+ DEGRADED, set by monitoring, never by a single test)."""
    if exc is not None:
        return egress.classify_exc(exc)
    # gateways name the reason in the body, with 200 or with 401/403/429 (data.go.kr: XML or JSON; older services write
    # the names with spaces). It says more than the status does.
    head = body[:4096]
    for marker, state, *code in preset.get("error_markers", ()):
        if marker in head or marker in head.replace(b" ", b"_"):
            return state, code[0] if code else _STATE_CODE.get(state, "NET.UNEXPECTED_RESPONSE")
    if status == 401:
        return "AUTH_FAILED", "AUTH.INVALID_CREDENTIALS"
    if status == 403:
        return "PERMISSION_DENIED", "PERM.DENIED"
    if status == 429:
        return "RATE_LIMITED", "RATE.LIMITED"
    if status is not None and 200 <= status < 300:
        if field := preset.get("ok_field"):
            try:
                data = json.loads(body)
            except ValueError:  # MCP Streamable HTTP may answer as an event stream: the first data line is the reply
                line = next((x[5:] for x in body.splitlines() if x.startswith(b"data:")), b"")
                try:
                    data = json.loads(line)
                except ValueError:
                    return "CONNECTION_FAILED", "NET.UNEXPECTED_RESPONSE"
            if not isinstance(data, dict):
                return "CONNECTION_FAILED", "NET.UNEXPECTED_RESPONSE"
            if not data.get(field):
                state = SLACK_ERRORS.get(str(data.get("error")), "CONNECTION_FAILED")
                return state, _STATE_CODE.get(state, "NET.UNEXPECTED_RESPONSE")
        return "CONNECTED", None
    return "CONNECTION_FAILED", "NET.UNEXPECTED_RESPONSE"  # 3xx (redirects are not followed), other 4xx, 5xx


def unsealed(ctx: TenantCtx, cid: uuid.UUID, trace: str | None):
    """(connection row, secret or None, secret version) for one outbound call. An expired key is destroyed here."""
    expired = False
    with tenant_session(ctx.tenant_id) as s:
        # FOR UPDATE: an expired key is shredded here, and two concurrent tests upgrading a share lock would deadlock
        conn = s.execute(text("select * from platform.connections where id = :id for update"), {"id": cid}) \
            .mappings().one_or_none()
        if conn is None:
            raise UdcpError("VAL.NOT_FOUND", "connection not found")
        if conn["state"] in ("NOT_CONFIGURED", "DISABLED"):
            raise UdcpError("VAL.SECRET_REQUIRED" if conn["state"] == "NOT_CONFIGURED" else "STATE.INVALID_TRANSITION",
                            f"connection is {conn['state']}")
        secret, tested_version = None, None
        if conn["auth_type"] != "none":
            v = s.execute(text("select version, kek_id, wrapped_dek, ciphertext, expires_at <= now() as expired "
                               "from platform.secret_versions where connection_id = :c and status = 'current'"),
                          {"c": cid}).one_or_none()
            if v is None:
                raise UdcpError("VAL.SECRET_REQUIRED", "no current secret")
            if v.expired:  # never use a key past its expiry; destroy it (04: NOT_CONFIGURED [secret.expired])
                _shred(s, cid)
                _move(s, ctx, conn, "NOT_CONFIGURED", "secret.expired", trace)
                record(s, ctx.tenant_id, ctx.principal.sub, "secret.expired", "connection", str(cid),
                       {"version": v.version}, trace)
                expired = True
            else:
                tested_version = v.version
                secret = vault.unseal(vault.Sealed(v.kek_id, bytes(v.wrapped_dek), bytes(v.ciphertext)),
                                      vault.aad(ctx.tenant_id, cid, v.version))
    if expired:  # raised after the commit above, so the state change and the shred stick
        raise UdcpError("AUTH.EXPIRED", "secret expired", connection_id=str(cid))
    return conn, secret, tested_version


def _key_is_known_good(ctx: TenantCtx, conn, secret: dict) -> bool:
    """This very key already opens another API of the same source here: this connection is CONNECTED (a new key resets
    that), or another connected one holds the same key. Opened like for any call, compared in memory in constant time;
    only yes or no leaves this function."""
    if conn["state"] == "CONNECTED":
        return True
    with tenant_session(ctx.tenant_id) as s:
        others = s.execute(text("select c.id, v.version, v.kek_id, v.wrapped_dek, v.ciphertext from platform.connections c "
                                "join platform.secret_versions v on v.connection_id = c.id and v.status = 'current' "
                                "where c.preset = :p and c.state = 'CONNECTED' and c.id <> :c "
                                "and (v.expires_at is null or v.expires_at > now()) limit 10"),
                           {"p": conn["preset"], "c": conn["id"]}).all()
    mine = plain_key(secret["value"]).encode()
    for o in others:
        try:
            theirs = vault.unseal(vault.Sealed(o.kek_id, bytes(o.wrapped_dek), bytes(o.ciphertext)), vault.aad(ctx.tenant_id, o.id, o.version))
        except Exception as e:  # noqa: BLE001 - another connection's broken secret says nothing about this one
            log.warning("sibling secret of %s cannot be opened: %s", o.id, type(e).__name__)
            continue
        if hmac.compare_digest(mine, plain_key(theirs["value"]).encode()):
            return True
    return False


@router.post("/connections/{cid}/test")
def test(cid: uuid.UUID, request: Request, ctx: TenantCtx = Depends(tenant),
         path: str | None = Query(default=None, max_length=300, pattern=r"^/[^\s#]*$")):
    """`path`: test with the very request the import will make (directory sources and web pages). One key can open one
    API of a portal and not the next (data.go.kr approves each), so the fixed test path would answer the wrong question."""
    require_role(ctx, EDITORS)
    _take_test_slot(ctx.tenant_id, ctx.principal.sub)
    conn, secret, tested_version = unsealed(ctx, cid, request.state.trace_id)
    # The outbound call runs outside any DB transaction so a slow provider never holds a lock.
    preset = PRESETS[conn["preset"]]
    started, status, body, exc = time.monotonic(), None, b"", None
    kind = preset.get("kind")
    if kind in ("postgres", "mysql", "redis", "mongodb", "sqlserver", "oracle"):
        probe, verdict = {"postgres": (dbprobe.probe, dbprobe.classify), "mysql": (dbprobe.probe_mysql, dbprobe.classify_mysql),
                          "redis": (dbprobe.probe_redis, dbprobe.classify_redis),
                          "mongodb": (mongoprobe.probe, mongoprobe.classify),
                          "sqlserver": (mssqlprobe.probe, mssqlprobe.classify),
                          "oracle": (oracleprobe.probe, oracleprobe.classify)}[kind]
        try:
            probe(conn["config"], secret)
        except Exception as e:  # classified below; message never returned (may contain hostnames/IPs)
            exc = e
        del secret
        state, code = verdict(exc)
    elif kind == "sample":  # built in: nothing to call
        state, code = "CONNECTED", None
    elif kind == "webhook":  # nothing to call: connected once a signed event has arrived
        del secret
        with tenant_session(ctx.tenant_id) as s:
            got = s.execute(text("select 1 from platform.webhook_events where connection_id = :c limit 1"), {"c": cid}).first()
        state, code = ("CONNECTED", None) if got else ("CONNECTION_FAILED", "NET.NO_EVENTS")
    elif kind == "webhook_out":  # a signed ping; the receiver answers 2xx
        try:
            reply = post_event(conn, secret, {"id": f"ping-{uuid.uuid4()}", "event": "ping",
                                              "at": datetime.now(timezone.utc).isoformat()})
            status = reply.status // 100 * 100  # the class only: what the receiver answers is not shown
        except Exception as e:  # classified below; message never returned (may contain hostnames/IPs)
            exc = e
        del secret
        state, code = classify(preset, status, b"", exc)
        if state == "CONNECTED" and not 200 <= status < 300:
            state, code = "CONNECTION_FAILED", "NET.UNEXPECTED_RESPONSE"
    elif kind in ("s3", "clickhouse"):
        try:
            reply = (s3probe.probe if kind == "s3" else dbprobe.probe_clickhouse)(conn["config"], secret)
            status, body = reply.status, reply.body
        except Exception as e:  # classified below; message never returned (may contain hostnames/IPs)
            exc = e
        del secret
        if isinstance(exc, dbprobe.BadCredential):
            state, code = "CONNECTION_FAILED", "VAL.INVALID_CONFIG"
        elif exc:
            state, code = classify(preset, None, b"", exc)
        elif kind == "s3":
            state, code = s3probe.classify(status, body)
        else:
            state, code = dbprobe.classify_clickhouse(status, body, reply.headers)
    else:
        headers, token_err, reason = {}, None, None
        try:
            own = path if conn["preset"] in SOURCES or conn["preset"] == "web_page" else None
            if own and preset.get("key_in_path") and "{key}" not in own:
                own = None  # would go out without its key: the fixed path still tells whether the key works
            url, headers = _request(conn, secret, own)  # oauth2: fetches the access token first
            reply = egress.get(url, headers, method=preset.get("method", "GET"), content=preset.get("body"))
            status, body = reply.status, reply.body
            if classify(preset, status, body, None)[1] == "AUTH.KEY_OR_APPROVAL":  # the source cannot tell; often we can
                if _key_is_known_good(ctx, conn, secret):
                    reason = "PERM.NOT_APPROVED"
                elif len(plain_key(secret["value"])) % 4:  # both kinds of key it issues are whole base64 or 64 hex digits
                    reason = "AUTH.KEY_FORMAT"
        except UdcpError as e:  # the oauth2 token endpoint refused or failed, or the key cannot be right
            token_err = e
        except Exception as e:  # classified below; message never returned (may contain hostnames/IPs)
            exc = e
        finally:
            headers.clear()
            del secret
        if token_err:
            state, code = ("AUTH_FAILED" if token_err.code in ("AUTH.INVALID_CREDENTIALS", "AUTH.KEY_FORMAT") else "CONNECTION_FAILED"), token_err.code
        else:
            state, code = classify(preset, status, body, exc)
            if reason:
                state, code = "AUTH_FAILED" if reason == "AUTH.KEY_FORMAT" else state, reason
    result = {"result": state, "error_code": code, "http_status": status,
              "latency_ms": round((time.monotonic() - started) * 1000), "at": datetime.now(timezone.utc).isoformat()}
    if isinstance(exc, sshtunnel.HostKeyUnknown):  # public, and what the operator compares on the bastion
        result["ssh_fingerprint"], result["ssh_seen_on"] = exc.fingerprint, _bastion(conn["config"])
    with tenant_session(ctx.tenant_id) as s:
        now = _row(s, cid, lock=True)
        current = s.execute(text("select version from platform.secret_versions where connection_id = :c "
                                 "and status = 'current'"), {"c": cid}).scalar_one_or_none()
        if current != tested_version or now["config"] != conn["config"] or now["auth_type"] != conn["auth_type"]:
            # The key or destination changed while we were testing: this result is about the old one.
            return result | {"superseded": True}
        if code == "PERM.NOT_APPROVED" and now["state"] == "CONNECTED":
            return result  # one API's approval is missing; the key and the datasets that use it are fine
        _move(s, ctx, now, state, code or "test.ok", request.state.trace_id)
        s.execute(text("update platform.connections set last_test = cast(:r as jsonb) where id = :id"),
                  {"r": json.dumps(result), "id": cid})
    return result


class HostKeyIn(BaseModel):
    fingerprint: str = Field(max_length=60, pattern=r"^SHA256:[A-Za-z0-9+/]{43}$")
    replace: bool = False  # say outright that a pinned key is being replaced (possible interception)


def _bastion(config: dict) -> str:
    s = config["ssh"]
    return f"{s['user']}@{s['host']}:{s['port']}"


@router.put("/connections/{cid}/ssh-host-key")
def pin_host_key(cid: uuid.UUID, body: HostKeyIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    """Trust the bastion key the last test saw, after a person compared its fingerprint (ADR-0012 §1)."""
    require_role(ctx, EDITORS)
    with tenant_session(ctx.tenant_id) as s:
        conn = _row(s, cid, lock=True)
        if not conn["config"].get("ssh"):
            raise UdcpError("VAL.INVALID_INPUT", "this connection has no SSH tunnel")
        last = conn["last_test"] or {}
        # only a key we actually saw, on this very bastion (not one seen before the address changed)
        if last.get("ssh_fingerprint") != body.fingerprint or last.get("ssh_seen_on") != _bastion(conn["config"]):
            raise UdcpError("VAL.INVALID_INPUT", "fingerprint does not match the last test of this bastion")
        old = conn["config"]["ssh"].get("host_key")
        if old and not body.replace:
            raise UdcpError("VAL.INVALID_INPUT", "a host key is already pinned; replacing it must be explicit")
        if old:  # the key changed under a pinned bastion: owners and admins decide, not every editor
            require_role(ctx, MANAGERS)
        s.execute(text("update platform.connections set config = jsonb_set(config, '{ssh,host_key}', "
                       "to_jsonb(cast(:k as text))), updated_at = now() where id = :id"), {"k": body.fingerprint, "id": cid})
        record(s, ctx.tenant_id, ctx.principal.sub,
               "connection.ssh_host_key_replaced" if old else "connection.ssh_host_key_pinned", "connection", str(cid),
               {"fingerprint": body.fingerprint, "replaced": old}, request.state.trace_id)
        return _out(s.execute(text(LIST + " where c.id = :id"), {"id": cid}).mappings().one())
