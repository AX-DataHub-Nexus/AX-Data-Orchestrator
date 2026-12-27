"""Data browser (docs/architecture/12 §browse): what each connection holds, by platform.

A refresh logs in the way the connection test does (same egress pin, TLS rules and deadlines) and runs our own fixed,
read-only listing: schemas/tables/columns for SQL engines, databases/collections for MongoDB, keyspaces and a key
sample for Redis, top-level prefixes/objects for S3. HTTP connections list their base URL and the paths datasets read.
Names come from the source: untrusted data (rule 6), shown as text and never followed. Only names and counts are kept.
"""
import html
import json
import os
import re
import socket
import threading
import time
import uuid

import pymysql
from fastapi import APIRouter, Depends, Request
from sqlalchemy import text

from . import dbprobe, mongoprobe, mssqlprobe, oracleprobe, s3probe
from .audit import record, require_role
from .auth import TenantCtx, tenant
from .connections import EDITORS, _take_test_slot, classify, unsealed
from .db import tenant_session
from .errors import UdcpError
from .presets import PRESETS

router = APIRouter(prefix="/api/v1")

MAX_ITEMS = 500       # tables / collections / objects per connection
MAX_COLUMNS = 20_000  # column rows read in total
MAX_PER_TABLE = 100
MAX_GROUPS = 50
NAME = 200


def _s(v) -> str:
    if isinstance(v, bytes):
        v = v.decode(errors="replace")
    return str(v)[:NAME]


def _n(v) -> int | None:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


ON_DELETE = {"a": "no action", "r": "restrict", "c": "cascade", "n": "set null", "d": "set default"}  # pg confdeltype


def _names(v) -> list[str]:
    """A column list: a Postgres array, or MySQL's GROUP_CONCAT string (shortcut: a comma inside a name splits it)."""
    if isinstance(v, (bytes, str)):
        v = _s(v).split(",") if v else []
    return [_s(x) for x in (v or [])][:32]


def _shape(tables, columns, types: dict, fks=(), keys=()) -> tuple[list[dict], bool]:
    """(schema, name, type, rows) and (schema, table, column, type) rows -> groups.
    fks: (schema, table, columns, ref schema, ref table, ref columns, on delete); keys: (schema, table, kind, columns)."""
    truncated = len(tables) > MAX_ITEMS or len(columns) >= MAX_COLUMNS
    cols: dict[tuple, list] = {}
    for sch, tab, col, typ in columns:
        lst = cols.setdefault((_s(sch), _s(tab)), [])
        if len(lst) < MAX_PER_TABLE:
            lst.append({"name": _s(col), "type": _s(typ)})
    rel: dict[tuple, dict] = {}
    for sch, tab, fcols, rsch, rtab, rcols, on_delete in list(fks)[:5000]:
        rel.setdefault((_s(sch), _s(tab)), {"fks": [], "pk": [], "indexes": []})["fks"].append(
            {"cols": _names(fcols), "ref": f"{_s(rsch)}.{_s(rtab)}", "ref_cols": _names(rcols),
             "on_delete": ON_DELETE.get(_s(on_delete), _s(on_delete).lower())})
    for sch, tab, kind, kcols in list(keys)[:10000]:
        r = rel.setdefault((_s(sch), _s(tab)), {"fks": [], "pk": [], "indexes": []})
        if kind == "pk":
            r["pk"] = _names(kcols)
        if len(r["indexes"]) < 50:
            r["indexes"].append(_names(kcols))
    groups: dict[str, list] = {}
    for sch, name, typ, rows in tables[:MAX_ITEMS]:
        sch, name = _s(sch), _s(name)
        groups.setdefault(sch, []).append({"name": name, "type": types.get(_s(typ).strip(), "table"),
                                           "rows": _n(rows), "columns": cols.get((sch, name), []),
                                           **rel.get((sch, name), {})})
    return [{"name": k, "items": v} for k, v in groups.items()], truncated


# ---- per engine: each runs on the probe's own login, inside its deadline ------------------------------------
SQL_SKIP = "('pg_catalog', 'information_schema')"
DEADLINE = 10.0


