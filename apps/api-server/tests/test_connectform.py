"""Connect forms (udcp/connectform.py): derived specs are validated and capped; model-filled values never carry keys."""
import re
import uuid

from test_assistant import ws  # noqa: F401  (fixture)
from udcp import assistant, connectform
from udcp.auth import TenantCtx
from udcp.sources import GUIDES, SOURCES


def test_every_curated_form_is_well_formed():
    for key, spec in connectform.OVERRIDES.items():
        assert key in SOURCES or key in GUIDES, key
        assert spec["access"] in ("api", "guide") and len(spec["fields"]) <= connectform.MAX_FIELDS
        for f in spec["fields"]:
            assert connectform.NAME.fullmatch(f["name"]) and f["at"] in ("path", "query", "meta")
            if f["pattern"]:
                re.compile(f["pattern"])
            assert not connectform._ok(f, f["value"]) or not f["value"], (key, f["name"])  # defaults pass their own rules
    for key, src in SOURCES.items():  # every directory source gets a form, override or generic
        spec = connectform.for_source(key, src)
        assert spec["fields"] and all(f["name"] != "serviceKey" for f in spec["fields"])


def test_validate_and_build_path_kosis():
    spec = connectform.OVERRIDES["kosis"]
    vals = {f["name"]: f["value"] for f in spec["fields"]}
    assert connectform.validate(spec, vals) == {}
    p = connectform.build_path(spec, vals)
    assert p.startswith("/Param/statisticsParameterData.do?") and "orgId=101" in p and "tblId=DT_1IN1502" in p
    bad = connectform.validate(spec, vals | {"tbl_id": "DT 1; drop", "prd_se": "X", "org_id": ""})
    assert set(bad) == {"tbl_id", "prd_se", "org_id"} and "입력해 주세요" in bad["org_id"]


def test_data_go_kr_query_cannot_carry_the_key_and_keeps_date_placeholders():
    spec = connectform.OVERRIDES["data_go_kr"]
    assert "query" in connectform.validate(spec, {"service_path": "/1360000/X/getY", "query": "serviceKey=abc&pageNo=1"})
    p = connectform.build_path(spec, {"service_path": "/1360000/X/getY", "query": "base_date={yesterday}"})
    assert p == "/1360000/X/getY?base_date={yesterday}"
    assert connectform.build_path(spec, {"service_path": "/1360000/X/getY", "query": ""}) == "/1360000/X/getY"


def test_openapi_derivation_is_capped_and_encodes_values():
    ops = [{"path": "/v1/stations/{city}/items", "records_path": "data", "pagination": ["page"],
            "params": [{"name": "city", "in": "path", "required": True}, {"name": "page", "in": "query", "required": False},
                       {"name": "bad name;", "in": "query"}, {"name": "X-Key", "in": "header"}]
            + [{"name": f"p{i}", "in": "query", "required": False} for i in range(40)]}]
    spec = connectform.for_openapi({"title": "Stations", "operations": ops})
    names = [f["name"] for f in spec["fields"]]
    assert names[:2] == ["city", "page"] and "bad name;" not in names and "X-Key" not in names
    assert len(spec["fields"]) <= connectform.MAX_FIELDS and spec["page_param"] == "page"
    assert connectform.validate(spec, {"city": "a/b"}) == {"city": connectform._ok(spec["fields"][0], "a/b")}
    assert connectform.build_path(spec, {"city": "서울", "page": "2"}) == "/v1/stations/%EC%84%9C%EC%9A%B8/items?page=2"
    assert connectform.for_openapi({"operations": [{"path": "no-slash"}]}) is None


def test_crawl_form_from_a_page():
    got = {"url": "https://stats.example.go.kr/list?y=2025", "title": "통계",
           "tables": [{"records_path": "table.0", "columns": ["지역", "값"], "rows": 12}, {"records_path": "evil", "rows": 1}]}
    spec = connectform.for_page(got)
    assert spec["access"] == "crawl" and [o[0] for o in spec["fields"][1]["options"]] == ["table.0"]
    assert connectform.build_path(spec, {"path": "/list?y=2025"}) == "/list?y=2025"
    assert connectform.for_page({"url": "http://plain.example/", "tables": got["tables"]}) is None


def test_prefill_drops_unknown_invalid_and_secret_looking_values():
    spec, dropped = connectform.prefill(connectform.OVERRIDES["huggingface"], [
        {"name": "dataset", "value": "stanfordnlp/imdb"}, {"name": "split", "value": "bad split"},
        {"name": "config", "value": "sk-ant-api03-" + "x" * 40}, {"name": "token", "value": "hf_abc"}, "junk"])
    vals = {f["name"]: f["value"] for f in spec["fields"]}
    assert vals["dataset"] == "stanfordnlp/imdb" and vals["split"] == "train" and vals["config"] == "default"
    assert set(dropped) == {"split", "config"}


def test_propose_connection_shows_the_form_with_conversation_values(ws):  # noqa: F811
    u, tid = ws
    ctx = TenantCtx(uuid.UUID(tid), "editor", None)
    proposals: list = []
    content, is_error = assistant.run_tool(ctx, "propose_connection", {
        "preset": "kosis", "name": "인구", "why": "인구 추이",
        "values": [{"name": "tbl_id", "value": "DT_1B040A3"}, {"name": "org_id", "value": "abc"}]}, proposals)
    assert not is_error and "org_id" in content
    i = proposals[0]["input"]
    vals = {f["name"]: f["value"] for f in i["form"]["fields"]}
    assert vals["tbl_id"] == "DT_1B040A3" and vals["org_id"] == "101" and "sample" not in i
    proposals = []
    content, is_error = assistant.run_tool(ctx, "propose_connection", {
        "preset": "aihub", "name": "AI Hub", "why": "음성", "values": [{"name": "datasetkey", "value": "593"}]}, proposals)
    i = proposals[0]["input"]
    assert not is_error and i["form"]["access"] == "guide" and i["connection_id"] is None
    assert any("{datasetkey}" in g for g in i["form"]["guide"])
    assert "AIHUB_APIKEY" in i["form"]["guide"][1] and "593" not in str(i["form"]["guide"])  # filled in the console only
