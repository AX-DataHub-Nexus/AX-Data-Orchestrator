"""Ontology after publishing (ADR-0019 §17): what is wrong with the data, going back, storage bounds, and questions through
the assistant. Real Postgres, object store and worker; only the AI provider is mocked."""
import json
import threading
import uuid
from http.server import ThreadingHTTPServer

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import test_assistant as ta
from test_datasets import base, client, ws  # noqa: F401  (fixtures)
from test_members import h
from test_ontology import (API, CUSTOMERS, ORDERS, checked, code, decide, extracted, items, jobs, live, member,  # noqa: F401
                           ok, publish, reshape, shop)
from udcp import assistant, ontology, ontology_ask, ontology_jobs
from udcp.auth import Principal, TenantCtx
from udcp.db import tenant_session
from udcp.errors import UdcpError
from udcp.provisioning import system_engine


def onto(u, tid) -> dict:
    return ok(client.get(API, headers=h(u, tid)))


def binding(u, tid, did) -> dict:
    return next(b for b in onto(u, tid)["bindings"] if b["dataset_id"] == did)


def listed(u, tid, what, **params) -> dict:
    return ok(client.get(f"{API}/objects/{what}", headers=h(u, tid), params=params))


# ---- quality and drift ---------------------------------------------------------------------------------------------

def test_broken_links_and_rules_are_counted_and_their_objects_listed(live):  # noqa: F811
    u, tid = live.u, live.tid
    b = binding(u, tid, live.orders)
    assert b["status"] == "ok" and [(x["rows"], x["matched"]) for x in b["quality"]["links"]] == [(5, 5)]
    # an order of a customer who is not there, and a status nobody has seen
    reshape(u, tid, live.orders, ORDERS.replace("(14, 3, '접수'", "(14, 9, '보류'"))
    jobs()
    b = binding(u, tid, live.orders)
    rule = next(i for i in b["quality"]["issues"] if i["rule_id"])
    link = next(i for i in b["quality"]["issues"] if i["code"] == "DATA.INTEGRITY_VIOLATION" and not i["rule_id"])
    assert (rule["count"], rule["property"], link["count"]) == (1, "status", 1)
    name = onto(u, tid)["definition"]["link_types"][0]["api_name"]
    assert [x["key"] for x in listed(u, tid, "order", issue=f"rule:{rule['rule_id']}")["items"]] == ["14"]
    assert [x["key"] for x in listed(u, tid, "order", issue=f"link:{name}")["items"]] == ["14"]  # 15 names no customer at all
    assert listed(u, tid, "order", issue=f"link:{name}", where="status:eq:접수")["total"] == 0
    for wrong in (f"rule:{uuid.uuid4()}", "link:nope"):
        assert client.get(f"{API}/objects/order", headers=h(u, tid), params={"issue": wrong}).status_code == 404
    assert client.get(f"{API}/objects/order", headers=h(u, tid), params={"issue": "x"}).status_code == 422
    assert client.get(f"{API}/objects/customer", headers=h(u, tid), params={"issue": f"link:{name}"}).status_code == 404
    # the customer arrives: the link starts at order, whose own data did not change
    reshape(u, tid, live.customers, CUSTOMERS.replace("(3, '박세찬'", "(9, '정다온', 'd@corp.example', 'gold'), (3, '박세찬'"))
    jobs()
    b = binding(u, tid, live.orders)
    assert b["quality"]["links"][0]["matched"] == 5 and [i["rule_id"] for i in b["quality"]["issues"]] == [rule["rule_id"]]