def _postgres(c) -> tuple[list[dict], bool]:
    # The probe bounds statements on the server; this bounds a server that trickles its answer.
    killer = socket.socket(fileno=os.dup(c.fileno()))
    timer = threading.Timer(DEADLINE, lambda: dbprobe._shutdown(killer))
    timer.start()
    try:
        tables = c.execute(f"""select n.nspname, c.relname, c.relkind::text, c.reltuples::bigint
            from pg_class c join pg_namespace n on n.oid = c.relnamespace
            where c.relkind in ('r', 'p', 'v', 'm', 'f') and n.nspname not in {SQL_SKIP} and n.nspname not like 'pg\\_%'
            order by 1, 2 limit {MAX_ITEMS + 1}""").fetchall()
        # pg_attribute, not information_schema.columns: the latter hides columns the login has no privilege on,
        # so a table it cannot read showed 0 columns. Names and types only, never data.
        columns = c.execute(f"""select n.nspname, c.relname, a.attname, format_type(a.atttypid, a.atttypmod)
            from pg_attribute a join pg_class c on c.oid = a.attrelid join pg_namespace n on n.oid = c.relnamespace
            where c.relkind in ('r', 'p', 'v', 'm', 'f') and a.attnum > 0 and not a.attisdropped
              and n.nspname not in {SQL_SKIP} and n.nspname not like 'pg\\_%'
            order by n.nspname, c.relname, a.attnum limit {MAX_COLUMNS}""").fetchall()
        fks = c.execute(f"""select sn.nspname, sc.relname,
              array(select a.attname from unnest(con.conkey) with ordinality k(n, o)
                    join pg_attribute a on a.attrelid = con.conrelid and a.attnum = k.n order by k.o),
              tn.nspname, tc.relname,
              array(select a.attname from unnest(con.confkey) with ordinality k(n, o)
                    join pg_attribute a on a.attrelid = con.confrelid and a.attnum = k.n order by k.o),
              con.confdeltype::text
            from pg_constraint con join pg_class sc on sc.oid = con.conrelid join pg_namespace sn on sn.oid = sc.relnamespace
            join pg_class tc on tc.oid = con.confrelid join pg_namespace tn on tn.oid = tc.relnamespace
            where con.contype = 'f' and sn.nspname not in {SQL_SKIP} and sn.nspname not like 'pg\\_%' limit 5000""").fetchall()
        keys = c.execute(f"""select n.nspname, c.relname,
              case when i.indisprimary then 'pk' when i.indisunique then 'unique' else 'index' end,
              array(select a.attname from unnest(i.indkey) with ordinality k(n, o)
                    join pg_attribute a on a.attrelid = i.indrelid and a.attnum = k.n order by k.o)
            from pg_index i join pg_class c on c.oid = i.indrelid join pg_namespace n on n.oid = c.relnamespace
            where n.nspname not in {SQL_SKIP} and n.nspname not like 'pg\\_%' limit 10000""").fetchall()
    finally:
        timer.cancel()
        killer.close()
    return _shape(tables, columns, {"r": "table", "p": "table", "v": "view", "m": "view", "f": "table"}, fks, keys)


MY_SKIP = "('mysql', 'information_schema', 'performance_schema', 'sys')"


def _mysql(conn) -> tuple[list[dict], bool]:
    with conn.cursor() as cur:
        cur.execute("start transaction read only")
        cur.execute(f"""select table_schema, table_name, table_type, table_rows from information_schema.tables
            where table_schema not in {MY_SKIP} order by 1, 2 limit {MAX_ITEMS + 1}""")
        tables = cur.fetchall()
        cur.execute(f"""select table_schema, table_name, column_name, data_type from information_schema.columns
            where table_schema not in {MY_SKIP} order by table_schema, table_name, ordinal_position limit {MAX_COLUMNS}""")
        columns = cur.fetchall()
        cur.execute(f"""select k.table_schema, k.table_name, group_concat(k.column_name order by k.ordinal_position),
              k.referenced_table_schema, k.referenced_table_name,
              group_concat(k.referenced_column_name order by k.ordinal_position), r.delete_rule
            from information_schema.key_column_usage k join information_schema.referential_constraints r
              on r.constraint_schema = k.constraint_schema and r.constraint_name = k.constraint_name
            where k.referenced_table_name is not null and k.table_schema not in {MY_SKIP}
            group by k.table_schema, k.table_name, k.constraint_name, k.referenced_table_schema, k.referenced_table_name,
              r.delete_rule limit 5000""")
        fks = cur.fetchall()
        cur.execute(f"""select table_schema, table_name,
              case when index_name = 'PRIMARY' then 'pk' when non_unique = 0 then 'unique' else 'index' end,
              group_concat(column_name order by seq_in_index) from information_schema.statistics
            where table_schema not in {MY_SKIP} group by table_schema, table_name, index_name, non_unique limit 10000""")
        keys = cur.fetchall()
    return _shape(tables, columns, {"VIEW": "view", "SYSTEM VIEW": "view"}, fks, keys)


