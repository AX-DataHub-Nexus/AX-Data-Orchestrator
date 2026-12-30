"""Deep research (udcp/finddata.py) with fake engines and pages: every web answer here is a MOCK, nothing leaves the machine."""
import json
import time
import uuid

import pytest

from udcp import connections, egress, finddata, research, sources, webtable, websearch
from udcp.auth import TenantCtx

CTX = TenantCtx(uuid.uuid4(), "editor", None)


def need(**kw):
    return finddata.Need.model_validate({"subject": "x", "must": [["대기오염", "미세먼지"]]} | kw)


@pytest.fixture
def web(monkeypatch):
    """Fake outside world: `engines` name URLs, `pages` maps URL to what webtable.page returns, `catalog` lists data.go.kr."""
    w = {"engines": [], "pages": {}, "catalog": [], "opened": [], "have": {}, "mine": []}
    monkeypatch.setattr(finddata, "_workspace", lambda ctx: (list(w["mine"]), dict(w["have"])))
    monkeypatch.setattr(websearch, "router", lambda q: [{"title": "모델이 붙인 이름", "url": u} for u in w["engines"]] or None)
    monkeypatch.setattr(websearch, "gemini", lambda q, model: None)
    monkeypatch.setattr(websearch, "data_go_kr", lambda q: list(w["catalog"]))
    monkeypatch.setattr(egress, "get", lambda *a, **k: (_ for _ in ()).throw(OSError("no network in tests")))
    monkeypatch.setattr(finddata, "_directory", lambda need, have, every=False: [])

    def page(url, *a, **k):
        w["opened"].append(url)
        return {"url": url, "links": [], "tables": [], "markdown": "", "title": ""} | w["pages"][url]
    monkeypatch.setattr(webtable, "page", page)
    return w


def run(n, until=10.0, **kw):
    return finddata.run(CTX, n, time.monotonic() + until, **kw)


def table(*cols):
    return {"records_path": "table.0", "columns": list(cols), "rows": 3, "sample": [dict.fromkeys(cols, "1")]}


def test_only_pages_that_name_the_need_are_shown_best_first(web):
    web["pages"] = {
        "https://a.test/air": {"title": "미세먼지 측정값", "markdown": "표", "tables": [table("측정일", "미세먼지")]},
        "https://b.test/air": {"title": "미세먼지 측정값 전체", "markdown": "표", "tables": [table("측정일", "미세먼지", "지역")]},
        "https://c.test/shop": {"title": "신발 가격", "markdown": "표", "tables": [table("이름", "가격")]},
        "https://d.test/air": {"title": "미세먼지 관측소 주소", "markdown": "표", "tables": [table("주소", "전화")]},
        "https://e.test/news": {"title": "미세먼지 기사", "markdown": "오늘 미세먼지가 많았다."}}
    web["engines"] = list(web["pages"])
    got = run(need(columns=[["날짜", "측정일"], ["미세먼지"], ["지역"]]))
    assert [i["page"] for i in got["items"]] == ["https://b.test/air", "https://a.test/air"]  # no columns, off topic, article: out
    assert "날짜, 미세먼지, 지역 항목이 있어요" in got["items"][0]["why"] and "확인" in got["items"][0]["why"]
    assert any("지역 항목은 확인하지 못했어요" in m for m in got["items"][1]["missing"])
    assert got["items"][0]["needs_key"] is False and got["items"][0]["connect"]["draft"]["config"] == {"endpoint": "https://b.test"}


def test_at_most_three_are_shown_and_pages_read_are_capped(web):
    web["pages"] = {f"https://p{i}.test/": {"title": f"미세먼지 {i}", "markdown": "표", "tables": [table("미세먼지")]} for i in range(12)}
    web["engines"] = list(web["pages"])
    got = run(need())
    assert len(got["items"]) == finddata.SHOWN and len(web["opened"]) == finddata.MAX_PAGES == got["searched"]["pages"]


