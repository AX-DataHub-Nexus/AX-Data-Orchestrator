"""Oracle Database connections end to end against the official Oracle Database Free image (fixtures profile)."""
import json
import os
import socket

import pytest

import kc
from test_connections import client, run_test, user  # noqa: F401  (user is a fixture)
from test_members import h, workspace

PORT = int(os.environ.get("ORACLE_FIXTURE_PORT", "11521"))
PASSWORD = os.environ.get("ORACLE_FIXTURE_PASSWORD")


def _up() -> bool:
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
        return bool(PASSWORD)
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not (kc.reachable() and _up()),
                                reason="SKIPPED: Keycloak or Oracle fixture not running (make up, make fixtures)")


@pytest.fixture
def ws(user, monkeypatch):  # noqa: F811
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"127.0.0.1:{PORT}")
    owner = user()
    return owner, workspace(owner)


def conn(owner, tid, password, database="FREEPDB1", sslmode="disable", status=201):
    r = client.post("/api/v1/connections", headers=h(owner, tid), json={
        "preset": "oracle", "name": "o-" + os.urandom(3).hex(),
        "config": {"host": "127.0.0.1", "port": PORT, "database": database, "sslmode": sslmode},
        "secret": {"username": "system", "password": password}})
    assert r.status_code == status, r.text
    return r.json()


def test_oracle_real_login_connects_and_password_is_write_only(ws):
    owner, tid = ws
    c = conn(owner, tid, PASSWORD)
    assert PASSWORD not in json.dumps(c)
    assert (r := run_test(owner, tid, c["id"]))["result"] == "CONNECTED", r


@pytest.mark.parametrize("kw,state,code", [
    (dict(password="wrong-password"), "AUTH_FAILED", "AUTH.INVALID_CREDENTIALS"),
    (dict(database="NO_SUCH_SERVICE"), "CONNECTION_FAILED", "VAL.INVALID_CONFIG"),
])
def test_oracle_result_codes(ws, kw, state, code):
    owner, tid = ws
    r = run_test(owner, tid, conn(owner, tid, **({"password": PASSWORD} | kw))["id"])
    assert (r["result"], r["error_code"]) == (state, code), r


def test_oracle_tls_to_a_plain_listener_fails_closed(ws):
    owner, tid = ws
    r = run_test(owner, tid, conn(owner, tid, PASSWORD, sslmode="verify-full")["id"])
    assert r["result"] in ("CONNECTION_FAILED", "TIMEOUT") and r["error_code"] != "AUTH.INVALID_CREDENTIALS", r


def test_oracle_requires_a_service_name(ws):
    owner, tid = ws
    r = client.post("/api/v1/connections", headers=h(owner, tid), json={
        "preset": "oracle", "name": "o", "config": {"host": "127.0.0.1", "port": PORT, "sslmode": "disable"},
        "secret": {"username": "system", "password": "x"}})
    assert r.status_code == 422


def test_oracle_catalog_lists_user_schemas_not_oracles_own(ws):
    import oracledb
    owner, tid = ws
    user_ = "ZZ_TEST_" + os.urandom(3).hex().upper()
    with oracledb.connect(user="system", password=PASSWORD, host="127.0.0.1", port=PORT, service_name="FREEPDB1") as c:
        c.cursor().execute(f'create user {user_} identified by "Pw{os.urandom(6).hex()}" default tablespace sysaux quota 1m on sysaux')
        c.cursor().execute(f"create table {user_}.orders (id number primary key, customer_email varchar2(100))")
    try:
        cid = conn(owner, tid, PASSWORD)["id"]
        r = client.post(f"/api/v1/connections/{cid}/catalog", headers=h(owner, tid))
        assert r.status_code == 200, r.text
        groups = {g["name"]: g for g in r.json()["groups"]}
        assert user_ in groups and "SYS" not in groups and "SYSTEM" not in groups
        item = next(i for i in groups[user_]["items"] if i["name"] == "ORDERS")
        assert [c["name"] for c in item["columns"]] == ["ID", "CUSTOMER_EMAIL"]
    finally:
        with oracledb.connect(user="system", password=PASSWORD, host="127.0.0.1", port=PORT, service_name="FREEPDB1") as c:
            c.cursor().execute(f"drop user {user_} cascade")
