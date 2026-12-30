"""Data files over HTTP (CSV, pipes, XLSX, ZIP) and the file entries of data.go.kr. MOCK: a local HTTP server and a fake
portal with the addresses and answers recorded from the real one on 2026-12-30; nothing leaves the machine."""
import io
import tracemalloc
import json
import threading
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from test_datasets import base, client, drain, ws  # noqa: F401  (fixtures)
from test_finddata import need, run, web  # noqa: F401
from test_members import h
from udcp import connectform, egress, filerows, finddata, profile, research, sources, webtable, websearch, xlsx
from udcp.errors import UdcpError

SHOPS = [{"코드": "00123", "가게": "하늘, 상점", "매출": 1200}, {"코드": "00456", "가게": "바다", "매출": 900}]
CSV = '코드,가게,매출\r\n00123,"하늘, 상점","1,200"\r\n00456,바다,900\r\n'


def zipped(name: str, body: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, body)
    return buf.getvalue()


@pytest.mark.parametrize("body", [
    CSV.encode(), CSV.encode("utf-8-sig"), CSV.encode("cp949"),
    '코드\t가게\t매출\n00123\t하늘, 상점\t1,200\n00456\t바다\t900\n'.encode(),
    '코드|가게|매출\n00123|하늘, 상점|1,200\n00456|바다|900\n'.encode(),
    xlsx.build(["코드", "가게", "매출"], SHOPS), zipped("가게.csv", CSV.encode("cp949"))],
    ids=["utf8", "bom", "cp949", "tab", "pipe", "xlsx", "zip"])
def test_a_file_becomes_rows_and_codes_keep_their_zeros(body):
    assert profile.rows_from(body, None) == (SHOPS, None)


@pytest.mark.parametrize("body,path", [
    (b"\n" * 300 + b"<!doctype html><html><body>a,b\n1,2\n3,4</body></html>", None),  # blank lines first, as JSP pages have
    (b"Notice: x, y\nmore, text\n<html><body>a,b</body></html>", None),
    ("서비스 점검 중입니다, 잠시 뒤 다시 시도해 주세요\n문의: 02-000-0000".encode(), None),
    (b"Unauthorized", None), (b"Sorry, the service is down.\nPlease, try again later.\n", None), (b'{"a": 1, "b": [1, 2\n{"a": 2, "b": 3', None), (b"%PDF-1.7\n\xff\xfe\x00", None), (b"", None),
    (CSV.encode(), "response.body.items.item")])  # an API whose list sits in a document answered with text
def test_an_error_page_or_prose_is_never_a_row(body, path):
    with pytest.raises(UdcpError) as e:
        profile.rows_from(body, path)
    assert e.value.code in ("DATA.NO_RECORDS", "VAL.INVALID_INPUT", "VAL.UNSUPPORTED_FILE")


def test_a_cut_file_says_so_and_a_zip_bomb_is_refused(monkeypatch):
    monkeypatch.setattr(filerows, "MAX_CELLS", 9)
    rows = profile.rows_from(b"a,b,c\n" + b"1,2,3\n" * 5, None)[0]
    assert len(rows) == 3 and filerows.full(rows) and not filerows.full(rows[:2]) and not filerows.full([])
    with pytest.raises(UdcpError) as e:
        profile.rows_from(zipped("a.csv", b"a,b\n" + b"1,2\n" * 50_000), None, cap=1000)
    assert e.value.code == "VAL.FILE_TOO_LARGE"


def workbook(sheet: str, strings: str = "") -> bytes:
    ns, r = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"', "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="{r}"><sheets><sheet name="s" r:id="r1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<R><Relationship Id="r1" Target="s.xml"/></R>')
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>{strings}</sst>")
        z.writestr("xl/s.xml", f"<worksheet {ns}><sheetData>{sheet}</sheetData></worksheet>")
    return buf.getvalue()


