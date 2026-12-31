"""Ontology manager (ADR-0019) against real Postgres, object store and worker. Only the AI provider is mocked."""
import json
import threading
import uuid
from contextlib import closing
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from sqlalchemy import text

import idp
from test_apitokens import bearer
from test_datasets import base, client, ws  # noqa: F401  (fixtures)
from test_members import h, workspace
from test_truncated import db, make, refresh
from udcp import datasets, objindex, ontology_jobs, worker
from udcp.assistant import PROVIDERS
from udcp.db import tenant_session
from udcp.errors import UdcpError
from udcp.ontology_model import Derived, ObjectType, Property, Rule
from udcp.ontology_sql import View, compare, key_parts, key_problems, key_text
from udcp.pipelines import _match
from udcp.provisioning import system_engine

API = "/api/v1/ontology"
CUSTOMERS = "select * from (values (1, '김하나', 'a@corp.example', 'gold'), (2, '이두리', 'b@corp.example', 'silver'), (3, '박세찬', 'c@corp.example', 'gold')) t(customer_id, customer_name, email, grade)"
ORDERS = """select * from (values (10, 1, '접수', 100, '2026-12-01', '2026-12-03'), (11, 1, '승인', 200, '2026-12-02', '2026-12-04'),
 (12, 2, '승인', 300, '2026-12-03', '2026-12-05'), (13, 2, '접수', 50, '2026-12-04', '2026-12-05'),
 (14, 3, '접수', 70, '2026-12-05', '2026-12-06'), (15, null, '승인', 10, '2026-12-06', '2026-12-07'))
 t(order_id, customer_id, status, amount, ordered_at, shipped_at)"""


def jobs(*kinds) -> list[dict]:
    """Run the real worker over the queued ontology jobs; their results in order."""
    out = []
    while (j := worker.claim(kinds or ("ontology.extract", "ontology.validate", "ontology.bind"))) is not None:
        state = worker.run(j)
        with system_engine().begin() as s:
            out.append({"kind": j.kind, "state": state, **(s.execute(text("select result from platform.jobs where id = :i"), {"i": j.id}).scalar() or {})})
    return out


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def code(r) -> str:
    return r.json()["error_code"]


def member(tid, role) -> idp.User:
    u = idp.User()
    with system_engine().begin() as s:
        s.execute(text("insert into platform.memberships (tenant_id, user_sub, email, role) values (:t, :u, :e, :r)"),
                  {"t": tid, "u": u.id, "e": u.email, "r": role})
    return u


def reshape(u, tid, did, sql) -> None:
    """The source table changes and the dataset is refreshed."""
    with system_engine().begin() as s:
        s.execute(text("update platform.datasets set source = jsonb_set(source, '{sql}', to_jsonb(cast(:q as text))) where id = :d"), {"q": sql, "d": did})
    refresh(u, tid, did)


def extracted(u, tid, **body) -> dict:
    ok(client.post(f"{API}/extract", headers=h(u, tid), json=body), 202)
    run = jobs()[-1]
    assert run["state"] == "COMPLETED", run
    return ok(client.get(f"{API}/draft", headers=h(u, tid)))


def items(draft, kind) -> list[dict]:
    return [i for i in draft["items"] if i["kind"] == kind]


def decide(u, tid, item, what="accept", status=200):
    return ok(client.post(f"{API}/draft/items/{item['id']}/{what}", headers=h(u, tid), json={"row_version": item["row_version"]}), status)


def checked(u, tid) -> dict:
    ok(client.post(f"{API}/draft/validate", headers=h(u, tid)), 202)
    assert jobs()[-1]["state"] == "COMPLETED"
    return ok(client.get(f"{API}/draft", headers=h(u, tid)))


def publish(u, tid) -> dict:
    d = checked(u, tid)
    assert d["state"] == "READY", d["validation"]
    return ok(client.post(f"{API}/draft/publish", headers=h(u, tid), json={"row_version": d["row_version"]}))


@pytest.fixture
def shop(ws, monkeypatch):  # noqa: F811
    """customers and orders, extracted without any AI key."""
    for _, _, env in PROVIDERS.values():
        for name in env.split(","):
            monkeypatch.delenv(name, raising=False)
    u, tid = ws()
    cid = db(u, tid, monkeypatch)
    c = make(u, tid, connection_id=cid, name="customers", sql=CUSTOMERS)
    o = make(u, tid, connection_id=cid, name="orders", sql=ORDERS)
    return SimpleNamespace(u=u, tid=tid, cid=cid, customers=c, orders=o)


