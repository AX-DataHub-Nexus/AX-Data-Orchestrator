"""File upload → dataset (udcp/filerows.py, POST /datasets/upload): zip limits, parsing, and the real worker landing a version."""
import io
import json
import uuid
import zipfile

import pytest
from sqlalchemy import text

import idp
from test_datasets import client, drain
from test_members import h, workspace
from udcp import datasets, filerows, storage, worker
from udcp.provisioning import system_engine
from udcp.errors import UdcpError
from udcp import xlsx


def _zip(files: dict[str, bytes]) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in files.items():
            z.writestr(n, d)
    return b.getvalue()


def code(f) -> str:
    with pytest.raises(UdcpError) as e:
        f()
    return e.value.code


def test_formats_parse_to_rows():
    rows, _, _, _ = filerows.rows("a.csv", "지역,값\n서울,1\n부산,2.5\n".encode("cp949"), 1 << 20)
    assert rows == [{"지역": "서울", "값": 1}, {"지역": "부산", "값": 2.5}]
    rows, _, _, _ = filerows.rows("a.tsv", b"a\tb\n1\tx\n", 1 << 20)
    assert rows == [{"a": 1, "b": "x"}]
    rows, _, _, _ = filerows.rows("a.jsonl", b'{"a": {"b": 1}}\n\n{"a": {"b": 2}}\n', 1 << 20)
    assert rows == [{"a.b": 1}, {"a.b": 2}]
    rows, _, _, _ = filerows.rows("a.json", b'{"items": [{"k": 1}]}', 1 << 20, records_path="items")
    assert rows == [{"k": 1}]
    book = xlsx.build(["이름", "수"], [{"이름": "가", "수": 3}, {"이름": "나", "수": 4}])
    rows, _, _, _ = filerows.rows("a.xlsx", book, 1 << 20)
    assert rows == [{"이름": "가", "수": 3}, {"이름": "나", "수": 4}]
    rows, _, pick, _ = filerows.rows("d.zip", _zip({"readme.txt": b"x", "data/b.csv": b"k\n1\n", "data/a.csv": b"k\n2\n"}), 1 << 20)
    assert pick == "data/a.csv" and rows == [{"k": 2}]
    assert code(lambda: filerows.rows("a.csv", b"only,header\n", 1 << 20)) == "DATA.NO_RECORDS"
    assert code(lambda: filerows.rows("a.exe", b"MZ", 1 << 20)) == "VAL.UNSUPPORTED_FILE"
    assert code(lambda: filerows.rows("a.jsonl", b"{bad\n", 1 << 20)) == "VAL.UNSUPPORTED_FILE"


def test_zip_limits():
    bomb = _zip({"big.csv": b"a\n" + b"1\n" * 600_000})  # ~1.2 MB inflated from a few KB
    assert len(bomb) < 20_000
    assert code(lambda: filerows.rows("b.zip", bomb, 1 << 20)) == "VAL.FILE_TOO_LARGE"
    assert code(lambda: filerows.entries(_zip({f"f{i}.csv": b"a\n1\n" for i in range(filerows.MAX_ENTRIES + 1)}), 1 << 20)) == "VAL.FILE_TOO_LARGE"
    for bad in ("../evil.csv", "/abs.csv", "C:/x.csv", "a/../../x.csv"):
        assert code(lambda: filerows.entries(_zip({bad: b"a\n1\n"}), 1 << 20)) == "VAL.INVALID_INPUT", bad
    assert filerows.entries(_zip({"inner.zip": _zip({"a.csv": b"a\n1\n"}), "__MACOSX/a.csv": b""}), 1 << 20) == []
    # headers that understate the size: the inflate budget still stops it
    z = zipfile.ZipFile(io.BytesIO(bomb))
    assert code(lambda: filerows._read(z, "big.csv", [100_000])) == "VAL.FILE_TOO_LARGE"
    assert code(lambda: filerows.entries(b"not a zip", 1 << 20)) == "VAL.UNSUPPORTED_FILE"