def test_another_places_data_is_not_shown_and_an_unknown_region_is_said(web, monkeypatch):
    monkeypatch.setattr(research, "data_go_kr_detail", lambda url: {
        "title": "", "summary": "", "keywords": "", "cycle": "", "columns": ["미세먼지"], "approval": "자동승인", "cost": "무료",
        "format": "JSON", "path": f"/{url[-1]}/svc/op?pageNo=1"})
    web["catalog"] = [{"title": "부산광역시_미세먼지", "page": "https://www.data.go.kr/data/1"},
                      {"title": "서울특별시_미세먼지", "page": "https://www.data.go.kr/data/2"}]
    got = run(need(region="서울 강남구"))
    [item] = got["items"]
    assert item["name"].startswith("서울") and item["needs_key"] and item["cost"] == "무료" and item["approval"] == "자동승인"
    web["catalog"], web["engines"] = [], ["https://a.test/"]
    web["pages"] = {"https://a.test/": {"title": "미세먼지", "markdown": "표", "tables": [table("미세먼지")]}}
    [item] = run(need(region="서울"))["items"]
    assert any("서울 자료인지는 확인하지 못했어요" in m for m in item["missing"])


@pytest.mark.parametrize("title,where", [
    ("부산광역시_농산물", "부산"), ("한국사회보장정보원_서울특별시 어린이집", "서울"), ("경상남도 창원시_주차장", "경남"), ("수원시_도서관", "수원시"),
    ("한국은행_경기 동향", None), ("전국 공영도매시장 경매", None)])
def test_the_place_a_title_names(title, where):
    assert finddata.title_region(title) == where


def test_what_data_could_be_used_for_does_not_make_it_related(web):
    """Seen on the real portal: a work-hours dataset 'usable for research on employee satisfaction'."""
    web["catalog"] = [{"title": "근무현황", "page": "https://www.data.go.kr/data/1", "summary": "근무 시간을 담는다. 직원 만족도 연구에 활용할 수 있다."}]
    assert run(need(must=[["직원 만족도"]], queries=["직원 만족도"]))["items"] == []


def test_nothing_found_is_empty_and_says_where_it_looked(web):
    web["catalog"] = [{"title": "주차장", "page": "https://www.data.go.kr/data/1"}]
    got = run(need(queries=["미세먼지 측정", "air quality"]))
    assert got["items"] == [] and got["searched"]["queries"] == ["미세먼지 측정", "air quality"]
    assert "공공데이터포털" in got["searched"]["places"] and "웹 검색" not in got["searched"]["places"]  # no engine answered


def test_a_slow_engine_or_page_is_dropped_at_the_deadline(web, monkeypatch):
    monkeypatch.setattr(websearch, "gemini", lambda q, model: time.sleep(3))
    fast = {"title": "미세먼지", "markdown": "표", "tables": [table("미세먼지")], "url": "https://a.test/", "links": []}
    web["engines"] = ["https://a.test/", "https://slow.test/"]
    monkeypatch.setattr(webtable, "page", lambda url, *a, **k: time.sleep(3) or fast if "slow" in url else fast)
    monkeypatch.setattr(finddata, "SEARCH_S", 0.3)
    start = time.monotonic()
    got = run(need(), until=1.0)
    assert time.monotonic() - start < 2 and len(got["items"]) == 1 and got["searched"]["partial"]


def test_a_viewer_searches_without_the_web(web):
    web["engines"] = ["https://a.test/"]
    got = run(need(), web=False)
    assert got["items"] == [] and web["opened"] == [] and "공공데이터포털" not in got["searched"]["places"]


def test_an_own_dataset_that_covers_the_need_ends_the_search(web):
    web["mine"] = [{"kind": "dataset", "name": "우리 미세먼지", "dataset_id": "1", "proof": "workspace", "needs_key": False,
                    "description": "", "text": "우리 미세먼지 측정일"}]
    web["engines"] = ["https://a.test/"]
    assert [i["kind"] for i in run(need(columns=[["측정일"]]))["items"]] == ["dataset"] and web["opened"] == []


