"""The stdlib Parquet writer, read back by pyarrow (dev dependency only): a format no reader has opened is not done."""
import io
import json

import pyarrow.parquet as pq

from udcp import parquet


def read(cols, rows):
    data = b"".join(parquet.stream(cols, lambda: iter(rows)))
    return pq.ParquetFile(io.BytesIO(data))


def test_types_nulls_korean_and_nested_values():
    rows = [
        {"b": True, "i": 2**63 - 1, "f": 1.5, "s": "한글 🙂", "m": 1, "nest": {"가": [1, None]}, "none": None,
         "over": 2**64, "wide": 2**53 + 1, "bi": True, "빈": ""},
        {"b": False, "i": -2**63, "f": 2, "s": "=1+1", "m": "둘", "nest": [1, "a"], "over": 1, "wide": 0.5, "bi": 3},
        {},
        {"b": True, "i": 0, "f": None, "s": "bad \ud800", "m": 2.5, "nest": None, "m2": "not a column"},
    ]
    cols = ["b", "i", "f", "s", "m", "nest", "none", "over", "wide", "bi", "빈"]
    t = read(cols, rows).read()
    assert t.column_names == cols
    assert [str(t.schema.field(c).type) for c in cols] == [
        "bool", "int64", "double", "string", "string", "string", "string", "string", "string", "string", "string"]
    got = t.to_pydict()
    assert got["b"] == [True, False, None, True]
    assert got["i"] == [2**63 - 1, -2**63, None, 0]
    assert got["f"] == [1.5, 2.0, None, None]
    assert got["s"] == ["한글 🙂", "=1+1", None, "bad ?"]
    assert got["m"] == ["1", "둘", None, "2.5"]  # mixed values become text
    assert [v and json.loads(v) for v in got["nest"]] == [{"가": [1, None]}, [1, "a"], None, None]
    assert got["none"] == [None] * 4
    assert got["over"] == [str(2**64), "1", None, None]  # outside int64: text, every digit kept
    assert got["wide"] == [str(2**53 + 1), "0.5", None, None]  # a double would round it
    assert got["bi"] == ["true", "3", None, None] and got["빈"] == ["", None, None, None]


def test_more_than_one_row_group():
    n = 45_003  # two columns close a group every 50_000 rows
    rows = [{"i": i, "ok": None if i % 7 == 0 else i % 2 == 0} for i in range(n)] * 3
    f = read(["i", "ok"], rows)
    assert f.num_row_groups == 3 and f.metadata.num_rows == len(rows)
    t = f.read()
    assert t["i"].to_pylist() == [r["i"] for r in rows] and t["ok"].to_pylist() == [r["ok"] for r in rows]


def test_long_text_closes_a_row_group_early():
    rows = [{"s": "가" * 100_000}] * 40
    f = read(["s"], rows)
    assert f.num_row_groups > 1 and f.read()["s"].to_pylist() == [r["s"] for r in rows]


def test_many_columns_and_no_rows():
    cols = [f"c{i}" for i in range(200)]  # thrift lists of 15 or more take the long header
    assert read(cols, [dict.fromkeys(cols, 1)]).read().to_pylist() == [dict.fromkeys(cols, 1)]
    empty = read(["a", "b"], []).read()
    assert empty.num_rows == 0 and empty.column_names == ["a", "b"]
    assert read([], []).read().num_rows == 0