def test_a_sheet_is_read_without_a_tree_of_it():
    """Every kind of cell, a gap, a split text; then millions of empty tags in a few KB must not become memory."""
    got = profile.rows_from(workbook(
        '<row><c r="A1" t="s"><v>0</v></c><c r="C1" t="inlineStr"><is><t>b</t></is></c><c t="s"><v>1</v></c></row>'
        '<row><c r="A2"><v>1.5</v></c><c r="B2"/><c r="C2" t="b"><v>1</v></c><c r="D2" t="str"><f>1</f><v>x&amp;y</v></c></row>',
        "<si><t>a</t></si><si><r><t>c</t></r><r><t>d</t></r></si>"), None)[0]
    assert [list(got[0]), *map(lambda r: list(map(str, r.values())), got)] == [["a", "col_2", "b", "cd"], ["1.5", "None", "True", "x&y"]]
    with pytest.raises(UdcpError) as e:
        profile.rows_from(workbook('<row><c t="s"><v>x</v></c></row>'), None)
    assert e.value.code == "VAL.UNSUPPORTED_FILE"
    bomb = workbook("<a/>" * 1_000_000)
    tracemalloc.start()
    with pytest.raises(UdcpError):
        profile.rows_from(bomb, None)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 20 * 1024 * 1024, peak


def test_a_zip_called_json_inside_a_zip_is_not_opened():
    with pytest.raises(UdcpError) as e:
        profile.rows_from(zipped("a.json", zipped("b.csv", CSV.encode())), None)
    assert e.value.code == "VAL.UNSUPPORTED_FILE"


def test_a_key_repeated_inside_a_packed_file_is_found():
    rows = [{"url": "https://x.test/?key=SECRETKEY1"}]
    assert filerows.holds(zipped("a.csv", b"a,b\n1,SECRETKEY1\n"), [b"SECRETKEY1"], [], 10_000)
    assert filerows.holds(zipped("a.csv", b""), [b"SECRETKEY1"], rows, 10_000)
    assert not filerows.holds(zipped("a.csv", b"a,b\n1,2\n"), [b"SECRETKEY1"], [{"a": "1"}], 10_000)


class Site(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        status, body = {"/shops.csv": (200, CSV.encode("cp949")), "/down.csv": (200, b"<html><body>a,b<br>1,2</body></html>")}.get(
            self.path, (404, b""))
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_a_csv_address_is_tested_imported_and_refreshed(ws, monkeypatch):  # noqa: F811
    """MOCK site, the card's own steps."""
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    at = f"127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", at)
    try:
        u, tid = ws()
        cid = client.post("/api/v1/connections", headers=h(u, tid), json={
            "preset": "web_page", "name": "w-" + uuid.uuid4().hex[:6], "auth_type": "none", "config": {"endpoint": f"http://{at}"}}).json()["id"]
        assert client.post(f"/api/v1/connections/{cid}/test", headers=h(u, tid), params={"path": "/shops.csv"}).json()["result"] == "CONNECTED"

        def add(name, path):
            return client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": name, "path": path})
        d = add("가게", "/shops.csv").json()
        job = drain(d["job_id"])
        assert job["state"] == "COMPLETED" and job["result"]["truncated"] is False, job
        assert client.get(f"/api/v1/datasets/{d['id']}/rows", headers=h(u, tid)).json()["rows"] == SHOPS
        again = client.post(f"/api/v1/datasets/{d['id']}/refresh", headers=h(u, tid))  # the job a schedule queues
        assert again.status_code < 300, again.text
        assert drain(again.json()["job_id"])["state"] == "COMPLETED"
        job = drain(add("고장", "/down.csv").json()["job_id"])
        assert job["state"] == "FAILED" and job["result"]["error_code"] == "DATA.NO_RECORDS"
        twice = add("가게", "/shops.csv")  # what the card turns into "choose another name"
        assert (twice.status_code, twice.json()["error_code"]) == (409, "CONFLICT.ALREADY_EXISTS")
    finally:
        srv.shutdown()


# ---- data.go.kr files (MOCK portal) ----------------------------------------------------------------------------------

PAGE = "https://www.data.go.kr/data/15002686/fileData.do"


