"""Briefs, datasets and ingest end to end: real BFF session, real Postgres, real S3 (SeaweedFS), a real local HTTP
provider, the real worker claiming and running the job. Profile rules are also tested as pure functions."""
import csv
import io
import json
import os
import threading
import uuid
from urllib.parse import parse_qsl, urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import idp
from test_members import h, workspace
from udcp import datasets, profile, research, storage, worker
from udcp.errors import UdcpError
from udcp.main import app
from udcp.provisioning import system_engine

client = TestClient(app, raise_server_exceptions=False)
GOOD = "good-key-" + "x" * 30
ORDERS = {"data": [
    {"id": 1, "total": 12.5, "ordered_at": "2026-01-03", "customer": {"email": "a@example.com"}, "tags": ["x"], "note": None},
    {"id": 2, "total": 7.0, "ordered_at": "2026-02-11", "customer": {"email": "b@example.com"}, "tags": [], "note": None},
    {"id": 3, "total": -1, "ordered_at": "2026-03-30", "customer": {"email": "=HYPERLINK(\"http://x\")"}, "tags": [], "note": "ok"},
], "next_cursor": "abc"}


# ---- pure rules ------------------------------------------------------------------------------------------------

def test_records_found_automatically_or_by_path():
    assert profile.records([{"a": 1}], None) == [{"a": 1}]
    assert profile.records({"meta": {}, "items": [{"a": 1}]}, None) == [{"a": 1}]
    assert profile.records({"a": {"b": [{"x": 1}]}}, "a.b") == [{"x": 1}]
    assert profile.records([{"page": 1}, [{"v": 2}]], "1") == [{"v": 2}]  # World Bank: [meta, rows]
    assert profile.records({"r": {"s": [{"d": [{"v": 3}]}]}}, "r.s.0.d") == [{"v": 3}]
    assert profile.records({"items": {"item": {"v": 4}}}, "items.item") == [{"v": 4}]  # data.go.kr single result
    with pytest.raises(UdcpError) as e:
        profile.records({"a": 1}, "a.b")
    assert e.value.code == "DATA.NO_RECORDS"


def test_schema_drift_names_gone_new_and_retyped_columns():
    before = [{"name": "id", "type": "integer"}, {"name": "total", "type": "integer"}, {"name": "memo", "type": "null"},
              {"name": "old", "type": "string"}]
    after = [{"name": "id", "type": "integer"}, {"name": "total", "type": "string"}, {"name": "memo", "type": "string"},
             {"name": "fresh", "type": "string"}]
    got = {(d["field"], d["level"]) for d in profile.drift(before, after)}
    assert got == {("old", "warn"), ("fresh", "info"), ("total", "warn")}  # memo: null before, not a type change
    assert profile.drift(None, after) == [] and profile.drift(after, after) == []


def test_suggestions_come_from_the_data():
    rows, doc = profile.rows_from(json.dumps(ORDERS).encode(), "")
    assert rows[0]["customer.email"] == "a@example.com"  # nested object flattened
    fields, prof, sug = profile.analyze(rows, doc, ["order_id", "total", "email"])
    codes = {(s["code"], s["field"]) for s in sug}
    assert prof == {"rows": 3, "columns": 6}
    assert ("KEY", "id") in codes and ("MORE_PAGES", None) in codes and ("PII", "customer.email") in codes
    assert ("DATE", "ordered_at") in codes and ("NESTED_LIST", "tags") in codes and ("MOSTLY_EMPTY", "note") in codes
    cov = next(s for s in sug if s["code"] == "BRIEF_COVERAGE")
    assert cov["level"] == "warn" and "order_id" in cov["message"]  # total and email are there, order_id is not


@pytest.mark.parametrize("col", [
    "이름", "성명", "고객명", "고객 이름", "담당자", "담당자명", "이름 (필수)", "전화번호", "휴대폰", "휴대폰번호2", "연락처", "이메일", "이메일주소",
    "주소", "도로명주소", "생년월일", "직원.생년월일", "생일", "주민등록번호", "카드번호", "계좌번호",
    "birthDate", "phoneNumber", "customerName", "customer.birth", "email", "mail", "CUSTOMER_NAME", "homeAddress"])
def test_personal_column_names(col):
    assert profile.pii_column(col)


@pytest.mark.parametrize("col", [
    "상품명", "회사명", "품목명", "파일이름", "상품이름", "속성명", "법인명", "사업자명", "도메인명", "고객사명", "병원명", "IP주소", "ip 주소",
    "웹주소", "홈페이지 주소", "webAddress", "site_address", "발생일", "발생년월일", "평생일자리", "회원수", "이메일수신여부",
    "출생률", "birth_rate", "customer_count", "productName", "fileName", "사업자등록번호", "휴대폰기종"])
def test_columns_that_only_look_personal(col):
    assert not profile.pii_column(col)


def test_resident_and_card_numbers_are_not_called_phone_numbers():
    kind = profile.pii_kind
    assert kind("a", ["900101-1234567", "010203-3******"]) == "rrn" and kind("a", [9001011234568]) == "rrn"
    assert kind("a", ["4111-1111-1111-1111", "5500 0000 0000 0004"]) == "card" and kind("a", ["4111111111111111"]) == "card"
    assert kind("a", ["010-1234-5678"]) == "phone" and kind("a", ["2026-01-01"]) is None and kind("a", [True, None]) is None
    assert kind("바코드", [8801062123456, 8801062123457, 8801062123458]) is None  # shaped like a resident number, no check digit


def test_personal_hints_name_the_kind_and_never_quote_values():
    rows = [{"주민등록번호": "900101-1234567", "카드": "4111-1111-1111-1111", "생년월일": "1990-01-01", "이름": "김하나", "전화번호": "010-1234-5678"},
            {"주민등록번호": "910202-2234567", "카드": "5500-0000-0000-0004", "생년월일": "1991-02-02", "이름": "이두리", "전화번호": "010-9876-5432"}]
    fields, _, sug = profile.analyze(rows)
    hints = {s["field"]: s["message"] for s in sug if s["code"] == "PII"}
    assert set(hints) == set(rows[0])
    for col, label in {"주민등록번호": "주민등록번호", "카드": "카드번호", "생년월일": "생년월일", "이름": "이름", "전화번호": "전화번호"}.items():
        assert label in hints[col].split("(")[1]
    out = json.dumps([fields, sug], ensure_ascii=False)
    assert not any(v in out for r in rows for v in r.values())
    numeric, _, _ = profile.analyze([{"생년월일": 19900101}, {"생년월일": 19910202}])
    assert numeric[0]["pii"] == "personal" and "min" not in numeric[0]


def test_research_ranks_operations_by_brief_coverage():
    result = {"operations": [
        {"path": "/users", "fields": [{"name": "name"}], "records_path": "", "ready": True},
        {"path": "/orders", "fields": [{"name": "id"}, {"name": "total"}], "records_path": "data", "ready": True},
    ]}
    ranked = research.rank(result, ["total", "id"])
    assert ranked["best_for_brief"] == "/orders" and ranked["operations"][0]["coverage"]["score"] == 1.0


def test_storage_is_write_once():
    key = f"raw/zz_test/{uuid.uuid4()}.json"
    storage.put(key, b"{}")
    assert storage.get(key) == b"{}"
    with pytest.raises(UdcpError) as e:
        storage.put(key, b"overwrite")
    assert e.value.code == "CONFLICT.ALREADY_EXISTS" and storage.get(key) == b"{}"