@pytest.fixture
def live(shop):
    d = extracted(shop.u, shop.tid)
    for i in [*items(d, "object"), *items(d, "link")]:
        decide(shop.u, shop.tid, i)
    publish(shop.u, shop.tid)
    return shop


def test_extract_approve_check_publish_and_read(shop):
    u, tid = shop.u, shop.tid
    assert ok(client.get(API, headers=h(u, tid))) | {"limits": 0} == {"version": None, "definition": None, "bindings": [], "limits": 0}
    assert ok(client.get(f"{API}/draft", headers=h(u, tid))) is None
    assert client.get(f"{API}/objects/order", headers=h(u, tid)).status_code == 404
    d = extracted(u, tid)  # ai defaults to true; no key is set anywhere
    run = ok(client.get(f"{API}/runs", headers=h(u, tid)))[0]
    assert run["kind"] == "ontology.extract" and run["result"]["ai"]["error_code"] == "AI.NOT_CONFIGURED" and run["result"]["proposed"] == 3
    objs = {i["proposed"]["api_name"]: i for i in items(d, "object")}
    assert {n: (i["proposed"]["label"], i["proposed"]["key"]) for n, i in objs.items()} == {
        "customer": ("고객", ["customer_id"]), "order": ("주문", ["order_id"])}
    link = items(d, "link")[0]
    assert link["evidence"]["verified"] is True and (link["evidence"]["rows"], link["evidence"]["matched"]) == (5, 5)
    assert d["definition"]["object_types"] == []  # nothing counts before a person says so

    viewer, editor = member(tid, "viewer"), member(tid, "editor")
    try:
        accept = f"{API}/draft/items/{objs['order']['id']}/accept"
        assert client.post(accept, headers=h(viewer, tid), json={"row_version": 1}).status_code == 403
        assert client.post(f"{API}/extract", headers=h(viewer, tid), json={}).status_code == 403
        assert code(client.post(f"{API}/draft/items/{link['id']}/accept", headers=h(editor, tid), json={"row_version": 1})) == "VAL.ONTOLOGY_LINK_TARGET"
        got = decide(editor, tid, objs["order"])
        assert got["item"]["state"] == "ACCEPTED" and got["draft"]["state"] == "DRAFT"
        assert code(client.post(accept, headers=h(editor, tid), json={"row_version": 1})) == "CONFLICT.CONCURRENT_UPDATE"
        final = objs["customer"]["proposed"] | {"label": "단골"}
        put = f"{API}/draft/items/{objs['customer']['id']}"
        assert client.put(put, headers=h(viewer, tid), json={"row_version": 1, "final": final}).status_code == 403
        assert ok(client.put(put, headers=h(editor, tid), json={"row_version": 1, "final": final}))["item"]["state"] == "EDITED"
        decide(editor, tid, link)
        now = ok(client.get(f"{API}/draft", headers=h(editor, tid)))
        assert code(client.post(f"{API}/draft/publish", headers=h(u, tid), json={"row_version": now["row_version"]})) == "VAL.ONTOLOGY_NOT_CHECKED"
        ready = checked(editor, tid)
        assert ready["state"] == "READY" and ready["validation"]["links"][0]["matched"] == 5
        assert client.post(f"{API}/draft/publish", headers=h(editor, tid), json={"row_version": ready["row_version"]}).status_code == 403
        pub = ok(client.post(f"{API}/draft/publish", headers=h(u, tid), json={"row_version": ready["row_version"]}))
        assert pub["version"]["state"] == "PUBLISHED" and {b["truncated"] for b in pub["bindings"]} == {False}

        def get(path, who=viewer):
            return client.get(f"{API}/objects/{path}", headers=h(who, tid))
        page = ok(get("order?limit=2&sort=-amount&where=amount:gt:20"))
        assert [i["key"] for i in page["items"]] == ["12", "11"] and page["total"] == 5 and page["truncated"] is False
        rest = ok(get(f"order?limit=2&sort=-amount&where=amount:gt:20&cursor={page['next_cursor']}"))
        assert [i["key"] for i in rest["items"]] == ["10", "14"]
        assert code(get(f"order?cursor=2.{'0' * 24}")) == "CONFLICT.CURSOR_EXPIRED"
        assert get("order?where=nope:eq:1").status_code == 422 and get("order?where=amount:drop:1").status_code == 422
        assert get("nope").status_code == 404 and get("order/99").status_code == 404
        one = ok(get("customer/1"))
        assert one["title"] == "김하나" and one["links"][0]["direction"] == "from" and one["links"][0]["many"] is True
        name = one["links"][0]["link"]
        mine = ok(get(f"customer/1/links/{name}"))
        assert [i["key"] for i in mine["items"]] == ["10", "11"] and mine["verified"] is True and mine["object_type"] == "order"
        assert [i["key"] for i in ok(get(f"order/12/links/{name}"))["items"]] == ["2"]
        assert ok(get(f"order/15/links/{name}"))["items"] == []  # no customer on this order
    finally:
        viewer.delete()
        editor.delete()