def _sqlserver(query) -> tuple[list[dict], bool]:
    tables = query(f"""select top {MAX_ITEMS + 1} cast(s.name as nvarchar(128)), cast(o.name as nvarchar(128)),
        cast(o.type as nvarchar(2)), cast((select sum(p.rows) from sys.partitions p where p.object_id = o.object_id
        and p.index_id in (0, 1)) as nvarchar(20))
        from sys.objects o join sys.schemas s on s.schema_id = o.schema_id
        where o.type in ('U', 'V') and o.is_ms_shipped = 0 order by s.name, o.name""")
    columns = query(f"""select top {MAX_COLUMNS} cast(table_schema as nvarchar(128)), cast(table_name as nvarchar(128)),
        cast(column_name as nvarchar(128)), cast(data_type as nvarchar(128)) from information_schema.columns
        order by table_schema, table_name, ordinal_position""")
    return _shape(tables, columns, {"U": "table", "V": "view"})


ORA_MINE = "owner in (select username from all_users where oracle_maintained = 'N')"  # not SYS, SYSTEM, XDB, …


def _oracle(conn) -> tuple[list[dict], bool]:
    with conn.cursor() as cur:
        cur.execute("set transaction read only")
        cur.execute(f"""select owner, table_name, 'TABLE', num_rows from all_tables where {ORA_MINE}
            union all select owner, view_name, 'VIEW', null from all_views where {ORA_MINE}
            order by 1, 2 fetch first {MAX_ITEMS + 1} rows only""")
        tables = cur.fetchall()
        cur.execute(f"""select owner, table_name, column_name, data_type from all_tab_columns where {ORA_MINE}
            order by owner, table_name, column_id fetch first {MAX_COLUMNS} rows only""")
        columns = cur.fetchall()
    return _shape(tables, columns, {"TABLE": "table", "VIEW": "view"})


CH_SKIP = "('system', 'INFORMATION_SCHEMA', 'information_schema')"


def _clickhouse(cfg: dict, secret: dict) -> tuple[list[dict], bool]:
    def q(sql: str) -> list:
        reply = dbprobe.probe_clickhouse(cfg, secret, sql + " FORMAT JSONCompact", 4 * 1024 * 1024)
        if reply.status != 200 or not any(k.startswith("x-clickhouse-") for k in reply.headers):
            _, code = dbprobe.classify_clickhouse(reply.status, reply.body, reply.headers)
            raise UdcpError(code or "NET.UNEXPECTED_RESPONSE", "catalog query failed")
        try:
            return json.loads(reply.body)["data"]
        except (ValueError, KeyError, TypeError):  # cut at max_body, or not ClickHouse
            raise UdcpError("NET.UNEXPECTED_RESPONSE", "catalog reply unreadable") from None
    tables = q(f"SELECT database, name, engine, total_rows FROM system.tables WHERE database NOT IN {CH_SKIP} "
               f"ORDER BY database, name LIMIT {MAX_ITEMS + 1}")
    columns = q(f"SELECT database, table, name, type FROM system.columns WHERE database NOT IN {CH_SKIP} "
                f"ORDER BY database, table, position LIMIT {MAX_COLUMNS}")
    return _shape(tables, columns, {"View": "view", "MaterializedView": "view"})


def _mongodb(cmd, database: str) -> tuple[list[dict], bool]:
    try:
        reply = cmd({"listDatabases": 1, "nameOnly": True, "authorizedDatabases": True, "$db": "admin"})
        names = [d["name"] for d in reply["databases"].values() if d.get("name") not in ("admin", "local", "config")]
    except mongoprobe.MongoReply:  # no listDatabases right: the authentication database is what we can see
        names = [database]
    groups, total, truncated = [], 0, len(names) > MAX_GROUPS
    for db in names[:MAX_GROUPS]:
        reply = cmd({"listCollections": 1, "nameOnly": True, "authorizedCollections": True, "$db": db})
        batch = list(reply["cursor"]["firstBatch"].values())
        truncated |= bool(reply["cursor"].get("id"))  # more than one batch
        items = [{"name": _s(c.get("name")), "type": "view" if c.get("type") == "view" else "collection",
                  "rows": None, "columns": []} for c in batch[:MAX_ITEMS - total]]
        total += len(items)
        groups.append({"name": _s(db), "items": items})
        if total >= MAX_ITEMS:
            truncated = True
            break
    return groups, truncated


REDIS_SAMPLE = 100


def _redis_bulk(sock, deadline: float) -> bytes | None:
    head = dbprobe._reply_line(sock, deadline)
    if not head.startswith(b"$"):
        raise dbprobe.RedisReply(head)
    n = int(head[1:])
    if n < 0:
        return None
    if n > 65536:
        raise dbprobe.RedisReply(b"-oversized reply")
    return mongoprobe._read(sock, n + 2, deadline)[:-2]