# ---- end to end ------------------------------------------------------------------------------------------------

TICK: list = []
STOCK: list = []
ONCE: list = []


class Provider(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        u = urlsplit(self.path)
        if u.path.startswith("/pk/") or u.path == "/qk":  # open-data style: key in the path or the query string
            key = u.path.split("/")[2] if u.path.startswith("/pk/") else dict(parse_qsl(u.query)).get("serviceKey")
            body = json.dumps({"S": {"row": [{"n": 1, "url": self.path}, {"n": 2}]}} if key == GOOD  # echoes the URL
                              else {"RESULT": {"CODE": "INFO-100"}}, separators=(",", ":"))
            self.send_response(200)  # like ECOS and data.go.kr: a bad key still answers 200
            self.end_headers()
            self.wfile.write(body.encode())
            return
        if u.path == "/robots.txt":  # public pages: no key, like a website
            body = b"User-agent: *\nDisallow: /private\n"
        elif u.path in ("/prices.html", "/private/p.html"):  # a web page: a layout table, then the data table
            body = ("<html><head><title>도매가격</title><style>td{}</style></head><body><table><tr><td>메뉴</td></tr></table>"
                    "<table><tr><th>품목</th><th>단위</th><th>가격</th></tr><tr><td>배추</td><td>10kg</td><td>8,400</td></tr>"
                    "<tr><td>무<br>(세척)</td><td>20kg</td><td>12,000</td></tr></table><a href='/prices.html?p=2'>다음</a></body></html>").encode()
        if u.path in ("/robots.txt", "/prices.html", "/private/p.html"):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)
            return
        if GOOD not in self.headers.get("Authorization", ""):
            self.send_response(401)
            self.end_headers()
            return
        body = {"/orders": json.dumps(ORDERS).encode(), "/html": b"<html>hi</html>"}.get(self.path, b"[]")
        u = urlsplit(self.path)
        q = dict(parse_qsl(u.query))
        if u.path == "/items":  # page numbers: two full pages, then empty
            n = int(q.get("page", "0"))
            body = json.dumps({"data": [{"id": n * 10 + i} for i in range(2)] if n in (1, 2) else []}).encode()
        elif u.path == "/tick":  # different rows on every call
            TICK.append(1)
            body = json.dumps([{"id": len(TICK)}]).encode()
        elif u.path == "/feed":  # cursor: c1 -> c2 -> c2 again (a stuck API must not loop)
            c = q.get("cursor", "")
            body = json.dumps({"data": [{"id": c or "first"}], "meta": {"next": "c2" if c else "c1"}}).encode()
        elif u.path == "/capped" and q.get("page") not in (None, "1"):  # a provider's page limit: page 2 is refused
            self.send_response(400)
            self.end_headers()
            return
        elif u.path == "/capped":
            body = json.dumps({"data": [{"id": 1}, {"id": 2}]}).encode()
        elif u.path.startswith("/range/"):  # ECOS style /range/{start}/{end}: five rows in all
            lo, hi = map(int, u.path.split("/")[2:4])
            body = json.dumps({"row": [{"id": i} for i in range(lo, min(hi, 5) + 1)]}).encode()
        elif u.path == "/links":  # the whole next URL in the body; page 2 points at another host
            host = self.headers["Host"]
            body = json.dumps({"data": [{"id": q.get("p", "1")}],
                               "next": f"http://{host}/links?p=2" if "p" not in q else "http://evil.example/links?p=3"}).encode()
        elif u.path == "/gh":  # GitHub style: the next page is in the Link header
            n = int(q.get("page", "1"))
            body = json.dumps([{"id": n}]).encode()
            self.send_response(200)
            if n < 3:
                self.send_header("Link", f'<http://{self.headers["Host"]}/gh?page={n + 1}>; rel="next", <http://x/gh?page=3>; rel="last"')
            self.end_headers()
            self.wfile.write(body)
            return
        elif u.path == "/stock":  # sku A changes every call, plus one new sku per call (append / upsert)
            STOCK.append(1)
            body = json.dumps([{"sku": "A", "qty": len(STOCK)}, {"sku": f"S{len(STOCK)}", "qty": 0}]).encode()
        elif u.path == "/once":  # rows on the first call, empty afterwards (an upstream outage that answers 200 [])
            ONCE.append(1)
            body = json.dumps([{"id": 1}] if len(ONCE) == 1 else []).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def base():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def ws(base, monkeypatch):
    if not idp.reachable():
        pytest.skip("SKIPPED: Valkey not reachable (make up)")
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", base.split("//")[1])
    users = []

    def make():
        u = idp.User()
        users.append(u)
        return u, workspace(u)
    yield make
    for u in users:
        u.delete()


