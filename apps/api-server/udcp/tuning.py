"""Data optimization and security tuning on a connected source (docs/architecture/12 §tuning). PostgreSQL only for now.

scan:  a read-only look (catalog login + pg_stat/pg_roles/ACLs) -> recommendations, each with an id = hash of its SQL.
       Each carries its SQL and rollback as advice; the one-click apply endpoint was removed (P1): a statement runs
       only through /connections/{id}/sql, where a manager approves the exact text (typed confirmation, audited).
"""
import hashlib
import json
import re
import uuid
from typing import Literal

import psycopg
from fastapi import APIRouter, Depends, Request
from psycopg import sql
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text

from . import browse, dbprobe
from .audit import MANAGERS, record, require_role
from .auth import TenantCtx, tenant
from .connections import EDITORS, _take_test_slot, unsealed
from .db import tenant_session
from .errors import UdcpError
from .presets import PRESETS
from .redact import redact

router = APIRouter(prefix="/api/v1")
MAX_RECS = 200
T = sql.Identifier
STAMP = re.compile(r"(updated|modified|changed|created)(_at|_on|_time|_date)?$|timestamp|^ts$", re.I)


def _rec(c, category: str, severity: str, title: str, detail: str, target: str,
         stmt=None, rollback=None, risk: str = "") -> dict:
    q = stmt.as_string(c) if stmt is not None else None
    return {"id": hashlib.sha256(f"{category}|{target}|{title}|{q}".encode()).hexdigest()[:16], "category": category,
            "severity": severity, "title": title, "detail": detail, "target": target, "sql": q,
            "rollback": rollback.as_string(c) if rollback is not None else None, "applicable": q is not None, "risk": risk}


def _table_advice(it: dict, target: str) -> list[dict]:
    """Engine-neutral advice from the catalog alone (key, change time, size, personal data)."""
    out = []
    if not it.get("pk"):
        out.append(_rec(None, "advance", "medium", "기본키 없음",
            "행을 하나로 특정할 수 없어 복제·수정·중복 제거가 어려워요. 고유한 열에 기본키를 정해 주세요.", target))
    if (it.get("rows") or 0) >= 1000 and not any(STAMP.search(col["name"]) for col in it["columns"]):
        out.append(_rec(None, "advance", "low", "변경 시각 열 없음",
            "어느 행이 언제 바뀌었는지 알 수 없어요. updated_at 열을 두면 바뀐 행만 찾아 확인하기 쉬워져요. (지금 Nexus는 새로 고칠 때마다 전체를 다시 가져와요.)", target))
    if (it.get("rows") or 0) >= 10_000_000:
        out.append(_rec(None, "advance", "medium", "큰 표 파티셔닝 검토",
            f"행이 약 {it['rows']:,}개예요. 날짜 기준 파티션으로 나누면 오래된 데이터 정리와 기간 조회가 빨라져요.", target))
    pii = [col["name"] for col in it["columns"] if browse.pii_column(col["name"], it["name"])]
    if pii:
        out.append(_rec(None, "security", "medium", "개인정보로 보이는 열",
            f"{', '.join(pii[:6])} 열은 암호화·마스킹하거나 읽기 권한을 따로 나누는 것을 권해요.", target))
    return out


BROAD = re.compile(r"^GRANT (ALL PRIVILEGES|.*\b(SUPER|GRANT OPTION|CREATE USER|FILE)\b.*) ON \*\.\*", re.I)


