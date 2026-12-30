"""Data browser: real catalog listings from every fixture engine, cached for members, cleared when the destination moves."""
import json
import struct

import pytest

import idp
import test_db_connections as pgt
import test_mongodb_connections as mot
import test_redis_clickhouse_connections as rct
import test_s3_connections as s3t
import test_sqlserver_connections as mst
from test_connections import client, user  # noqa: F401  (user is a fixture)
from test_members import h, workspace
from udcp import mssqlprobe

pytestmark = pytest.mark.skipif(not idp.reachable(), reason="SKIPPED: Valkey not reachable (make up)")


@pytest.fixture
def ws(user, monkeypatch):  # noqa: F811
    ports = [pgt.PORT, pgt.MY_PORT, mot.PORT, mst.PORT, rct.VALKEY_PORT, rct.CH_PORT, s3t.S3_PORT]
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", ",".join(f"127.0.0.1:{p}" for p in ports))
    owner = user()
    return owner, workspace(owner)


ENGINES = {  # kind -> (make connection, password present)
    "postgres": (lambda o, t: pgt.pg(o, t, pgt.READER), pgt.READER),
    "mysql": (lambda o, t: (pgt._mysql_session("udcp_fixture", pgt.MY_PASSWORD),  # warm caching_sha2 like myws
                            pgt.my(o, t, pgt.MY_PASSWORD, sslmode="disable"))[1], pgt._mysql_up()),
    "mongodb": (lambda o, t: mot.conn(o, t, mot.local(database="admin"), mot.PASSWORD), mot.PASSWORD),
    "sqlserver": (lambda o, t: mst.conn(o, t, mst.local(database="master"), mst.PASSWORD), mst.PASSWORD),
    "redis": (lambda o, t: rct.redis(o, t, rct.VALKEY_PASSWORD), rct.VALKEY_PASSWORD),
    "clickhouse": (lambda o, t: rct.clickhouse(o, t, rct.CH_PASSWORD), rct.CH_PASSWORD),
    "s3": (lambda o, t: s3t.s3(o, t, s3t.AK, s3t.SK), s3t.AK),
}
SECRETS = [s for s in (pgt.READER, pgt.MY_PASSWORD, mot.PASSWORD, mst.PASSWORD, rct.VALKEY_PASSWORD, rct.CH_PASSWORD, s3t.SK) if s]


@pytest.mark.parametrize("kind", ENGINES)
def test_real_catalog_is_listed_cached_and_secret_free(ws, kind):
    make, ready = ENGINES[kind]
    if not ready:
        pytest.skip(f"SKIPPED: {kind} fixture credentials missing (make env, make fixtures)")
    owner, tid = ws
    c = make(owner, tid)
    assert client.get(f"/api/v1/connections/{c['id']}/catalog", headers=h(owner, tid)).json()["at"] is None
    r = client.post(f"/api/v1/connections/{c['id']}/catalog", headers=h(owner, tid))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == kind and body["at"] and isinstance(body["groups"], list)
    assert not any(s in r.text for s in SECRETS)
    for g in body["groups"]:
        assert g["name"] and all(i["name"] and i["type"] for i in g["items"])
    if kind == "postgres":  # structure comes from pg_attribute: names and types even without a grant, never values
        tables = {i["name"]: i for g in body["groups"] if g["name"] == "platform" for i in g["items"]}
        assert "connections" in tables
        assert {"name": "id", "type": "uuid"} in tables["connections"]["columns"]
    if kind == "s3":
        assert body["groups"][0]["name"] == s3t.BUCKET
    cached = client.get(f"/api/v1/connections/{c['id']}/catalog", headers=h(owner, tid)).json()
    assert cached == body


@pytest.mark.skipif(not pgt.READER, reason="SKIPPED: PG_READER_PASSWORD not set (make env)")
def test_moving_the_destination_drops_the_cached_catalog(ws):
    owner, tid = ws
    c = pgt.pg(owner, tid, pgt.READER)
    assert client.post(f"/api/v1/connections/{c['id']}/catalog", headers=h(owner, tid)).status_code == 200
    r = client.patch(f"/api/v1/connections/{c['id']}", headers=h(owner, tid),
                     json={"config": {"host": "127.0.0.1", "port": pgt.PORT, "database": "postgres", "sslmode": "disable"}})
    assert r.status_code == 200, r.text
    after = client.get(f"/api/v1/connections/{c['id']}/catalog", headers=h(owner, tid)).json()
    assert (after["at"], after["groups"]) == (None, [])