def connection(u, tid, base, key=GOOD):
    r = client.post("/api/v1/connections", headers=h(u, tid), json={
        "preset": "custom_rest", "name": "shop-" + uuid.uuid4().hex[:6], "auth_type": "bearer",
        "config": {"endpoint": base, "test_path": "/orders"}, "secret": {"value": key}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def drain(jid) -> dict:
    """Run the real worker over queued ingest jobs until ours has finished."""
    while (j := worker.claim(["dataset.ingest"])) is not None:
        worker.run(j)
    with system_engine().begin() as s:
        return dict(s.execute(text("select state, result from platform.jobs where id = :id"), {"id": jid}).mappings().one())


def test_brief_dataset_ingest_preview_export_and_raw_is_kept(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    b = client.post("/api/v1/briefs", headers=h(u, tid), json={"title": "월별 매출", "goal": "주문 합계", "fields": ["total", "order_id"]})
    assert b.status_code == 201
    proposal = {"connection_id": cid, "name": "orders", "path": "/orders", "brief_id": b.json()["id"],
                "proposal_id": uuid.uuid4().hex}
    d = client.post("/api/v1/datasets", headers=h(u, tid), json=proposal).json()
    assert client.post("/api/v1/datasets", headers=h(u, tid), json=proposal).json() == {
        "id": d["id"], "job_id": d["job_id"]}  # the same agent proposal approved again: no second dataset
    assert client.get("/api/v1/datasets", headers=h(u, tid)).json()[0]["job_state"] == "QUEUED"
    job = drain(d["job_id"])
    assert job["state"] == "COMPLETED" and job["result"]["rows"] == 3

    got = client.get(f"/api/v1/datasets/{d['id']}", headers=h(u, tid)).json()
    assert got["row_count"] == 3 and got["job_state"] == "COMPLETED"
    codes = {s["code"] for s in got["latest"]["suggestions"]}
    assert {"KEY", "MORE_PAGES", "PII", "BRIEF_COVERAGE"} <= codes
    assert client.get(f"/api/v1/datasets/{d['id']}/rows?limit=2", headers=h(u, tid)).json()["total"] == 3
    first = client.get(f"/api/v1/datasets/{d['id']}/rows?limit=2", headers=h(u, tid)).json()["rows"]
    rest = client.get(f"/api/v1/datasets/{d['id']}/rows?limit=2&offset=2", headers=h(u, tid)).json()["rows"]
    assert len(first) == 2 and len(rest) == 1 and rest[0] not in first  # pages do not overlap
    vid = client.get(f"/api/v1/datasets/{d['id']}/rows?limit=1", headers=h(u, tid)).json()["version_id"]
    pinned = client.get(f"/api/v1/datasets/{d['id']}/rows?limit=1&offset=2&version={vid}", headers=h(u, tid)).json()
    assert pinned["version_id"] == vid and pinned["rows"] == rest
    other = client.get(f"/api/v1/datasets/{d['id']}/rows?version={uuid.uuid4()}", headers=h(u, tid))
    assert other.status_code == 404  # a version of another dataset (or none) is not served
    with system_engine().begin() as s:
        data_key = s.execute(text("select data_key from platform.dataset_versions where id = :v"), {"v": vid}).scalar_one()
    assert data_key.endswith(".jsonl.gz") and storage.get(data_key)[:2] == b"\x1f\x8b"  # new versions are gzip

    r = client.get(f"/api/v1/datasets/{d['id']}/export.csv", headers=h(u, tid))
    table = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert table[0][:2] == ["id", "total"] and len(table) == 4
    assert table[3][table[0].index("customer.email")].startswith("'=")  # formula neutralised
    assert table[3][table[0].index("total")] == "-1"  # numbers are not formulas
    x = client.get(f"/api/v1/datasets/{d['id']}/export.xlsx", headers=h(u, tid))
    import zipfile
    sheet = zipfile.ZipFile(io.BytesIO(x.content)).read("xl/worksheets/sheet1.xml").decode()
    assert x.headers["content-type"].startswith("application/vnd.openxmlformats") and sheet.count("<row ") == 4
    assert "<f>" not in sheet and 't="inlineStr"><is><t xml:space="preserve">=' in sheet  # text, never a formula
    from udcp import datasets
    assert datasets._XLSX_SLOT.acquire(blocking=False)
    try:  # one xlsx at a time per process: a second is refused, not queued in memory
        busy = client.get(f"/api/v1/datasets/{d['id']}/export.xlsx", headers=h(u, tid))
        assert busy.status_code == 429 and busy.json()["error_code"] == "RATE.LIMITED"
    finally:
        datasets._XLSX_SLOT.release()
    p = client.get(f"/api/v1/datasets/{d['id']}/export.parquet", headers=h(u, tid))
    import pyarrow.parquet as pq
    t = pq.read_table(io.BytesIO(p.content))
    assert p.headers["content-type"] == "application/vnd.apache.parquet" and t.num_rows == 3
    assert t.column_names == table[0] and t["total"].to_pylist()[2] == -1  # same columns as the CSV, a number
    assert t["customer.email"].to_pylist()[2].startswith("=")  # no formulas in parquet, so no prefix
    with system_engine().begin() as s:
        audit = s.execute(text("""select count(*) from audit.audit_events where action = 'dataset.exported'
            and tenant_id = :t"""), {"t": tid}).scalar_one()
    assert audit == 3  # csv, xlsx, parquet (the refused busy one is not recorded)
    assert client.get(f"/api/v1/datasets/{d['id']}/export.pdf", headers=h(u, tid)).status_code == 422

    with system_engine().begin() as s:
        raw_key = s.execute(text("select raw_key from platform.dataset_versions where dataset_id = :d"),
                            {"d": d["id"]}).scalar_one()
    assert raw_key.startswith(f"raw/{tid}/") and json.loads(storage.get(raw_key)) == ORDERS  # byte-for-byte source

    again = client.post(f"/api/v1/datasets/{d['id']}/refresh", headers=h(u, tid)).json()
    twice = client.post(f"/api/v1/datasets/{d['id']}/refresh", headers=h(u, tid)).json()
    assert twice == {"job_id": again["job_id"], "already_queued": True}  # no pile-up while one is queued
    same = drain(again["job_id"])
    assert same["state"] == "COMPLETED" and same["result"]["unchanged"] is True  # identical rows: no new version
    assert len(client.get(f"/api/v1/datasets/{d['id']}", headers=h(u, tid)).json()["versions"]) == 1


@pytest.mark.parametrize("key,path,code", [("wrong", "/orders", "AUTH.INVALID_CREDENTIALS"),
                                           (GOOD, "/html", "DATA.NO_RECORDS")])
def test_ingest_failures_are_classified_and_not_retried(ws, base, key, path, code):
    u, tid = ws()
    cid = connection(u, tid, base, key)
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "x", "path": path}).json()
    job = drain(d["job_id"])
    assert job["state"] == "FAILED" and job["result"] == {"error_code": code}
    assert client.get("/api/v1/datasets", headers=h(u, tid)).json()[0]["job_error"] == code


def test_another_workspace_cannot_see_or_use_a_dataset(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "o", "path": "/orders"}).json()
    other, otid = ws()
    assert client.get(f"/api/v1/datasets/{d['id']}", headers=h(other, otid)).json()["error_code"] == "VAL.NOT_FOUND"
    assert client.post(f"/api/v1/datasets/{d['id']}/refresh", headers=h(other, otid)).json()["error_code"] == "VAL.NOT_FOUND"
    assert client.get(f"/api/v1/datasets/{d['id']}/export.parquet", headers=h(other, otid)).status_code == 404
    r = client.post("/api/v1/datasets", headers=h(other, otid), json={"connection_id": cid, "name": "steal", "path": "/orders"})
    assert r.json()["error_code"] == "VAL.NOT_FOUND"  # someone else's connection (and its key) is invisible


def test_scheduled_refresh_queues_once_when_due(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "o", "path": "/orders"}).json()
    drain(d["job_id"])
    url = f"/api/v1/datasets/{d['id']}/schedule"
    assert client.put(url, headers=h(u, tid), json={"every_hours": 2}).json()["error_code"] == "VAL.INVALID_INPUT"
    assert client.put(url, headers=h(u, tid), json={"every_hours": 6}).json()["every_hours"] == 6
    assert client.get("/api/v1/datasets", headers=h(u, tid)).json()[0]["sync_every_hours"] == 6
    count = "select count(*) from platform.jobs where payload->>'dataset_id' = :d"
    with system_engine().begin() as s:
        before = s.execute(text(count), {"d": d["id"]}).scalar_one()
        s.execute(text("update platform.datasets set next_sync_at = now() - interval '1 minute' where id = :d"), {"d": d["id"]})
    worker.sync_datasets()
    worker.sync_datasets()  # not due any more: no second job
    with system_engine().begin() as s:
        assert s.execute(text(count), {"d": d["id"]}).scalar_one() == before + 1
        nxt = s.execute(text("select next_sync_at > now() + interval '5 hours' from platform.datasets where id = :d"),
                        {"d": d["id"]}).scalar_one()
    assert nxt
    assert client.put(url, headers=h(u, tid), json={"every_hours": None}).json()["next_sync_at"] is None


def test_a_scheduled_refresh_past_the_daily_runs_is_skipped_and_the_schedule_goes_on(ws, base, monkeypatch):
    u, tid, did, run, slot = scheduled(ws, base)
    assert run()["state"] == "COMPLETED"
    monkeypatch.setattr(datasets, "RUNS_PER_DAY", 0)
    assert slot() == 6
    with system_engine().begin() as s:
        jobs = s.execute(text("select count(*) from platform.jobs where payload->>'dataset_id' = :d"), {"d": did}).scalar_one()
        nxt = s.execute(text("select next_sync_at > now() + interval '5 hours' from platform.datasets where id = :d"), {"d": did}).scalar_one()
    assert jobs == 1 and nxt