def page_html(button=True, fmt="CSV", columns=("공항별", "주차장면적")) -> bytes:
    doc = {"@type": "Dataset", "name": "한국공항공사_공항 주차장 정보", "description": "전국 공항 주차장", "keywords": "공항 주차장",
           "license": {"name": "공공저작물 : 출처표시 (제 1유형)"}, "encodingFormat": fmt, "dateModified": "2026-07-17",
           "variableMeasured": [{"name": c} for c in columns], "additionalProperty": [{"name": "업데이트 주기", "value": "연간"}]}
    click = "<a onclick=\"fileDetailObj.fn_fileDataDown('15002686', 'uddi:784158ac-8e47', '','1', '1')\">다운로드</a>" if button else ""
    return f'<html><script type="application/ld+json">{json.dumps(doc, ensure_ascii=False)}</script>{click}</html>'.encode()


@pytest.fixture
def portal(monkeypatch):
    """The portal's own steps; `asked` is what was requested, in order."""
    p = {"page": page_html(), "gate": (200, b'{"needCaptcha":false}'), "id": "FILE_1", "robots": b"", "asked": [],
         "files": {"FILE_1": CSV.encode("cp949"), "FILE_2": CSV.replace("900", "950").encode("cp949")}}

    def get(url, headers, max_body=0, method="GET", content=None):
        u = urlsplit(url)
        assert u.hostname == "www.data.go.kr"
        if u.path == "/robots.txt":
            return egress.Reply(200, p["robots"], {})
        p["asked"].append((method, u.path))
        form = {k: v[0] for k, v in parse_qs((content or b"").decode() or u.query).items()}
        if u.path == "/data/15002686/fileData.do":
            return egress.Reply(200, p["page"], {})
        if u.path == "/tcs/dss/selectFileDataDownload.do":
            assert form["publicDataDetailPk"] == "uddi:784158ac-8e47" and method == "POST"
            return egress.Reply(200, json.dumps({"status": True, "atchFileId": p["id"], "fileDetailSn": "1"}).encode(), {})
        if u.path == "/cmm/cmm/check-limit.json":
            assert form == {"atchFileId": p["id"], "fileDetailSn": "1"} and method == "POST"
            return egress.Reply(*p["gate"], {})
        assert u.path == "/cmm/cmm/fileDownload.do"
        return egress.Reply(200, p["files"][form["atchFileId"]], {})
    monkeypatch.setattr(webtable, "_ROBOTS", {})
    monkeypatch.setattr(egress, "get", get)
    return p


def test_the_portals_file_comes_the_way_its_button_gets_it(portal):
    assert profile.rows_from(research.data_go_kr_file(PAGE, 1 << 20), None)[0] == SHOPS
    assert portal["asked"] == [("GET", "/data/15002686/fileData.do"), ("POST", "/tcs/dss/selectFileDataDownload.do"),
                               ("POST", "/cmm/cmm/check-limit.json"), ("GET", "/cmm/cmm/fileDownload.do")]


@pytest.mark.parametrize("change,code", [
    ({"gate": (200, b'{"needCaptcha":true}')}, "DATA.DOWNLOAD_BY_HAND"), ({"gate": (403, b"")}, "DATA.DOWNLOAD_BY_HAND"),
    ({"gate": (200, b"{}")}, "DATA.DOWNLOAD_BY_HAND"), ({"gate": (500, b"")}, "NET.UNEXPECTED_RESPONSE"),
    ({"page": page_html(button=False)}, "DATA.DOWNLOAD_BY_HAND"),
    ({"robots": b"User-agent: *\nDisallow: /cmm/"}, "DATA.ROBOTS_DISALLOWED")])
def test_a_captcha_or_a_refusal_stops_before_the_file(portal, change, code):
    portal.update(change)
    with pytest.raises(UdcpError) as e:
        research.data_go_kr_file(PAGE, 1 << 20)
    assert e.value.code == code and ("GET", "/cmm/cmm/fileDownload.do") not in portal["asked"]