def _redis(sock, deadline: float) -> tuple[list[dict], bool]:
    sock.sendall(dbprobe._resp("INFO", "keyspace"))
    info = (_redis_bulk(sock, deadline) or b"").decode(errors="replace")
    counts = {m.group(1): int(m.group(2)) for m in re.finditer(r"^(db\d+):keys=(\d+)", info, re.M)}
    sock.sendall(dbprobe._resp("SCAN", "0", "COUNT", str(REDIS_SAMPLE)))
    if dbprobe._reply_line(sock, deadline) != b"*2":
        raise dbprobe.RedisReply(b"-unexpected reply")
    cursor = _redis_bulk(sock, deadline)
    head = dbprobe._reply_line(sock, deadline)
    if not head.startswith(b"*") or not 0 <= int(head[1:]) <= 10_000:
        raise dbprobe.RedisReply(b"-unexpected reply")
    keys = [_redis_bulk(sock, deadline) for _ in range(int(head[1:]))]
    sample = [{"name": _s(k), "type": "key", "rows": None, "columns": []} for k in keys[:REDIS_SAMPLE] if k is not None]
    # The login selects db0 (the URL's database is not used), so the sample belongs to db0.
    groups = [{"name": db, "count": n, "items": sample if db == "db0" else []}
              for db, n in sorted(counts.items(), key=lambda kv: int(kv[0][2:]))][:MAX_GROUPS]
    return groups, cursor != b"0"


def _s3(cfg: dict, secret: dict) -> tuple[list[dict], bool]:
    reply = s3probe.probe(cfg, secret, f"?delimiter=%2F&list-type=2&max-keys={MAX_ITEMS}", 2 * 1024 * 1024)
    _, code = s3probe.classify(reply.status, reply.body)
    if code:
        raise UdcpError(code, "catalog listing failed")
    body = reply.body.decode(errors="replace")  # regexes, not an XML parser: no entities or DTDs get expanded

    def un(v: str) -> str:
        return _s(html.unescape(v))
    items = [{"name": un(p), "type": "folder", "rows": None, "columns": []}
             for p in re.findall(r"<CommonPrefixes>\s*<Prefix>(.*?)</Prefix>", body, re.S)]
    for block in re.findall(r"<Contents>(.*?)</Contents>", body, re.S):
        key, size = re.search(r"<Key>(.*?)</Key>", block, re.S), re.search(r"<Size>(\d+)</Size>", block)
        if key:
            items.append({"name": un(key.group(1)), "type": "object", "size": _n(size and size.group(1)),
                          "rows": None, "columns": []})
    return [{"name": _s(cfg["bucket"]), "items": items[:MAX_ITEMS]}], "<IsTruncated>true</IsTruncated>" in body


def _http(ctx: TenantCtx, conn) -> tuple[list[dict], bool]:
    p = PRESETS[conn["preset"]]
    base = p["endpoint"] or conn["config"].get("endpoint") or ""
    with tenant_session(ctx.tenant_id) as s:
        rows = s.execute(text("select name, source->>'path' as path from platform.datasets where connection_id = :c "
                              "order by created_at"), {"c": conn["id"]}).all()
    items = [{"name": p["test_path"] or conn["config"].get("test_path") or "/", "type": "endpoint", "rows": None,
              "columns": [], "note": "연결 확인 경로"}]
    items += [{"name": _s(r.path or "/"), "type": "endpoint", "rows": None, "columns": [], "note": _s(r.name)} for r in rows]
    return [{"name": _s(base), "items": items}], False


def _webhook(ctx: TenantCtx, conn) -> tuple[list[dict], bool]:
    """Received events: how many, and the top-level fields of the latest one (stored data, nothing is called)."""
    with tenant_session(ctx.tenant_id) as s:
        n, last = s.execute(text("""select count(*), (select body from platform.webhook_events where connection_id = :c
            order by received_at desc limit 1) from platform.webhook_events where connection_id = :c"""), {"c": conn["id"]}).one()
    cols = [{"name": _s(k), "type": type(v).__name__} for k, v in list(last.items())[:MAX_PER_TABLE]] if isinstance(last, dict) else []
    return [{"name": "받은 이벤트", "items": [{"name": "events", "type": "table", "rows": n, "columns": cols,
                                            "note": "최근 30일"}]}], False


