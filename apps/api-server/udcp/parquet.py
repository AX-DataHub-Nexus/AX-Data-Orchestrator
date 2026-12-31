"""A flat-table Parquet writer from columns and rows, standard library only (pyarrow is too big for the API process;
tests read the output back with it).

One PLAIN data page (v1) per column per row group, every column OPTIONAL, GZIP, Thrift compact footer.
Column types are boolean, int64, double or UTF-8 text, chosen from every value: a column that does not fit one
type without loss is text (lists and objects as their JSON).
"""
import gzip
import json
import struct
from collections.abc import Callable, Iterable, Iterator

BOOLEAN, INT64, DOUBLE, BYTE_ARRAY = 0, 2, 5, 6  # parquet physical types
GROUP_CELLS = 100_000  # a row group closes at about this many cells (at least 500 rows) ...
GROUP_BYTES = 8 << 20  # ... or this much encoded text, so memory does not grow with the dataset
_I32, _I64, _BINARY, _LIST, _STRUCT = 5, 6, 8, 9, 12  # thrift compact type ids


def _varint(n: int) -> bytes:
    out = bytearray()
    while n > 0x7F:
        out.append(n & 0x7F | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def _int(n: int) -> bytes:  # zigzag, for i32 and i64 (never negative here)
    return _varint(n << 1)


def _str(s: str) -> bytes:
    b = s.encode("utf-8", "replace")  # a lone surrogate from JSON is not valid UTF-8
    return _varint(len(b)) + b


def _struct(*fields: tuple[int, int, bytes]) -> bytes:
    out, last = bytearray(), 0
    for fid, kind, body in fields:  # ids ascend and never jump more than 15
        out.append((fid - last) << 4 | kind)
        out += body
        last = fid
    out.append(0)
    return bytes(out)


def _list(kind: int, items: list[bytes]) -> bytes:
    head = bytes([len(items) << 4 | kind]) if len(items) < 15 else bytes([0xF0 | kind]) + _varint(len(items))
    return head + b"".join(items)


def _bits(flags: list) -> bytes:
    """Booleans packed eight to a byte, first value in the lowest bit."""
    return bytes(sum(1 << i for i, f in enumerate(flags[at:at + 8]) if f) for at in range(0, len(flags), 8))


def _kinds(columns: list[str], rows: Iterable[dict]) -> list[int]:
    seen: list[set[str]] = [set() for _ in columns]
    for r in rows:
        for c, s in zip(columns, seen):
            v = r.get(c)
            if v is None:
                continue
            if isinstance(v, bool):
                s.add("bool")
            elif isinstance(v, int):
                s.add("int" if -2**53 <= v <= 2**53 else "long" if -2**63 <= v < 2**63 else "text")
            else:
                s.add("float" if isinstance(v, float) else "text")
    return [BOOLEAN if s == {"bool"} else INT64 if s and s <= {"int", "long"}
            else DOUBLE if s and s <= {"int", "float"} else BYTE_ARRAY for s in seen]


def _value(kind: int, v) -> bytes:
    if kind == INT64:
        return struct.pack("<q", v)
    if kind == DOUBLE:
        return struct.pack("<d", v)
    if not isinstance(v, str):
        v = json.dumps(v, ensure_ascii=False, default=str) if isinstance(v, (list, dict, int, float)) else str(v)
    b = v.encode("utf-8", "replace")
    return struct.pack("<I", len(b)) + b


def stream(columns: list[str], open_rows: Callable[[], Iterable[dict]]) -> Iterator[bytes]:
    """`open_rows()` gives the rows from the start each time: once to type the columns, once to write them."""
    kinds = _kinds(columns, open_rows())
    group_rows = max(500, GROUP_CELLS // max(1, len(columns)))
    offset, total, groups = 4, 0, []
    yield b"PAR1"
    present: list[list[bool]] = [[] for _ in columns]
    values: list = [[] if k == BOOLEAN else bytearray() for k in kinds]
    n = size = 0

    def flush() -> Iterator[bytes]:
        nonlocal offset, total, n, size
        chunks, raw_total = [], 0
        for i, (name, kind) in enumerate(zip(columns, kinds)):
            levels = _varint((n + 7) // 8 << 1 | 1) + _bits(present[i])  # one bit-packed run of definition levels
            body = struct.pack("<I", len(levels)) + levels + (_bits(values[i]) if kind == BOOLEAN else values[i])
            packed = gzip.compress(body, 6, mtime=0)
            header = _struct((1, _I32, _int(0)), (2, _I32, _int(len(body))), (3, _I32, _int(len(packed))),
                             (5, _STRUCT, _struct((1, _I32, _int(n)), (2, _I32, _int(0)), (3, _I32, _int(3)),
                                                  (4, _I32, _int(3)))))
            meta = _struct((1, _I32, _int(kind)), (2, _LIST, _list(_I32, [_int(0), _int(3)])),
                           (3, _LIST, _list(_BINARY, [_str(name)])), (4, _I32, _int(2)), (5, _I64, _int(n)),
                           (6, _I64, _int(len(header) + len(body))), (7, _I64, _int(len(header) + len(packed))),
                           (9, _I64, _int(offset)))
            chunks.append(_struct((2, _I64, _int(offset)), (3, _STRUCT, meta)))
            raw_total += len(header) + len(body)
            offset += len(header) + len(packed)
            present[i] = []
            values[i] = [] if kind == BOOLEAN else bytearray()
            yield header + packed
        groups.append(_struct((1, _LIST, _list(_STRUCT, chunks)), (2, _I64, _int(raw_total)), (3, _I64, _int(n))))
        total += n
        n = size = 0

    for r in open_rows():
        for i, (name, kind) in enumerate(zip(columns, kinds)):
            v = r.get(name)
            present[i].append(v is not None)
            if v is None:
                continue
            if kind == BOOLEAN:
                values[i].append(v)
            else:
                b = _value(kind, v)
                values[i] += b
                size += len(b)
        n += 1
        if n >= group_rows or size >= GROUP_BYTES:
            yield from flush()
    if n:
        yield from flush()

    schema = [_struct((4, _BINARY, _str("schema")), (5, _I32, _int(len(columns))))]
    for name, kind in zip(columns, kinds):
        utf8 = [(6, _I32, _int(0))] if kind == BYTE_ARRAY else []
        schema.append(_struct((1, _I32, _int(kind)), (3, _I32, _int(1)), (4, _BINARY, _str(name)), *utf8))
    footer = _struct((1, _I32, _int(1)), (2, _LIST, _list(_STRUCT, schema)), (3, _I64, _int(total)),
                     (4, _LIST, _list(_STRUCT, groups)), (6, _BINARY, _str("udcp")))
    yield footer + struct.pack("<I", len(footer)) + b"PAR1"