def test_another_workspace_and_other_tokens_see_nothing(live, ws):  # noqa: F811
    u, tid = live.u, live.tid
    stranger, other = ws()
    for t in ("ontology_versions", "ontology_proposal_items", "ontology_bindings"):
        with tenant_session(uuid.UUID(other)) as s:
            assert s.execute(text(f"select count(*) from platform.{t} where tenant_id = :t"), {"t": tid}).scalar() == 0
        with tenant_session(uuid.UUID(tid)) as s:
            assert s.execute(text(f"select count(*) from platform.{t}")).scalar() > 0
    item = ok(client.get(f"{API}/versions", headers=h(u, tid)))[0]["id"]
    assert client.get(f"{API}/versions/{item}", headers=h(stranger, other)).status_code == 404
    assert client.get(f"{API}/objects/order/10", headers=h(stranger, other)).status_code == 404
    assert client.get(f"{API}/objects/order/10", headers=h(stranger, tid)).status_code == 403

    def token(who, t, **body):
        return ok(client.post("/api/v1/api-tokens", headers=h(who, t), json={"name": "t", **body}), 201)["token"]
    reader, theirs = token(u, tid, scopes=["ontology"]), token(stranger, other, scopes=["ontology"])
    narrow, wide = token(u, tid, scopes=["briefs"]), token(u, tid, role="editor")
    assert ok(client.get(f"{API}/objects/order/10", headers=bearer(reader)))["properties"]["amount"] == 100
    assert client.get(f"{API}/objects/order/10", headers=bearer(theirs)).status_code == 404
    assert client.get(f"{API}/objects/order/10", headers=bearer(theirs, tid)).status_code == 403
    assert client.get(f"{API}/objects/order/10", headers=bearer(narrow)).status_code == 403
    assert client.get("/api/v1/datasets", headers=bearer(reader)).status_code == 403
    for method, path in (("GET", "/draft"), ("POST", "/draft"), ("POST", "/extract"), ("POST", "/draft/validate"), ("DELETE", "/draft"), ("GET", "/versions")):
        assert client.request(method, API + path, headers=bearer(wide), json={}).status_code == 403, path
    doc = ok(client.get(f"{API}/openapi.json", headers=bearer(reader)))
    assert doc["openapi"] == "3.1.0" and "/ontology/objects/order/{key}" in doc["paths"]
    assert doc["components"]["schemas"]["order"]["properties"]["properties"]["properties"]["amount"]["type"] == ["integer", "null"]


