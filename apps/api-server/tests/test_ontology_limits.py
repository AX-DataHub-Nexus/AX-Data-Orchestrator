"""Limits, locks and grants of the ontology manager (security and database reviews of 2026-12-30)."""
import json
import os
import random
import threading
import time
import uuid
from contextlib import closing
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, text

from test_datasets import base, client, ws  # noqa: F401  (fixtures)
from test_members import h
from test_ontology import API, ORDERS, code, decide, extracted, items, jobs, live, ok, reshape, shop, table, thing  # noqa: F401
from test_truncated import make, refresh
from udcp import datasets, objindex, ontology, ontology_jobs, ontology_model, ontology_names, profile, worker
from udcp.db import engine, tenant_session
from udcp.errors import UdcpError
from udcp.ontology_extract import Source, by_rules
from udcp.ontology_model import ColumnPair, Definition, Derived, LinkType, Property, Rule, check
from udcp.ontology_sql import View
from udcp.provisioning import system_engine


def prop(name, col=None, **k):
    return Property(api_name=name, label=name, source_column=col, type="string", **k)


def refused(d: Definition) -> str:
    with pytest.raises(UdcpError) as e:
        check(d)
    return e.value.code


def column(name, **k):
    return {"name": name, "type": "string", "null_rate": 0, "distinct": 10, "min": None, "max": None, **k}


# ---- limits a person meets when saving, not when reading ---------------------------------------------------------

def test_derived_text_and_count_are_refused_when_the_draft_is_saved(shop):  # noqa: F811
    d = extracted(shop.u, shop.tid, ai=False)
    order = next(i for i in items(d, "object") if i["proposed"]["api_name"] == "order")

    def put(derived):
        final = order["proposed"] | {"properties": [*order["proposed"]["properties"], *derived]}
        return client.put(f"{API}/draft/items/{order['id']}", headers=h(shop.u, shop.tid), json={"row_version": 1, "final": final})

    def join(value, op="concat", a="status"):
        return {"label": "가", "type": "string", "derived": {"op": op, "a": a, "value": value}}
    r = put([join("가" * 201) | {"api_name": "d"}])
    assert code(r) == "VAL.ONTOLOGY_DERIVED_LIMIT" and "200자" in r.text
    assert code(put([join("가" * 200) | {"api_name": f"d{i}"} for i in range(21)])) == "VAL.ONTOLOGY_DERIVED_LIMIT"
    assert code(put([join(2**63, "add", "amount") | {"api_name": "d"}])) == "VAL.ONTOLOGY_DERIVED_LIMIT"  # SQLite cannot bind it
    ok(put([join("가" * 200) | {"api_name": f"d{i}"} for i in range(20)]))


def test_an_answer_stops_growing(tmp_path):
    path = table(tmp_path, [{"id": i, "a": "x" * 50_000} for i in range(200)], ["id", "a"])
    v = View(thing([prop("id", "id"), prop("a", "a"),
                    *[prop(f"d{i}", derived=Derived(op="concat", a="a", b="a")) for i in range(20)]]), ["id", "a"])
    with closing(objindex.connect(path)) as con:
        with pytest.raises(UdcpError) as e:
            v.fetch(con, sort="-d3", limit=200)
        assert e.value.code == "VAL.ONTOLOGY_PAGE_TOO_BIG"
        got, total = v.fetch(con, sort="-id", limit=1, offset=1)
        assert (got[0]["key"], total) == ("198", 200)


def test_a_cell_too_long_is_refused_when_the_index_is_built(tmp_path):
    with pytest.raises(UdcpError) as e:
        table(tmp_path, [{"id": 1, "a": "x" * (objindex.CELL + 1)}], ["id", "a"])
    assert e.value.code == "VAL.ONTOLOGY_CELL_TOO_BIG"
    cols = ["id", *(f"c{i}" for i in range(4))]  # a row over VALUE_BYTES of cells that each fit is still readable
    path = table(tmp_path, [dict.fromkeys(cols, "😀" * objindex.CELL)], cols)
    with closing(objindex.connect(path)) as con:
        o = thing([prop("id", "id"), prop("two", derived=Derived(op="concat", a="id", b="id"))])
        assert len(View(o, cols).fetch(con)[0][0]["properties"]["two"]) == 2 * objindex.CELL
        assert con.execute("select length(c4) from t").fetchone()[0] == objindex.CELL


