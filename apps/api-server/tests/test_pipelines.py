"""Data pipelines: graph rules as pure functions, then a real run joining a stored dataset (real worker ingest) with a
live Postgres query, saved, exported and kept to its workspace."""
import csv
import io

import pytest

import idp
import test_db_connections as pgt
from test_datasets import base, client, connection, drain  # noqa: F401  (base is a fixture)
from test_members import h, workspace
from udcp.errors import UdcpError
from udcp.pipelines import Graph, Node, _order, _transform


def g(nodes, edges):
    return Graph.model_validate({"nodes": nodes, "edges": edges})


def test_cycles_and_unknown_edges_are_refused():
    with pytest.raises(UdcpError):
        _order(g([{"id": "a", "type": "filter"}, {"id": "b", "type": "filter"}],
                 [{"source": "a", "target": "b"}, {"source": "b", "target": "a"}]))
    with pytest.raises(UdcpError):
        _order(g([{"id": "a", "type": "output"}], [{"source": "x", "target": "a"}]))
    with pytest.raises(UdcpError):
        _order(g([{"id": "a", "type": "output"}, {"id": "a", "type": "output"}], []))


def test_transforms():
    rows = [{"k": "a", "v": "10"}, {"k": "b", "v": 2}, {"k": "a", "v": 3.5}, {"k": "c", "v": None}]
    t = lambda typ, cfg, ins=(rows,), hs=(None,): _transform(Node(id="n", type=typ, config=cfg), list(ins), list(hs))  # noqa: E731
    assert [r["v"] for r in t("filter", {"column": "v", "op": "gt", "value": "3"})] == ["10", 3.5]  # numeric, not text
    assert [r["v"] for r in t("sort", {"column": "v", "desc": False})] == [2, 3.5, "10", None]
    agg = t("aggregate", {"group_by": ["k"], "metrics": [{"op": "sum", "column": "v"}, {"op": "count"}]})
    assert agg[0] == {"k": "a", "sum_v": 13.5, "count": 2}
    right = [{"id": "a", "name": "A", "v": "x"}]
    j = t("join", {"left_key": "k", "right_key": "id", "how": "left"}, (rows, right), ("left", "right"))
    assert j[0] == {"k": "a", "v": "10", "name": "A", "right_v": "x"} and len(j) == 4
    assert len(t("join", {"left_key": "k", "right_key": "id"}, (right, rows), ("right", "left"))) == 2  # inner
    with pytest.raises(ValueError):
        t("filter", {"op": "eq"})