def test_a_schedule_that_keeps_failing_pauses_itself(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base, key="wrong-key")  # every ingest fails (401, not retried)
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "o", "path": "/orders"}).json()
    assert drain(d["job_id"])["state"] == "FAILED"
    for _ in range(worker.PAUSE_AFTER - 1):
        drain(client.post(f"/api/v1/datasets/{d['id']}/refresh", headers=h(u, tid)).json()["job_id"])
    client.put(f"/api/v1/datasets/{d['id']}/schedule", headers=h(u, tid), json={"every_hours": 6})
    with system_engine().begin() as s:
        s.execute(text("update platform.datasets set next_sync_at = now() - interval '1 minute' where id = :d"), {"d": d["id"]})
    worker.sync_datasets()
    got = client.get(f"/api/v1/datasets/{d['id']}", headers=h(u, tid)).json()
    assert got["sync_every_hours"] is None and got["job_state"] == "FAILED"  # paused, no fourth run queued
    actions = [e["action"] for e in client.get("/api/v1/audit-events", headers=h(u, tid)).json()["events"]]
    assert "dataset.schedule_paused" in actions


def scheduled(ws, base, key=GOOD):
    """A dataset on a schedule, and run(): one real run of it, last attempt, through the real worker."""
    u, tid = ws()
    d = client.post("/api/v1/datasets", headers=h(u, tid),
                    json={"connection_id": connection(u, tid, base, key), "name": "o", "path": "/orders"}).json()
    client.put(f"/api/v1/datasets/{d['id']}/schedule", headers=h(u, tid), json={"every_hours": 6})
    first = [d["job_id"]]

    def run() -> dict:
        jid = first.pop() if first else client.post(f"/api/v1/datasets/{d['id']}/refresh", headers=h(u, tid)).json()["job_id"]
        with system_engine().begin() as s:
            s.execute(text("update platform.jobs set max_attempts = 1 where id = :j"), {"j": jid})
        return drain(jid)

    def slot() -> int | None:  # the next slot falls due -> the schedule afterwards
        with system_engine().begin() as s:
            s.execute(text("update platform.datasets set next_sync_at = now() - interval '1 minute' "
                           "where id = :d and sync_every_hours is not null"), {"d": d["id"]})
        worker.sync_datasets()
        return client.get(f"/api/v1/datasets/{d['id']}", headers=h(u, tid)).json()["sync_every_hours"]
    return u, tid, d["id"], run, slot


def mails(addr: str, word: str) -> list[str]:
    import httpx

    from test_notify import MAILPIT, drain as relay, inbox
    relay()
    return [httpx.get(f"{MAILPIT}/api/v1/message/{m['ID']}").json()["Text"] for m in inbox(addr) if word in m["Subject"]]


def test_a_wrong_key_pauses_the_schedule_with_one_mail(ws, base, monkeypatch):
    from udcp import notify
    monkeypatch.setattr(notify, "OPTIONAL_MAIL_PER_DAY", 0)  # essential: not held back by the optional cap
    u, tid, did, run, slot = scheduled(ws, base, key="wrong-key")
    client.put("/api/v1/me/notifications", headers=h(u, tid), json={"job_failures": False})  # nor by the opt-out
    for _ in range(worker.PAUSE_AFTER):
        assert run()["result"] == {"error_code": "AUTH.INVALID_CREDENTIALS"}
    assert slot() is None
    slot()  # nothing left to pause
    got = mails(u.email, "자동 새로고침")
    assert len(got) == 1 and "/sources" in got[0] and "새 키" in got[0] and "다시 켜" in got[0]
    assert mails(u.email, "가져오기가 실패") == []

    # switched on again: the old failures do not count, it gets its tries back
    client.put(f"/api/v1/datasets/{did}/schedule", headers=h(u, tid), json={"every_hours": 6})
    assert slot() == 6


def test_a_source_that_is_down_keeps_its_schedule(ws, base, monkeypatch):
    import socket
    with socket.socket() as c:
        c.bind(("127.0.0.1", 0))
        dead = f"127.0.0.1:{c.getsockname()[1]}"
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"{base.split('//')[1]},{dead}")
    u, tid, did, run, slot = scheduled(ws, f"http://{dead}")
    for _ in range(worker.PAUSE_AFTER):
        assert run() == {"state": "FAILED", "result": {"error_code": "NET.CONNECT_REFUSED"}}
    assert slot() == 6
    assert mails(u.email, "자동 새로고침") == []


def test_the_monthly_free_limit_keeps_the_schedule(ws, base, monkeypatch):
    def full(_):  # MOCK: the guard's refusal; test_freetier covers the guard itself
        raise UdcpError("RATE.FREE_TIER_REACHED")
    monkeypatch.setattr(worker, "HANDLERS", {"dataset.ingest": full})
    u, tid, did, run, slot = scheduled(ws, base)
    for _ in range(worker.PAUSE_AFTER):
        assert run()["result"] == {"error_code": "RATE.FREE_TIER_REACHED"}
    assert slot() == 6


def test_a_connection_with_datasets_cannot_be_deleted(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "o", "path": "/orders"})
    r = client.delete(f"/api/v1/connections/{cid}", headers=h(u, tid))
    assert r.status_code == 409 and r.json()["error_code"] == "CONFLICT.IN_USE"  # was a 500 (FK violation)


def test_presets_say_what_can_become_a_dataset_as_the_server_decides_it():
    from udcp.datasets import DatasetIn, _source_spec
    from udcp.presets import PRESETS, dataset_from
    for key, p in PRESETS.items():
        body = DatasetIn(connection_id=uuid.uuid4(), name="x", path="/{key}/x" if p.get("key_in_path") else "/x", sql="select 1")
        try:
            got = "query" if "sql" in _source_spec(body, p) else "path"
        except UdcpError:
            got = None
        assert dataset_from(p) == got, key


def test_example_data_runs_the_whole_flow_without_any_outside_call(ws):
    owner, tid = ws()
    c = client.post("/api/v1/connections", headers=h(owner, tid), json={"preset": "sample", "name": "예시"}).json()
    assert c["state"] == "CONFIGURED"
    assert client.post(f"/api/v1/connections/{c['id']}/test", headers=h(owner, tid)).json()["result"] == "CONNECTED"
    d = client.post("/api/v1/datasets", headers=h(owner, tid), json={
        "connection_id": c["id"], "name": "orders", "path": "/orders", "records_path": "data"}).json()
    job = drain(d["job_id"])
    assert job["state"] == "COMPLETED" and job["result"]["rows"] == 200
    rows = client.get(f"/api/v1/datasets/{d['id']}/rows?limit=2", headers=h(owner, tid)).json()
    assert rows["total"] == 200 and rows["rows"][0]["order_id"] == "O0001"
    bad = client.post("/api/v1/datasets", headers=h(owner, tid), json={"connection_id": c["id"], "name": "x", "path": "/nope"}).json()
    assert drain(bad["job_id"])["state"] == "FAILED"