def test_a_removed_column_keeps_the_earlier_version_and_it_is_never_pruned(live, monkeypatch):
    u, tid = live.u, live.tid
    monkeypatch.setattr(datasets, "KEEP_VERSIONS", 1)

    def state():
        b = next(b for b in ok(client.get(API, headers=h(u, tid)))["bindings"] if b["dataset_id"] == live.orders)
        return b["dataset_version_id"], b["error_code"], b["newer_data"]
    first = state()[0]
    reshape(u, tid, live.orders, "select 10 as order_id, 1 as customer_id, '접수' as status")
    assert jobs() == [{"kind": "ontology.bind", "state": "COMPLETED", "moved": 0, "refused": ["SCHEMA.MISMATCH"]}]
    assert state() == (first, "SCHEMA.MISMATCH", True)
    objindex.forget(f"data/{tid}/{live.orders}/{first}.jsonl.gz")  # a restart: read again from the object store
    assert ok(client.get(f"{API}/objects/order/12", headers=h(u, tid)))["properties"]["amount"] == 300
    reshape(u, tid, live.orders, ORDERS.replace("(11, 1", "(10, 1"))
    jobs()
    assert state()[:2] == (first, "DATA.DUPLICATE")
    reshape(u, tid, live.orders, ORDERS.replace("300", "301"))
    jobs()
    assert state()[0] != first and state()[1:] == (None, False)
    assert ok(client.get(f"{API}/objects/order/12", headers=h(u, tid)))["properties"]["amount"] == 301
    r = client.delete(f"/api/v1/datasets/{live.orders}", headers=h(u, tid))
    assert code(r) == "CONFLICT.USED_BY_ONTOLOGY"
    exported = ok(client.get("/api/v1/tenants/current/export", headers=h(u, tid)))
    assert len(exported["ontology"]["definition"]["object_types"]) == 2 and "김하나" not in json.dumps(exported["ontology"], ensure_ascii=False)


def test_publishing_during_a_bind_check_leaves_no_stale_binding(live, monkeypatch):
    """The new data has unique ids but a repeated email. The old definition (key: id) would accept it; the one published
    while the check runs (key: email) must not."""
    u, tid = live.u, live.tid
    draft = ok(client.post(f"{API}/draft", headers=h(u, tid), json={}), 201)
    d = draft["definition"]
    d["link_types"] = []
    d["object_types"] = [o | {"key": ["email"]} for o in d["object_types"] if o["api_name"] == "customer"]
    ok(client.put(f"{API}/draft", headers=h(u, tid), json={"row_version": draft["row_version"], "definition": d}))
    ready = checked(u, tid)
    assert ready["state"] == "READY"
    before = {b["object_type_id"]: b["dataset_version_id"] for b in ok(client.get(API, headers=h(u, tid)))["bindings"]}
    real, seen = ontology_jobs._check_object, []

    def check_while_someone_publishes(t, definition, o, v):
        out = real(t, definition, o, v)
        if not seen:
            ok(client.post(f"{API}/draft/publish", headers=h(u, tid), json={"row_version": ready["row_version"]}))
        seen.append((o.key, bool(out[0])))
        return out
    monkeypatch.setattr(ontology_jobs, "_check_object", check_while_someone_publishes)
    reshape(u, tid, live.customers, CUSTOMERS.replace("b@corp", "a@corp"))
    jobs()
    assert seen[:2] == [(["customer_id"], False), (["email"], True)]
    now = ok(client.get(API, headers=h(u, tid)))
    assert now["version"]["version_no"] == 2 and len(now["bindings"]) == 1  # the order binding went with its object type
    b = now["bindings"][0]
    assert b["error_code"] == "DATA.DUPLICATE" and b["dataset_version_id"] == before[b["object_type_id"]]


def test_a_key_is_checked_on_every_row(ws, monkeypatch):  # noqa: F811
    """The profile stops counting different values at 10,000; the only repeated id is on row 12,000."""
    u, tid = ws()
    cid = db(u, tid, monkeypatch)
    monkeypatch.setattr(datasets, "DB_ROWS", 20_000)
    did = make(u, tid, connection_id=cid, name="orders",
               sql="select case when g = 12000 then 1 else g end as order_id, g as seq from generate_series(1, 12000) g")
    d = extracted(u, tid, ai=False)
    got = items(d, "object")[0]
    assert "order_id" not in got["proposed"]["key"]
    o = got["proposed"] | {"key": ["order_id"]}
    ok(client.put(f"{API}/draft/items/{got['id']}", headers=h(u, tid), json={"row_version": 1, "final": o}))
    v = checked(u, tid)
    assert v["state"] == "DRAFT" and [(e["code"], e["count"]) for e in v["validation"]["errors"]] == [("DATA.DUPLICATE", 1)]
    assert did


