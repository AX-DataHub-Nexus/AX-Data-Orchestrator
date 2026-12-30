"""data.go.kr with a key, from the chat's form to a dataset. MOCK gateway: a local HTTP server. Its refusals 20, 30 and 12
are bodies recorded from the real gateway on 2026-12-30; 22, 23 and 31 use the same envelope with the names in the portal's
error table; the apartment rows follow the API's published schema (no real answer with rows has been recorded: that needs
a key). The last test makes the same trip for REAL and is SKIPPED without DATA_GO_KR_KEY in the environment."""
import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import text

from test_datasets import base, client, drain, ws  # noqa: F401  (fixtures)
from test_members import h
from udcp import connectform, connections, profile, sources
from udcp.errors import UdcpError
from udcp.presets import PRESETS
from udcp.provisioning import system_engine

KEY = "Ab+/" * 21 + "abc="  # 88 characters, as the portal issues them
APT = "/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
PAGE = 2


def refusal(name: str, why: str, code: int) -> bytes:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<OpenAPI_ServiceResponse>\n<cmmMsgHeader>\n  <errMsg>{name}</errMsg>\n'
            f"  <returnAuthMsg>{why}</returnAuthMsg>\n  <returnReasonCode>{code}</returnReasonCode>\n</cmmMsgHeader>\n</OpenAPI_ServiceResponse>").encode()


UNKNOWN = refusal("SERVICE_KEY_IS_NOT_REGISTERED_ERROR", "등록되지 않은 서비스키", 30)
BY_PATH = {"/1/Expired/get": (401, refusal("DEADLINE_HAS_EXPIRED_ERROR", "활용기간 만료", 31)),
           "/1/Daily/get": (429, refusal("LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR", "서비스 요청제한횟수 초과", 22)),
           "/1/Fast/get": (429, refusal("LIMITED_NUMBER_OF_SERVICE_REQUESTS_PER_SECOND_EXCEEDS_ERROR", "초당 제한", 23)),
           "/1/Denied/get": (200, refusal("SERVICE ACCESS DENIED ERROR.", "서비스 접근거부", 20)),  # older services: 200, spaces
           "/1/Gone/get": (400, refusal("NO_OPENAPI_SERVICE_ERROR", "해당 오픈API 서비스가 없거나 폐기됨", 12)),
           "/1/NotMine/get": (403, UNKNOWN)}


def apartments(rows: list[tuple], total: int) -> bytes:
    items = "".join(f"<item><aptNm>{n}</aptNm><bonbun>{b}</bonbun><dealAmount>{a}</dealAmount><excluUseAr>84.9</excluUseAr>"
                    f"<rgstDate> </rgstDate><sggCd>11680</sggCd></item>" for n, b, a in rows)
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><response><header><resultCode>000</resultCode><resultMsg>OK</resultMsg>'
            f"</header><body><items>{items}</items><numOfRows>{PAGE}</numOfRows><pageNo>1</pageNo><totalCount>{total}</totalCount></body></response>").encode()


ROWS = [("래미안", "0012", "82,500"), ("은마", "0316", "245,000"), ("현대", "0001", "310,000"), ("우성", "0077", "199,000")]


class Gateway(BaseHTTPRequestHandler):
    asked: list = []

    def do_GET(self):  # noqa: N802
        u = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        Gateway.asked.append((u.path, q))
        if q.get("serviceKey") != KEY:
            status, body = 403, UNKNOWN
        elif u.path in BY_PATH:
            status, body = BY_PATH[u.path]
        elif q["LAWD_CD"] == "11110":  # one sale that month
            status, body = 200, apartments(ROWS[:1] if q["pageNo"] == "1" else [], 1)
        else:
            n = int(q["pageNo"])
            status, body = 200, apartments(ROWS[(n - 1) * PAGE:n * PAGE], len(ROWS))
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def gateway(ws, monkeypatch):  # noqa: F811
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Gateway.asked = []
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setitem(PRESETS, "data_go_kr", PRESETS["data_go_kr"] | {"endpoint": f"http://127.0.0.1:{srv.server_address[1]}"})
    yield ws
    srv.shutdown()


def connect(u, tid, key=KEY, name="공공데이터포털") -> str:
    r = client.post("/api/v1/connections", headers=h(u, tid), json={"preset": "data_go_kr", "name": name, "secret": {"value": key}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def try_(u, tid, cid, path) -> tuple:
    r = client.post(f"/api/v1/connections/{cid}/test", headers=h(u, tid), params={"path": path}).json()
    return r["result"], r["error_code"]


def state(u, tid, cid) -> str:
    return next(c for c in client.get("/api/v1/connections", headers=h(u, tid)).json() if c["id"] == cid)["state"]


def apartment_path(region: str, period: str = "") -> str:
    s = next(s for s in sources.SOURCES["data_go_kr"]["samples"] if s.get("apply") == "15126468")
    form, _ = connectform.data_go_kr(s["path"], s["records_path"], region, period)
    vals = {f["name"]: f["value"] for f in form["fields"]}
    assert connectform.validate(form, vals) == {}
    return connectform.build_path(form, vals)


def trip(u, tid, cid, path) -> tuple[dict, list[dict]]:
    """The card's own steps: test with the import's request, then import every page."""
    assert try_(u, tid, cid, path) == ("CONNECTED", None)
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": cid, "name": path[-100:], "path": path,
                    "records_path": "response.body.items.item", "page_param": "pageNo", "max_pages": 5}).json()
    job = drain(d["job_id"])
    assert job["state"] == "COMPLETED", job
    return job["result"], client.get(f"/api/v1/datasets/{d['id']}/rows?limit=500", headers=h(u, tid)).json()["rows"]


