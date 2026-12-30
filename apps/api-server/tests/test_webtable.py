"""The crawling engine as pure functions: HTML tables, encodings, the catalog search parser, paired-key requests."""
from udcp import webtable
from udcp.connections import _request


def test_tables_take_header_cells_spans_and_skip_script_text():
    html = ("<table><tr><th>품목</th><th colspan='2'>가격</th></tr><tr><td>배추<script>x()</script></td><td>1</td><td>2</td></tr>"
            "<tr><td></td><td></td><td></td></tr><tr><td>무</td></tr></table>").encode()
    assert webtable.tables(html) == [[{"품목": "배추", "가격": "1", "가격_2": "2"}, {"품목": "무", "가격": "", "가격_2": ""}]]


def test_a_cp949_page_and_a_headerless_single_row_table():
    html = "<html><meta charset='euc-kr'><table><tr><td>쌀</td><td>20kg</td></tr></table></html>".encode("cp949")
    assert webtable.tables(html) == [[{"열1": "쌀", "열2": "20kg"}]]


def test_the_data_go_kr_search_page_is_read_into_results(monkeypatch):
    page = ('<div class="apply-result-item"><span class="krds-badge small bg-light-secondary">농축수산</span>'
            '<span class="krds-badge file-ext-css" data-ext="XML"> XML </span><a href="/data/15004517/openapi.do"> 주요 품목 <em>가격</em> </a>'
            '<span class="apply-result-summary"> 가락시장 <em>농산물</em> 가격 </span></div>').encode()
    monkeypatch.setattr(webtable, "fetch", lambda url: page)
    assert webtable.search_data_go_kr("농산물") == [{"title": "주요 품목 가격", "page": "https://www.data.go.kr/data/15004517/openapi.do",
                                                    "id": "15004517", "file": False, "summary": "가락시장 농산물 가격", "format": "XML", "categories": ["농축수산"]}]


def test_kamis_sends_its_id_and_key_as_query_parameters():
    url, headers = _request({"preset": "kamis", "config": {}, "auth_type": "basic"}, {"username": "me", "password": "k&1"})
    assert url.endswith("&p_cert_id=me&p_cert_key=k%261") and "Authorization" not in headers


def test_robots_follows_one_same_host_redirect_and_a_network_failure_is_a_net_error(monkeypatch):
    import httpx
    import pytest
    from udcp import egress, webtable
    from udcp.errors import UdcpError
    calls: list[str] = []

    def fake(url, headers, max_body=0, **_):
        calls.append(url)
        if url == "http://a.example/robots.txt":
            return egress.Reply(301, b"", {"location": "https://a.example/robots.txt"})
        if url == "https://a.example/robots.txt":
            return egress.Reply(200, b"User-agent: *\nDisallow: /private")
        if url == "http://b.example/robots.txt":  # a redirect to another host is not followed
            return egress.Reply(302, b"", {"location": "https://evil.example/robots.txt"})
        if "c.example" in url:
            raise httpx.ConnectError("refused")
        return egress.Reply(200, b"<table><tr><th>a</th></tr><tr><td>1</td></tr></table>")
    monkeypatch.setattr(egress, "get", fake)
    webtable._ROBOTS.clear()
    assert webtable.allowed("http://a.example/open") and not webtable.allowed("http://a.example/private/x")
    assert "https://evil.example/robots.txt" not in calls and not webtable.allowed("http://b.example/x")
    with pytest.raises(UdcpError) as e:
        webtable.fetch("http://c.example/page")
    assert e.value.code.startswith("NET.")  # unreachable is not "robots disallow"
    n = len(calls)
    with pytest.raises(UdcpError):
        webtable.fetch("http://c.example/other")
    assert len(calls) == n  # the failure is cached for a minute
    webtable._ROBOTS.clear()