@pytest.fixture
def ws():
    if not idp.reachable():
        pytest.skip("SKIPPED: Valkey not reachable (make up)")
    u = idp.User()
    yield u, workspace(u)
    u.delete()


def _post(u, tid, body: bytes, **q):
    return client.post("/api/v1/datasets/upload", headers=h(u, tid) | {"Content-Type": "application/octet-stream"},
                       params={"name": "업로드", **q}, content=body)


def test_upload_lands_a_version_in_parts_and_cleans_up(ws, monkeypatch):
    u, tid = ws
    csv = ("id,지역,이메일\n" + "".join(f"{i},서울,u{i}@example.com\n" for i in range(1, 51))).encode()
    data = _zip({"aihub/label.csv": csv})
    monkeypatch.setattr(datasets, "UPLOAD_PART", 300)  # force several parts
    uid = str(uuid.uuid4())
    chunks = [data[i:i + 300] for i in range(0, len(data), 300)]
    assert len(chunks) > 1
    for n, c in enumerate(chunks[:-1]):
        r = _post(u, tid, c, filename="d.zip", upload_id=uid, part=n, parts=len(chunks))
        assert r.status_code == 202, r.text
    r = _post(u, tid, chunks[-1], filename="d.zip", upload_id=uid, part=len(chunks) - 1, parts=len(chunks))
    assert r.status_code == 201, r.text
    did, jid = r.json()["id"], r.json()["job_id"]
    assert storage.keys(f"raw/{tid}/staging/{uid}/") == []  # parts assembled and removed
    assert drain(jid)["state"] == "COMPLETED"
    d = client.get(f"/api/v1/datasets/{did}", headers=h(u, tid)).json()
    assert d["latest"]["row_count"] == 50 and {f["name"] for f in d["latest"]["fields"]} == {"id", "지역", "이메일"}
    assert any(f.get("pii") == "email" for f in d["latest"]["fields"])
    assert any(s["code"] == "KEY" for s in d["latest"]["suggestions"])
    assert storage.keys(f"raw/{tid}/{did}/upload") == []  # staged copy dropped once the version holds the file
    # a refresh reads the version's RAW: same rows, no new version
    r = client.post(f"/api/v1/datasets/{did}/refresh", headers=h(u, tid))
    assert r.status_code == 202 and drain(r.json()["job_id"])["state"] == "COMPLETED"
    assert client.delete(f"/api/v1/datasets/{did}", headers=h(u, tid)).status_code == 204


def test_a_wide_file_is_cut_by_cells_not_only_rows():
    data = (",".join(f"c{i}" for i in range(200)) + "\n" + "1\n" * 100_000).encode()  # 200 KB that held 1.2 GB
    got, _, _, cut = filerows.rows("a.csv", data, 10 << 20)
    assert cut and len(got) * 200 <= filerows.MAX_CELLS


def test_upload_parts_are_capped_per_person_a_day(ws, monkeypatch):
    u, tid = ws
    monkeypatch.setattr(datasets, "UPLOAD_PARTS_PER_DAY", 2)
    uid = str(uuid.uuid4())
    codes = [_post(u, tid, b"a\n1\n", filename="x.csv", upload_id=uid, part=n, parts=5).status_code for n in range(3)]
    assert codes == [202, 202, 429]
    assert storage.keys(f"staging/{tid}/{uid}/") != [] and not storage.keys(f"raw/{tid}/staging/")  # outside raw/