def test_apartment_sales_from_the_persons_words_to_rows(gateway):
    """MOCK gateway. XML only: every page is read, codes keep their zeros, blanks are empty, the last page ends the read."""
    u, tid = gateway()
    path = apartment_path("서울 강남구", "2025년 11월")
    assert path.startswith(APT + "?LAWD_CD=11680&DEAL_YMD=202511&")
    out, rows = trip(u, tid, cid := connect(u, tid), path)
    assert out["rows"] == 4 and [r["aptNm"] for r in rows] == [r[0] for r in ROWS]
    assert rows[0]["bonbun"] == "0012" and rows[0]["dealAmount"] == 82500 and rows[0]["rgstDate"] is None
    out, rows = trip(u, tid, cid, apartment_path("종로구"))  # a single sale is a table of one row
    assert out["rows"] == 1 and rows[0]["aptNm"] == "래미안"
    assert all(q["DEAL_YMD"].isdigit() and len(q["DEAL_YMD"]) == 6 for p, q in Gateway.asked if p == APT)


@pytest.mark.parametrize("path,result,code", [
    ("/1/Expired/get", "AUTH_FAILED", "AUTH.EXPIRED"), ("/1/Daily/get", "RATE_LIMITED", "RATE.PROVIDER_DAILY"),
    ("/1/Fast/get", "RATE_LIMITED", "RATE.LIMITED"), ("/1/Denied/get", "PERMISSION_DENIED", "PERM.NOT_APPROVED"),
    ("/1/Gone/get", "CONNECTION_FAILED", "NET.UNEXPECTED_RESPONSE"), ("/1/NotMine/get", "PERMISSION_DENIED", "AUTH.KEY_OR_APPROVAL")])
def test_each_refusal_has_its_own_reason(gateway, path, result, code):
    """MOCK gateway."""
    u, tid = gateway()
    assert try_(u, tid, connect(u, tid), path) == (result, code)


def test_a_key_that_works_elsewhere_means_the_approval_is_missing(gateway, monkeypatch):
    """MOCK gateway: the same code 30, told apart by what this workspace already knows."""
    u, tid = gateway()
    good = connect(u, tid)
    assert try_(u, tid, good, apartment_path("강남구"))[0] == "CONNECTED"
    assert try_(u, tid, good, "/1/NotMine/get") == ("PERMISSION_DENIED", "PERM.NOT_APPROVED")
    assert state(u, tid, good) == "CONNECTED"  # its other datasets go on
    encoded = connect(u, tid, KEY.replace("+", "%2B").replace("/", "%2F").replace("=", "%3D"), "같은 키")
    assert try_(u, tid, encoded, "/1/NotMine/get") == ("PERMISSION_DENIED", "PERM.NOT_APPROVED")
    other = connect(u, tid, "Zz+/" * 22, "다른 키")
    assert try_(u, tid, other, "/1/NotMine/get") == ("PERMISSION_DENIED", "AUTH.KEY_OR_APPROVAL")
    real, broken = connections.vault.unseal, connections.vault.aad(uuid.UUID(str(tid)), uuid.UUID(str(good)), 1)
    hit = []
    with monkeypatch.context() as m:  # a sibling whose secret cannot be opened does not decide this test
        m.setattr(connections.vault, "unseal", lambda s_, ad, *a: hit.append(1) or 1 / 0 if ad == broken else real(s_, ad, *a))
        assert try_(u, tid, other, "/1/NotMine/get") == ("PERMISSION_DENIED", "AUTH.KEY_OR_APPROVAL") and hit
    v, vid = gateway()  # another workspace's working key says nothing here
    assert try_(v, vid, connect(v, vid), "/1/NotMine/get") == ("PERMISSION_DENIED", "AUTH.KEY_OR_APPROVAL")
    d = client.post("/api/v1/datasets", headers=h(u, tid), json={"connection_id": good, "name": "x", "path": "/1/NotMine/get"}).json()
    assert drain(d["job_id"])["result"]["error_code"] == "PERM.NOT_APPROVED"
    with system_engine().begin() as s:
        kept = s.execute(text("select coalesce(string_agg(last_test::text, ''), '') from platform.connections where tenant_id = :t"), {"t": tid}).scalar()
    assert KEY not in kept