def test_refused_data_says_which_property_and_a_dead_check_can_be_run_again(live):  # noqa: F811
    u, tid = live.u, live.tid
    reshape(u, tid, live.orders, ORDERS.replace("amount, ordered_at", "price, ordered_at"))
    b = binding(u, tid, live.orders)
    assert b["status"] == "checking"
    jobs()
    b = binding(u, tid, live.orders)
    assert b["status"] == "refused" and [(i["code"], i["property"], i["count"]) for i in b["issues"]] == [("SCHEMA.MISMATCH", "amount", None)]
    assert b["quality"]["links"]  # still about what is served
    # the way the screen repairs it: the property reads the new column, its id and api_name stay
    d = ok(client.post(f"{API}/draft", headers=h(u, tid), json={}), 201)
    for o in d["definition"]["object_types"]:
        for p in o["properties"]:
            if p["source_column"] == "amount":
                p["source_column"] = "price"
    ok(client.put(f"{API}/draft", headers=h(u, tid), json={"row_version": d["row_version"], "definition": d["definition"]}))
    publish(u, tid)
    b = binding(u, tid, live.orders)
    assert b["status"] == "ok" and b["issues"] == [] and listed(u, tid, "order", where="amount:eq:300")["total"] == 1

    reshape(u, tid, live.orders, ORDERS.replace("amount, ordered_at", "price, ordered_at").replace("300", "301"))
    with system_engine().begin() as s:  # the check died and ran out of attempts
        s.execute(text("delete from platform.jobs where tenant_id = :t and kind = 'ontology.bind'"), {"t": tid})
    assert binding(u, tid, live.orders)["status"] == "waiting"
    again = f"{API}/bindings/{live.orders}/check"
    assert client.post(again, headers=h(member(tid, "viewer"), tid)).status_code == 403
    assert client.post(f"{API}/bindings/{uuid.uuid4()}/check", headers=h(u, tid)).status_code == 404
    first = ok(client.post(again, headers=h(u, tid)), 202)
    assert ok(client.post(again, headers=h(u, tid)), 202) == {"job_id": first["job_id"], "already_queued": True}
    assert jobs()[-1]["moved"] == 1 and binding(u, tid, live.orders)["status"] == "ok"
    # published before quality was kept: asking again counts what is served already
    with tenant_session(uuid.UUID(tid)) as s:
        s.execute(text("update platform.ontology_bindings set quality = null"))
    ok(client.post(again, headers=h(u, tid)), 202)
    jobs()
    assert binding(u, tid, live.orders)["quality"]["links"][0]["rows"] == 5


def test_the_check_limit_and_a_role_taken_away_stop_a_check(live, monkeypatch):  # noqa: F811
    tid = live.tid
    editor = member(tid, "editor")
    monkeypatch.setattr(ontology, "CHECKS_PER_DAY", 0)
    r = client.post(f"{API}/bindings/{live.orders}/check", headers=h(editor, tid))
    assert code(r) == "RATE.DAILY_ONTOLOGY"
    monkeypatch.undo()
    with system_engine().begin() as s:
        s.execute(text("update platform.memberships set role = 'viewer' where tenant_id = :t and user_sub = :u"), {"t": tid, "u": editor.id})
    assert client.post(f"{API}/bindings/{live.orders}/check", headers=h(editor, tid)).status_code == 403


def test_a_link_too_slow_to_check_does_not_hold_the_new_data_back(live, monkeypatch):  # noqa: F811
    u, tid = live.u, live.tid

    def slow(*_a):
        raise UdcpError("VAL.ONTOLOGY_TOO_SLOW", "x")
    monkeypatch.setattr(ontology_jobs, "_check_link", slow)
    reshape(u, tid, live.orders, ORDERS.replace("300", "301"))
    assert jobs()[-1]["moved"] == 1
    q = binding(u, tid, live.orders)["quality"]
    assert q["links"] == [] and [i["code"] for i in q["issues"]] == ["VAL.ONTOLOGY_TOO_SLOW"]


# ---- going back, and storage ---------------------------------------------------------------------------------------

def rename(u, tid, label) -> None:
    d = ok(client.post(f"{API}/draft", headers=h(u, tid), json={}), 201)
    d["definition"]["object_types"][0]["label"] = label
    ok(client.put(f"{API}/draft", headers=h(u, tid), json={"row_version": d["row_version"], "definition": d["definition"]}))
    publish(u, tid)