def test_wrong_password_is_a_classified_error_not_a_listing(ws):
    if not pgt.READER:
        pytest.skip("SKIPPED: PG_READER_PASSWORD not set (make env)")
    owner, tid = ws
    c = pgt.pg(owner, tid, "wrong-password")
    r = client.post(f"/api/v1/connections/{c['id']}/catalog", headers=h(owner, tid))
    assert r.status_code >= 400 and r.json()["error_code"] == "AUTH.INVALID_CREDENTIALS", r.text
    assert "wrong-password" not in r.text


# ---- TDS row reader -----------------------------------------------------------------------------------------
def _colmeta(*names: str) -> bytes:
    out = b"\x81" + struct.pack("<H", len(names))
    for n in names:
        out += struct.pack("<IH", 0, 0) + b"\xe7" + struct.pack("<H", 8000) + b"\x00" * 5 + bytes([len(n)]) + n.encode("utf-16-le")
    return out


def _nv(v: str | None) -> bytes:
    return b"\xff\xff" if v is None else struct.pack("<H", len(v) * 2) + v.encode("utf-16-le")


class _Canned:
    def __init__(self, data: bytes):
        self.data, self.sent = data, []

    def send(self, kind, payload):
        self.sent.append((kind, payload))

    def message(self, kinds, limit):
        return self.data


DONE = b"\xfd" + struct.pack("<HHQ", 0x10, 0xC1, 1)


def test_tds_reader_reads_rows_and_nbc_rows():
    data = _colmeta("a", "b") + b"\xd1" + _nv("x") + _nv(None) + b"\xd2\x02" + _nv("y") + DONE
    assert mssqlprobe._query(_Canned(data), "select 1") == [("x", None), ("y", None)]


@pytest.mark.parametrize("data", [
    _colmeta("a").replace(b"\xe7", b"\x26"),          # a column that is not NVARCHAR
    _colmeta("a") + b"\xd1" + struct.pack("<H", 40),   # value longer than the reply
    _colmeta("a") + b"\x99",                           # unknown token
])
def test_tds_reader_fails_closed(data):
    with pytest.raises((mssqlprobe.MssqlReply, IndexError, struct.error)):
        mssqlprobe._query(_Canned(data), "select 1")


def test_tds_reader_raises_server_errors():
    err = b"\xaa" + struct.pack("<H", 6) + struct.pack("<i", 229) + b"\x00\x00"
    with pytest.raises(mssqlprobe.MssqlReply) as e:
        mssqlprobe._query(_Canned(err + DONE), "select 1")
    assert e.value.args[0] == 229


def test_catalog_json_is_small_and_plain():
    from udcp.browse import _shape
    groups, truncated = _shape([("s", "t" * 500, "r", -1)], [("s", "t" * 500, "c", "int")], {"r": "table"})
    item = groups[0]["items"][0]
    assert len(item["name"]) == 200 and item["rows"] is None and item["columns"] == [{"name": "c", "type": "int"}]
    assert not truncated and json.dumps(groups)


def test_a_bare_name_is_personal_only_in_a_table_of_people():
    from udcp.browse import pii_column
    assert pii_column("name", "customers") and pii_column("customer_name") and pii_column("email")
    from udcp.browse import purpose
    assert "개인정보 가능" in purpose({"name": "t", "columns": [{"name": "고객명"}]})["traits"]
    assert purpose({"name": "t", "columns": [{"name": "상품명"}]})["traits"] == []
    assert not pii_column("name", "products") and not pii_column("name") and not pii_column("product_name")


@pytest.mark.parametrize("sql", [
    "select load_file('/etc/passwd')",
    "select 1 into outfile '/tmp/x'",
    "select /*+ MAX_EXECUTION_TIME(4294967295) */ 1",
    "select sleep(100)",
    "select get_lock('a', 0)",
    "select * from t for update",
    "show full processlist",
    "select * from t for/**/update",
    "select * from t /*!50000 for */ update",
])
def test_mysql_query_refuses_files_locks_sleeps_and_hints_before_connecting(sql):
    from udcp.browse import readonly_query
    from udcp.errors import UdcpError
    with pytest.raises(UdcpError) as e:  # no host: it must refuse before any connection
        readonly_query({"preset": "mysql", "config": {}}, None, sql)
    assert e.value.code == "VAL.INVALID_INPUT"


def test_a_nul_in_a_source_name_is_dropped():
    from udcp.browse import _s
    assert _s(b"\xac\xed\x00\x05t\x00key").endswith("\x05tkey")  # a Java-serialised Redis key; jsonb refuses NUL