@pytest.mark.parametrize("key", [KEY[:40] + " " + KEY[41:], KEY[:-4] + "%3", "serviceKey=" + KEY, "발급받은 인증키를 넣으세요"])
def test_what_cannot_be_a_key_is_never_sent(gateway, key):
    u, tid = gateway()
    assert try_(u, tid, connect(u, tid, key), "/1/NotMine/get") == ("AUTH_FAILED", "AUTH.KEY_FORMAT") and Gateway.asked == []


def test_a_cut_key_is_named_after_the_gateway_refused_it(gateway):
    """MOCK gateway. Length alone does not stop a key from being sent: the portal may issue another kind one day."""
    u, tid = gateway()
    assert try_(u, tid, connect(u, tid, KEY[:-2]), "/1/NotMine/get") == ("AUTH_FAILED", "AUTH.KEY_FORMAT") and len(Gateway.asked) == 1


@pytest.mark.parametrize("given", [KEY, "Ab%2B%2F" * 21 + "abc%3D", "Ab%252B%252F" * 21 + "abc%253D", f" {KEY}\n"])
def test_every_form_of_one_key_is_sent_as_issued(given):
    url, _ = connections._request({"preset": "data_go_kr", "config": {}, "auth_type": "api_key"}, {"value": given}, "/1/a")
    assert parse_qs(urlsplit(url).query)["serviceKey"] == [KEY]


# ---- XML as rows ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", [None, "response.body.items.item", "response.body.items", "body.items.item"])
def test_xml_rows_are_found_like_json_rows(path):
    one, two = apartments(ROWS[:1], 1), apartments(ROWS[:2], 2)
    assert [len(profile.rows_from(b, path)[0]) for b in (one, two)] == [1, 2]
    for bad in (apartments([], 0), apartments([], 0).replace(b"<resultCode>000", b"<resultCode>22"), UNKNOWN):
        with pytest.raises(UdcpError) as e:
            profile.rows_from(bad, path)
        assert e.value.code == "DATA.NO_RECORDS"


def test_xml_shapes_that_carry_data_in_other_ways():
    rows = lambda b: profile.rows_from(b, None)[0]  # noqa: E731
    assert rows(b'<r><row id="01" v="2"/><row id="03" v=""/></r>') == [{"id": "01", "v": "2"}, {"id": "03", "v": ""}]
    assert rows(b'<results><data><item><col name="a">1</col><col name="b"/></item></data></results>') == [{"item.a": "1", "item.b": None}]
    assert rows('<?xml version="1.0" encoding="EUC-KR"?><r><row><a>서울</a></row></r>'.encode("cp949")) == [{"a": "서울"}]
    assert rows(b"<r><row><a><![CDATA[x & y]]></a></row></r>") == [{"a": "x & y"}]


@pytest.mark.parametrize("body", [
    b'<!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><r><row><x>&b;</x></row></r>',
    b'<!DOCTYPE r SYSTEM "http://127.0.0.1/x.dtd"><r><row><x>1</x></row></r>',
    b"<r><row><x>&undefined;</x></row></r>", b"<r><row>", b"<html><body><p>login</p></body></html>",
    b"<a>" * 40 + b"</a>" * 40])
def test_unsafe_or_broken_xml_is_refused(body):
    with pytest.raises(UdcpError):
        profile.rows_from(body, None)


def test_the_number_of_xml_elements_is_limited(monkeypatch):
    monkeypatch.setattr(profile, "XML_ELEMENTS", 50)
    with pytest.raises(UdcpError) as e:
        profile.rows_from(b"<r>" + b"<a/>" * 60 + b"</r>", None)
    assert e.value.code == "VAL.INVALID_INPUT"


# ---- the place a person names ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("words,code,choices", [
    ("서울 강남구", "11680", 1), ("분당", "41135", 1), ("수원 영통구", "41117", 1), ("광주 남구", "12270", 1), ("경기 광주", "41610", 1),
    ("서울", "", 25), ("고성군", "", 2), ("수원시", "", 4), ("", "", 256), ("전국", "", 256)])
def test_a_region_code_is_the_official_one_or_is_asked(words, code, choices):
    options, got = connectform.region_codes(words)
    assert got == code and len(options) == choices and all(len(o[0]) == 5 for o in options)


# ---- the real gateway -----------------------------------------------------------------------------------------------

def test_real_gateway_from_key_to_rows(ws):  # noqa: F811
    """REAL calls to apis.data.go.kr: needs a key approved for data 15126468 (아파트 매매 실거래가 상세)."""
    if not os.environ.get("DATA_GO_KR_KEY"):
        pytest.skip("SKIPPED: DATA_GO_KR_KEY not set")
    u, tid = ws()
    out, rows = trip(u, tid, connect(u, tid, os.environ["DATA_GO_KR_KEY"]), apartment_path("서울 강남구"))
    assert out["rows"] > 0 and {"aptNm", "dealAmount", "excluUseAr"} <= set(rows[0])
    assert os.environ["DATA_GO_KR_KEY"] not in json.dumps(rows)