def test_pipeline_joins_a_dataset_with_a_live_query(base, monkeypatch):  # noqa: F811
    if not idp.reachable():
        pytest.skip("SKIPPED: Valkey not reachable (make up)")
    if not pgt.READER:
        pytest.skip("SKIPPED: PG_READER_PASSWORD missing (make env)")
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"{base.split('//')[1]},127.0.0.1:{pgt.PORT}")
    u, other = idp.User(), idp.User()
    try:
        tid = workspace(u)
        d = client.post("/api/v1/datasets", headers=h(u, tid), json={
            "connection_id": connection(u, tid, base), "name": "orders", "path": "/orders"}).json()
        assert drain(d["job_id"])["state"] == "COMPLETED"
        pg = pgt.pg(u, tid, pgt.READER)
        graph = {"nodes": [
            {"id": "d", "type": "source.dataset", "config": {"dataset_id": d["id"]}},
            {"id": "q", "type": "source.sql", "config": {"connection_id": pg["id"],
                                                         "sql": "select * from (values (1, 'gold'), (2, 'silver')) t(id, tier)"}},
            {"id": "j", "type": "join", "config": {"left_key": "id", "right_key": "id"}},
            {"id": "f", "type": "filter", "config": {"column": "total", "op": "gt", "value": "0"}},
            {"id": "s", "type": "sort", "config": {"column": "total", "desc": True}},
            {"id": "o", "type": "output"}],
            "edges": [{"source": "d", "target": "j", "targetHandle": "left"},
                      {"source": "q", "target": "j", "targetHandle": "right"},
                      {"source": "j", "target": "f"}, {"source": "f", "target": "s"}, {"source": "s", "target": "o"}]}
        r = client.post("/api/v1/pipelines/run", headers=h(u, tid), json={"graph": graph})
        assert r.status_code == 200, r.text
        out = r.json()
        assert [(x["id"], x["tier"]) for x in out["result"]["rows"]] == [(1, "gold"), (2, "silver")]
        assert out["nodes"]["q"] == {"state": "ok", "rows": 2, "truncated": False}
        assert pgt.READER not in r.text
        assert client.post("/api/v1/pipelines/run", headers=h(u, tid),
                           json={"graph": graph, "node_id": "q"}).json()["result"]["total"] == 2  # one node's preview

        broken = {**graph, "nodes": [n if n["id"] != "f" else {**n, "config": {"op": "gt"}} for n in graph["nodes"]]}
        bad = client.post("/api/v1/pipelines/run", headers=h(u, tid), json={"graph": broken}).json()
        assert bad["nodes"]["f"]["code"] == "VAL.INVALID_INPUT" and bad["nodes"]["o"]["state"] == "skipped"
        assert bad["result"] is None and bad["nodes"]["j"]["state"] == "ok"

        p = client.post("/api/v1/pipelines", headers=h(u, tid), json={"name": "등급별 주문", "graph": graph})
        assert p.status_code == 201, p.text
        pid = p.json()["id"]
        assert client.put(f"/api/v1/pipelines/{pid}", headers=h(u, tid),
                          json={"name": "등급 주문", "graph": graph}).json()["name"] == "등급 주문"
        v = client.get(f"/api/v1/pipelines/{pid}", headers=h(u, tid)).json()["row_version"]
        first = client.put(f"/api/v1/pipelines/{pid}", headers=h(u, tid), json={"name": "A", "graph": graph, "row_version": v})
        assert first.status_code == 200 and first.json()["row_version"] == v + 1
        stale = client.put(f"/api/v1/pipelines/{pid}", headers=h(u, tid), json={"name": "B", "graph": graph, "row_version": v})
        assert stale.status_code == 409 and stale.json()["error_code"] == "CONFLICT.CONCURRENT_UPDATE"  # second editor
        assert client.get(f"/api/v1/pipelines/{pid}", headers=h(u, tid)).json()["name"] == "A"  # not overwritten
        assert [x["id"] for x in client.get("/api/v1/pipelines", headers=h(u, tid)).json()["items"]] == [pid]
        csv_r = client.get(f"/api/v1/pipelines/{pid}/export.csv", headers=h(u, tid))
        table = list(csv.reader(io.StringIO(csv_r.content.decode("utf-8-sig"))))
        assert len(table) == 3 and "tier" in table[0]
        xlsx_r = client.get(f"/api/v1/pipelines/{pid}/export.xlsx", headers=h(u, tid))
        assert xlsx_r.status_code == 200 and xlsx_r.content[:2] == b"PK"  # the build slot is free again before the xlsx takes it
        pq_r = client.get(f"/api/v1/pipelines/{pid}/export.parquet", headers=h(u, tid))
        import pyarrow.parquet as pq
        assert pq.read_table(io.BytesIO(pq_r.content)).to_pylist()[0]["tier"] == "gold"

        cyc = client.post("/api/v1/pipelines", headers=h(u, tid), json={"name": "x", "graph": {
            "nodes": [{"id": "a", "type": "filter"}, {"id": "b", "type": "filter"}],
            "edges": [{"source": "a", "target": "b"}, {"source": "b", "target": "a"}]}})
        assert cyc.json()["error_code"] == "VAL.INVALID_INPUT"

        otid = workspace(other)  # another workspace sees nothing and cannot read this one's dataset
        assert client.get(f"/api/v1/pipelines/{pid}", headers=h(other, otid)).json()["error_code"] == "VAL.NOT_FOUND"
        stolen = client.post("/api/v1/pipelines/run", headers=h(other, otid), json={"graph": {
            "nodes": [{"id": "d", "type": "source.dataset", "config": {"dataset_id": d["id"]}}, {"id": "o", "type": "output"}],
            "edges": [{"source": "d", "target": "o"}]}}).json()
        assert stolen["result"] is None and stolen["nodes"]["d"]["code"] == "VAL.NOT_FOUND"

        assert client.delete(f"/api/v1/pipelines/{pid}", headers=h(u, tid)).status_code == 204
    finally:
        u.delete()
        other.delete()