def test_a_database_query_becomes_a_dataset_with_whole_values(ws, monkeypatch):
    import test_db_connections as pgt
    if not pgt.READER:
        pytest.skip("SKIPPED: PG_READER_PASSWORD not set (make env)")
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"127.0.0.1:{pgt.PORT}")
    owner, tid = ws()
    cid = pgt.pg(owner, tid, pgt.READER)["id"]
    sql = "select * from (values (1, repeat('y', 300), date '2026-01-02'), (2, 'b', null)) as t(id, note, day)"
    d = client.post("/api/v1/datasets", headers=h(owner, tid), json={"connection_id": cid, "name": "q", "sql": sql})
    assert d.status_code == 201, d.text
    job = drain(d.json()["job_id"])
    assert job["state"] == "COMPLETED" and job["result"]["rows"] == 2 and job["result"]["truncated"] is False
    rows = client.get(f"/api/v1/datasets/{d.json()['id']}/rows?limit=5", headers=h(owner, tid)).json()["rows"]
    assert rows[0] == {"id": 1, "note": "y" * 300, "day": "2026-01-02"} and rows[1]["day"] is None  # not cut to 200
    with system_engine().begin() as s:
        raw_key = s.execute(text("select raw_key from platform.dataset_versions where dataset_id = :d"),
                            {"d": d.json()["id"]}).scalar_one()
    assert json.loads(storage.get(raw_key))["sql"] == sql  # RAW says what was read

    no_sql = client.post("/api/v1/datasets", headers=h(owner, tid), json={"connection_id": cid, "name": "x", "path": "/a"})
    assert no_sql.status_code == 422  # VAL.INVALID_INPUT: a database dataset is a query, not a path
    write = client.post("/api/v1/datasets", headers=h(owner, tid),
                        json={"connection_id": cid, "name": "w", "sql": "delete from platform.jobs"}).json()
    job = drain(write["job_id"])  # the read-only guard refuses it at ingest
    assert job["state"] == "FAILED" and job["result"]["error_code"] == "VAL.INVALID_INPUT"

    import udcp.datasets as dsm  # a wide result stops while reading, before it sits whole in worker memory
    monkeypatch.setattr(dsm, "MAX_RAW", 1000)
    wide = client.post("/api/v1/datasets", headers=h(owner, tid), json={
        "connection_id": cid, "name": "wide", "sql": "select repeat('x', 400) from generate_series(1, 100)"}).json()
    job = drain(wide["job_id"])
    assert job["state"] == "FAILED" and job["result"]["error_code"] == "VAL.INVALID_INPUT"


def test_paged_api_follows_page_numbers_and_cursors(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    pages = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": cid, "name": "items", "path": "/items?sort=id", "records_path": "data",
        "page_param": "page", "max_pages": 5}).json()
    assert drain(pages["job_id"])["result"]["rows"] == 4  # pages 1 and 2; page 3 is empty and ends it
    rows = client.get(f"/api/v1/datasets/{pages['id']}/rows?limit=10", headers=h(u, tid)).json()["rows"]
    assert [r["id"] for r in rows] == [10, 11, 20, 21]
    with system_engine().begin() as s:
        raw_key = s.execute(text("select raw_key from platform.dataset_versions where dataset_id = :d"),
                            {"d": pages["id"]}).scalar_one()
    assert len(json.loads(storage.get(raw_key))) == 3  # every page body as read

    feed = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": cid, "name": "feed", "path": "/feed", "records_path": "data",
        "page_param": "cursor", "next_path": "meta.next", "max_pages": 50}).json()
    assert drain(feed["job_id"])["result"]["rows"] == 3  # first, c1, c2; c2 again stops it
    capped = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": cid, "name": "two", "path": "/items", "records_path": "data", "page_param": "page",
        "max_pages": 1}).json()
    assert drain(capped["job_id"])["result"]["rows"] == 0  # max_pages 1 means no paging: /items alone is empty
    bad = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": cid, "name": "x", "path": "/feed", "next_path": "meta.next", "max_pages": 3})
    assert bad.status_code == 422  # a cursor needs its parameter


def test_open_data_keys_go_in_the_path_or_query_and_a_200_error_fails_the_run(ws, base, monkeypatch):
    from udcp import sources
    from udcp.presets import PRESETS
    common = dict(category="공개 데이터", test_path="/pk/{key}/t", auth=["api_key"], key_label="키", key_placeholder="",
                  docs_url=None, error_markers=[(b"INFO-100", "AUTH_FAILED")])
    monkeypatch.setitem(PRESETS, "zz_path", dict(common, name="P", endpoint=base, key_in_path=True))
    monkeypatch.setitem(PRESETS, "zz_query", dict(common, name="Q", endpoint=base, key_query="serviceKey"))
    monkeypatch.setitem(sources.SOURCES, "zz_path", PRESETS["zz_path"])
    u, tid = ws()

    def make(preset, key):
        r = client.post("/api/v1/connections", headers=h(u, tid), json={
            "preset": preset, "name": preset + uuid.uuid4().hex[:6], "secret": {"value": key}})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    good, bad, q = make("zz_path", GOOD), make("zz_path", "wrong"), make("zz_query", GOOD)
    assert client.post(f"/api/v1/connections/{good}/test", headers=h(u, tid)).json()["result"] == "CONNECTED"
    assert client.post(f"/api/v1/connections/{bad}/test", headers=h(u, tid)).json()["result"] == "AUTH_FAILED"
    no_slot = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": good, "name": "x", "path": "/pk/rows", "records_path": "S.row"})
    assert no_slot.status_code == 422  # a path-key API needs {key} in the path
    ok = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": good, "name": "p", "path": "/pk/{key}/rows", "records_path": "S.row"}).json()
    assert drain(ok["job_id"])["result"]["rows"] == 2
    with system_engine().begin() as s:  # the stored source keeps the placeholder, never the key
        src = s.execute(text("select source::text from platform.datasets where id = :d"), {"d": ok["id"]}).scalar_one()
    assert "{key}" in src and GOOD not in src
    rows = client.get(f"/api/v1/datasets/{ok['id']}/rows?limit=5", headers=h(u, tid)).json()["rows"]
    assert GOOD not in json.dumps(rows) and "[REDACTED]" in rows[0]["url"]  # an echoed key is blanked before storing
    in_query = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": good, "name": "x", "path": "/pk/x?q={key}", "records_path": "S.row"})
    assert in_query.status_code == 422  # the key goes in a path segment only
    qd = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": q, "name": "q", "path": "/qk?x=1", "records_path": "S.row"}).json()
    assert drain(qd["job_id"])["result"]["rows"] == 2
    failed = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": bad, "name": "b", "path": "/pk/{key}/rows", "records_path": "S.row"}).json()
    job = drain(failed["job_id"])
    assert job["state"] == "FAILED" and job["result"]["error_code"] == "AUTH.INVALID_CREDENTIALS"


def test_versions_are_kept_to_a_limit_and_a_dataset_can_be_deleted(ws, base, monkeypatch):
    import udcp.datasets as dsm
    monkeypatch.setattr(dsm, "KEEP_VERSIONS", 2)
    u, tid = ws()
    cid = connection(u, tid, base)
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "t", "path": "/tick"}).json()
    assert client.delete(f"/api/v1/datasets/{d['id']}", headers=h(u, tid)).status_code == 409  # ingest still queued
    drain(d["job_id"])
    for _ in range(2):
        drain(client.post(f"/api/v1/datasets/{d['id']}/refresh", headers=h(u, tid)).json()["job_id"])
    with system_engine().begin() as s:
        keys = s.execute(text("select raw_key, data_key from platform.dataset_versions where dataset_id = :d"),
                         {"d": d["id"]}).all()
    assert len(keys) == 2  # three runs with new rows each, two kept
    assert client.delete(f"/api/v1/connections/{cid}", headers=h(u, tid)).status_code == 409  # dataset uses it

    assert client.delete(f"/api/v1/datasets/{d['id']}", headers=h(u, tid)).status_code == 204
    assert client.get(f"/api/v1/datasets/{d['id']}", headers=h(u, tid)).status_code == 404
    for k in (k for pair in keys for k in pair):
        with pytest.raises(Exception):
            storage.get(k)  # objects are gone too
    assert client.delete(f"/api/v1/connections/{cid}", headers=h(u, tid)).status_code == 204  # and the key can go