# ---- purpose: what a table is for, guessed from its name and columns (rule-based, shown as an estimate) -------
# (key, label, what it holds, name words). On a tie of words, the last word of the name wins.
PURPOSES = [
    ("system", "시스템·운영", "마이그레이션, 작업 큐, 잠금처럼 앱이 스스로 쓰는 운영용 테이블", "alembic migration migrations flyway schema job jobs queue lock locks idempotency cache celery knex sequelize prisma"),
    ("auth", "인증·보안", "로그인 세션, 토큰, 권한과 역할", "session sessions token tokens credential credentials secret secrets permission permissions role roles oauth apikey otp password auth"),
    ("org", "조직·팀", "회사, 워크스페이스, 팀과 소속", "tenant tenants organization organizations org orgs team teams workspace workspaces membership memberships invitation invitations company companies department"),
    ("user", "회원·고객", "사람(회원, 고객, 프로필) 한 명당 한 행", "user users member members account accounts customer customers profile profiles person people client clients employee employees"),
    ("order", "주문·결제", "주문, 결제, 청구, 환불 같은 돈의 흐름", "order orders payment payments invoice invoices transaction transactions refund refunds billing charge charges cart checkout subscription subscriptions purchase purchases settlement"),
    ("product", "상품·재고", "판매하거나 관리하는 물건과 재고", "product products item items sku inventory stock catalog price prices variant variants goods"),
    ("content", "콘텐츠", "글, 댓글, 리뷰, 파일 같은 사용자 콘텐츠", "post posts article articles comment comments review reviews page pages media file files document documents attachment attachments image images video videos"),
    ("message", "알림·메시지", "알림, 메일, 문자, 채팅", "notification notifications message messages email emails mail sms push chat chats inbox"),
    ("event", "로그·이벤트", "일어난 일을 시간순으로 쌓는 기록", "log logs event events audit history activity activities tracking track click clicks pageview pageviews visit visits trace traces"),
    ("analytics", "집계·리포트", "미리 계산해 둔 통계와 리포트", "stat stats statistic statistics report reports summary summaries daily weekly monthly agg aggregate metric metrics kpi dashboard"),
    ("data", "데이터 수집", "외부에서 가져온 원본과 데이터셋", "dataset datasets raw staging import imports export exports brief briefs ingest snapshot snapshots version versions"),
    ("integration", "외부 연동", "외부 서비스 연결 정보와 동기화 상태", "connection connections integration integrations webhook webhooks provider providers sync"),
    ("config", "설정·코드표", "설정값, 코드, 카테고리 같은 기준 정보", "setting settings config configs configuration option options code codes enum lookup category categories tag tags type types preference preferences"),
    ("geo", "위치·주소", "주소, 지역, 좌표", "address addresses location locations region regions city cities country countries geo place places"),
]
GENERIC = {"item", "items", "line", "lines", "detail", "details", "entry", "entries", "version", "versions", "history"}
WORDS = {w: k for k, _, _, words in reversed(PURPOSES) for w in words.split()}
LABEL = {k: (label, about) for k, label, about, _ in PURPOSES}
PII = re.compile(r"(^|_)(e?mail|phone|mobile|tel|(first|last|full|real|given|family|person|customer|member|user|"
                 r"employee|contact|patient|student|recipient|holder)_?name|address|birth|birthday|ssn|rrn|resident|passport|"
                 r"ip(_?addr)?)($|_)", re.I)
PEOPLE = re.compile(r"(^|_)(users?|customers?|members?|employees?|people|persons?|contacts?|patients?|students?|staff)($|_)", re.I)


def pii_column(col: str, table: str = "") -> bool:
    """A bare `name` is a person's name only in a table of people (a product or workspace name is not personal data)."""
    return bool(PII.search(col)) or (col.lower() == "name" and bool(PEOPLE.search(table)))
TIME = re.compile(r"(^|_)(created|updated|occurred|deleted|timestamp|time|date|at|ts)($|_)", re.I)
MONEY = re.compile(r"(^|_)(amount|price|total|cost|fee|revenue|balance|paid|currency|tax)($|_)", re.I)
FILES = {"csv": "data", "tsv": "data", "parquet": "data", "json": "data", "jsonl": "data", "xlsx": "data", "avro": "data",
         "log": "event", "gz": "data", "png": "content", "jpg": "content", "jpeg": "content", "gif": "content", "webp": "content",
         "pdf": "content", "mp4": "content", "sql": "system", "bak": "system"}


def _words(name: str) -> list[str]:
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()
    out = []
    for w in re.split(r"[^a-z0-9]+", name):
        if w:
            out.append(w)
            if w.endswith("ies"):
                out.append(w[:-3] + "y")
            elif w.endswith("s") and len(w) > 3:
                out.append(w[:-1])
    return out