def test_rules_allowed_values_and_link_columns_are_capped(tmp_path):
    def allowed(n):
        return [Rule(label="r", kind="allowed", property="b", values=[str(i * 100 + j) for j in range(100)]) for i in range(n)]
    props = [prop("id", "id"), prop("b", "b")]
    full = thing(props, rules=allowed(50))  # 5,000 values, two variables each
    check(Definition(object_types=[full]))
    with closing(objindex.connect(table(tmp_path, [{"id": 1, "b": "x"}], ["id", "b"]))) as con:
        assert len(View(full, ["id", "b"]).fetch(con)[0][0]["violations"]) == 50
    assert refused(Definition(object_types=[thing(props, rules=allowed(51))])) == "VAL.ONTOLOGY_TOO_BIG"

    def many(n, k):
        return [thing([prop("id", "id")], rules=[Rule(label="r", kind="required", property="id")] * n).model_copy(update={"api_name": f"o{i}"})
                for i in range(k)]
    check(Definition(object_types=many(250, 4)))
    assert refused(Definition(object_types=many(251, 4))) == "VAL.ONTOLOGY_TOO_BIG"
    d = Definition(object_types=many(400, 1))
    d.object_types[0].rules.append(d.object_types[0].rules[0])  # accepting a rule appends: this once made the draft unreadable
    assert refused(d) == "VAL.ONTOLOGY_TOO_BIG"
    a, b = thing([prop("id", "id"), *[prop(f"c{i}", f"c{i}") for i in range(20)]]), thing([prop("id", "id")])
    b.api_name = "y"
    links = [LinkType(api_name=f"l{i}", label="l", from_id=a.id, to_id=b.id, on=[ColumnPair(from_column=f"c{i}", to_column="id")])
             for i in range(20)]
    check(Definition(object_types=[a, b], link_types=links[:19]))
    assert refused(Definition(object_types=[a, b], link_types=links)) == "VAL.ONTOLOGY_TOO_BIG"


def test_a_definition_is_limited_in_bytes_and_so_are_edited_proposals(shop, monkeypatch):  # noqa: F811
    o = thing([Property(api_name=f"p{i}", label="가" * 100, description="가" * 500, source_column="id", type="string") for i in range(200)])
    d = Definition(object_types=[o, o])
    assert len(d.model_dump_json()) < ontology_model.MAX_DEFINITION < len(d.model_dump_json().encode())
    with pytest.raises(UdcpError) as e:
        ontology.dump(d)
    assert e.value.code == "VAL.ONTOLOGY_TOO_BIG"
    u, tid = shop.u, shop.tid
    a, b = items(extracted(u, tid, ai=False), "object")
    sizes = [len(json.dumps(i["proposed"], ensure_ascii=False).encode()) for i in (a, b)]
    monkeypatch.setattr(ontology, "MAX_DEFINITION", sum(sizes) - 100)  # room for either, not for both
    path = f"{API}/draft/items/"
    row = ok(client.put(path + a["id"], headers=h(u, tid), json={"row_version": 1, "final": a["proposed"]}))["draft"]["row_version"]
    ok(client.put(f"{API}/draft", headers=h(u, tid), json={"row_version": row, "definition": {}}))  # the item keeps its copy
    assert code(client.put(path + b["id"], headers=h(u, tid), json={"row_version": 1, "final": b["proposed"]})) == "VAL.ONTOLOGY_TOO_BIG"


def test_proposals_that_cannot_fit_one_definition_are_reported_not_stored():
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    objs = [{"kind": "object", "proposed": {"id": i, "dataset_id": i, "x": "가" * n}, "evidence": {"dataset": i}} for i, n in ((a, 10), (b, 1000))]
    link = {"kind": "link", "proposed": {"from_id": a, "to_id": b}, "evidence": {}}
    skipped = []
    assert ontology_jobs._fitting([*objs, link], skipped, 1000) == objs[:1]
    assert skipped == [{"dataset_id": b, "name": b, "error_code": "VAL.ONTOLOGY_TOO_BIG"}]


# ---- time ----------------------------------------------------------------------------------------------------------