def test_cut_data_marks_links_unverified(ws, monkeypatch):  # noqa: F811
    u, tid = ws()
    cid = db(u, tid, monkeypatch)
    make(u, tid, connection_id=cid, name="customers", sql=CUSTOMERS)
    monkeypatch.setattr(datasets, "DB_ROWS", 4)
    make(u, tid, connection_id=cid, name="orders", sql=ORDERS)
    d = extracted(u, tid, ai=False)
    link = items(d, "link")[0]
    assert link["evidence"]["verified"] is False
    for i in [*items(d, "object"), link]:
        decide(u, tid, i)
    v = checked(u, tid)["validation"]
    assert v["ok"] and v["links"][0]["verified"] is False and "DATA.TRUNCATED" in {w["code"] for w in v["warnings"]}
    publish(u, tid)
    got = ok(client.get(f"{API}/objects/customer/1/links/{link['proposed']['api_name']}", headers=h(u, tid)))
    assert got["verified"] is False and got["truncated"] is True
    with system_engine().begin() as s:  # versions made before 0042: unknown is not whole
        s.execute(text("update platform.dataset_versions set truncated = null where tenant_id = :t"), {"t": tid})
    assert ok(client.get(f"{API}/objects/customer/1/links/{link['proposed']['api_name']}", headers=h(u, tid)))["verified"] is False


def test_undoing_an_object_reopens_what_hangs_on_it_and_names_stay_after_publishing(shop):
    u, tid = shop.u, shop.tid
    d = extracted(u, tid, ai=False)
    link = items(d, "link")[0]
    done = [decide(u, tid, i)["item"] for i in [*items(d, "object"), link]]
    customer = next(i for i in done if i["proposed"].get("api_name") == "customer")
    out = decide(u, tid, customer, "reject")
    assert out["reopened"] == [link["id"]] and out["item"]["state"] == "REJECTED"
    now = ok(client.get(f"{API}/draft", headers=h(u, tid)))
    assert now["definition"]["link_types"] == [] and len(now["definition"]["object_types"]) == 1
    again = extracted(u, tid, ai=False)  # a second run: decisions stay, the undecided link is replaced
    assert [(i["proposed"]["api_name"], i["state"]) for i in items(again, "object")] and len(items(again, "object")) == 2
    assert len(items(again, "link")) == 1 and items(again, "link")[0]["id"] != link["id"]
    decide(u, tid, out["item"], "accept")
    decide(u, tid, items(again, "link")[0])
    publish(u, tid)
    draft = ok(client.post(f"{API}/draft", headers=h(u, tid), json={}), 201)
    assert code(client.post(f"{API}/draft", headers=h(u, tid), json={})) == "CONFLICT.DRAFT_EXISTS"
    body = {"row_version": draft["row_version"], "definition": json.loads(json.dumps(draft["definition"]))}
    body["definition"]["object_types"][0]["api_name"] = "renamed"
    assert code(client.put(f"{API}/draft", headers=h(u, tid), json=body)) == "VAL.ONTOLOGY_NAME_FIXED"
    body["definition"]["object_types"][0]["api_name"] = body["definition"]["object_types"][1]["api_name"]
    assert code(client.put(f"{API}/draft", headers=h(u, tid), json=body)) == "VAL.ONTOLOGY_NAME_TAKEN"
    ok(client.delete(f"{API}/draft", headers=h(u, tid)), 204)
    assert ok(client.get(API, headers=h(u, tid)))["version"]["version_no"] == 1