def scan_mysql(c, cfg: dict) -> list[dict]:
    """MySQL/MariaDB: advice only (no statements): keys, redundant and unused indexes, the login's reach, TLS."""
    groups, _ = browse._mysql(c)
    recs: list[dict] = []
    for g in groups:
        for it in g["items"]:
            if it["type"] != "table":
                continue
            target = f"{g['name']}.{it['name']}"
            recs += _table_advice(it, target)
            ixs = [tuple(ix) for ix in it.get("indexes", [])]
            for a in set(ixs):
                if any(b != a and b[:len(a)] == a for b in ixs) and a != tuple(it.get("pk") or ()):
                    recs.append(_rec(None, "optimize", "low", "겹치는 인덱스",
                        f"({', '.join(a)}) 인덱스는 같은 열로 시작하는 더 긴 인덱스가 대신할 수 있어요. 지우면 쓰기가 빨라져요.", target))
    with c.cursor() as cur:
        try:  # performance_schema may be off or not granted: then this advice is skipped
            cur.execute(f"""select object_schema, object_name, index_name from performance_schema.table_io_waits_summary_by_index_usage
                where index_name is not null and index_name <> 'PRIMARY' and count_star = 0
                  and object_schema not in {browse.MY_SKIP} limit 100""")
            for sch, tab, ix in cur.fetchall():
                recs.append(_rec(None, "optimize", "low", "쓰이지 않는 인덱스",
                    f"{ix} 인덱스는 서버가 켜진 뒤 한 번도 쓰이지 않았어요. 복제본에서 쓰는지 확인한 뒤 지우세요.", f"{sch}.{tab}"))
        except Exception:  # noqa: BLE001  (pymysql error classes; the message is not shown)
            pass
        cur.execute("show grants")
        broad = [g for (g,) in cur.fetchall() if BROAD.match(str(g))]
    if broad:
        recs.append(_rec(None, "security", "high", "연결 계정의 권한이 너무 넓어요",
            "이 연결은 모든 데이터베이스에 대한 관리자급 권한이 있는 계정을 써요. 필요한 데이터베이스만 읽는 계정을 따로 만들어 연결하는 것을 권해요.",
            "connection"))
    if cfg.get("sslmode") == "disable":
        recs.append(_rec(None, "security", "high", "암호화하지 않은 연결",
            "비밀번호와 데이터가 평문으로 오가요. 연결 설정에서 '인증서까지 확인'을 켜 주세요.", "connection"))
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(recs, key=lambda r: order[r["severity"]])[:MAX_RECS]


def _ix_name(table: str, cols: list[str]) -> str:
    base = "ix_" + "_".join([table, *cols]).lower()
    base = "".join(ch if ch.isascii() and (ch.isalnum() or ch == "_") else "_" for ch in base)
    return base[:50] + "_" + hashlib.sha256(base.encode()).hexdigest()[:8]  # <= 63 bytes, unique per target


def _qual(sch: str, tab: str):
    return sql.SQL("{}.{}").format(T(sch), T(tab))