def test_a_run_that_lost_its_lease_stores_no_version(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "o", "path": "/orders"}).json()
    while (j := worker.claim(["dataset.ingest"])) is not None and str(j.id) != d["job_id"]:
        worker.run(j)
    import dataclasses  # the handler's lease check sees another owner, as after a reaper or deadline takeover
    worker.run(dataclasses.replace(j, owner="someone-else"))
    with system_engine().begin() as s:
        assert s.execute(text("select count(*) from platform.dataset_versions where dataset_id = :d"),
                         {"d": d["id"]}).scalar_one() == 0
        res = s.execute(text("select result from platform.jobs where id = :id"), {"id": j.id}).scalar_one()
    assert res["error_code"] == "CONFLICT.STATE_CHANGED"


def test_runs_are_listed_and_a_waiting_run_can_be_cancelled(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "o", "path": "/orders"}).json()
    first = client.get(f"/api/v1/datasets/{d['id']}/runs", headers=h(u, tid)).json()
    assert [(r["state"], r["cancellable"]) for r in first] == [("QUEUED", True)]
    url = f"/api/v1/datasets/{d['id']}/runs/{d['job_id']}/cancel"
    assert client.post(url, headers=h(u, tid)).json() == {"state": "CANCELLED"}
    assert client.post(url, headers=h(u, tid)).json()["error_code"] == "STATE.INVALID_TRANSITION"  # once only
    assert drain(d["job_id"])["state"] == "CANCELLED"  # the worker never claims a cancelled run
    with system_engine().begin() as s:
        hist = s.execute(text("select to_state, actor_type from platform.state_transitions where entity_id = :j "
                              "order by id"), {"j": d["job_id"]}).all()
    assert hist[-1] == ("CANCELLED", "user")  # through the state machine, with history

    again = client.post(f"/api/v1/datasets/{d['id']}/refresh", headers=h(u, tid)).json()  # retry = a new run
    assert drain(again["job_id"])["state"] == "COMPLETED"
    runs = client.get(f"/api/v1/datasets/{d['id']}/runs", headers=h(u, tid)).json()
    assert [r["state"] for r in runs] == ["COMPLETED", "CANCELLED"] and runs[0]["rows"] == 3
    assert client.post(f"/api/v1/datasets/{d['id']}/runs/{again['job_id']}/cancel",
                       headers=h(u, tid)).json()["error_code"] == "STATE.INVALID_TRANSITION"


def test_a_mysql_query_becomes_a_dataset_and_writes_are_refused(ws, monkeypatch):
    import test_db_connections as pgt
    if not pgt._mysql_up():
        pytest.skip("SKIPPED: MySQL fixture not running (make fixtures)")
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"127.0.0.1:{pgt.MY_PORT}")
    root = os.environ["MYSQL_FIXTURE_ROOT_PASSWORD"]
    pgt._mysql_session("root", root, "create table if not exists fixture.ro_check (id int)")
    pgt._mysql_session("root", root, "grant select, insert, delete on fixture.ro_check to 'udcp_fixture'@'%'")
    pgt._mysql_session("udcp_fixture", pgt.MY_PASSWORD)  # warm caching_sha2 for the plaintext login below
    owner, tid = ws()
    cid = pgt.my(owner, tid, pgt.MY_PASSWORD, sslmode="disable")["id"]
    sql = "select 1 as id, repeat('z', 300) as note, date '2026-02-03' as day union all select 2, 'b', null"
    d = client.post("/api/v1/datasets", headers=h(owner, tid), json={"connection_id": cid, "name": "m", "sql": sql}).json()
    job = drain(d["job_id"])
    assert job["state"] == "COMPLETED" and job["result"]["rows"] == 2, job
    rows = client.get(f"/api/v1/datasets/{d['id']}/rows?limit=5", headers=h(owner, tid)).json()["rows"]
    assert rows[0] == {"id": 1, "note": "z" * 300, "day": "2026-02-03"} and rows[1]["day"] is None

    # the login may delete here; the read-only transaction is what stops a write hidden in a CTE
    w = client.post("/api/v1/datasets", headers=h(owner, tid), json={
        "connection_id": cid, "name": "w", "sql": "with t as (select 1) delete from fixture.ro_check"}).json()
    job = drain(w["job_id"])
    assert job["state"] == "FAILED" and job["result"]["error_code"] == "VAL.INVALID_INPUT"


def test_dataset_count_and_daily_runs_are_capped(ws, base, monkeypatch):
    import udcp.datasets as dsm
    u, tid = ws()
    cid = connection(u, tid, base)
    monkeypatch.setattr(dsm, "MAX_DATASETS", 1)
    first = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "a", "path": "/orders"})
    assert first.status_code == 201, first.text
    r = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "b", "path": "/orders"})
    assert r.status_code == 429 and r.json()["error_code"] == "RATE.DATASET_LIMIT"
    monkeypatch.setattr(dsm, "RUNS_PER_DAY", 1)  # the create above was this workspace's one run today
    r = client.post(f"/api/v1/datasets/{first.json()['id']}/refresh", headers=h(u, tid))
    assert r.status_code == 429 and r.json()["error_code"] == "RATE.DAILY_RUNS" and r.json()["retryable"] is False
    r = client.delete(f"/api/v1/datasets/{first.json()['id']}", headers=h(u, tid))
    assert r.status_code == 409 and r.json()["error_code"] == "CONFLICT.DATASET_BUSY"  # its first run is still queued
    drain(first.json()["job_id"])


def test_paging_reports_more_rows_and_keeps_pages_before_a_refused_one(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    at_max = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": cid, "name": "m", "path": "/items", "records_path": "data", "page_param": "page", "max_pages": 2}).json()
    job = drain(at_max["job_id"])
    assert job["state"] == "COMPLETED" and job["result"]["rows"] == 4 and job["result"]["truncated"] is True
    refused = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": cid, "name": "c", "path": "/capped", "records_path": "data", "page_param": "page", "max_pages": 5}).json()
    job = drain(refused["job_id"])
    assert job["state"] == "COMPLETED" and job["result"]["rows"] == 2 and job["result"]["truncated"] is True


def test_an_empty_reply_never_replaces_good_data(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    ONCE.clear()
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "o", "path": "/once"}).json()
    assert drain(d["job_id"])["state"] == "COMPLETED"
    again = client.post(f"/api/v1/datasets/{d['id']}/refresh", headers=h(u, tid)).json()
    job = drain(again["job_id"])
    assert job["state"] in ("FAILED", "RETRYING") and job["result"]["error_code"] == "DATA.NO_RECORDS"
    rows = client.get(f"/api/v1/datasets/{d['id']}/rows?limit=5", headers=h(u, tid)).json()["rows"]
    assert rows == [{"id": 1}]  # the earlier version is still the latest


@pytest.mark.parametrize("doc", [
    {"response": {"header": {"resultCode": "30", "resultMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"}}},
    {"RESULT": {"CODE": "INFO-200", "MESSAGE": "해당하는 데이터가 없습니다."}},
    {"error": {"message": "invalid key"}},
])
def test_an_error_envelope_with_http_200_is_never_one_row(doc):
    with pytest.raises(UdcpError) as e:
        profile.records(doc, None)
    assert e.value.code == "DATA.NO_RECORDS"


