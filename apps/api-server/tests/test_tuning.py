"""Tuning on the local Postgres: a scratch schema with an unindexed foreign key gets an index recommendation."""
import os
import uuid

import psycopg
import pytest

import idp
import test_db_connections as pgt
from test_connections import client, user  # noqa: F401  (user is a fixture)
from test_members import h, workspace

ADMIN, ADMIN_PW = os.environ.get("PG_ADMIN_USER"), os.environ.get("PG_ADMIN_PASSWORD")
pytestmark = pytest.mark.skipif(not (idp.reachable() and ADMIN_PW and pgt.READER),
                                reason="SKIPPED: stack or PG_ADMIN_PASSWORD/PG_READER_PASSWORD missing (make up, make env)")


def _admin():
    return psycopg.connect(host="127.0.0.1", port=pgt.PORT, dbname="udcp", user=ADMIN, password=ADMIN_PW, autocommit=True)


@pytest.fixture
def scratch():
    name = "zz_test_tune_" + uuid.uuid4().hex[:8]
    with _admin() as c:
        c.execute(f"create schema {name}; create table {name}.parent (id int primary key);"
                  f"create table {name}.child (id int primary key, parent_id int references {name}.parent (id));"
                  f"grant usage on schema {name} to udcp_reader; grant select on all tables in schema {name} to udcp_reader")
    yield name
    with _admin() as c:
        c.execute(f"drop schema {name} cascade")


@pytest.fixture
def ws(user, monkeypatch):  # noqa: F811
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"127.0.0.1:{pgt.PORT},127.0.0.1:{pgt.MY_PORT}")
    owner = user()
    return owner, workspace(owner)