def scan(c, cfg: dict) -> list[dict]:
    groups, _ = browse._postgres(c)
    recs: list[dict] = []
    for g in groups:
        for it in g["items"]:
            if it["type"] != "table":
                continue
            target, qual = f"{g['name']}.{it['name']}", _qual(g["name"], it["name"])
            for fk in it.get("fks", []):
                if not any(set(ix[:len(fk["cols"])]) == set(fk["cols"]) for ix in it.get("indexes", [])):
                    name = _ix_name(it["name"], fk["cols"])
                    recs.append(_rec(c, "tuning", "medium" if (it.get("rows") or 0) >= 1000 else "low",
                        "외래키 열에 인덱스 추가",
                        f"{', '.join(fk['cols'])} → {fk['ref']} 조인과, {fk['ref']}의 행을 지우거나 바꿀 때 이 표 전체를 훑어요.",
                        target,
                        sql.SQL("CREATE INDEX CONCURRENTLY IF NOT EXISTS {} ON {} ({})").format(
                            T(name), qual, sql.SQL(", ").join(map(T, fk["cols"]))),
                        sql.SQL("DROP INDEX CONCURRENTLY IF EXISTS {}").format(_qual(g["name"], name)),
                        "표를 잠그지 않고 만들어요. 쓰기가 많은 큰 표는 시간이 걸릴 수 있어요."))
            recs += _table_advice(it, target)
    for sch, tab, live, dead, mod, analyzed, seq, idx in c.execute("""select schemaname, relname, n_live_tup, n_dead_tup,
            n_mod_since_analyze, coalesce(last_analyze, last_autoanalyze) is not null, seq_scan, coalesce(idx_scan, 0)
            from pg_stat_user_tables where schemaname not like 'pg\\_%' limit 2000""").fetchall():
        target, qual = f"{sch}.{tab}", _qual(sch, tab)
        if dead > 10_000 and dead > 0.2 * max(live, 1):
            recs.append(_rec(c, "optimize", "high", "정리되지 않은 행이 많아요",
                f"지워진 행 {dead:,}개가 남아 디스크와 조회 시간을 차지해요. VACUUM으로 정리해요.", target,
                sql.SQL("VACUUM (ANALYZE) {}").format(qual), None, "잠그지 않고 실행돼요. 되돌릴 필요가 없어요."))
        elif live > 1000 and (not analyzed or mod > max(10_000, 0.2 * live)):
            recs.append(_rec(c, "optimize", "medium", "통계가 오래됐어요",
                "실행 계획이 실제 데이터와 맞지 않을 수 있어요. ANALYZE로 통계를 새로 고쳐요.", target,
                sql.SQL("ANALYZE {}").format(qual), None, "읽기만 해요. 되돌릴 필요가 없어요."))
        if live > 100_000 and seq > 1000 and seq > 10 * idx:
            recs.append(_rec(c, "tuning", "medium", "전체 스캔이 잦아요",
                f"전체 스캔 {seq:,}회, 인덱스 사용 {idx:,}회예요. 자주 쓰는 조회 조건 열에 인덱스를 검토해 주세요.", target))
    for sch, tab, ix, size in c.execute("""select s.schemaname, s.relname, s.indexrelname, pg_relation_size(s.indexrelid)
            from pg_stat_user_indexes s join pg_index i on i.indexrelid = s.indexrelid
            where s.idx_scan = 0 and not i.indisunique and not i.indisprimary and pg_relation_size(s.indexrelid) > 1048576
            and s.schemaname not like 'pg\\_%' order by 4 desc limit 100""").fetchall():
        recs.append(_rec(c, "optimize", "medium" if size > 100 * 1048576 else "low", "쓰이지 않는 인덱스",
            f"{ix} 인덱스({size / 1048576:,.0f}MB)는 통계가 초기화된 뒤 한 번도 쓰이지 않았어요. 쓰기를 느리게 하고 공간을 차지해요. "
            "복제본에서 쓰는지 확인한 뒤 지우세요.", f"{sch}.{tab}"))
    public_create = c.execute("""select exists(select 1 from pg_namespace n,
            aclexplode(coalesce(n.nspacl, acldefault('n', n.nspowner))) a
            where n.nspname = 'public' and a.grantee = 0 and a.privilege_type = 'CREATE')""").fetchone()[0]
    if public_create:
        recs.append(_rec(c, "security", "high", "누구나 public 스키마에 표를 만들 수 있어요",
            "모든 로그인이 public 스키마에 객체를 만들 수 있어 검색 경로를 노린 공격에 쓰일 수 있어요.", "public",
            sql.SQL("REVOKE CREATE ON SCHEMA public FROM PUBLIC"), sql.SQL("GRANT CREATE ON SCHEMA public TO PUBLIC"),
            "public 스키마에 직접 표를 만드는 앱 계정이 있다면 그 계정에 따로 권한을 줘야 해요."))
    for sch, tab in c.execute("""select n.nspname, c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace,
            aclexplode(c.relacl) a where a.grantee = 0 and a.privilege_type = 'SELECT' and c.relkind in ('r', 'p', 'v', 'm')
            and n.nspname not in ('pg_catalog', 'information_schema') and n.nspname not like 'pg\\_%' limit 200""").fetchall():
        qual = _qual(sch, tab)
        recs.append(_rec(c, "security", "high", "모든 계정이 읽을 수 있는 표",
            "PUBLIC에 SELECT 권한이 있어 어떤 로그인으로도 이 표를 읽을 수 있어요.", f"{sch}.{tab}",
            sql.SQL("REVOKE SELECT ON {} FROM PUBLIC").format(qual), sql.SQL("GRANT SELECT ON {} TO PUBLIC").format(qual),
            "이 표를 PUBLIC 권한으로 읽던 계정은 따로 권한을 받아야 해요."))
    sup, crole, bypass = c.execute("select rolsuper, rolcreaterole, rolbypassrls from pg_roles "
                                   "where rolname = current_user").fetchone()
    if sup or crole or bypass:
        recs.append(_rec(c, "security", "high", "연결 계정의 권한이 너무 넓어요",
            "이 연결은 " + ", ".join(n for n, on in (("슈퍼유저", sup), ("역할 생성", crole), ("RLS 우회", bypass)) if on)
            + " 권한이 있는 계정을 써요. 읽기 전용 계정을 따로 만들어 연결하는 것을 권해요.", "connection"))
    if cfg.get("sslmode") == "disable":
        recs.append(_rec(c, "security", "high", "암호화하지 않은 연결",
            "비밀번호와 데이터가 평문으로 오가요. 연결 설정에서 '인증서까지 확인'을 켜 주세요.", "connection"))
    # Index, VACUUM, ANALYZE and REVOKE need the object's owner (or a member of it): say so before the user clicks.
    owned = {f"{s}.{t}" for s, t in c.execute("""select n.nspname, c.relname from pg_class c
            join pg_namespace n on n.oid = c.relnamespace where c.relkind in ('r', 'p', 'v', 'm')
            and pg_has_role(current_user, c.relowner, 'USAGE')""").fetchall()}
    owned |= {s for (s,) in c.execute("select nspname from pg_namespace where pg_has_role(current_user, nspowner, 'USAGE')")}
    for r in recs:
        if r["applicable"] and r["target"] not in owned:
            r["applicable"], r["blocked"] = False, "OWNER_REQUIRED"
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(recs, key=lambda r: (order[r["severity"]], not r["applicable"]))[:MAX_RECS]


