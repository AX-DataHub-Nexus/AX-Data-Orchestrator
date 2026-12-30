"""Local SQLite index of one dataset version (ADR-0019 §5): how ontology objects are found without a full scan.

A throwaway cache in this process's temp directory: rebuilt from the object store after a restart, bounded by DISK_BYTES
(least recently used goes first). One file per dataset version holding every source column as it was read, so a new
ontology definition needs no rebuild, only maybe another index. Column names in SQL are ours (c0, c1, ...); values are
always parameters. shortcut: assumes the temp directory is disk, as datasets._disk does; on tmpfs this is memory.
"""
import atexit
import gzip
import io
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Iterable
from contextlib import closing, contextmanager
from contextvars import ContextVar
from functools import cache

from . import datasets, ratelimit, storage
from .errors import UdcpError
from .filerows import MAX_CELLS

log = logging.getLogger("udcp.objindex")
DISK_BYTES = int(os.environ.get("UDCP_ONTOLOGY_DISK_MB", "128")) * 1024 * 1024
MAX_ROWS = 50_000  # with MAX_CELLS: at 0.1 CPU a build takes 7 to 10 s on a quiet host, up to 23 s on a busy one (M0, progress.md)
WAIT = 10.0  # seconds a request waits for another heavy job before it is told to retry
CELL = 100_000  # characters; joining two of them stays under VALUE_BYTES, so a read never meets a value it may not load
VALUE_BYTES = 1_000_000
BUILDS_PER_HOUR = 40  # per workspace, for requests: 30 object types after a restart fit, evicting in a loop does not
_deadline: ContextVar[float | None] = ContextVar("ontology_deadline", default=None)
_files: OrderedDict[str, tuple[str, int, set]] = OrderedDict()  # data key -> (path, size, column tuples with an index)
_lock = threading.Lock()


@cache
def _dir() -> str:
    d = tempfile.mkdtemp(prefix="udcp-ontology-")  # 0700, per process
    atexit.register(shutil.rmtree, d, True)
    return d


def _cell(v):
    if v is None or v == "":
        return None
    if isinstance(v, (list, dict)):
        v = json.dumps(v, ensure_ascii=False)
    if isinstance(v, str) and len(v) > CELL:
        raise UdcpError("VAL.ONTOLOGY_CELL_TOO_BIG", f"a cell of {len(v)} characters")
    if isinstance(v, int) and not -2**63 <= v < 2**63:
        return str(v)
    return v


def build(lines: Iterable[str | bytes], columns: list[str], path: str) -> None:
    """JSONL rows -> table t(c0, c1, ...) in a new SQLite file; empty text is stored as null."""
    with closing(sqlite3.connect(path, isolation_level=None)) as con:
        con.executescript("pragma journal_mode=off; pragma synchronous=off; pragma temp_store=file; begin")
        con.execute(f"create table t ({', '.join(f'c{i}' for i in range(len(columns)))})")
        con.executemany(f"insert into t values ({','.join('?' * len(columns))})",
                        ([_cell(r.get(c)) for c in columns] for r in map(json.loads, lines)))
        con.execute("commit")


def add_index(path: str, positions: tuple[int, ...]) -> None:
    with closing(sqlite3.connect(path, isolation_level=None)) as con:
        con.execute(f"create index if not exists i{'_'.join(map(str, positions))} on t ({', '.join(f'c{p}' for p in positions)})")


def _trim(keep: str) -> None:
    while len(_files) > 1 and sum(size for _, size, _ in _files.values()) > DISK_BYTES:
        key = next(k for k in _files if k != keep)
        datasets._unlink(_files.pop(key)[0])


@contextmanager
def budget(deadline: float):
    """Index builds and queries inside stop once time.monotonic() passes this: a check that outlives the job's own deadline
    would be run again from the start."""
    token = _deadline.set(deadline)
    try:
        yield
    except sqlite3.OperationalError:  # 'interrupted', by the progress handler of connect
        if time.monotonic() < deadline:
            raise
        raise _too_slow() from None
    finally:
        _deadline.reset(token)