def test_going_back_to_an_earlier_version(live, monkeypatch):  # noqa: F811
    u, tid = live.u, live.tid
    first = onto(u, tid)
    rename(u, tid, "둘째")
    old = next(v for v in ok(client.get(f"{API}/versions", headers=h(u, tid))) if v["state"] == "RETIRED")
    assert old["id"] == first["version"]["id"]
    d = ok(client.post(f"{API}/draft", headers=h(u, tid), json={"from_version_id": old["id"]}), 201)
    assert d["definition"] == first["definition"]
    assert code(client.post(f"{API}/draft", headers=h(u, tid), json={"from_version_id": old["id"]})) == "CONFLICT.DRAFT_EXISTS"
    publish(u, tid)
    now = onto(u, tid)
    assert now["definition"] == first["definition"] and now["version"]["version_no"] == 3
    # only the newest earlier versions stay, by number and by size; the published one never goes
    monkeypatch.setattr(ontology, "KEEP_RETIRED", 1)
    rename(u, tid, "넷째")
    assert [v["state"] for v in ok(client.get(f"{API}/versions", headers=h(u, tid)))] == ["PUBLISHED", "RETIRED"]
    monkeypatch.setattr(ontology, "RETIRED_BYTES", 10)
    rename(u, tid, "다섯째")
    assert [v["state"] for v in ok(client.get(f"{API}/versions", headers=h(u, tid)))] == ["PUBLISHED"]
    assert client.get(f"{API}/versions/{old['id']}", headers=h(u, tid)).status_code == 404


def test_the_app_can_clear_only_what_is_finished(live, ws):  # noqa: F811
    u, tid = live.u, live.tid
    ok(client.post(f"{API}/draft", headers=h(u, tid), json={}), 201)
    other, theirs = ws()
    for t, left in ((tid, 2), (theirs, 0)):
        with tenant_session(uuid.UUID(t)) as s:  # the published version, the open draft: the database itself keeps them
            assert s.execute(text("delete from platform.ontology_versions")).rowcount == 0
            assert s.execute(text("delete from platform.ontology_proposal_items")).rowcount == 0
            assert s.execute(text("select count(*) from platform.ontology_versions")).scalar() == left
    ok(client.delete(f"{API}/draft", headers=h(u, tid)), 204)
    assert client.get(f"{API}/versions", headers=h(other, theirs)).json() == []
    with pytest.raises(DBAPIError), tenant_session(uuid.UUID(tid)) as s:
        s.execute(text("update platform.ontology_bindings set object_type_id = gen_random_uuid()"))


def test_proposals_of_one_draft_have_a_size_limit(shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ontology_jobs, "PROPOSED", 10)
    ok(client.post(f"{API}/extract", headers=h(shop.u, shop.tid), json={"ai": False}), 202)
    got = jobs()[-1]
    assert got["proposed"] == 0 and {x["error_code"] for x in got["skipped"]} == {"VAL.ONTOLOGY_TOO_BIG"}
    run = ok(client.get(f"{API}/runs", headers=h(shop.u, shop.tid)))[0]
    assert all(x["error_message"].startswith("온톨로지 정의가") for x in run["result"]["skipped"])


def test_titles_read_as_written_and_limits_are_served(live):  # noqa: F811
    u, tid = live.u, live.tid
    reshape(u, tid, live.orders, ORDERS.replace("(10, 1", "('A/1', 1").replace("(11,", "('11',").replace("(12,", "('12',").replace(
        "(13,", "('13',").replace("(14,", "('14',").replace("(15,", "('15',"))
    jobs()
    o = next(o for o in onto(u, tid)["definition"]["object_types"] if o["api_name"] == "order")
    assert o["title_property"] is None
    if binding(u, tid, live.orders)["status"] == "ok":
        assert next(x for x in listed(u, tid, "order")["items"] if x["key"] == "A~21")["title"] == "A/1"
    else:  # number ids that became text are refused as the wrong type: the definition says integer
        assert binding(u, tid, live.orders)["issues"][0]["property"] == "order_id"
    assert onto(u, tid)["limits"] == {"dataset_rows": 50_000, "dataset_cells": 400_000, "extracts_per_day": 3, "checks_per_day": 60, "ai_calls": 4}


# ---- questions -----------------------------------------------------------------------------------------------------

def tool(u, tid, name, said="", seen=None, proposals=None, **args):
    seen = seen if seen is not None else {"hosts": [], "datasets": [], "queried": []}
    seen["user_text"] = said
    ctx = TenantCtx(uuid.UUID(tid), "viewer", Principal(u.id, None))
    out, bad = assistant.run_tool(ctx, name, args, proposals if proposals is not None else [], seen)
    return (out if bad else json.loads(out.split("<external_data>\n")[1].split("\n</external_data>")[0])), bad


FIND = {"where": [], "sort": "", "from_ref": "", "link": ""}
SUM = {"where": [], "how": "count", "measure": "", "group_by": ""}


