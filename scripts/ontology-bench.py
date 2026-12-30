"""M0 measurement (ADR-0019 §5): SQLite index of one dataset version, built and read under Render-free limits.

Standard library only, generated data. One size per run, so an out-of-memory kill shows as that container's exit code 137:
  docker run --rm --network none --cpus 0.1 --memory 512m --memory-swap 512m -v "$PWD/scripts:/s:ro" -v <disk dir>:/w \
    python:3.15.3-slim python /s/ontology-bench.py --rows 100000 --cols 6 --dir /w
--ballast is memory the API process already holds (prodsim: 125 MiB idle). --tmpfs in docker shows a RAM-backed temp dir.
"""
import argparse
import gzip
import io
import json
import os
import random
import resource
import sqlite3
import time

p = argparse.ArgumentParser()
p.add_argument("--rows", type=int, required=True)
p.add_argument("--cols", type=int, default=6)
p.add_argument("--dir", required=True)
p.add_argument("--out", help="where the index goes; default --dir")
p.add_argument("--ballast", type=int, default=125, help="MiB")
p.add_argument("--make", action="store_true", help="only write the input file (run this one without a CPU limit)")
a = p.parse_args()
src, db = f"{a.dir}/in-{a.rows}-{a.cols}.jsonl.gz", f"{a.out or a.dir}/ix-{a.rows}-{a.cols}.db"


def row(i: int, r: random.Random) -> dict:
    out = {"order_id": f"ORD-{i:08d}", "customer_id": r.randrange(max(1, a.rows // 10)), "status": r.choice("접수 승인 반려 완료".split()),
           "amount": r.randrange(1000, 900000), "ordered_at": f"2026-{r.randrange(1, 13):02d}-{r.randrange(1, 29):02d}",
           "memo": "".join(r.choices("가나다라마바사아자차카타파하 ", k=30))}
    return out | {f"extra_{n}": r.randrange(10**6) if n % 2 else f"값{r.randrange(10**5)}" for n in range(a.cols - 6)}


if a.make:
    r = random.Random(7)
    with gzip.open(src, "wt", compresslevel=6, encoding="utf-8") as f:
        for i in range(a.rows):
            f.write(json.dumps(row(i, r), ensure_ascii=False) + "\n")
    raise SystemExit

held = bytearray(os.urandom(1024)) * (a.ballast * 1024)
t0, c0 = time.monotonic(), time.process_time()
data = open(src, "rb").read()  # storage.get returns the whole compressed object
con = sqlite3.connect(db, isolation_level=None)
con.executescript("pragma journal_mode=off; pragma synchronous=off; pragma temp_store=file; begin")
con.execute("create table t (" + ", ".join(f"c{i}" for i in range(a.cols)) + ")")
raw = [0]


def values():
    for line in gzip.GzipFile(fileobj=io.BytesIO(data)):
        raw[0] += len(line)
        yield tuple(json.loads(line).values())


con.executemany(f"insert into t values ({','.join('?' * a.cols)})", values())
con.execute("create index i0 on t (c0)")
con.execute("create index i1 on t (c1)")
con.execute("commit")
build_s, build_cpu = time.monotonic() - t0, time.process_time() - c0


def timed(sql: str, args=lambda: (), n: int = 1) -> float:
    ts = []
    for _ in range(n):
        s = time.monotonic()
        con.execute(sql, args()).fetchall()
        ts.append((time.monotonic() - s) * 1000)
    return round(sorted(ts)[int(len(ts) * 0.95)], 2)


r = random.Random(1)
out = {"rows": a.rows, "cols": a.cols, "gz_mb": round(len(data) / 2**20, 1), "jsonl_mb": round(raw[0] / 2**20, 1),
       "build_s": round(build_s, 1), "build_cpu_s": round(build_cpu, 2), "db_mb": round(os.path.getsize(db) / 2**20, 1),
       "key_p95_ms": timed("select * from t where c0 = ?", lambda: (f"ORD-{r.randrange(a.rows):08d}",), 300),
       "link_p95_ms": timed("select * from t where c1 = ? limit 50", lambda: (r.randrange(max(1, a.rows // 10)),), 300),
       "filter_scan_ms": timed("select * from t where c2 = ? and c3 > ? order by c4 limit 50", lambda: ("승인", 500000), 3),
       "unique_ms": timed("select 1 from t group by cast(c0 as text) having count(*) > 1 limit 1"),
       "rss_peak_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)}
os.unlink(db)
print(json.dumps(out), len(held) and "")