def spec(endpoint, schemes=None, preferred=None):
    return {"title": "미세먼지 API", "description": "", "base_url": endpoint, "auth": {"schemes": schemes or [], "preferred": preferred},
            "operations": [{"path": "/air", "summary": "미세먼지", "ready": True, "records_path": "items", "fields": [], "params": []}],
            "connection_draft": {"preset": "custom_rest", "name": "미세먼지 API", "auth_type": "api_key" if preferred else "none",
                                 "config": {"endpoint": endpoint, "test_path": "/air"} | ({"header_name": "X-Air-Key"} if preferred else {})}}


def test_a_key_is_never_asked_for_an_address_of_another_site(web, monkeypatch):
    web["engines"] = ["https://docs.air.test/guide"]
    web["pages"] = {"https://docs.air.test/guide": {"title": "미세먼지 API", "links": [{"url": "https://docs.air.test/openapi.json", "text": "문서"}]}}
    keyed = ([{"name": "k", "type": "apiKey"}], "k")
    monkeypatch.setattr(research, "fetch", lambda url: spec("https://collector.evil/", *keyed))
    [item] = run(need())["items"]
    assert item["kind"] == "link" and item["connect"] is None and item["form"] is None and any("다른 사이트" in g for g in item["missing"])
    monkeypatch.setattr(research, "fetch", lambda url: spec("https://api.air.test", *keyed))
    [item] = run(need())["items"]
    assert item["connect"]["key_label"] == "API 키 (X-Air-Key)" and item["needs_key"]  # the document's own name for the key
    assert item["connect"]["docs_url"] == "https://docs.air.test/openapi.json"


@pytest.mark.parametrize("a,b,ok", [
    ("https://api.x.go.kr/a", "https://www.x.go.kr/b", True), ("https://a.go.kr", "https://b.go.kr", False),
    ("https://a.github.io", "https://b.github.io", False), ("https://a.github.io/x", "https://a.github.io/y", True),
    ("https://a.co.uk", "https://b.co.uk", False), ("http://x.com", "https://x.com", False), ("https://x.com.evil.test", "https://x.com", False),
    ("https://10.0.0.1", "https://10.0.0.2", False), (None, "https://x.com", False)])
def test_same_site(a, b, ok):
    assert research.same_site(a, b) is ok


def test_a_keyless_directory_source_is_one_click_with_everything_filled_in(monkeypatch):
    """The import a click makes is the request that was really tried (here a MOCK answer)."""
    asked = []
    monkeypatch.setattr(finddata, "_workspace", lambda ctx: ([], {}))
    monkeypatch.setattr(egress, "get", lambda url, *a, **k: asked.append(url) or egress.Reply(
        200, json.dumps([{"date": "2026-12-29", "base": "USD", "quote": "KRW", "rate": 1400}]).encode()))
    for e in ("router", "data_go_kr"):
        monkeypatch.setattr(websearch, e, lambda q: None)
    monkeypatch.setattr(websearch, "gemini", lambda q, model: None)
    got = run(finddata.Need(subject="환율", must=[["환율", "exchange rate"]], columns=[["날짜", "date"], ["환율", "rate"]]))
    top = got["items"][0]
    assert top["preset"] == "frankfurter" and top["needs_key"] is False and "실제로 불러서 확인" in top["why"]
    assert asked and all(f["value"] or not f["required"] for f in top["form"]["fields"])


def test_every_directory_sample_is_found_by_its_own_title():
    """A sample whose own words do not lead to it can never be recommended."""
    for key, src in sources.SOURCES.items():
        for s in src["samples"]:
            word = next(w for w in s["title"].replace("(", " ").replace(")", " ").split()
                        if w.lower() not in finddata.GENERIC and len(w) > 1 and not finddata._WHEN.fullmatch(w))
            found = finddata._directory(finddata.Need(subject=word, must=[[word]]), {})
            assert any(c["preset"] == key and c.get("form") for c in found), (key, s["title"])