def test_a_refresh_takes_the_newest_file_of_the_page(ws, portal, monkeypatch):  # noqa: F811
    u, tid = ws()
    r = client.post("/api/v1/connections", headers=h(u, tid), json={
        "preset": "web_page", "name": "공항", "auth_type": "none", "config": {"endpoint": "https://www.data.go.kr"}})
    assert r.status_code == 201, r.text
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={
        "connection_id": r.json()["id"], "name": "공항 주차장", "path": "/data/15002686/fileData.do"}).json()
    assert drain(d["job_id"])["state"] == "COMPLETED"
    portal["id"] = "FILE_2"  # a new upload: another file id on the same page
    again = client.post(f"/api/v1/datasets/{d['id']}/refresh", headers=h(u, tid)).json()
    assert drain(again["job_id"])["state"] == "COMPLETED"
    rows = client.get(f"/api/v1/datasets/{d['id']}/rows", headers=h(u, tid)).json()["rows"]
    assert [x["매출"] for x in rows] == [1200, 950]


def hit(**kw):
    return {"title": "한국공항공사_공항 주차장 정보", "page": PAGE, "file": True, "summary": "공항 주차장 면적"} | kw


def test_a_portal_file_is_one_click_and_says_what_it_holds(portal):
    c = finddata._catalog(hit(), {}, need(subject="공항 주차장", must=[["공항"]]))
    assert c["kind"] == "table" and c["needs_key"] is False and c["gaps"] == [] and c["proof"] == "page"
    assert "담긴 항목: 공항별, 주차장면적" in c["description"] and "출처표시" in c["description"] and "연간" in c["description"]
    assert c["connect"]["draft"]["config"] == {"endpoint": "https://www.data.go.kr"}
    assert connectform.build_path(c["form"], {f["name"]: f["value"] for f in c["form"]["fields"]}) == "/data/15002686/fileData.do"
    assert portal["asked"] == [("GET", "/data/15002686/fileData.do")]  # looking never downloads


@pytest.mark.parametrize("page,why", [(page_html(button=False), "제공 기관의 사이트"), (page_html(fmt="HWP"), "HWP 파일이라")])
def test_a_file_the_portal_does_not_hold_or_we_cannot_read_stays_a_link(portal, page, why):
    portal["page"] = page
    c = finddata._catalog(hit(), {}, need(subject="공항 주차장", must=[["공항"]]))
    assert c["kind"] == "link" and "connect" not in c and why in c["gaps"][0]


def test_a_data_file_the_search_named_is_one_click(web, monkeypatch):  # noqa: F811
    body = b"Symbol|Security Name|ETF\nAAAP|Pacer ETF|Y\nAACG|ATA Creativity|N\n"
    url = "https://files.test/dir/listed.txt"
    monkeypatch.setattr(webtable, "fetch", lambda u, *a, **k: {url: body, "https://files.test/readme.txt": b"Hello, there\nbye"}[u])
    monkeypatch.setattr(websearch, "router", lambda q: [{"title": "모델이 붙인 이름", "url": u} for u in (url, "https://files.test/readme.txt")])
    got = run(need(subject="Security", must=[["Security"]]))["items"]
    assert [i["name"] for i in got] == ["listed.txt (files.test)"] and web["opened"] == []
    assert got[0]["description"] == "담긴 항목: Symbol, Security Name, ETF · 2행" and got[0]["connect"]["preset"] == "web_page"


def test_the_earthquake_form_makes_the_directorys_own_request():
    form = connectform.OVERRIDES["usgs_earthquake"]
    vals = {f["name"]: f["value"] for f in form["fields"]}
    assert connectform.validate(form, vals) == {} and connectform.validate(form, vals | {"starttime": "지난달"})
    assert connectform.build_path(form, vals) == sources.SOURCES["usgs_earthquake"]["samples"][0]["path"]
    c = finddata.judge(need(subject="지진", must=[["지진"]]), next(
        c for c in finddata._directory(need(subject="지진", must=[["지진"]]), {}) if c["preset"] == "usgs_earthquake"))
    assert c["form"]["name_by"] and c["needs_key"] is False and "2026년 1월 1일부터" in c["missing"][0]  # the period is said


def test_a_monthly_region_import_says_what_names_it():
    form, _ = connectform.data_go_kr("/1613000/X/getX?LAWD_CD=1&DEAL_YMD=2", region="강남구", period="2025년 11월")
    assert form["name_by"] == ["LAWD_CD", "DEAL_YMD"]