def purpose(item: dict) -> dict:
    """{'key', 'label', 'about', 'why', 'traits'}: an estimate from names only; the data itself is never read."""
    name, cols = item.get("name", ""), [c.get("name", "") for c in item.get("columns", [])]
    key, why = None, ""
    if item.get("type") == "object" and "." in name:
        ext = name.rsplit(".", 1)[-1].lower()
        if ext in FILES:
            key, why = FILES[ext], f"파일 형식 .{ext}"
    if key is None:
        hits = [(w, WORDS[w]) for w in _words(name.split(":")[0] if item.get("type") == "key" else name) if w in WORDS]
        # The last word names the thing (user_orders -> order), unless it is generic (order_items -> order);
        # an operations word anywhere wins (alembic_version -> system).
        real = [h for h in hits if h[0] not in GENERIC] or hits
        pick = next((h for h in hits if h[1] == "system"), None) or (real[-1] if real else None)
        if pick:
            key, why = pick[1], f"이름의 '{pick[0]}'"
    if key is None and cols:
        ids = [c for c in cols if c.lower().endswith("_id")]
        if len(cols) <= 4 and len(ids) >= 2:
            key, why = "relation", f"열 대부분이 다른 표를 가리키는 키({', '.join(ids[:3])})"
        else:
            votes: dict[str, int] = {}
            for c in cols:
                for w in _words(c):
                    if w in WORDS and WORDS[w] not in ("system", "config"):
                        votes[WORDS[w]] = votes.get(WORDS[w], 0) + 1
            if votes:
                key, why = max(votes, key=votes.get), "열 이름 구성"
    traits = [t for t, rx in (("개인정보 가능", PII), ("금액", MONEY), ("시간 기록", TIME)) if any(rx.search(c) for c in cols)]
    if key == "relation":
        label, about = "연결(매핑)", "두 표를 이어 주는 연결용 테이블"
    elif key:
        label, about = LABEL[key]
    else:
        key, label, about, why = "other", "기타", "이름과 열만으로는 용도를 알기 어려워요", ""
    return {"key": key, "label": label, "about": about, "why": why, "traits": traits}


# ---- run, classify, store -----------------------------------------------------------------------------------
def fetch(conn, secret: dict | None) -> tuple[list[dict], bool]:
    """Outside any DB transaction: a slow source never holds a lock."""
    preset = PRESETS[conn["preset"]]
    kind, cfg = preset.get("kind"), conn["config"]
    probes = {"postgres": (lambda: dbprobe.probe(cfg, secret, _postgres), dbprobe.classify),
              "mysql": (lambda: dbprobe.probe_mysql(cfg, secret, _mysql), dbprobe.classify_mysql),
              "sqlserver": (lambda: mssqlprobe.probe(cfg, secret, _sqlserver), mssqlprobe.classify),
              "oracle": (lambda: oracleprobe.probe(cfg, secret, _oracle), oracleprobe.classify),
              "mongodb": (lambda: mongoprobe.probe(cfg, secret, lambda cmd: _mongodb(cmd, cfg["database"])),
                          mongoprobe.classify),
              "redis": (lambda: dbprobe.probe_redis(cfg, secret, _redis), dbprobe.classify_redis),
              "clickhouse": (lambda: _clickhouse(cfg, secret), None),
              "s3": (lambda: _s3(cfg, secret), None)}
    run, verdict = probes[kind]
    try:
        return run()
    except UdcpError:
        raise
    except Exception as e:  # message never returned (may carry hosts or names)
        _, code = verdict(e) if verdict else classify(preset, None, b"", e)
        raise UdcpError(code or "NET.UNEXPECTED_RESPONSE", "catalog failed") from None


# ---- agent read-only query -----------------------------------------------------------------------------------
QUERY_ROWS = 100
QUERY_CELL = 200  # characters per value sent back
QUERY_KINDS = {"postgres", "mysql"}  # shortcut: other engines once they have a tested read-only path
_QUERY_START = re.compile(r"^\s*(select|with|table|values|explain|show)\b", re.I)
# MySQL: a read-only transaction still allows these: files (FILE privilege), optimizer hints that lift
# max_execution_time, and locks that can block the customer's application.
# shortcut: a keyword denylist (may refuse a literal that spells one); a least-privilege login is the real boundary.
_MYSQL_DENY = re.compile(r"/\*\+|\b(outfile|dumpfile|load_file|max_execution_time|get_lock|sleep|benchmark|"
                         r"for\s+update|for\s+share|lock\s+in\s+share\s+mode|processlist|max_statement_time)\b", re.I)