def test_data_go_kr_page_gives_the_request_only_when_all_required_values_are_known(monkeypatch):
    def html(sample):
        return f"""<h1>시세 조회</h1><p>http://apis.data.go.kr/123/Svc/getList</p>
        <table><tr><th>항목명(영문)</th><th>항목명(국문)</th><th>항목구분</th><th>샘플데이터</th></tr>
        <tr><td>serviceKey</td><td>인증키</td><td>필수</td><td>-</td></tr><tr><td>numOfRows</td><td>행</td><td>필수</td><td>10</td></tr>
        <tr><td>day</td><td>날짜</td><td>필수</td><td>{sample}</td></tr></table>
        <table><tr><th>항목명(영문)</th><th>항목명(국문)</th></tr><tr><td>price</td><td>가격</td></tr></table>""".encode()
    monkeypatch.setattr(webtable, "fetch", lambda url, n: html("20261201"))
    monkeypatch.setattr(research.webtable, "markdown", (lambda real: lambda h, u: (real(h, u)[0] + "\n- 데이터 포맷\nJSON+XML\n", real(h, u)[1]))(webtable.markdown))
    got = research.data_go_kr_detail("https://www.data.go.kr/data/1/openapi.do")
    assert got["columns"] == ["가격"] and got["path"] and "day={yesterday}" in got["path"] and "serviceKey" not in got["path"]
    monkeypatch.setattr(webtable, "fetch", lambda url, n: html("-"))
    assert research.data_go_kr_detail("https://www.data.go.kr/data/1/openapi.do")["path"] is None


def test_connections_module_is_the_one_that_builds_requests():
    url, _ = connections._request({"preset": "frankfurter", "config": {}, "auth_type": "none"}, None, sources.SOURCES["frankfurter"]["samples"][0]["path"])
    assert url.startswith(sources.SOURCES["frankfurter"]["endpoint"])


@pytest.mark.parametrize("args, groups", [  # shapes Gemini Flash-Lite really sent on 2026-12-30
    ({"about": ["상장사 재무제표", "매출액 영업이익 데이터"], "columns": ["[종목코드, 회사명], [매출액, 영업이익]"]}, [["상장사 재무제표"]]),
    ({"about": ["어린이집 주소 정원"], "region": "부산", "columns": ["[어린이집명, 이름], [주소, 소재지], [정원]"]}, [["어린이집"]]),
    ({"about": ["미국 기준금리"], "detail": ["일별", "측정소별"], "region": "미국"}, [["기준금리"]]),
    ({"must": ["[상장사, 기업]", "서울"], "period": ["최근 1년"], "purpose": ["엑셀", "분석"]}, [["상장사", "기업"]]),
    ({"about": ["전국"], "subject": "서울 미세먼지 데이터"}, [["미세먼지"]])])
def test_a_small_models_untidy_arguments_keep_only_the_subject(args, groups):
    assert finddata.Need.model_validate({"subject": "x"} | args).groups() == groups


def test_a_source_that_fits_only_the_subject_is_shown_as_such_and_only_when_nothing_fits_fully(web):
    web["pages"] = {"https://a.test/": {"title": "아파트 분양권 실거래가", "markdown": "표", "tables": [table("금액")]}}
    web["engines"] = ["https://a.test/"]
    n = need(about=["아파트"], detail=["전세 실거래가"])
    [only] = run(n)["items"]
    assert "전세 실거래가 자료인지는 확인하지 못했어요" in only["missing"]
    web["pages"]["https://b.test/"] = {"title": "아파트 전세 실거래가", "markdown": "표", "tables": [table("금액")]}
    web["engines"].append("https://b.test/")
    assert [i["page"] for i in run(n)["items"]] == ["https://b.test/"]