def _postgres_only(conn) -> None:
    if PRESETS[conn["preset"]].get("kind") != "postgres":
        raise UdcpError("VAL.INVALID_CONFIG", "tuning supports PostgreSQL connections only")


def _run(conn, secret, then, write=False):
    try:
        return dbprobe.probe(conn["config"], secret, then, write=write)
    except UdcpError:
        raise
    except Exception as e:  # message never returned (may carry hosts or names)
        _, code = dbprobe.classify(e)
        raise UdcpError(code or "DB.CONNECTION_FAILED", "tuning failed") from None


@router.post("/connections/{cid}/tuning/scan")
def tuning_scan(cid: uuid.UUID, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, EDITORS)
    _take_test_slot(ctx.tenant_id)
    conn, secret, _ = unsealed(ctx, cid, request.state.trace_id)
    try:
        if PRESETS[conn["preset"]].get("kind") == "mysql":
            try:
                recs = dbprobe.probe_mysql(conn["config"], secret, lambda c: scan_mysql(c, conn["config"]))
            except Exception as e:  # message never returned (may carry hosts or names)
                raise UdcpError(dbprobe.classify_mysql(e)[1] or "DB.CONNECTION_FAILED", "tuning failed") from None
        else:
            _postgres_only(conn)
            recs = _run(conn, secret, lambda c: scan(c, conn["config"]))
    finally:
        del secret
    return {"recommendations": recs, "truncated": len(recs) >= MAX_RECS}


def _error_code(e: Exception) -> str:
    if isinstance(e, (psycopg.errors.InsufficientPrivilege, psycopg.errors.ReadOnlySqlTransaction)):  # read-only login
        return "PERM.DENIED"
    if isinstance(e, (psycopg.errors.LockNotAvailable, psycopg.errors.QueryCanceled)):
        return "TIMEOUT.READ"
    return "DB.QUERY_ERROR"