def test_the_assistant_counts_every_object_and_never_sees_names(live):  # noqa: F811
    u, tid = live.u, live.tid
    d, _ = tool(u, tid, "describe_ontology")
    order, customer = (next(o for o in d["objects"] if o["name"] == n) for n in ("order", "customer"))
    link = order["links"][0]["name"]
    assert order["count"] == 6 and any("값 가려짐" in p for p in customer["properties"]) and "김하나" not in json.dumps(d, ensure_ascii=False)

    assert tool(u, tid, "summarize_objects", type="order", **SUM)[0]["groups"] == [{"value": None, "objects": 6, "result": 6}]
    got = tool(u, tid, "summarize_objects", type="order", **SUM | {"how": "sum", "measure": "amount", "group_by": "ordered_at:month"})[0]
    assert got["groups"] == [{"value": "2026-12", "objects": 6, "result": 730}] and got["all_rows_read"] is True
    seen, cards = {"hosts": [], "datasets": [], "queried": []}, []
    got = tool(u, tid, "summarize_objects", seen=seen, proposals=cards, type="order", **SUM | {"how": "sum", "measure": "amount", "group_by": link})[0]
    assert [g["result"] for g in got["groups"]] == [350, 300, 70, 10] and got["groups"][-1]["ref"] is None
    assert "이두리" not in json.dumps(got, ensure_ascii=False) and "corp.example" not in json.dumps(got)
    assert [o["label"] for o in cards[0]["input"]["options"]] == ["이두리 · 350", "김하나 · 300", "박세찬 · 70"]  # only on the member's screen
    # one more step from a ref; the card is replaced, not stacked
    got = tool(u, tid, "find_objects", seen=seen, proposals=cards, **FIND | {"type": "", "from_ref": got["groups"][0]["ref"], "link": link})[0]
    assert (got["type"], got["total"]) == ("order", 2) and len(cards) == 1 and cards[0]["input"]["options"][0]["value"] == "/app/ontology?type=order&key=12"


def test_masked_values_can_be_searched_only_for_what_the_member_wrote(live):  # noqa: F811
    u, tid = live.u, live.tid

    def by_name(value, said):
        return tool(u, tid, "find_objects", said, **FIND | {"type": "customer", "where": [{"property": "customer_name", "op": "contains", "value": value}]})[0]
    assert by_name("김하나", "김하나 고객 찾아 줘")["total"] == 1
    assert by_name("김하나", "고객 이름을 모두 알려 줘") == {"masked": "customer_name"}
    assert by_name("김", "김하나 고객 찾아 줘") == {"masked": "customer_name"}  # one letter at a time spells a name
    assert tool(u, tid, "find_objects", **FIND | {"type": "customer", "sort": "email"})[0] == {"masked": "email"}
    assert tool(u, tid, "summarize_objects", type="customer", **SUM | {"group_by": "customer_name"})[0] == {"masked": "customer_name"}
    for name, args in (("find_objects", {}), ("find_objects", FIND | {"type": "order", "where": ["x"]}), ("find_objects", FIND | {"type": "", "from_ref": "customer#9", "link": "x"}),
                       ("summarize_objects", SUM | {"type": "order", "group_by": "ordered_at:week"}), ("summarize_objects", SUM | {"type": "order", "how": "sum", "measure": "status"}),
                       ("summarize_objects", SUM | {"type": "nope"})):
        out, bad = tool(u, tid, name, **args)
        assert bad and isinstance(out, str), (name, args)


def test_another_workspace_asks_only_its_own(live, ws):  # noqa: F811
    other, theirs = ws()
    assert tool(other, theirs, "summarize_objects", type="order", **SUM)[0] == {"published": False}
    assert client.get(f"{API}/objects/order", headers=h(other, theirs), params={"issue": "link:x"}).status_code == 404
    assert client.post(f"{API}/bindings/{live.orders}/check", headers=h(other, theirs)).status_code == 404
    with tenant_session(uuid.UUID(theirs)) as s:
        assert s.execute(text("update platform.ontology_bindings set quality = null, issues = null")).rowcount == 0