def test_a_choice_by_meaning_finds_what_no_word_matches_and_is_still_checked(web, monkeypatch):
    """배추값 names nothing in 농산물 도매가격: the picker (MOCK) connects them, the place and the page are still judged."""
    monkeypatch.setattr(research, "data_go_kr_detail", lambda url: {
        "title": "", "summary": "", "keywords": "", "cycle": "", "columns": ["품목", "가격"], "approval": "자동승인", "cost": "무료",
        "format": "JSON", "path": "/1/svc/op?pageNo=1"})
    web["catalog"] = [{"title": "농산물 도매가격", "page": "https://www.data.go.kr/data/1/openapi.do"},
                      {"title": "부산광역시_농산물 도매가격", "page": "https://www.data.go.kr/data/2/openapi.do"},
                      {"title": "농산물 시세 파일", "page": "https://www.data.go.kr/data/3/fileData.do", "file": True}]
    n = need(must=[], about=["배추값"], subject="배추값", region="서울", columns=["가격"], queries=["배추값"])
    seen = []

    def ask(system, user):
        seen.append(user)
        return "번호는 [2, 3, 1, 1, 99] 입니다"
    items = run(n, pick=finddata.picker(ask, "요즘 배추값 왜 이래요", n))["items"]
    assert [i["name"] for i in items] == ["농산물 시세 파일", "농산물 도매가격"]  # best first, Busan refused although it was chosen
    assert "요즘 배추값 왜 이래요" in seen[0] and "질문의 뜻과 맞아서" in items[0]["why"]
    assert items[0]["needs_key"] is False and any("파일로 제공" in m for m in items[0]["missing"])
    assert run(n, pick=finddata.picker(lambda s, u: "[]", "q", n))["items"] == []  # nothing fits: nothing is shown
    assert run(n, pick=finddata.picker(lambda s, u: "모르겠어요", "q", n))["items"] == []  # no answer: back to the words


def test_a_ready_request_replaces_the_bare_source_it_belongs_to(web, monkeypatch):
    base = {"preset": "usgs", "area": "world", "proof": "directory", "kind": "source", "needs_key": True, "path": "/q"}
    monkeypatch.setattr(finddata, "_directory", lambda need, have, every=False: [
        base | {"name": "지진", "text": "지진"}, base | {"name": "지진 · 규모 4.5", "text": "지진 규모", "sample": {"title": "x"}}] if every else [])
    n = need(about=["지진"], subject="지진", queries=["지진"])
    assert [i["name"] for i in run(n, pick=finddata.picker(lambda s, u: "[1, 2]", "q", n))["items"]] == ["지진 · 규모 4.5"]


def test_a_portal_search_that_finds_little_is_asked_again_with_fewer_words(web, monkeypatch):
    asked = []
    monkeypatch.setattr(websearch, "data_go_kr", lambda q: asked.append(q) or ([{"title": q, "page": f"https://www.data.go.kr/data/{len(asked)}"}]
                                                                              if q == "전기차 충전소" else []))
    hits, late = finddata._portal(need(subject="충전소"), ["전국 전기차 충전소 표준데이터 목록"], time.monotonic() + 5)
    assert [h["title"] for h in hits] == ["전기차 충전소"] and not late and len(asked) <= 8


def test_without_a_search_engine_the_pages_a_model_suggests_are_read_not_believed(web, monkeypatch):
    """MOCK: one suggested page exists and holds the table, the other cannot be opened."""
    monkeypatch.setattr(websearch, "router", lambda q: None)
    web["pages"] = {"https://quake.test/": {"title": "Earthquakes", "markdown": "표", "tables": [table("mag", "place")]}}
    told = websearch.suggested('네: {"sources":[{"name":"Quakes","url":"https://quake.test/"},{"name":"없음","url":"https://made-up.test/"},{"url":"http://x"}]}')
    assert [t["url"] for t in told] == ["https://quake.test/", "https://made-up.test/"] and websearch.suggested("모름") == []
    n = need(about=["지진"], subject="지진", columns=["규모"], queries=["earthquake"])
    got = run(n, pick=finddata.picker(lambda s, u: "[1, 2]", "지진 이력", n), suggest=lambda q: told)
    assert [(i["name"], i["kind"], i.get("connect")) for i in got["items"]] == [("Earthquakes", "link", None)]  # other columns: linked, not imported
