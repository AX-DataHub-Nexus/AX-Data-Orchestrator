"""dataset_versions.truncated (0042, ADR-0019): every way in marks a version whose source had more rows than were kept."""
import io
import uuid
import zipfile

import pytest
from sqlalchemy import text

import test_db_connections as pgt
from test_datasets import base, client, connection, drain, ws  # noqa: F401  (fixtures)
from test_members import h
from udcp import datasets, filerows, pipelines, xlsx
from udcp.db import tenant_session


def mark(tid, did):
    """(truncated of the newest version, number of versions)."""
    with tenant_session(uuid.UUID(str(tid))) as s:
        got = s.execute(text("select truncated from platform.dataset_versions where dataset_id = :d order by created_at desc"),
                        {"d": did}).scalars().all()
    return got[0], len(got)


def db(u, tid, monkeypatch) -> str:
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"127.0.0.1:{pgt.PORT}")
    return pgt.pg(u, tid, pgt.READER)["id"]


def make(u, tid, **body) -> str:
    r = client.post("/api/v1/datasets", headers=h(u, tid), json={"name": uuid.uuid4().hex[:8], **body})
    assert r.status_code == 201, r.text
    assert drain(r.json()["job_id"])["state"] == "COMPLETED"
    return r.json()["id"]


def refresh(u, tid, did) -> dict:
    return drain(client.post(f"/api/v1/datasets/{did}/refresh", headers=h(u, tid)).json()["job_id"])


def test_unknown_marks_stay_unknown():
    assert datasets.cut(False, None) is None and datasets.cut(None, True) is True and datasets.cut(False, False) is False
    assert datasets.cut() is False


def test_database_rows_one_over_the_limit_and_an_unchanged_refresh(ws, monkeypatch):  # noqa: F811
    u, tid = ws()
    cid = db(u, tid, monkeypatch)
    monkeypatch.setattr(datasets, "DB_ROWS", 3)
    fits = make(u, tid, connection_id=cid, sql="select * from generate_series(1, 3) as id")
    over = make(u, tid, connection_id=cid, sql="select * from generate_series(1, 4) as id")
    assert mark(tid, fits) == (False, 1) and mark(tid, over) == (True, 1)
    # a pipeline that reads a cut dataset is cut, whatever its own row count
    graph = {"nodes": [{"id": "a", "type": "source.dataset", "config": {"dataset_id": over}},
                       {"id": "f", "type": "limit", "config": {"n": 1}}, {"id": "o", "type": "output"}],
             "edges": [{"source": "a", "target": "f"}, {"source": "f", "target": "o"}]}
    p = client.post("/api/v1/pipelines", headers=h(u, tid), json={"name": "p", "graph": graph}).json()
    made = make(u, tid, pipeline_id=p["id"])
    assert mark(tid, made) == (True, 1)
    monkeypatch.setattr(datasets, "DB_ROWS", 4)
    refresh(u, tid, over)
    assert mark(tid, over) == (False, 2)  # the fourth row is new content


def test_an_unchanged_refresh_corrects_the_mark_and_tells_dependents(ws, monkeypatch):  # noqa: F811
    u, tid = ws()
    cid = db(u, tid, monkeypatch)
    monkeypatch.setattr(datasets, "DB_ROWS", 3)
    did = make(u, tid, connection_id=cid, sql="select * from generate_series(1, 3) as id")
    graph = {"nodes": [{"id": "a", "type": "source.dataset", "config": {"dataset_id": did}}, {"id": "o", "type": "output"}],
             "edges": [{"source": "a", "target": "o"}]}
    p = client.post("/api/v1/pipelines", headers=h(u, tid), json={"name": "p", "graph": graph}).json()
    dep = make(u, tid, pipeline_id=p["id"])
    assert mark(tid, did) == (False, 1) and mark(tid, dep) == (False, 1)
    real = datasets.readonly_query  # the source grew by a row past the limit: the same three rows are kept
    monkeypatch.setattr(datasets, "readonly_query", lambda *a, **k: real(*a, **k) | {"truncated": True})
    out = refresh(u, tid, did)
    assert out["result"]["unchanged"] is True and mark(tid, did) == (True, 1)
    assert mark(tid, dep) == (True, 1)  # drained in the same pass: same rows there too, only the mark moved