def test_ai_words_are_kept_only_where_they_fit_the_data(shop, monkeypatch):
    """MOCK: a fake Chat Completions server stands in for the provider."""
    import test_assistant as ta
    from udcp import assistant
    u, tid = shop.u, shop.tid
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ta.FakeOpenAI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("GEMINI_API_KEY", "operator-mock-key")
    monkeypatch.setenv("UDCP_AI_GEMINI_URL", f"http://127.0.0.1:{srv.server_address[1]}/v1")
    monkeypatch.setattr(assistant, "FREE_MODEL", "gemini:gemini-mock")
    ta.SCRIPT.clear()
    ta.SEEN.clear()
    try:
        d = extracted(u, tid)  # the script is empty: the provider drops the connection, the rules' result stays
        assert len(items(d, "object")) == 2 and len(items(d, "link")) == 1 and not items(d, "rule")
        run = ok(client.get(f"{API}/runs", headers=h(u, tid)))[0]["result"]["ai"]
        assert run["calls"] == 1 and run["error_code"].startswith("AI.")
        good = {"label": "출고일은 주문일 이후", "kind": "compare", "property": "shipped_at", "op": "gte", "other": "ordered_at"}
        false = {"label": "금액은 천 이상", "kind": "range", "property": "amount", "min": 1000}  # every row breaks it
        ta.SCRIPT.append(ta.chat_msg("```json\n" + json.dumps({"objects": [
            {"api_name": "order", "label": "주문서", "description": "고객이 낸 주문입니다.",
             "properties": [{"api_name": "amount", "label": "주문 금액", "unit": "원"}, {"api_name": "ghost", "label": "없는 열"}],
             "derived": [{"api_name": "order_month", "label": "주문 월", "type": "string", "derived": {"op": "month", "a": "ordered_at"}},
                         {"api_name": "bad", "label": "잘못", "type": "number", "derived": {"op": "add", "a": "status", "b": "amount"}}],
             "rules": [good, false]}]}, ensure_ascii=False) + "\n```"))
        ta.SCRIPT.append(ta.chat_msg("not json"))  # the links call: refused, the rest stays
        ta.SEEN.clear()
        d = extracted(u, tid)
        order = next(i for i in items(d, "object") if i["proposed"]["api_name"] == "order")
        props = {p["api_name"]: p for p in order["proposed"]["properties"]}
        assert order["proposed"]["label"] == "주문서" and order["evidence"]["ai"] is True
        assert (props["amount"]["label"], props["amount"]["unit"]) == ("주문 금액", "원") and "order_month" in props and "bad" not in props
        assert [(i["origin"], i["proposed"]["rule"]["label"]) for i in items(d, "rule")] == [("ai", "출고일은 주문일 이후")]
        assert ok(client.get(f"{API}/runs", headers=h(u, tid)))[0]["result"]["ai"] == {
            "calls": 2, "dropped": 3, "error_code": "AI.INVALID_OUTPUT", "not_sent": []}
        sent = json.dumps([x["body"] for x in ta.SEEN], ensure_ascii=False)
        assert "customer_id" in sent and "corp.example" not in sent and "김하나" not in sent
        for i in [*items(d, "object"), *items(d, "rule")]:
            decide(u, tid, i)
        publish(u, tid)
        got = ok(client.get(f"{API}/objects/order/10", headers=h(u, tid)))
        assert got["properties"]["order_month"] == "2026-12" and got["violations"] == []
    finally:
        srv.shutdown()


# ---- no database -------------------------------------------------------------------------------------------------

def table(tmp_path, rows, cols, indexes=()):
    path = str(tmp_path / f"{uuid.uuid4().hex}.db")
    objindex.build((json.dumps(r) for r in rows), cols, path)
    for i in indexes:
        objindex.add_index(path, i)
    return path


def thing(props, key=("id",), rules=()):
    return ObjectType(api_name="x", label="x", dataset_id=uuid.uuid4(), key=list(key), properties=props, rules=list(rules))


def test_filters_agree_with_the_pipeline_filter(tmp_path):
    vals = [1, 2, 10, 2.5, None, -3]
    texts = ["가", "나", "가나", None, "ABC", "10"]
    path = table(tmp_path, [{"n": a, "s": b} for a, b in zip(vals, texts)], ["n", "s"])
    with closing(objindex.connect(path)) as con:
        for col, ptype, data, wants in (("c0", "number", vals, ["2", "2.5", "0"]), ("c1", "string", texts, ["가", "10", "abc", "나"])):
            for want in wants:
                for op in ("eq", "ne", "gt", "gte", "lt", "lte", "contains", "empty", "not_empty"):
                    sql, args = compare(col, ptype, op, want)
                    got = [r[0] for r in con.execute(f"select rowid - 1 from t where {sql} order by 1", args)]
                    exp = [i for i, v in enumerate(data) if _match(v, op, want) and not (v is None and op in ("gt", "gte", "lt", "lte"))]
                    assert got == exp, (ptype, op, want)