def test_long_column_names_are_read_quickly_and_skipped_not_fatal(tmp_path):
    r = random.Random(1)
    long = "".join(chr(0xAC00 + r.randrange(11172)) for _ in range(4000))
    t = time.process_time()
    ontology_names.words(long)
    assert time.process_time() - t < 0.5
    assert ontology_names.words("고객번호") == ["customer", "no"]
    path = table(tmp_path, [{"id": f"x{i}", long: "v"} for i in range(10)], ["id", long])
    item = by_rules([Source(uuid.uuid4(), "주문", uuid.uuid4(), [column("id"), column(long)], 10, False, path)])[0]
    assert [p["source_column"] for p in item["proposed"]["properties"]] == ["id"] and item["proposed"]["key"] == ["id"]
    assert item["evidence"]["skipped_columns"] == [long[:60]]


def test_index_builds_for_requests_are_limited_per_workspace(monkeypatch):
    monkeypatch.setattr(objindex.storage, "get", lambda k: b'{"a": 1}')
    monkeypatch.setattr(objindex, "BUILDS_PER_HOUR", 2)
    tid = uuid.uuid4()
    keys = [f"data/{tid}/{i}.jsonl.gz" for i in range(3)]
    try:
        for k in (keys[0], keys[1], keys[0]):  # a file that is there costs nothing
            objindex.path_of(k, 1, ["a"])
        with pytest.raises(UdcpError) as e:
            objindex.path_of(keys[2], 1, ["a"])
        assert e.value.code == "RATE.LIMITED" and datasets.HEAVY.acquire(timeout=1)
        datasets.HEAVY.release()
        objindex.path_of(keys[2], 1, ["a"], wait=None)  # the worker is bounded by its own budget
    finally:
        for k in keys:
            objindex.forget(k)


def test_a_check_over_its_time_ends_once_with_a_reason(shop, tmp_path, monkeypatch):  # noqa: F811
    path = table(tmp_path, [{"a": i} for i in range(3000)], ["a"])
    t = time.monotonic()
    with pytest.raises(UdcpError) as e, objindex.budget(t + 0.2), closing(objindex.connect(path)) as con:
        con.execute("select count(*) from t a, t b, t c").fetchone()
    assert e.value.code == "VAL.ONTOLOGY_TOO_SLOW" and time.monotonic() - t < 5
    u, tid = shop.u, shop.tid
    for i in items(extracted(u, tid, ai=False), "object"):
        decide(u, tid, i)
    monkeypatch.setattr(ontology_jobs, "BUDGET", -1)
    for start in ("draft/validate", "extract"):
        ok(client.post(f"{API}/{start}", headers=h(u, tid), json={}), 202)
        assert [(j["state"], j["error_code"]) for j in jobs()] == [("FAILED", "VAL.ONTOLOGY_TOO_SLOW")]
    assert "시간" in ok(client.get(f"{API}/runs", headers=h(u, tid)))[0]["error_message"]
    assert jobs() == []


def test_links_on_values_alone_are_tried_a_limited_number_of_times(tmp_path, monkeypatch):
    from udcp import ontology_extract
    cols = ["코드", "가나", "다라", "마바"]
    path = table(tmp_path, [dict.fromkeys(cols, f"v{i}") for i in range(10)], cols)
    sources = [Source(uuid.uuid4(), n, uuid.uuid4(), [column(c) for c in cols], 10, False, path) for n in ("하나", "두리", "세찬")]
    tried = []
    monkeypatch.setattr(ontology_extract, "inclusion", lambda *a: tried.append(1) or (10, 0))

    def count(limit):
        tried.clear()
        monkeypatch.setattr(ontology_extract, "VALUE_LINKS", limit)
        by_rules(sources)
        return len(tried)
    assert count(4) == count(0) + 4 < count(200)


# ---- what leaves the process ---------------------------------------------------------------------------------------

def test_a_read_loads_the_definition_once(live):  # noqa: F811
    seen = []

    def hear(conn, cur, sql, params, ctx, many):
        if "ontology_versions" in sql:
            seen.append(sql)
    ontology._parsed.cache_clear()
    event.listen(engine, "before_cursor_execute", hear)
    try:
        for _ in range(3):
            ok(client.get(f"{API}/objects/order/10", headers=h(live.u, live.tid)))
        ok(client.get(f"{API}/versions", headers=h(live.u, live.tid)))
    finally:
        event.remove(engine, "before_cursor_execute", hear)
    assert sum("definition::text" in q for q in seen) == 1 and not any("*" in q for q in seen)
    assert ontology._parsed.cache_info().maxsize <= 4