# ---- statements written by the agent, run only after a manager approves the exact text --------------------------
_NOISE = re.compile(r"--[^\n]*|/\*[\s\S]*?\*/|'(?:[^']|'')*'|\$(\w*)\$[\s\S]*?\$\1\$")  # comments, literals, $$ bodies
_SAFE = re.compile(r"^\s*(select|insert|create\s+(table|index|view|schema|unique\s+index)|alter\s+table\s+\S+\s+add)\b", re.I)
_SCOPED = re.compile(r"^\s*(update|delete)\b[\s\S]*\bwhere\b", re.I)
SQL_ROWS = 100


def _bare(stmt: str) -> str:
    return _NOISE.sub(" ", stmt)


def mask_literals(stmt: str) -> str:
    """For the audit log: values typed into INSERT/UPDATE may be personal data; keep the statement's shape only."""
    return redact(re.sub(r"'(?:[^']|'')*'", "'…'", stmt))[:2000]


def dangerous(stmt: str) -> bool:
    """Drops, truncates and DELETE/UPDATE without WHERE: the console asks for an extra look before these."""
    # shortcut: advisory only (the typed confirmation is the gate); anything not known to be additive or scoped is flagged
    bare = _bare(stmt)
    return not (_SAFE.match(bare) or _SCOPED.match(bare)) or bool(re.search(r"\bor\s+replace\b", bare, re.I))


SQL_KINDS = ("postgres", "mysql")
MY_DENIED, MY_TIMEOUT = {1044, 1142, 1143, 1227, 1370}, {1205, 3024}  # access denied for db/table/column/routine; lock wait, max time


def _run_mysql(c, stmt: str, verb: str) -> dict:
    """pymysql leaves CLIENT_MULTI_STATEMENTS off, so the server refuses a second statement after ';' (1064)."""
    import pymysql
    try:
        with c.cursor() as cur:
            cur.execute(stmt)  # no args: pymysql does no %-formatting
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchmany(SQL_ROWS) if cols else []
        c.commit()
        return {"ok": True, "status": f"{verb} {cur.rowcount}", "rowcount": cur.rowcount, "columns": cols,
                "rows": [{n: browse._cell(v) for n, v in zip(cols, r)} for r in rows], "error_code": None}
    except pymysql.MySQLError as e:  # only the number's class goes back: the message may quote data
        n = e.args[0] if e.args and isinstance(e.args[0], int) else 0
        code = "PERM.DENIED" if n in MY_DENIED else "TIMEOUT.READ" if n in MY_TIMEOUT else \
            "VAL.INVALID_INPUT" if isinstance(e, (pymysql.ProgrammingError, pymysql.IntegrityError, pymysql.DataError)) else "DB.QUERY_ERROR"
        if code == "DB.QUERY_ERROR" and isinstance(e, pymysql.OperationalError) and n in (1054, 1064, 1146):
            code = "VAL.INVALID_INPUT"
        return {"ok": False, "error_code": code, "error_class": type(e).__name__}


class SqlIn(BaseModel):
    sql: str = Field(min_length=1, max_length=5000)

    @field_validator("sql")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = v.strip().rstrip(";").strip()
        if not _bare(v).strip():
            raise ValueError("empty statement")
        return v
    confirm: Literal["실행"]  # typed by the operator after reading the statement
    proposal_id: str = Field(pattern=r"^[0-9a-f]{32}$")  # the agent's proposal this text came from


