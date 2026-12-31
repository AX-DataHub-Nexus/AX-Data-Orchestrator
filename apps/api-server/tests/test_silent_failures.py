"""Regressions for silent failures: each of these once lost or doubled data, or said nothing."""
import time
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from test_datasets import base, client, connection, drain, ws  # noqa: F401  (fixtures)
from test_members import h
from test_upload import _post
from udcp import datasets, finddata, pipelines, websearch, worker
from udcp.db import tenant_session
from udcp.errors import UdcpError


def make(u, tid, **body) -> dict:
    r = client.post("/api/v1/datasets", headers=h(u, tid), json={"name": uuid.uuid4().hex[:8], **body})
    assert r.status_code == 201, r.text
    assert drain(r.json()["job_id"])["state"] == "COMPLETED"
    return r.json()


def scalar(tid, sql, **p):
    with tenant_session(uuid.UUID(tid)) as s:
        return s.execute(text(sql), p).scalar()


def test_a_retried_job_does_not_append_twice(ws, base):  # noqa: F811
    u, tid = ws()
    made = make(u, tid, connection_id=connection(u, tid, base), path="/tick", write_mode="append")
    job = SimpleNamespace(id=uuid.UUID(made["job_id"]), tenant_id=uuid.UUID(tid), payload={"dataset_id": made["id"]},
                          owner=worker.ME)
    again = datasets.ingest(job)  # the version landed, the job was not marked done
    assert again["rows"] == 1
    assert scalar(tid, "select count(*) from platform.dataset_versions where dataset_id = :d", d=made["id"]) == 1
    d = client.get(f"/api/v1/datasets/{made['id']}", headers=h(u, tid)).json()
    assert d["latest"]["truncated"] is False  # the data page can say whether it is whole


@pytest.mark.parametrize("code, kept", [("TIMEOUT.READ", False), ("RATE.LIMITED", False), ("VAL.INVALID_INPUT", True)])
def test_a_later_page_that_fails_for_now_is_not_the_end(monkeypatch, code, kept):
    def get(preset, url, headers, cap):
        if "/1/" in url:
            return b'[{"id": 1}, {"id": 2}]', None
        raise UdcpError(code)
    monkeypatch.setattr(datasets, "_get", get)
    ds = {"source": {"page_size": 2, "max_pages": 3}}
    fetch = lambda: datasets._fetch_http({}, ("http://api.test/{start}/{end}", {}), ds)  # noqa: E731
    if kept:
        rows, _, _, truncated = fetch()
        assert len(rows) == 2 and truncated is True
    else:
        with pytest.raises(UdcpError) as e:
            fetch()
        assert e.value.code == code


ROWS = [{"item": "a", "price": "1,200원"}, {"item": "b", "price": "900원"}]


@pytest.mark.parametrize("kind, config, code", [
    ("aggregate", {"metrics": [{"op": "sum", "column": "cost"}]}, "DATA.REQUIRED_MISSING"),
    ("aggregate", {"group_by": ["shop"]}, "DATA.REQUIRED_MISSING"),
    ("aggregate", {"metrics": [{"op": "sum", "column": "price"}]}, "DATA.TYPE_ERROR"),
    ("filter", {"column": "cost", "op": "eq", "value": "1"}, "DATA.REQUIRED_MISSING"),
    ("select", {"columns": ["item", "cost"]}, "DATA.REQUIRED_MISSING"),
    ("rename", {"mapping": {"cost": "price"}}, "DATA.REQUIRED_MISSING"),
    ("sort", {"column": "cost"}, "DATA.REQUIRED_MISSING"),
])
def test_a_missing_or_text_column_is_not_a_zero(kind, config, code):
    with pytest.raises(UdcpError) as e:
        pipelines._transform(pipelines.Node(id="n", type=kind, config=config), [ROWS], [None])
    col = {"aggregate": "cost", "filter": "cost", "select": "cost", "rename": "cost", "sort": "cost"}[kind]
    col = {"DATA.TYPE_ERROR": "price"}.get(code, "shop" if "group_by" in config else col)
    assert e.value.code == code and f"'{col}'" in e.value.say  # the person is told which column


def test_no_rows_is_not_a_missing_column():
    n = pipelines.Node(id="n", type="filter", config={"column": "cost"})
    assert pipelines._transform(n, [[]], [None]) == []


def test_a_dependent_result_is_queued_behind_a_running_one_and_a_skip_is_audited(ws, base, monkeypatch):  # noqa: F811
    u, tid = ws()
    src = make(u, tid, connection_id=connection(u, tid, base), path="/tick")["id"]
    graph = {"nodes": [{"id": "a", "type": "source.dataset", "config": {"dataset_id": src}}, {"id": "o", "type": "output"}],
             "edges": [{"source": "a", "target": "o"}]}
    p = client.post("/api/v1/pipelines", headers=h(u, tid), json={"name": "p", "graph": graph}).json()
    dep = make(u, tid, pipeline_id=p["id"])["id"]
    count = "select count(*) from platform.jobs where kind = 'dataset.ingest' and dataset_id = :d and state = :st"

    def land():
        with tenant_session(uuid.UUID(tid)) as s:
            return datasets._queue_dependents(s, uuid.UUID(tid), src, [])

    monkeypatch.setattr(datasets, "RUNS_PER_DAY", 0)
    assert land() == []
    assert scalar(tid, "select count(*) from audit.audit_events where action = 'dataset.refresh_skipped' and target_id = :d",
                  d=dep) == 1
    monkeypatch.undo()
    client.post(f"/api/v1/datasets/{dep}/refresh", headers=h(u, tid))
    busy = worker.claim(["dataset.ingest"])  # an ingest that may have read the old version is under way
    assert land() == [dep] and land() == [dep]  # one waiting run covers both
    assert scalar(tid, count, d=dep, st="QUEUED") == 1
    worker.run(busy)
    while (j := worker.claim(["dataset.ingest"])) is not None:
        worker.run(j)


def test_a_portal_outage_is_a_partial_search(monkeypatch):
    def down(q, n=10):
        raise UdcpError("TIMEOUT.READ")
    monkeypatch.setattr(websearch.webtable, "search_data_go_kr", down)
    hits, partial = finddata._portal(SimpleNamespace(subject="농산물"), ["농산물 가격"], time.monotonic() + 5)
    assert hits == [] and partial is True


def test_upload_part_sent_again_and_refusal_before_the_rest(ws, monkeypatch):  # noqa: F811
    u, tid = ws()
    uid = str(uuid.uuid4())

    def part(n, body):
        return _post(u, tid, body, filename="x.csv", upload_id=uid, part=n, parts=2)

    assert part(0, b"a\n1\n").status_code == 202
    assert part(0, b"a\n1\n").status_code == 202  # the reply was lost: same bytes are accepted
    assert part(0, b"a\n9\n").json()["error_code"] == "CONFLICT.ALREADY_EXISTS"
    monkeypatch.setattr(datasets, "MAX_DATASETS", 0)
    assert part(1, b"2\n").json()["error_code"] == "RATE.DATASET_LIMIT"
    assert _post(u, tid, b"a\n", filename="y.csv", upload_id=str(uuid.uuid4()), part=0,
                 parts=2).json()["error_code"] == "RATE.DATASET_LIMIT"  # not after the whole file went up
    monkeypatch.undo()
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", "")
    assert part(1, b"2\n").status_code == 201  # the staged part survived the refusal