def _cell(v, full: bool = False):
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<binary {len(v)} bytes>"
    s = v.isoformat() if hasattr(v, "isoformat") else str(v)
    return s if full or len(s) <= QUERY_CELL else s[:QUERY_CELL] + "…"


def _kind_of(v) -> str | None:
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float) or type(v).__name__ == "Decimal":
        return "number"
    return "date" if hasattr(v, "isoformat") else "string" if v is not None else None


def readonly_query(conn, secret: dict | None, sql: str, max_rows: int = QUERY_ROWS, full: bool = False,
                   max_bytes: int | None = None) -> dict:
    """One read-only statement on a Postgres- or MySQL-family connection. Read-only in layers: it must start like a
    query; Postgres: default_transaction_read_only with a 5 s statement_timeout (dbprobe.probe), and stream() uses the
    extended protocol, which rejects a second statement; MySQL: START TRANSACTION READ ONLY with max_execution_time
    5 s, no multi-statement flag, the probe's wall-clock deadline and byte cap. At most max_rows rows are read before
    the connection closes. The login's own grants stay the last word: the guide asks for a read-only account.
    full keeps whole values (dataset ingest); the agent gets QUERY_CELL characters per value. max_bytes stops reading
    once the values read so far pass it (rough size), so a wide result never sits whole in worker memory.
    -> {columns, rows, fields (for masking), truncated}"""
    if PRESETS[conn["preset"]].get("kind") not in QUERY_KINDS:
        raise UdcpError("VAL.INVALID_INPUT", "query not supported for this connection kind")
    if len(sql) > 5000 or not _QUERY_START.match(sql):
        raise UdcpError("VAL.INVALID_INPUT", "only one read-only query (select, with, explain, show)")
    mysql = PRESETS[conn["preset"]].get("kind") == "mysql"
    if mysql and _MYSQL_DENY.search(re.sub(r"/\*!?\d*|\*/|--[^\n]*|#[^\n]*", " ", sql) + "\n" + sql + "\n"
                                    + re.sub(r"/\*(?!!).*?\*/", " ", sql, flags=re.S)):  # for/*x*/update  # for/**/update, /*!50000 */
        raise UdcpError("VAL.INVALID_INPUT", "files, locks, sleeps and hints are not allowed in a query")

    def collect(rows_in):
        rows, size = [], 0
        for r in rows_in:
            if len(rows) == max_rows:
                return rows, True
            if max_bytes:
                size += sum(len(v) if isinstance(v, (str, bytes)) else 16 for v in r)
                if size >= max_bytes:
                    raise UdcpError("VAL.INVALID_INPUT", "result larger than 20 MB; select fewer columns or rows")
            rows.append(r)
        return rows, False

    def run(c):
        cur = c.cursor()
        stream = cur.stream(sql)
        try:
            rows, cut = collect(stream)
        finally:  # closing cancels the rest; left open, the connection's exit rollback waits on it forever
            stream.close()
        return [d.name for d in cur.description or []], rows, cut

    def run_mysql(c):
        c._cap = (max_bytes or 0) + dbprobe.MYSQL_MAX_CATALOG_BYTES  # wire bytes; max_bytes counts values
        cur = c.cursor(pymysql.cursors.SSCursor)  # unbuffered: rows stream, nothing past max_rows is decoded
        try:
            # MariaDB (same wire protocol) names the statement limit differently, in seconds
            cur.execute("set session max_statement_time = 5" if "MariaDB" in c.get_server_info()
                        else "set session max_execution_time = 5000")
            cur.execute("start transaction read only")
            cur.execute(sql)
            rows, cut = collect(iter(cur.fetchone, None))
            return [d[0] for d in cur.description or []], rows, cut
        finally:  # never drain unread rows (a slow server would hold this thread past the deadline)
            if c._result is not None:
                c._result.unbuffered_active = False
            c._force_close()
    try:
        cols, raw, truncated = (dbprobe.probe_mysql(conn["config"], secret, run_mysql) if mysql
                                else dbprobe.probe(conn["config"], secret, run))
    except UdcpError:
        raise
    except Exception as e:  # the server's message may quote data; only the code goes back
        _, code = (dbprobe.classify_mysql if mysql else dbprobe.classify)(e)
        if type(e).__name__ in ("SyntaxError", "UndefinedTable", "UndefinedColumn", "ReadOnlySqlTransaction"):
            code = "VAL.INVALID_INPUT"
        elif type(e).__name__ == "QueryCanceled":  # the 5 s statement_timeout, not a lost connection
            code = "TIMEOUT.READ"
        err = getattr(e, "args", (None,))[0] if mysql else None
        if err in (1064, 1146, 1054, 1792):  # syntax, unknown table, unknown column, write in a read-only transaction
            code = "VAL.INVALID_INPUT"
        elif err in (3024, 1969):  # MySQL max_execution_time / MariaDB max_statement_time reached
            code = "TIMEOUT.READ"
        elif err == 1142:  # the login may not read that table
            code = "PERM.DENIED"
        raise UdcpError(code or "NET.UNEXPECTED_RESPONSE", type(e).__name__) from None
    fields = []
    for i, name in enumerate(cols):
        vals = [r[i] for r in raw if r[i] is not None]
        kinds = {_kind_of(v) for v in vals}
        fields.append({"name": name, "type": kinds.pop() if len(kinds) == 1 else "string",
                       "format": "date" if all(_kind_of(v) == "date" for v in vals) and vals else None,
                       "distinct": len({str(v) for v in vals}), "pii": pii_column(name),
                       "distinct_capped": len(raw) < 10})  # too few rows to call a text column a category
    rows = [{name: _cell(r[i], full) for i, name in enumerate(cols)} for r in raw]
    return {"columns": cols, "rows": rows, "fields": fields, "truncated": truncated}