def test_keys_travel_in_urls_and_lookups_use_the_index(tmp_path):
    raw = ("a/b", "c|d~1", 5)
    assert "/" not in key_text(raw) and key_parts(key_text(raw), 3) == ["a/b", "c|d~1", "5"] and quote(key_text(raw))
    with pytest.raises(UdcpError):
        key_parts("a|b", 1)
    path = table(tmp_path, [{"id": i, "d": f"2026-12-{i % 28 + 1:02d}", "v": i} for i in range(500)], ["id", "d", "v"], [(0,)])
    v = View(thing([Property(api_name="id", label="i", source_column="id", type="integer"),
                    Property(api_name="v", label="v", source_column="v", type="integer"),
                    Property(api_name="twice", label="t", type="number", derived=Derived(op="mul", a="v", value=2))],
                   rules=[Rule(label="작게", kind="range", property="v", max=400)]), ["id", "d", "v"])
    with closing(objindex.connect(path)) as con:
        plan = []
        con.set_trace_callback(plan.append)
        got, total = v.fetch(con, eq=[("id", "450")])
        con.set_trace_callback(None)
        assert total == 1 and got[0]["properties"] == {"id": 450, "v": 450, "twice": 900} and got[0]["violations"][0]["label"] == "작게"
        steps = [r[3] for q in plan for r in con.execute("explain query plan " + q)]
        assert any("USING INDEX i0" in s or "USING COVERING INDEX i0" in s for s in steps) and not any(s.startswith("SCAN t") for s in steps)
        assert key_problems(con, [0]) == (0, 0) and key_problems(con, [1])[1] == 28
        with pytest.raises(Exception):  # the file is opened read-only
            con.execute("create table evil (a)")


def test_index_limits(monkeypatch, tmp_path):
    for rows, cols in ((50_001, "a"), (40_001, "abcdefghij")):
        with pytest.raises(UdcpError) as e:
            objindex.path_of("data/x/y.jsonl.gz", rows, list(cols))
        assert e.value.code == "VAL.ONTOLOGY_DATA_TOO_BIG"
    monkeypatch.setattr(objindex.storage, "get", lambda k: b'{"a": 1}\n{"a": 2}')
    with datasets.HEAVY, pytest.raises(UdcpError) as e:
        objindex.path_of("data/x/busy.jsonl.gz", 2, ["a"], wait=0.01)
    assert e.value.code == "RES.CPU_THROTTLED"
    monkeypatch.setattr(objindex, "DISK_BYTES", 1)
    one, two = objindex.path_of("data/x/1.jsonl.gz", 2, ["a"]), objindex.path_of("data/x/2.jsonl.gz", 2, ["a"], [("a",)])
    with pytest.raises(UdcpError):
        objindex.connect(one)  # the older one made room
    objindex.connect(two).close()
    objindex.forget("data/x/2.jsonl.gz")
    with pytest.raises(UdcpError):
        objindex.connect(two)


def test_foreign_keys_come_from_the_catalog(shop):
    assert ontology_jobs._table_of('select * from sales."orders" where a = 1') == "sales.orders"
    assert ontology_jobs._table_of("select a, b from orders;") == "public.orders"
    for sql in ("select * from a join b on true", "select * from (select 1) x", "select * from a, b", None):
        assert ontology_jobs._table_of(sql) is None
    catalog = {"groups": [{"name": "public", "items": [
        {"name": "orders", "fks": [{"cols": ["cust"], "ref": "public.people", "ref_cols": ["id"], "on_delete": ""}]}, {"name": "people"}]}]}
    cid = uuid.UUID(shop.cid)
    with system_engine().begin() as s:
        s.execute(text("update platform.connections set catalog = cast(:c as jsonb) where id = :i"), {"c": json.dumps(catalog), "i": cid})
    a, b = uuid.uuid4(), uuid.uuid4()
    versions = {a: SimpleNamespace(connection_id=cid, source={"sql": "select * from orders"}),
                b: SimpleNamespace(connection_id=cid, source={"sql": "select * from public.people"})}
    assert ontology_jobs._foreign_keys(uuid.UUID(shop.tid), versions) == {a: [{"cols": ["cust"], "ref_dataset": b, "ref_cols": ["id"]}]}
    assert ontology_jobs._foreign_keys(uuid.UUID(workspace(shop.u)), versions) == {}


def test_state_never_changes_outside_the_state_machine(live):
    with pytest.raises(Exception, match="state"), tenant_session(uuid.UUID(live.tid)) as s:
        s.execute(text("update platform.ontology_versions set state = 'RETIRED' where state = 'PUBLISHED'"))