def test_personal_columns_are_known_by_name_and_give_no_examples(tmp_path):
    cols = ["id", "주민등록번호"]
    path = table(tmp_path, [{"id": f"x{i}", "주민등록번호": f"90010{i % 2}-1234567"} for i in range(10)], cols)
    fields = [column("id"), column("주민등록번호", distinct=2)]  # profiled before the name rule: no pii mark
    p = by_rules([Source(uuid.uuid4(), "직원", uuid.uuid4(), fields, 10, False, path)])[0]["proposed"]
    assert [q["pii"] for q in p["properties"]] == [False, True] and "900100" not in json.dumps(p)
    rule = Rule(label="r", kind="allowed", property="b", values=["010-1234-5678"])
    assert "examples" not in ontology._prop_schema(prop("b", "b", pii=True), [rule])
    assert ontology._prop_schema(prop("b", "b"), [rule])["examples"] == ["010-1234-5678"]


# ---- locks, bindings, grants, retention ----------------------------------------------------------------------------

def _blocked() -> None:
    """Until another connection waits for an advisory lock."""
    for _ in range(100):
        with system_engine().begin() as s:
            if s.execute(text("select count(*) from pg_locks where locktype = 'advisory' and not granted")).scalar():
                return
        time.sleep(0.05)
    raise AssertionError("nobody waits")


@pytest.mark.parametrize("what", ["delete", "refresh"])
def test_dataset_changes_and_a_publish_do_not_deadlock(shop, what):  # noqa: F811
    """publish takes the workspace's ontology lock, then rows of datasets. Whoever else takes both must do the same."""
    u, tid, out = shop.u, shop.tid, {}
    did = make(u, tid, connection_id=shop.cid, name="free", sql="select 1 as id")

    def other():
        if what == "delete":
            out["r"] = client.delete(f"/api/v1/datasets/{did}", headers=h(u, tid)).status_code
        else:
            reshape(u, tid, did, "select 2 as id")
            out["r"] = 204
    with tenant_session(uuid.UUID(tid)) as s:
        ontology.lock(s, uuid.UUID(tid))
        t = threading.Thread(target=other)
        t.start()
        _blocked()
        s.execute(text("set local lock_timeout = '500ms'"))
        s.execute(text(f"select 1 from platform.datasets where id = :d for {'key share' if what == 'delete' else 'update'}"), {"d": did}).one()
    t.join(30)
    assert out == {"r": 204}


def test_a_failed_rebind_is_tried_again_by_an_unchanged_refresh(live):  # noqa: F811
    u, tid = live.u, live.tid
    reshape(u, tid, live.orders, ORDERS.replace("300", "301"))
    with system_engine().begin() as s:  # the bind ended without an answer (store down until its attempts ran out)
        s.execute(text("delete from platform.jobs where tenant_id = :t and kind = 'ontology.bind'"), {"t": tid})
    refresh(u, tid, live.orders)
    assert [j["moved"] for j in jobs()] == [1]
    refresh(u, tid, live.orders)
    assert jobs() == []  # nothing lags any more
    reshape(u, tid, live.orders, "select 1 as order_id")
    assert jobs()[0]["refused"] == ["SCHEMA.MISMATCH"]
    refresh(u, tid, live.orders)
    assert jobs() == []  # refused with a reason: the same rows would be refused again


def test_an_older_bind_does_not_undo_a_newer_one(live, monkeypatch):  # noqa: F811
    u, tid = live.u, live.tid

    def bound():
        return next(b for b in ok(client.get(API, headers=h(u, tid)))["bindings"] if b["dataset_id"] == live.orders)
    job = SimpleNamespace(tenant_id=uuid.UUID(tid), payload={"dataset_id": live.orders}, trace_id=None)
    monkeypatch.setattr(ontology_jobs, "_fence", lambda s, j: ontology.lock(s, j.tenant_id))
    real, seen = ontology_jobs._check_object, []

    def while_a_newer_one_is_bound(t, d, o, v):
        out = real(t, d, o, v)
        seen.append(v.id)
        if len(seen) == 1:
            reshape(u, tid, live.orders, ORDERS.replace("300", "302"))
            ontology_jobs.bind(job)  # another worker, newer data, done first
        return out
    reshape(u, tid, live.orders, ORDERS.replace("300", "301"))
    monkeypatch.setattr(ontology_jobs, "_check_object", while_a_newer_one_is_bound)
    ontology_jobs.bind(job)
    assert bound()["dataset_version_id"] != str(seen[0]) and bound()["newer_data"] is False