def _conn(owner, tid, username, password):
    r = client.post("/api/v1/connections", headers=h(owner, tid), json={
        "preset": "postgresql", "name": "pg-" + uuid.uuid4().hex[:6],
        "config": {"host": "127.0.0.1", "port": pgt.PORT, "database": "udcp", "sslmode": "disable"},
        "secret": {"username": username, "password": password}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _fk_rec(owner, tid, cid, schema):
    r = client.post(f"/api/v1/connections/{cid}/tuning/scan", headers=h(owner, tid))
    assert r.status_code == 200, r.text
    recs = r.json()["recommendations"]
    return recs, next((x for x in recs if x["target"] == f"{schema}.child" and x["title"] == "외래키 열에 인덱스 추가"), None)


def test_scan_recommends_the_missing_index(ws, scratch):
    owner, tid = ws
    cid = _conn(owner, tid, ADMIN, ADMIN_PW)
    recs, rec = _fk_rec(owner, tid, cid, scratch)
    assert rec and rec["applicable"] and rec["sql"].startswith("CREATE INDEX CONCURRENTLY") and rec["rollback"]
    assert any(x["title"] == "연결 계정의 권한이 너무 넓어요" for x in recs)  # the admin login is a superuser
    assert any(x["title"] == "암호화하지 않은 연결" for x in recs)
    assert ADMIN_PW not in str(recs)
    assert client.post(f"/api/v1/connections/{cid}/tuning/apply", headers=h(owner, tid),
                       json={"ids": [rec["id"]], "confirm": "적용"}).status_code in (404, 405)  # one-click apply is gone


def test_read_only_login_is_refused_by_the_source(ws, scratch):
    owner, tid = ws
    cid = _conn(owner, tid, "udcp_reader", pgt.READER)
    _, rec = _fk_rec(owner, tid, cid, scratch)
    assert rec and rec["blocked"] == "OWNER_REQUIRED" and not rec["applicable"]  # told before anyone clicks


def _propose(u, tid, cid, q):
    """The agent's proposal as _save stores it, in the user's own conversation."""
    import json
    from sqlalchemy import text
    from udcp.db import tenant_session
    pid = uuid.uuid4().hex
    with tenant_session(tid, u.id) as s:
        conv = s.execute(text("insert into platform.conversations (tenant_id, user_sub, title) values (:t, :u, 'x') returning id"),
                         {"t": tid, "u": u.id}).scalar_one()
        s.execute(text("insert into platform.conversation_messages (tenant_id, conversation_id, role, text, proposals) "
                       "values (:t, :c, 'assistant', 'x', cast(:p as jsonb))"),
                  {"t": tid, "c": conv, "p": json.dumps([{"id": pid, "type": "sql", "input": {"connection_id": str(cid), "sql": q}}])})
    return pid


def test_sql_runs_only_as_the_agents_own_proposal_and_once(ws, scratch):
    owner, tid = ws
    cid = _conn(owner, tid, ADMIN, ADMIN_PW)
    post = lambda q, pid: client.post(f"/api/v1/connections/{cid}/sql", headers=h(owner, tid),  # noqa: E731
                                      json={"sql": q, "confirm": "실행", "proposal_id": pid})
    q = f"create table {scratch}.once (id int)"
    assert client.post(f"/api/v1/connections/{cid}/sql", headers=h(owner, tid), json={"sql": q, "confirm": "실행"}).status_code == 422
    assert post(q, uuid.uuid4().hex).json()["error_code"] == "VAL.NOT_FOUND"  # no such proposal
    pid = _propose(owner, tid, cid, q)
    assert post(q + " -- and more", pid).json()["error_code"] == "VAL.INVALID_INPUT"  # not the approved text
    other = _conn(owner, tid, ADMIN, ADMIN_PW)
    assert client.post(f"/api/v1/connections/{other}/sql", headers=h(owner, tid),
                       json={"sql": q, "confirm": "실행", "proposal_id": pid}).json()["error_code"] == "VAL.NOT_FOUND"
    assert post(q, pid).json()["ok"]
    r = post(q, pid)
    assert r.status_code == 409 and r.json()["error_code"] == "CONFLICT.DUPLICATE_RUN"  # each proposal runs once


def test_approved_sql_runs_with_the_connections_own_grants(ws, scratch):
    from udcp.tuning import dangerous
    owner, tid = ws
    cid = _conn(owner, tid, ADMIN, ADMIN_PW)

    def run(q, confirm="실행", c=cid, pid=None):
        pid = pid or _propose(owner, tid, c, q)
        return client.post(f"/api/v1/connections/{c}/sql", headers=h(owner, tid), json={"sql": q, "confirm": confirm, "proposal_id": pid})
    assert run(f"create table {scratch}.notes (id int primary key, body text)", "ok").status_code == 422
    r = run(f"create table {scratch}.notes (id int primary key, body text)").json()
    assert r["ok"] and r["status"] == "CREATE TABLE"
    r = run(f"insert into {scratch}.notes values (1, 'a'), (2, 'b') returning id").json()
    assert r["ok"] and r["rowcount"] == 2 and r["rows"] == [{"id": 1}, {"id": 2}]
    r = run(f"update {scratch}.notes set body = 'c' where id = 1; drop table {scratch}.parent cascade").json()
    assert (r["ok"], r["error_code"]) == (False, "VAL.INVALID_INPUT")  # a second statement is refused by the server
    with _admin() as c:
        assert c.execute(f"select body from {scratch}.notes where id = 1").fetchone()[0] == "a"
        assert c.execute("select to_regclass(%s)", (f"{scratch}.parent",)).fetchone()[0]
    reader = _conn(owner, tid, "udcp_reader", pgt.READER)
    r = run(f"insert into {scratch}.parent values (1)", c=reader).json()
    assert (r["ok"], r["error_code"]) == (False, "PERM.DENIED")  # the source's grants are the last word
    assert run("   ").status_code == 422  # blank is refused before anything runs
    assert not dangerous("delete from t where id = 1") and not dangerous("insert into t values (1)")
    for bad in ("DELETE FROM t", "drop table t", "/* x */ drop table t", "update t set a = 'where'",
                "update t set a = (select 1) -- where", "do $$ begin drop table t; end $$", "grant all on t to x",
                "with d as (delete from t returning *) select * from d", "create or replace view v as select 1"):
        assert dangerous(bad), bad
    from udcp.tuning import mask_literals
    assert mask_literals("insert into t values ('kim@example.com')") == "insert into t values ('…')"


@pgt.needs_mysql
def test_approved_sql_runs_on_mysql_one_statement_only(ws):
    owner, tid = ws
    cid = pgt.my(owner, tid, pgt.MY_PASSWORD)["id"]
    t = "zz_test_sql_" + uuid.uuid4().hex[:8]

    def run(q):
        return client.post(f"/api/v1/connections/{cid}/sql", headers=h(owner, tid),
                           json={"sql": q, "confirm": "실행", "proposal_id": _propose(owner, tid, cid, q)}).json()
    try:
        r = run(f"create table {t} (id int primary key, body text)")
        assert r.get("ok"), r
        r = run(f"insert into {t} values (1, 'a'), (2, 'b')")
        assert r["ok"] and r["rowcount"] == 2
        r = run(f"update {t} set body = 'c' where id = 1; drop table {t}")
        assert (r["ok"], r["error_code"]) == (False, "VAL.INVALID_INPUT")  # the server refuses a second statement
        r = run(f"select id, body from {t} order by id")
        assert r["rows"] == [{"id": 1, "body": "a"}, {"id": 2, "body": "b"}]  # committed, and the update did not run
    finally:
        run(f"drop table if exists {t}")


@pgt.needs_mysql
def test_mysql_diagnostics_give_advice_without_statements(ws):
    owner, tid = ws
    t = "zz_test_diag_" + uuid.uuid4().hex[:8]
    pgt._mysql_session("udcp_fixture", pgt.MY_PASSWORD, f"create table fixture.{t} (a int, b int, customer_email varchar(100), "
                                                         "index ix_a (a), index ix_ab (a, b))")
    try:
        cid = pgt.my(owner, tid, pgt.MY_PASSWORD)["id"]
        r = client.post(f"/api/v1/connections/{cid}/tuning/scan", headers=h(owner, tid))
        assert r.status_code == 200, r.text
        mine = {x["title"] for x in r.json()["recommendations"] if x["target"] == f"fixture.{t}"}
        assert {"기본키 없음", "겹치는 인덱스", "개인정보로 보이는 열"} <= mine
        recs = r.json()["recommendations"]
        assert any(x["title"] == "암호화하지 않은 연결" for x in recs)
        assert all(x["sql"] is None and not x["applicable"] for x in recs)  # advice only on MySQL
    finally:
        pgt._mysql_session("udcp_fixture", pgt.MY_PASSWORD, f"drop table if exists fixture.{t}")