def test_files_one_row_over_the_cell_limit(monkeypatch):
    monkeypatch.setattr(filerows, "MAX_CELLS", 6)
    cap = 1 << 20
    assert filerows.rows("a.csv", b"a,b\n1,2\n3,4\n5,6\n", cap)[3] is False
    assert filerows.rows("a.csv", b"a,b\n1,2\n3,4\n5,6\n7,8\n", cap)[3] is True
    assert filerows.rows("a.jsonl", b'{"a":1,"b":2}\n' * 4, cap)[3] is True
    # rows longer than the header reach the cell limit before the row limit does: the unread rest still counts
    grid = "".join(f"<row>{'<c><v>1</v></c>' * 4}</row>" for _ in range(9))
    book = xlsx.build(["a"], [{"a": 1}])
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(book)) as src, zipfile.ZipFile(out, "w") as dst:
        for n in src.namelist():
            body = src.read(n)
            if n.startswith("xl/worksheets/"):
                body = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                        "<row><c><v>7</v></c></row>" + grid + "</sheetData></worksheet>").encode()
            dst.writestr(n, body)
    got = filerows.rows("a.xlsx", out.getvalue(), cap)
    assert len(got[0]) < 9 and got[3] is True


def test_http_pages(ws, base):  # noqa: F811
    u, tid = ws()
    cid = connection(u, tid, base)
    one = make(u, tid, connection_id=cid, path="/orders")  # one page read, and the answer names a next cursor
    ranged = make(u, tid, connection_id=cid, path="/range/{start}/{end}", records_path="row", page_size=2, max_pages=1)
    whole = make(u, tid, connection_id=cid, path="/range/{start}/{end}", records_path="row", page_size=2, max_pages=5)
    linked = make(u, tid, connection_id=cid, path="/gh")  # one page, and the Link header names a next one
    assert [mark(tid, d)[0] for d in (one, ranged, whole, linked)] == [True, True, False, True]


def test_pipeline_source_limit_and_unknown_versions(ws, base, monkeypatch):  # noqa: F811
    u, tid = ws()
    cid = connection(u, tid, base)
    did = make(u, tid, connection_id=cid, path="/range/{start}/{end}", records_path="row", page_size=2, max_pages=5)
    graph = {"nodes": [{"id": "a", "type": "source.dataset", "config": {"dataset_id": did}}, {"id": "o", "type": "output"}],
             "edges": [{"source": "a", "target": "o"}]}
    p = client.post("/api/v1/pipelines", headers=h(u, tid), json={"name": "p", "graph": graph}).json()
    monkeypatch.setattr(pipelines, "SOURCE_ROWS", 4)
    assert mark(tid, make(u, tid, pipeline_id=p["id"]))[0] is True
    monkeypatch.setattr(pipelines, "SOURCE_ROWS", 5)
    assert mark(tid, make(u, tid, pipeline_id=p["id"]))[0] is False
    with tenant_session(uuid.UUID(tid)) as s:
        s.execute(text("update platform.dataset_versions set truncated = null where dataset_id = :d"), {"d": did})
    assert mark(tid, make(u, tid, pipeline_id=p["id"]))[0] is None


@pytest.mark.parametrize("before, new, want", [(True, False, True), (None, False, None), (False, False, False)])
def test_append_carries_the_earlier_mark(ws, base, before, new, want):  # noqa: F811
    u, tid = ws()
    cid = connection(u, tid, base)
    did = make(u, tid, connection_id=cid, path="/tick", write_mode="append")
    with tenant_session(uuid.UUID(tid)) as s:
        s.execute(text("update platform.dataset_versions set truncated = :b where dataset_id = :d"), {"b": before, "d": did})
    refresh(u, tid, did)
    assert mark(tid, did) == (want, 2)