def test_a_question_in_the_chat(live, monkeypatch):  # noqa: F811
    """MOCK: a fake Chat Completions server stands in for the provider; tools, masking and storage are real."""
    u, tid = live.u, live.tid
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ta.FakeOpenAI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("GEMINI_API_KEY", "operator-mock-key")
    monkeypatch.setenv("UDCP_AI_GEMINI_URL", f"http://127.0.0.1:{srv.server_address[1]}/v1")
    monkeypatch.setattr(assistant, "FREE_MODEL", "gemini:gemini-mock")
    ta.SEEN.clear()
    link = onto(u, tid)["definition"]["link_types"][0]["api_name"]

    def call(name, args):
        return ta.chat_msg(None, [{"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}])
    ta.SCRIPT[:] = [call("summarize_objects", SUM | {"type": "order", "group_by": link}), ta.chat_msg("2건씩 주문한 고객이 둘이에요.")]
    try:
        r = ok(client.post("/api/v1/assistant/messages", headers=h(member(tid, "viewer"), tid), json={"message": "주문이 가장 많은 고객은?"}))
        assert r["tools_used"] == ["summarize_objects"] and r["proposals"][0]["input"]["options"][0]["label"].endswith(" · 2")
        sent = json.dumps([x["body"] for x in ta.SEEN], ensure_ascii=False)
        assert "<external_data>" in sent and "김하나" not in sent and "corp.example" not in sent
        ta.SCRIPT[:] = []  # the provider is down: an error the screen can show, nothing half-saved
        assert code(client.post("/api/v1/assistant/messages", headers=h(u, tid), json={"message": "주문은 몇 개야?"})).startswith("AI.")
    finally:
        srv.shutdown()


def test_tools_are_registered_once():
    names = [t["name"] for t in assistant.TOOLS]
    assert len(names) == len(set(names)) and ontology_ask.NAMES <= set(names) and ontology_ask.NAMES <= set(assistant.TOOL_STATUS)


def test_values_sent_to_the_model_are_audited_and_a_personal_mark_binds_the_column(live, monkeypatch):  # noqa: F811
    u, tid = live.u, live.tid

    def sent(name, **args):
        seen = {"hosts": [], "datasets": [], "queried": []}
        assert not tool(u, tid, name, seen=seen, **args)[1]
        return set(seen["datasets"])
    orders, customers = str(live.orders), str(live.customers)
    assert sent("find_objects", **FIND | {"type": "order"}) == {orders}  # 03 M1
    link = next(o for o in tool(u, tid, "describe_ontology")[0]["objects"] if o["name"] == "order")["links"][0]["name"]
    assert sent("summarize_objects", type="order", **SUM | {"group_by": link}) == {orders, customers}

    sample = tool(u, tid, "get_dataset", dataset_id=orders)[0]
    assert sample["sample_rows"][0]["amount"] != "••••" and any("max" in f for f in sample["latest"]["fields"] if f["name"] == "amount")
    real = ontology_ask._live

    def marked(ctx):  # 'amount' marked personal, and a second property that reads the same column without the mark
        got = real(ctx)
        d = got.d.model_copy(deep=True)
        o = next(x for x in d.object_types if x.api_name == "order")
        p = next(x for x in o.properties if x.source_column == "amount")
        o.properties.append(p.model_copy(update={"id": uuid.uuid4(), "api_name": "amount_again"}))
        p.pii, got.d = True, d
        return got
    monkeypatch.setattr(ontology_ask, "_live", marked)
    sample = tool(u, tid, "get_dataset", dataset_id=orders)[0]
    assert {r["amount"] for r in sample["sample_rows"]} == {"••••"}
    assert not any("max" in f for f in sample["latest"]["fields"] if f["name"] == "amount")
    assert tool(u, tid, "find_objects", **FIND | {"type": "order", "sort": "amount_again"})[0] == {"masked": "amount_again"}


def test_a_masked_value_is_matched_by_whole_words_only(live):  # noqa: F811
    def by(op, value, said):
        return tool(live.u, live.tid, "find_objects", said, **FIND | {"type": "customer", "where": [{"property": "customer_name", "op": op, "value": value}]})[0]
    assert by("eq", "김하나", "김하나의 주문")["total"] == by("eq", "김하나", "김하나 고객님이 산 것")["total"] == 1
    for op, value in (("contains", "하나"), ("contains", "김하"), ("gt", "김하나"), ("ne", "김하나"), ("lte", "김하나")):
        assert by(op, value, "김하나 고객 찾아 줘") == {"masked": "customer_name"}, (op, value)