def _view(conn_id, kind: str, catalog, at) -> dict:
    groups = (catalog or {}).get("groups", [])
    incoming: dict[str, list] = {}  # "schema.table" -> foreign keys pointing at it: what a change there reaches
    for g in groups:
        for i in g["items"]:
            for fk in i.get("fks", []):
                incoming.setdefault(fk["ref"], []).append({"from": f"{g['name']}.{i['name']}", "cols": fk["cols"],
                                                           "ref_cols": fk["ref_cols"], "on_delete": fk["on_delete"]})
    return {"connection_id": str(conn_id), "kind": kind, "at": at.isoformat() if at else None,
            # purpose and incoming references are computed on read, so catalogs cached before them get them too
            "groups": [{**g, "items": [{**i, "purpose": purpose(i), "refs_in": incoming.get(f"{g['name']}.{i['name']}", [])}
                                       for i in g["items"]]} for g in groups],
            "truncated": (catalog or {}).get("truncated", False)}


@router.get("/connections/{cid}/catalog")
def get_catalog(cid: uuid.UUID, ctx: TenantCtx = Depends(tenant)):
    with tenant_session(ctx.tenant_id) as s:
        r = s.execute(text("select id, preset, catalog, catalog_at from platform.connections where id = :id"),
                      {"id": cid}).one_or_none()
    if r is None:
        raise UdcpError("VAL.NOT_FOUND", "connection not found")
    return _view(r.id, PRESETS[r.preset].get("kind", "http"), r.catalog, r.catalog_at)


@router.post("/connections/{cid}/catalog")
def refresh_catalog(cid: uuid.UUID, request: Request, ctx: TenantCtx = Depends(tenant)):
    require_role(ctx, EDITORS)
    _take_test_slot(ctx.tenant_id)
    trace = request.state.trace_id
    conn, secret, _ = unsealed(ctx, cid, trace)  # also refuses NOT_CONFIGURED / DISABLED connections
    kind = PRESETS[conn["preset"]].get("kind", "http")
    if kind == "webhook_out":
        raise UdcpError("VAL.INVALID_INPUT", "an outgoing webhook has nothing to browse")
    started = time.monotonic()
    try:
        # HTTP: nothing to ask the provider; the base URL and the dataset paths are ours.
        groups, truncated = _http(ctx, conn) if kind in ("http", "sample") else _webhook(ctx, conn) if kind == "webhook" \
            else fetch(conn, secret)
    finally:
        del secret
    catalog = {"groups": groups, "truncated": truncated}
    with tenant_session(ctx.tenant_id) as s:
        # The config may have changed during the call: then this list is about the old destination; keep it out.
        at = s.execute(text("update platform.connections set catalog = cast(:c as jsonb), catalog_at = now() "
                            "where id = :id and config = cast(:cfg as jsonb) returning catalog_at"),
                       {"c": json.dumps(catalog), "id": cid, "cfg": json.dumps(conn["config"])}).scalar_one_or_none()
        record(s, ctx.tenant_id, ctx.principal.sub, "connection.catalog_refreshed", "connection", str(cid),
               {"groups": len(groups), "items": sum(len(g["items"]) for g in groups),
                "ms": round((time.monotonic() - started) * 1000), "stored": at is not None}, trace)
    return _view(cid, kind, catalog, at)