def test_upload_errors_are_catalog_codes(ws, monkeypatch):
    u, tid = ws
    r = _post(u, tid, b"MZ", filename="x.exe")
    assert r.status_code == 415 and r.json()["error_code"] == "VAL.UNSUPPORTED_FILE" and "CSV" in r.json()["title"]
    r = _post(u, tid, _zip({"../x.csv": b"a\n1\n"}), filename="x.zip")
    assert r.status_code == 422 and r.json()["error_code"] == "VAL.INVALID_INPUT"
    r = _post(u, tid, _zip({"notes.txt": b"x"}), filename="x.zip")
    assert r.json()["error_code"] == "VAL.UNSUPPORTED_FILE"
    monkeypatch.setattr(datasets, "UPLOAD_PART", 100)
    r = _post(u, tid, b"a\n" + b"1\n" * 100, filename="x.csv")
    assert r.status_code == 413 and r.json()["error_code"] == "VAL.FILE_TOO_LARGE"
    r = _post(u, tid, b"a\n1\n", filename="x.csv", parts=2, part=1, upload_id=str(uuid.uuid4()))
    assert r.json()["error_code"] == "VAL.INVALID_INPUT"  # part 0 never arrived
    # a file the worker cannot read fails the job with a catalog code, shown in the chat's run card
    r = _post(u, tid, b"only,header\n", filename="x.csv")
    assert r.status_code == 201
    j = drain(r.json()["job_id"])
    assert j["state"] == "FAILED" and json.dumps(j["result"] or {}).find("DATA.NO_RECORDS") >= 0
    viewer_err = client.post("/api/v1/datasets/upload", headers={"Content-Type": "application/octet-stream"},
                             params={"name": "x", "filename": "a.csv"}, content=b"a\n1\n")
    assert viewer_err.status_code in (401, 403)


@pytest.mark.parametrize("line", [b'{"k":1,"v":NaN}', b'{"k":1,"v":1e999}', b'{"k":1,"v":"a\\u0000b"}', b'{"k":1,"v\\u0000":"ab"}',
                                  b'{"k":1,"v":"\\ud800"}', b'{"k":1,"v":{"a":[{"b":NaN}]}}', b'{"k":1,"v":' + b"[" * 900 + b"]" * 900 + b"}"],
                         ids=["nan", "infinity", "nul", "nul-name", "surrogate", "nested-nan", "deep"])
def test_values_postgres_or_json_cannot_hold_do_not_fail_the_import(ws, line):
    u, tid = ws
    r = _post(u, tid, line + b'\n{"k":2,"v":1}\n', filename="a.jsonl")
    assert r.status_code == 201 and drain(r.json()["job_id"])["state"] == "COMPLETED"
    rows = client.get(f"/api/v1/datasets/{r.json()['id']}/rows", headers=h(u, tid))
    assert rows.status_code == 200 and [x["k"] for x in rows.json()["rows"]] == [1, 2]


def test_a_storage_outage_loses_no_part_and_leaves_no_orphan(ws, monkeypatch):
    u, tid = ws
    uid, get, put = str(uuid.uuid4()), storage.get, storage.put

    def down(*_a, **_k):
        raise UdcpError("STORAGE.UNAVAILABLE")
    assert _post(u, tid, b"a\n1\n", filename="x.csv", upload_id=uid, part=0, parts=2).status_code == 202
    monkeypatch.setattr(storage, "get", down)
    assert _post(u, tid, b"2\n", filename="x.csv", upload_id=uid, part=1, parts=2).status_code == 503
    monkeypatch.setattr(storage, "get", get)
    r = _post(u, tid, b"2\n", filename="x.csv", upload_id=uid, part=1, parts=2)
    assert r.status_code == 201, r.text  # the last part alone is enough
    did = r.json()["id"]
    monkeypatch.setattr(storage, "put", lambda k, b: down() if k.startswith("data/") else put(k, b))
    j = drain(r.json()["job_id"])
    assert j["state"] == "RETRYING" and not [k for k in storage.keys(f"raw/{tid}/{did}/") if "upload" not in k]
    monkeypatch.setattr(storage, "put", put)
    with system_engine().begin() as c:  # the wait before a retry is over
        c.execute(text("update platform.jobs set next_attempt_at = now() where id = :i"), {"i": r.json()["job_id"]})
    worker.promote()
    assert drain(r.json()["job_id"])["state"] == "COMPLETED"
