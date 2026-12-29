"""Open data directory: key placement in query/path, 200-with-error documents, search and the assistant's tools."""
from urllib.parse import parse_qs, urlsplit

import pytest

from udcp import connections, sources
from udcp.presets import PRESETS


@pytest.fixture
def fake(monkeypatch):
    q = dict(name="Q", category="공개 데이터", endpoint="https://q.example", test_path="/t?x=1", auth=["api_key"],
             key_query="serviceKey", topics=["아파트", "실거래가", "real estate"], description="아파트 매매 실거래가",
             error_markers=[(b"SERVICE_KEY_IS_NOT_REGISTERED", "AUTH_FAILED")])
    pth = dict(name="P", category="공개 데이터", endpoint="https://p.example/api", test_path="/S/{key}/json/1/5",
               auth=["api_key"], key_in_path=True, topics=["zz환율", "zz exchange"], description="zz 통계")
    for k, v in (("zz_q", q), ("zz_p", pth)):
        monkeypatch.setitem(PRESETS, k, v)
        monkeypatch.setitem(sources.SOURCES, k, v)
    return q, pth


def _conn(preset):
    return {"preset": preset, "config": {}, "auth_type": "api_key"}


def test_query_key_is_added_once_and_an_encoded_key_is_not_encoded_twice(fake):
    for given in ("a+b/c==", "a%2Bb%2Fc%3D%3D"):  # data.go.kr's decoding and encoding forms of one key
        url, headers = connections._request(_conn("zz_q"), {"value": given})
        assert parse_qs(urlsplit(url).query) == {"x": ["1"], "serviceKey": ["a+b/c=="]}
        assert "a+b" not in str(headers)


def test_path_key_fills_the_placeholder_url_safe(fake):
    url, _ = connections._request(_conn("zz_p"), {"value": "k/1?"})
    assert url == "https://p.example/api/S/k%2F1%3F/json/1/5"


def test_a_200_error_document_is_an_auth_failure(fake):
    body = b"<OpenAPI_ServiceResponse><returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>"
    assert connections.classify(fake[0], 200, body, None) == ("AUTH_FAILED", "AUTH.INVALID_CREDENTIALS")


def test_find_ranks_korean_compounds_and_english(fake):
    assert sources.find("아파트실거래가 추이")[0][0] == "zz_q"
    assert sources.find("zz exchange")[0][0] == "zz_p"
    assert all(k != "zz_q" for k, _ in sources.find("날씨"))


def test_every_directory_entry_is_a_complete_preset():
    for k, p in sources.SOURCES.items():
        assert p["endpoint"].startswith("https://"), k  # egress refuses plaintext to outside hosts
        assert p["topics"] and p["description"] and p["docs_url"], k
        if p["auth"] != ["none"]:
            assert p["signup_url"] and (p.get("key_query") or p.get("key_in_path") or p.get("key_header") or p.get("pair_query")), k
        if p.get("key_in_path"):
            assert p["test_path"].count("{key}") == 1 and all(s["path"].count("{key}") == 1 for s in p["samples"]), k
        for s in p.get("samples", []):
            assert s["path"].startswith("/") and "serviceKey=" not in s["path"], k


def test_scrub_covers_every_echoed_form_of_the_key():
    from udcp.datasets import _scrub
    forms = _scrub({"value": "ab/cd+ef=="})
    for echoed in (b"ab/cd+ef==", b"ab%2Fcd%2Bef%3D%3D", b"ab%2Fcd%2Bef%3D%3D", b"ab\\/cd+ef=="):
        assert any(f == echoed for f in forms), echoed
    assert _scrub({"value": "short"}) == [] and _scrub(None) == []  # a short value would blank ordinary text


def test_date_placeholders_fill_in_korean_time_at_each_request():
    from datetime import datetime, timezone

    from udcp.connections import fill_dates
    now = datetime(2027, 1, 1, 15, 30, tzinfo=timezone.utc)  # 2027-01-02 00:30 KST
    assert fill_dates("/a?d={today}&y={yesterday}&w={today-7}", now) == "/a?d=20270102&y=20270101&w=20261226"
    assert fill_dates("/r?to={yesterday_iso}&t={today_iso}", now) == "/r?to=2027-01-01&t=2027-01-02"
    assert fill_dates("/n?base_date={hour_ago_date}&base_time={hour_ago}", now) == "/n?base_date=20270101&base_time=2300"
    assert fill_dates("/x/{key}/y", now) == "/x/{key}/y"  # the key placeholder is not a date