def test_ai_step_plans_in_words_and_runs_the_plan_here(monkeypatch):
    """MOCK: a fake Chat Completions server stands in for the free plan's Gemini; the rows come from real Postgres."""
    import json
    import threading
    from http.server import ThreadingHTTPServer

    import test_assistant as ta
    if not idp.reachable():
        pytest.skip("SKIPPED: Valkey not reachable (make up)")
    if not pgt.READER:
        pytest.skip("SKIPPED: PG_READER_PASSWORD missing (make env)")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ta.FakeOpenAI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("GEMINI_API_KEY", "operator-mock-key")
    monkeypatch.setenv("UDCP_AI_GEMINI_URL", f"http://127.0.0.1:{srv.server_address[1]}/v1")
    from udcp import assistant
    monkeypatch.setattr(assistant, "FREE_MODEL", "gemini:gemini-mock")
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"127.0.0.1:{pgt.PORT}")
    ta.SCRIPT.clear()
    ta.SEEN.clear()
    u = idp.User()
    try:
        tid = workspace(u)
        pg = pgt.pg(u, tid, pgt.READER)
        sql = ("select * from (values (1, 'gold', 30, 'kim@corp.example'), (2, 'silver', 50, 'lee@corp.example'), "
               "(3, 'bronze', 10, 'park@corp.example')) t(id, tier, amount, email)")
        graph = {"nodes": [
            {"id": "q", "type": "source.sql", "config": {"connection_id": pg["id"], "sql": sql}},
            {"id": "a", "type": "ai", "config": {"instruction": "20 넘는 등급만 금액 큰 순으로, 이메일은 빼 줘"}},
            {"id": "o", "type": "output"}],
            "edges": [{"source": "q", "target": "a"}, {"source": "a", "target": "o"}]}
        plan = {"summary": "금액 20 초과만 남기고 큰 순으로 정렬했어요.", "steps": [
            {"type": "filter", "config": {"column": "amount", "op": "gt", "value": "20"}, "why": "20 초과"},
            {"type": "sort", "config": {"column": "amount", "desc": True}, "why": "큰 순"},
            {"type": "select", "config": {"columns": ["tier", "amount"]}, "why": "이메일 제외"},
            {"type": "source.sql", "config": {"sql": "drop table x"}, "why": "not a transform: dropped"}]}
        ta.SCRIPT.append(ta.chat_msg("```json\n" + json.dumps(plan, ensure_ascii=False) + "\n```"))
        out = client.post("/api/v1/pipelines/run", headers=h(u, tid), json={"graph": graph}).json()
        assert out["result"]["rows"] == [{"tier": "silver", "amount": 50}, {"tier": "gold", "amount": 30}], out
        got = out["nodes"]["a"]["plan"]
        assert [s["type"] for s in got["steps"]] == ["filter", "sort", "select"] and got["model"] == "gemini:gemini-mock"
        sent = json.dumps(ta.SEEN[0]["body"], ensure_ascii=False)
        assert "corp.example" not in sent and "email" in sent  # column names go out, the values stay masked

        graph["nodes"][1]["config"]["plan"] = got  # saved plan: a rerun asks the AI nothing (SCRIPT is empty)
        again = client.post("/api/v1/pipelines/run", headers=h(u, tid), json={"graph": graph}).json()
        assert again["result"]["total"] == 2 and len(ta.SEEN) == 1

        ta.SCRIPT.append(ta.chat_msg('{"steps": [], "summary": "이 데이터로는 할 수 없어요."}'))
        graph["nodes"][1]["config"]["instruction"] = "날씨 알려줘"
        nope = client.post("/api/v1/pipelines/run", headers=h(u, tid), json={"graph": graph}).json()
        assert nope["nodes"]["a"]["state"] == "error" and nope["nodes"]["a"]["plan"]["summary"] == "이 데이터로는 할 수 없어요."

        # the CSV export is a GET: without a saved plan it asks the AI nothing and spends nothing
        pid = client.post("/api/v1/pipelines", headers=h(u, tid), json={"name": "ai", "graph": graph}).json()["id"]
        assert client.get(f"/api/v1/pipelines/{pid}/export.csv", headers=h(u, tid)).json()["error_code"] == "VAL.PREVIEW_REQUIRED"
        assert len(ta.SEEN) == 2
    finally:
        srv.shutdown()
        u.delete()