def test_a_single_real_object_is_still_one_row():
    assert profile.records({"code": "KR", "name": "Korea"}, None) == [{"code": "KR", "name": "Korea"}]
    assert profile.records({"response": {"header": {"resultCode": "00"}, "body": {"total": 1}}}, None)


def test_numbers_sent_as_text_become_numbers_but_codes_stay_text():
    rows = profile.coerce([{"n": "1,234", "t": "36.5", "zip": "01234", "mix": "3", "e": ""},
                           {"n": "-7", "t": "0.25", "zip": "12345", "mix": "-", "e": ""}])
    assert rows == [{"n": 1234, "t": 36.5, "zip": "01234", "mix": "3", "e": ""},
                    {"n": -7, "t": 0.25, "zip": "12345", "mix": "-", "e": ""}]
    assert profile.coerce([{"id": "12345678901234567890"}]) == [{"id": "12345678901234567890"}]  # beyond JS safe ints


def test_range_paging_fills_start_and_end_in_the_path(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    bad = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "r", "path": "/range/{start}/9"})
    assert bad.status_code == 422
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": cid, "name": "r", "path": "/range/{start}/{end}", "records_path": "row", "page_size": 2, "max_pages": 10}).json()
    job = drain(d["job_id"])
    assert job["state"] == "COMPLETED" and job["result"]["rows"] == 5 and job["result"]["truncated"] is False  # 1-2, 3-4, 5
    rows = client.get(f"/api/v1/datasets/{d['id']}/rows?limit=10", headers=h(u, tid)).json()["rows"]
    assert [r["id"] for r in rows] == [1, 2, 3, 4, 5]