def _claim_proposal(ctx: TenantCtx, cid: uuid.UUID, body: SqlIn) -> None:
    """Only a statement the agent proposed in the caller's own conversation (owner-only RLS) within a day, for this
    connection, with exactly this text, runs; and each proposal runs once (idempotency key, 409 on a second try)."""
    with tenant_session(ctx.tenant_id, ctx.principal.sub) as s:
        props = s.execute(text("""select p from platform.conversation_messages m, jsonb_array_elements(m.proposals) p
            where m.role = 'assistant' and m.created_at > now() - interval '1 day' and m.proposals @> cast(:q as jsonb)
              and p->>'id' = :id limit 1"""), {"q": json.dumps([{"id": body.proposal_id}]), "id": body.proposal_id}).scalar()
        inp = (props or {}).get("input") or {}
        if not props or props.get("type") != "sql" or inp.get("connection_id") != str(cid):
            raise UdcpError("VAL.NOT_FOUND", "proposal not found")
        if str(inp.get("sql", "")).strip().rstrip(";").strip() != body.sql:
            raise UdcpError("VAL.INVALID_INPUT", "statement differs from the proposal")
        done = s.execute(text("""insert into platform.idempotency_keys (tenant_id, scope, principal_id, key, request_hash, status)
            values (:t, 'sql.proposal', :p, :k, :h, 'COMPLETED') on conflict do nothing returning key"""),
            {"t": ctx.tenant_id, "p": ctx.principal.sub, "k": body.proposal_id,
             "h": hashlib.sha256(body.sql.encode()).hexdigest()}).scalar()
        if done is None:
            raise UdcpError("CONFLICT.DUPLICATE_RUN", "proposal already executed")


@router.post("/connections/{cid}/sql")
def execute_sql(cid: uuid.UUID, body: SqlIn, request: Request, ctx: TenantCtx = Depends(tenant)):
    """One statement with the connection's own credentials: the source's grants decide what is allowed (CRUD, DDL).
    prepare=True sends it with the extended protocol, so the server refuses a second statement hidden after ';'.
    No transaction wrapper: a single statement is atomic, and CREATE INDEX CONCURRENTLY / CREATE DATABASE need that."""
    require_role(ctx, MANAGERS)
    _take_test_slot(ctx.tenant_id)
    trace = request.state.trace_id
    conn, secret, _ = unsealed(ctx, cid, trace)
    mysql = PRESETS[conn["preset"]].get("kind") == "mysql"
    if not mysql:
        _postgres_only(conn)
    _claim_proposal(ctx, cid, body)
    verb = (_bare(body.sql).split(None, 1) or ["?"])[0].upper()[:20]
    detail = {"verb": verb, "danger": dangerous(body.sql), "sql": mask_literals(body.sql)}
    with tenant_session(ctx.tenant_id) as s:  # before it runs: a crash mid-statement still leaves the attempt
        record(s, ctx.tenant_id, ctx.principal.sub, "connection.sql_started", "connection", str(cid), detail, trace)

    def run(c):
        try:
            cur = c.cursor()
            cur.execute(body.sql, prepare=True)
            cols = [d.name for d in cur.description] if cur.description else []
            rows = cur.fetchmany(SQL_ROWS) if cols else []
            return {"ok": True, "status": cur.statusmessage, "rowcount": cur.rowcount, "columns": cols,
                    "rows": [{n: browse._cell(v) for n, v in zip(cols, r)} for r in rows], "error_code": None}
        except psycopg.Error as e:  # the server's message may quote data: only the code and class go back
            code = _error_code(e)
            if code == "DB.QUERY_ERROR" and e.sqlstate and e.sqlstate[:2] in ("42", "22", "23"):
                code = "VAL.INVALID_INPUT"  # syntax, missing/duplicate object, bad value, constraint
            return {"ok": False, "error_code": code, "error_class": type(e).__name__}
    try:
        if mysql:
            try:
                out = dbprobe.probe_mysql(conn["config"], secret, lambda c: _run_mysql(c, body.sql, verb))
            except Exception as e:  # login/transport failure; message never returned
                raise UdcpError(dbprobe.classify_mysql(e)[1] or "DB.CONNECTION_FAILED", "sql failed") from None
        else:
            out = _run(conn, secret, run, write=True)
    finally:
        del secret
    with tenant_session(ctx.tenant_id) as s:
        record(s, ctx.tenant_id, ctx.principal.sub, "connection.sql_executed", "connection", str(cid),
               detail | {k: out.get(k) for k in ("ok", "status", "rowcount", "error_code")}, trace)
    return out