def test_a_pipeline_result_is_stored_as_a_dataset_and_refreshes_like_one(base, monkeypatch):  # noqa: F811
    """The worker runs the saved pipeline (no AI) and lands its result as a dataset version."""
    if not idp.reachable():
        pytest.skip("SKIPPED: Valkey not reachable (make up)")
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", base.split("//")[1])
    u = idp.User()
    try:
        tid = workspace(u)
        cid = connection(u, tid, base)
        src = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "orders", "path": "/orders"}).json()
        assert drain(src["job_id"])["state"] == "COMPLETED"
        graph = {"nodes": [{"id": "d", "type": "source.dataset", "config": {"dataset_id": src["id"]}},
                           {"id": "l", "type": "limit", "config": {"n": 2}}, {"id": "o", "type": "output"}],
                 "edges": [{"source": "d", "target": "l"}, {"source": "l", "target": "o"}]}
        p = client.post("/api/v1/pipelines", headers=h(u, tid), json={"name": "top 2", "graph": graph}).json()
        both = {"name": "x", "pipeline_id": p["id"], "connection_id": cid}
        assert client.post("/api/v1/datasets", headers=h(u, tid), json=both).status_code == 422
        d = client.post("/api/v1/datasets", headers=h(u, tid), json={"name": "가공 결과", "pipeline_id": p["id"]}).json()
        job = drain(d["job_id"])
        assert job["state"] == "COMPLETED" and job["result"]["rows"] == 2, job
        got = client.get(f"/api/v1/datasets/{d['id']}", headers=h(u, tid)).json()
        assert got["source"] == {"pipeline_id": p["id"]} and got["row_count"] == 2
        assert len(client.get(f"/api/v1/datasets/{d['id']}/rows", headers=h(u, tid)).json()["rows"]) == 2
    finally:
        u.delete()


def test_tidy_types_values_derives_date_parts_dedupes_and_orders_like_an_index():
    from udcp.pipelines import tidy
    rows = [{"가격": "1,200원", "일자": "2026.12.02", "시장": " 가락 ", "비고": "", "번호": "B"},
            {"가격": "900", "일자": "20261201", "시장": "강서", "비고": None, "번호": "A"},
            {"가격": "900", "일자": "20261201", "시장": "강서", "비고": None, "번호": "A"}]  # duplicate
    got = tidy(rows)
    assert got == [
        {"번호": "A", "일자": "2026-12-01", "일자_연": 2026, "일자_월": "2026-12", "시장": "강서", "가격": 900},
        {"번호": "B", "일자": "2026-12-02", "일자_연": 2026, "일자_월": "2026-12", "시장": "가락", "가격": 1200}]
    assert tidy([]) == []


def test_tidy_never_guesses_codes_months_units_or_times_and_keeps_odd_columns_as_text():
    from udcp.datasets import _scrub
    from udcp.pipelines import tidy
    out = tidy([{"code": "00123", "ym": "202411", "w": "500g", "t": "2026-12-01 01:00", "p": "1,200원"},
                {"code": "00124", "ym": "202412", "w": "1t", "t": "2026-12-01 02:00", "p": "-"}])
    assert len(out) == 2  # times kept, so the two rows are not duplicates
    assert {r["code"] for r in out} == {"00123", "00124"} and {r["w"] for r in out} == {"500g", "1t"}
    assert {r["p"] for r in out} == {"1,200원", "-"}  # one odd value: the column stays text, nothing nulled
    assert "ym_연" not in out[0]  # 202411 is not 2024-01-01
    assert tidy([{"d": "20261201"}, {"d": "2026.12.02"}])[0]["d_월"] == "2026-12"
    assert {b"myid12345", b"secret-key-1"} <= set(_scrub({"username": "myid12345", "password": "secret-key-1"}))


def test_numbers_too_big_for_a_float_are_text_not_a_crash():
    rows = [{"v": 10 ** 400, "t": "9" * 400}, {"v": 1, "t": "1"}]
    got = _transform(Node(id="n", type="aggregate", config={"metrics": [{"op": "sum", "column": c} for c in "vt"]}), [rows], [None])
    assert got == [{"sum_v": 1.0, "sum_t": 1.0}]
    assert _transform(Node(id="n", type="tidy"), [rows], [None])[1]["t"] in ("1", "9" * 400)