def test_a_next_page_url_is_followed_on_the_same_host_only(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": cid, "name": "l", "path": "/links", "records_path": "data", "page_param": "p", "next_path": "next", "max_pages": 5}).json()
    job = drain(d["job_id"])
    assert job["state"] == "COMPLETED" and job["result"]["rows"] == 2 and job["result"]["truncated"] is True


def test_personal_data_columns_show_shape_not_values():
    fields, _, _ = profile.analyze([{"email": "kim@ex.com", "phone": "010-1234-5678", "amount": 5, "name_kr": "홍길동"},
                                    {"email": "lee@ex.com", "phone": "010-9999-0000", "amount": 7, "name_kr": "김철수"}])
    f = {x["name"]: x for x in fields}
    assert f["email"]["sample"] == ["k••@e•.c••", "l••@e•.c••"] and "min" not in f["email"]
    assert f["phone"]["sample"] == ["•••-••••-••••", "•••-••••-••••"]
    assert f["amount"]["sample"] == ["5", "7"] and f["amount"]["min"] == 5  # not personal data


def test_the_link_header_leads_to_the_next_page(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": cid, "name": "g", "path": "/gh", "next_path": "@link", "max_pages": 10}).json()
    job = drain(d["job_id"])
    assert job["state"] == "COMPLETED" and job["result"]["rows"] == 3 and job["result"]["truncated"] is False


def test_a_web_page_table_becomes_a_dataset_and_robots_txt_is_honoured(ws, base):
    u, tid = ws()
    r = client.post("/api/v1/connections", headers=h(u, tid), json={
        "preset": "web_page", "name": "w-" + uuid.uuid4().hex[:6], "auth_type": "none", "config": {"endpoint": base}})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": cid, "name": "prices", "path": "/prices.html", "records_path": "table.1"}).json()
    job = drain(d["job_id"])
    assert job["state"] == "COMPLETED" and job["result"]["rows"] == 2, job
    rows = client.get(f"/api/v1/datasets/{d['id']}/rows", headers=h(u, tid)).json()["rows"]
    assert rows == [{"품목": "배추", "단위": "10kg", "가격": 8400}, {"품목": "무 (세척)", "단위": "20kg", "가격": 12000}]
    # the result as an OpenAPI document: typed from the profile, members only
    spec = client.get(f"/api/v1/datasets/{d['id']}/openapi.json", headers=h(u, tid)).json()
    assert spec["openapi"] == "3.1.0" and f"/datasets/{d['id']}/rows" in spec["paths"]
    from udcp.config import CONSOLE_URL
    assert spec["servers"] == [{"url": CONSOLE_URL.rstrip("/") + "/api/v1"}]  # the public origin, never the API host
    assert spec["components"]["schemas"]["Row"]["properties"]["가격"]["type"] == ["integer", "null"]
    assert client.get(f"/api/v1/datasets/{d['id']}/openapi.json").status_code == 401
    bad = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": cid, "name": "private", "path": "/private/p.html", "records_path": "table.1"}).json()
    job = drain(bad["job_id"])
    assert job["state"] == "FAILED" and job["result"]["error_code"] == "DATA.ROBOTS_DISALLOWED"


def test_a_workspace_over_its_storage_quota_cannot_land_a_version(monkeypatch):
    if not idp.reachable():
        pytest.skip("SKIPPED: Valkey not reachable (make up)")
    from types import SimpleNamespace
    from udcp import datasets
    u = idp.User()
    try:
        tid = workspace(u)
        monkeypatch.setattr(datasets, "STORAGE_QUOTA", 100)
        job = SimpleNamespace(id=uuid.uuid4(), owner="test")
        with pytest.raises(UdcpError) as e:
            datasets._store(job, uuid.UUID(tid), uuid.uuid4(), [{"v": os.urandom(150).hex()}], None, b"{}", False, None)  # random: gzip cannot shrink it
        assert e.value.code == "RATE.STORAGE_FULL"  # refused before anything is written to storage
    finally:
        u.delete()


def test_jsonl_reads_plain_and_gzip_objects_and_caches_by_bytes(monkeypatch):
    import gzip
    from udcp import datasets
    plain, packed = f"data/zz/{uuid.uuid4()}.jsonl", f"data/zz/{uuid.uuid4()}.jsonl.gz"
    storage.put(plain, b'{"a": 1}')  # a version landed before 0031
    storage.put(packed, gzip.compress(b'{"a": 2}'))
    try:
        assert datasets._jsonl(plain) == b'{"a": 1}' and datasets._jsonl(packed) == b'{"a": 2}'
        monkeypatch.setattr(storage, "get", lambda k: pytest.fail("cached object downloaded again"))
        assert datasets._jsonl(packed) == b'{"a": 2}'
    finally:
        monkeypatch.undo()
        storage.delete(plain)
        storage.delete(packed)
    monkeypatch.setattr(datasets, "CACHE_BYTES", 40)
    for i in range(5):
        datasets._cache[f"k{i}"] = b"x" * 10
    monkeypatch.setattr(storage, "get", lambda k: b"y" * 10)
    datasets._jsonl("new")
    assert sum(map(len, datasets._cache.values())) <= 40 and "new" in datasets._cache and "k0" not in datasets._cache
    datasets._cache.clear()


def test_big_versions_page_from_a_bounded_disk_cache(monkeypatch):
    import gzip
    import os
    from udcp import datasets
    monkeypatch.setattr(datasets, "CACHE_BYTES", 0)  # every version counts as big
    monkeypatch.setattr(datasets, "DISK_BYTES", 250)
    blobs = {f"k{i}": "\n".join(json.dumps({"i": i, "n": n}) for n in range(5)).encode() for i in range(4)}
    monkeypatch.setattr(storage, "get", lambda k: gzip.compress(blobs[k]))
    try:
        for k in blobs:
            assert datasets._jsonl(k) == blobs[k]
        paths = [p for p, _ in datasets._disk.values()]
        assert sum(n for _, n in datasets._disk.values()) <= 250 and "k3" in datasets._disk and "k0" not in datasets._disk
        assert sorted(os.listdir(datasets._disk_dir())) == sorted(os.path.basename(p) for p in paths)  # evicted: unlinked
        monkeypatch.setattr(storage, "get", lambda k: pytest.fail("cached object downloaded again"))
        v = type("V", (), {"id": 1, "data_key": "k3", "row_count": 5, "fields": [{"name": "i"}, {"name": "n"}]})
        monkeypatch.setattr(datasets, "_version", lambda *a: v)
        assert datasets._read(None, None, 2, 3) == ([{"i": 3, "n": 3}, {"i": 3, "n": 4}], 5, 1)
        assert datasets._read(None, None, 2, 9) == ([], 5, 1)
        assert datasets._read(None, None, 1, 1, where={"i": "3"}) == ([{"i": 3, "n": 1}], 5, 1)
        datasets._forget("k3")
        assert "k3" not in datasets._disk and not os.path.exists(paths[-1])
    finally:
        for k in blobs:
            datasets._forget(k)


def test_append_and_upsert_write_modes_and_equals_filters(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    bad = {"connection_id": cid, "name": "x", "path": "/stock", "write_mode": "upsert"}
    assert client.post("/api/v1/datasets", headers=h(u, tid), json=bad).status_code == 422  # upsert needs key columns
    assert client.post("/api/v1/datasets", headers=h(u, tid), json=bad | {"write_mode": "append", "key_columns": ["sku"]}).status_code == 422
    STOCK.clear()
    up = client.post("/api/v1/datasets", headers=h(u, tid), json=bad | {"key_columns": ["sku"]}).json()
    assert drain(up["job_id"])["state"] == "COMPLETED"
    assert drain(client.post(f"/api/v1/datasets/{up['id']}/refresh", headers=h(u, tid)).json()["job_id"])["state"] == "COMPLETED"
    rows = client.get(f"/api/v1/datasets/{up['id']}/rows", headers=h(u, tid)).json()["rows"]
    assert rows == [{"sku": "A", "qty": 2}, {"sku": "S1", "qty": 0}, {"sku": "S2", "qty": 0}]  # A replaced in place
    STOCK.clear()
    ap = client.post("/api/v1/datasets", headers=h(u, tid), json=bad | {"name": "y", "write_mode": "append"}).json()
    drain(ap["job_id"])
    drain(client.post(f"/api/v1/datasets/{ap['id']}/refresh", headers=h(u, tid)).json()["job_id"])
    got = client.get(f"/api/v1/datasets/{ap['id']}/rows", headers=h(u, tid)).json()
    assert got["total"] == 4 and [r["qty"] for r in got["rows"] if r["sku"] == "A"] == [1, 2]
    # equals filters: only the version's own columns, matched in memory; total counts matches; limit/offset apply after
    f = client.get(f"/api/v1/datasets/{ap['id']}/rows?where=sku=A&limit=1&offset=1", headers=h(u, tid)).json()
    assert f["total"] == 2 and f["rows"] == [{"sku": "A", "qty": 2}]
    both = client.get(f"/api/v1/datasets/{ap['id']}/rows?where=sku=A&where=qty=1", headers=h(u, tid)).json()
    assert both["total"] == 1
    for q in ("where=nope=1", "where=sku", "where=sku%3BDROP=1"):
        r = client.get(f"/api/v1/datasets/{ap['id']}/rows?{q}", headers=h(u, tid))
        assert r.status_code == 422 and r.json()["error_code"] == "VAL.INVALID_INPUT", q


def test_a_new_source_version_refreshes_pipeline_datasets_that_read_it(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    STOCK.clear()
    src = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "s", "path": "/stock"}).json()
    assert drain(src["job_id"])["state"] == "COMPLETED"
    graph = {"nodes": [{"id": "d", "type": "source.dataset", "config": {"dataset_id": src["id"]}}, {"id": "o", "type": "output"}],
             "edges": [{"source": "d", "target": "o"}]}
    p = client.post("/api/v1/pipelines", headers=h(u, tid), json={"name": "copy", "graph": graph}).json()
    dep = client.post("/api/v1/datasets", headers=h(u, tid), json={"name": "copy", "pipeline_id": p["id"]}).json()
    assert drain(dep["job_id"])["state"] == "COMPLETED"
    again = client.post(f"/api/v1/datasets/{src['id']}/refresh", headers=h(u, tid)).json()
    job = drain(again["job_id"])  # drains the dependent's job too
    assert job["result"]["refreshed"] == [dep["id"]]
    with system_engine().begin() as s:
        last = s.execute(text("select state, payload from platform.jobs where kind = 'dataset.ingest' and dataset_id = :d "
                              "order by created_at desc limit 1"), {"d": dep["id"]}).one()
    assert last.state == "COMPLETED" and last.payload["upstream"] == [src["id"]]
    rows = client.get(f"/api/v1/datasets/{dep['id']}/rows", headers=h(u, tid)).json()["rows"]
    assert {"sku": "A", "qty": 2} in rows  # the dependent now holds the source's new version


def test_csv_streams_in_batches_and_xlsx_has_a_row_cap(monkeypatch):
    from udcp import datasets
    chunks = list(datasets._csv_lines(["n"], ({"n": i} for i in range(2500))))
    assert len(chunks) == 3 and chunks[0].startswith("\ufeffn\r\n")
    assert list(csv.reader(io.StringIO("".join(chunks).lstrip("\ufeff"))))[-1] == ["2499"]
    assert len(list(datasets._csv_lines(["n"], []))) == 1  # header only
    monkeypatch.setattr(datasets, "XLSX_MAX_ROWS", 2)
    with pytest.raises(UdcpError) as e:
        datasets.table_file(["n"], [{"n": 1}] * 3, "xlsx", "x")  # the pipelines export shares this path
    assert e.value.code == "VAL.EXPORT_TOO_LARGE" and "CSV" in e.value.entry["ko"]
    assert datasets.table_file(["n"], [{"n": 1}] * 3, "csv", "x").media_type.startswith("text/csv")


def test_a_token_limited_to_one_dataset_reaches_only_that_dataset(ws, base):
    u, tid = ws()
    cid = connection(u, tid, base)
    a = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "a", "path": "/orders"}).json()
    b = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": "b", "path": "/orders"}).json()
    drain(a["job_id"])
    drain(b["job_id"])
    t = client.post("/api/v1/api-tokens", headers=h(u, tid), json={"name": "a only", "dataset_ids": [a["id"]]})
    assert t.status_code == 201 and t.json()["scopes"] == [f"datasets/{a['id']}"]
    bearer = {"Authorization": f"Bearer {t.json()['token']}"}
    assert client.get(f"/api/v1/datasets/{a['id']}/rows", headers=bearer).status_code == 200
    assert client.get(f"/api/v1/datasets/{b['id']}/rows", headers=bearer).status_code == 403
    assert client.get("/api/v1/datasets", headers=bearer).status_code == 403  # not even the list of names
    assert client.post("/api/v1/api-tokens", headers=h(u, tid), json={"name": "x", "dataset_ids": [str(uuid.uuid4())]}).status_code == 404
    assert client.post("/api/v1/api-tokens", headers=h(u, tid), json={"name": "x", "dataset_ids": [a["id"]],
                                                                    "scopes": ["datasets"]}).status_code == 422