def test_roles_hold_no_more_than_the_code_uses(live):  # noqa: F811
    tables = ("ontology_versions", "ontology_proposal_items", "ontology_bindings")
    with system_engine().begin() as s:
        def has(role, table, what, col=None):
            return s.execute(text("select has_column_privilege(:r, :t, :c, :w)" if col else "select has_table_privilege(:r, :t, :w)"),
                             {"r": role, "t": f"platform.{table}", "w": what} | ({"c": col} if col else {})).scalar()
        for t in tables:
            assert [has("udcp_system", t, w) for w in ("SELECT", "DELETE", "INSERT", "UPDATE")] == [True, True, False, False], t
            assert not has("udcp_app", t, "UPDATE") and not has("udcp_app", t, "UPDATE", "tenant_id")
        assert not has("udcp_app", "ontology_versions", "UPDATE", "created_by")
        assert not has("udcp_app", "ontology_proposal_items", "UPDATE", "proposed")
        assert [has("udcp_app", t, "DELETE") for t in tables] == [True, True, True]  # finished ones only: a restrictive policy, test_ontology_next


def test_discarded_drafts_leave_at_once_and_the_sweep_is_a_backstop(live):  # noqa: F811
    u, tid = live.u, live.tid

    def states():
        with system_engine().begin() as s:
            return sorted(s.execute(text("select state from platform.ontology_versions where tenant_id = :t"), {"t": tid}).scalars())
    ok(client.post(f"{API}/draft", headers=h(u, tid), json={}), 201)
    ok(client.delete(f"{API}/draft", headers=h(u, tid)), 204)
    assert states() == ["PUBLISHED"]
    admin = create_engine(system_engine().url.set(username=os.environ["PG_ADMIN_USER"], password=os.environ["PG_ADMIN_PASSWORD"]))
    with admin.begin() as s:  # one the code before 0043 left behind, two days ago
        s.execute(text("""insert into platform.ontology_versions (tenant_id, version_no, state, definition, created_by, updated_at)
            values (:t, 90, 'DISCARDED', '{}', 'x', now() - interval '2 days')"""), {"t": tid})
    admin.dispose()
    worker.prune_tables()
    assert states() == ["PUBLISHED"]

def test_rules_follow_what_a_column_means(tmp_path):
    def source(name, rows):
        fields, path = profile.analyze(rows)[0], str(tmp_path / f"{name}.db")
        objindex.build((json.dumps(r, ensure_ascii=False) for r in rows), [f["name"] for f in fields], path)
        return Source(uuid.uuid4(), name, uuid.uuid4(), fields, len(rows), False, path)
    staff = [{"직원번호": f"E{i}", "직원명": f"직원{i % 3}", "사용여부": "Y" if i else "N"} for i in range(5)]
    lots = [{"LOT_NO": f"L{i:03d}", "EMP_NO": f"E{i % 5}", "INSP_EMP_NO": f"E{i % 4}", "수량": i, "온도": 20 + i, "층": 1 + i % 9} for i in range(60)]
    items = by_rules([source("직원", staff), source("LOT_INFO", lots)])
    got = {(p["source_column"], r["kind"]) for i in items if i["kind"] == "object" for p in i["proposed"]["properties"]
           for r in i["proposed"]["rules"] if r["property"] == p["api_name"]}
    assert got == {("직원명", "required"), ("사용여부", "required"), ("사용여부", "allowed"),  # names repeat; five rows are enough for Y/N
                   ("EMP_NO", "required"),  # a pointer: its values are the staff; the inspector may come later
                   ("수량", "required"), ("수량", "range"), ("층", "required")}  # a temperature may be missing or negative