def _too_slow() -> UdcpError:
    return UdcpError("VAL.ONTOLOGY_TOO_SLOW", "over the time budget of an ontology job")


def _late() -> bool:
    return (end := _deadline.get()) is not None and time.monotonic() > end


def path_of(data_key: str, row_count: int, columns: list[str], indexes: Iterable[tuple[str, ...]] = (),
            wait: float | None = WAIT) -> str:
    """The index file of a version, built if this process does not have it, with these column groups indexed.
    Holds datasets.HEAVY while building (one memory peak at a time): never call it from inside an ingest.
    wait=None: a worker job waits as long as it takes."""
    if row_count > MAX_ROWS or row_count * len(columns) > MAX_CELLS:
        raise UdcpError("VAL.ONTOLOGY_DATA_TOO_BIG", f"{row_count} rows x {len(columns)} columns over {MAX_ROWS} rows or {MAX_CELLS} cells")
    want = {tuple(columns.index(c) for c in cols) for cols in indexes}

    def ready() -> str | None:
        with _lock:
            f = _files.get(data_key)
            if f is None or not want <= f[2]:
                return None
            _files.move_to_end(data_key)
            return f[0]
    if path := ready():
        return path
    if not datasets.HEAVY.acquire(timeout=wait):
        raise UdcpError("RES.CPU_THROTTLED", "another heavy job is running")
    try:
        if path := ready():  # built while we waited
            return path
        have = _files.get(data_key)
        path, done = (have[0], set(have[2])) if have else (os.path.join(_dir(), data_key.replace("/", "-") + ".db"), set())
        if not have:
            if _late():
                raise _too_slow()
            if wait is not None and not ratelimit.take(data_key.split("/")[1], "ontology_build", BUILDS_PER_HOUR, 3600):
                raise UdcpError("RATE.LIMITED", f"{BUILDS_PER_HOUR} index builds an hour")
            raw = storage.get(data_key)
            lines = gzip.GzipFile(fileobj=io.BytesIO(raw)) if raw[:2] == b"\x1f\x8b" else io.BytesIO(raw)
            tmp = path + ".tmp"
            datasets._unlink(tmp)
            try:
                build(lines, columns, tmp)
                os.replace(tmp, path)  # a half-written file is never read
            finally:
                datasets._unlink(tmp)
        for p in want - done:
            add_index(path, p)
        with _lock:
            _files[data_key] = (path, os.path.getsize(path), done | want)
            _files.move_to_end(data_key)
            _trim(data_key)
        return path
    except (sqlite3.OperationalError, OSError) as e:
        forget(data_key)
        log.warning("object index not built (%s)", type(e).__name__)
        raise UdcpError("RES.STORAGE_FULL", type(e).__name__) from None
    finally:
        datasets.HEAVY.release()


def forget(data_key: str) -> None:
    """The version is gone (dataset or workspace deleted, or pruned): its rows must not stay on this disk."""
    with _lock:
        f = _files.pop(data_key, None)
    if f:
        datasets._unlink(f[0])


def connect(path: str) -> sqlite3.Connection:
    """Read-only. A file trimmed between path_of and here is a retry for the caller, not a crash."""
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        con.execute("select 1 from t limit 1")
        con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, VALUE_BYTES)
        if _late():
            con.close()
            raise _too_slow()
        if _deadline.get() is not None:
            con.set_progress_handler(_late, 10_000)
        return con
    except sqlite3.OperationalError as e:
        raise UdcpError("RES.CPU_THROTTLED", type(e).__name__) from None


def attach(con: sqlite3.Connection, path: str) -> None:
    """A second index file as schema b of a connection of connect()."""
    try:
        con.execute("attach ? as b", (f"file:{path}?mode=ro",))
        con.execute("select 1 from b.t limit 1")
    except sqlite3.OperationalError as e:
        raise UdcpError("RES.CPU_THROTTLED", type(e).__name__) from None
