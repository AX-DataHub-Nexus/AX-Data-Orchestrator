"""prodsim load and probe tool (scripts/prodsim/README.md). Talks to the API container like the Pages Function does
(X-Origin-Auth, X-Client-IP), samples the container process's memory from /proc, prints one JSON line per step.

  load.py serve PORT                      local data source: /cap (15000 rows) and /big (just under UDCP_MAX_RAW_MB)
  load.py setup                           workspace + no-auth REST connection + the /cap dataset, waits for its ingest
  load.py exports | ingest | poll | slowloris | bigbody | refresh
Env: BASE, ORIGIN, SID, PID (host pid of uvicorn), SRC (source base URL), STATE (json file shared between steps).
"""
import json
import os
import socket
import statistics
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

BASE, ORIGIN = os.environ.get("BASE", ""), os.environ.get("ORIGIN", "")
STATE = os.environ.get("STATE", "")
MAX_RAW = int(os.environ.get("MAX_RAW_MB", "10")) * 1024 * 1024
CAP_ROWS = int(os.environ.get("CAP_ROWS", "15000"))


def row(i: int) -> dict:
    return {"id": i, "name": f"고객-{i:06d}", "city": ("서울", "부산", "대구", "Incheon")[i % 4], "amount": i * 1.25,
            "paid": i % 3 == 0, "sku": f"SKU-{i % 997:04d}", "note": "가나다라마바사 abcdefg " * 3}


def body_of(n_bytes: int | None, n_rows: int | None) -> bytes:
    if n_rows is not None:
        return json.dumps([row(i) for i in range(n_rows)], ensure_ascii=False).encode()
    out, size, i = [], 2, 0
    while True:
        b = json.dumps(row(i), ensure_ascii=False).encode()
        if size + len(b) + 1 >= n_bytes:
            break
        out.append(b)
        size += len(b) + 1
        i += 1
    return b"[" + b",".join(out) + b"]"


def serve(port: int) -> None:
    docs = {"/cap": body_of(None, CAP_ROWS), "/big": body_of(MAX_RAW - 64 * 1024, None)}  # under the RAW budget

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            b = docs.get(self.path.split("?")[0])
            self.send_response(200 if b else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b or b"")))
            self.end_headers()
            self.wfile.write(b or b"")

        def log_message(self, *a):
            pass
    print(json.dumps({"serve": port, "cap_bytes": len(docs["/cap"]), "big_bytes": len(docs["/big"])}), flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


# ---- memory sampling --------------------------------------------------------------------------------------------

def mem() -> dict:
    """VmRSS/VmHWM of the uvicorn process (MiB) and the container cgroup's memory.current/peak."""
    out = {}
    try:
        for line in open(f"/proc/{os.environ['PID']}/status"):
            k, _, v = line.partition(":")
            if k in ("VmRSS", "VmHWM"):
                out[k] = round(int(v.split()[0]) / 1024, 1)
    except (OSError, KeyError):
        pass
    cg = os.environ.get("CGROUP", "")
    for f in ("memory.current", "memory.peak"):
        try:
            out[f] = round(int(open(f"{cg}/{f}").read()) / 2**20, 1)
        except (OSError, ValueError):
            pass
    return out


class Sampler:
    def __init__(self):
        self.peak, self.stop = 0.0, threading.Event()
        self.t = threading.Thread(target=self.run, daemon=True)

    def run(self):
        while not self.stop.is_set():
            self.peak = max(self.peak, mem().get("VmRSS", 0.0))
            self.stop.wait(0.25)

    def __enter__(self):
        self.t.start()
        return self

    def __exit__(self, *a):
        self.stop.set()
        self.t.join()


# ---- API helpers --------------------------------------------------------------------------------------------------

def state() -> dict:
    try:
        return json.load(open(STATE))
    except (OSError, ValueError):
        return {}


def save(**kv) -> None:
    s = state() | kv
    json.dump(s, open(STATE, "w"))


def hdr(ip: str = "203.0.113.10", write: bool = False) -> dict:
    s = state()
    h = {"X-Origin-Auth": ORIGIN, "X-Client-IP": ip, "Cookie": f"__Host-udcp_sid={os.environ['SID']}"}
    if s.get("tenant"):
        h["X-Tenant-Id"] = s["tenant"]
    if write:
        h["X-CSRF"] = "1"
    return h


def client(timeout: float = 120) -> httpx.Client:
    return httpx.Client(base_url=BASE, timeout=timeout)


def ok(r: httpx.Response, *codes: int) -> dict:
    if r.status_code not in (codes or (200, 201, 202)):
        sys.exit(f"{r.request.method} {r.request.url.path} -> {r.status_code} {r.text[:300]}")
    return r.json() if r.content else {}


def wait_dataset(c: httpx.Client, did: str, timeout: float) -> tuple[str, float]:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        r = c.get(f"/api/v1/datasets/{did}", headers=hdr())
        st = r.json().get("job_state") if r.status_code == 200 else f"HTTP{r.status_code}"
        if st in ("COMPLETED", "FAILED", "CANCELLED"):
            return st, round(time.monotonic() - t0, 1)
        time.sleep(3)
    return "TIMEOUT", round(time.monotonic() - t0, 1)


def dataset(c: httpx.Client, path: str, name: str) -> str:
    return ok(c.post("/api/v1/datasets", headers=hdr(write=True),
                     json={"connection_id": state()["conn"], "name": name, "path": path}))["id"]


def setup() -> None:
    with client() as c:
        slug = "zz_prodsim_" + uuid.uuid4().hex[:6]
        t = ok(c.post("/api/v1/tenants", headers=hdr(write=True), json={"slug": slug, "name": "prodsim"}))
        save(tenant=t["id"])
        conn = ok(c.post("/api/v1/connections", headers=hdr(write=True), json={
            "preset": "custom_rest", "name": "prodsim-source", "auth_type": "none",
            "config": {"endpoint": os.environ["SRC"], "test_path": "/cap"}}))
        save(conn=conn["id"])
        did = dataset(c, "/cap", "cap")
        st, secs = wait_dataset(c, did, 900)
        save(cap=did)
        graph = {"nodes": [{"id": "d", "type": "source.dataset", "config": {"dataset_id": did}}, {"id": "o", "type": "output"}],
                 "edges": [{"source": "d", "target": "o"}]}
        save(pipe=ok(c.post("/api/v1/pipelines", headers=hdr(write=True), json={"name": "cap-pipe", "graph": graph}))["id"])
        print(json.dumps({"step": "setup", "cap_ingest": st, "seconds": secs, "mem": mem()}))


def exports() -> None:
    """3 xlsx + 3 csv of the CAP_ROWS dataset and 1 xlsx + 1 csv of a pipeline over it, all at once: one xlsx is built,
    the others are refused (one heavy slot); the pipeline runs its graph (all rows) before it takes that slot."""
    st = state()

    def one(fmt: str, i: int):
        t0 = time.monotonic()
        path = f"/api/v1/pipelines/{st['pipe']}/export.{fmt[2:]}" if fmt.startswith("p-") else f"/api/v1/datasets/{st['cap']}/export.{fmt}"
        with client(600) as c:
            r = c.get(path, headers=hdr(f"203.0.113.{20 + i}"))
            return fmt, r.status_code, len(r.content), round(time.monotonic() - t0, 1), (
                r.json().get("error_code") if r.headers.get("content-type", "").startswith("application/problem") else None)
    before = mem()
    # freetier.HEAVY_SLOTS=2 downloads per process: the 8-at-once group checks the door, the pairs measure the peaks
    groups = {"all8": ["xlsx", "xlsx", "xlsx", "csv", "csv", "csv", "p-xlsx", "p-csv"], "xlsx+p-xlsx": ["xlsx", "p-xlsx"],
              "p-xlsx+xlsx": ["p-xlsx", "xlsx"], "xlsx+p-csv": ["xlsx", "p-csv"], "csv+p-csv": ["csv", "p-csv"]}
    for g, fmts in groups.items():
        time.sleep(2)
        with Sampler() as s, ThreadPoolExecutor(len(fmts)) as ex:
            res = list(ex.map(lambda a: (time.sleep(a[0] * 0.3), one(a[1], a[0]))[1], enumerate(fmts)))
        print(json.dumps({"step": f"exports {g}", "results": res, "rss_before": before.get("VmRSS"), "rss_peak": s.peak,
                          "mem_after": mem()}, ensure_ascii=False), flush=True)


def ingest() -> None:
    before = mem()
    with Sampler() as s, client() as c:
        did = dataset(c, "/big", "big")
        save(big=did)
        st, secs = wait_dataset(c, did, 1800)
        d = c.get(f"/api/v1/datasets/{did}", headers=hdr()).json()
    print(json.dumps({"step": "ingest", "state": st, "seconds": secs, "rows": d.get("row_count"),
                      "error": d.get("job_error"), "rss_before": before.get("VmRSS"), "rss_peak": s.peak, "mem_after": mem()}))


def _upload(c: httpx.Client, data: bytes, filename: str, part_size: int = 1536 * 1024) -> httpx.Response:
    parts = max(1, -(-len(data) // part_size))
    uid = str(uuid.uuid4())
    for i in range(parts):
        r = c.post("/api/v1/datasets/upload", headers=hdr(write=True) | {"Content-Type": "application/octet-stream"},
                   params={"name": filename, "filename": filename, "upload_id": uid, "part": i, "parts": parts},
                   content=data[i * part_size:(i + 1) * part_size])
        if r.status_code != 202:
            return r
    return r


def upload() -> None:
    """A CSV just under UDCP_MAX_RAW_MB sent in 1.5 MiB parts, the same CSV zipped, and a zip bomb (one entry that inflates
    past MAX_RAW): the first two are read by the worker, the bomb is refused at upload."""
    import csv as _csv
    import io
    import zipfile
    buf, lines, i, size = io.StringIO(), [], 0, 0
    w = _csv.writer(buf)
    w.writerow(list(row(0)))
    while size < MAX_RAW - 512 * 1024:
        w.writerow(list(row(i).values()))
        lines.append(buf.getvalue().encode())
        size += len(lines[-1])
        buf.seek(0)
        buf.truncate()
        i += 1
    data = b"".join(lines)
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f:
        f.writestr("rows.csv", data)
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as f:
        f.writestr("bomb.csv", b"a,b\n" + b"0,0\n" * (8 * MAX_RAW // 4))
    before, out = mem(), {}
    with Sampler() as s, client(300) as c:
        for name, blob in (("big.csv", data), ("big.zip", z.getvalue()), ("bomb.zip", bomb.getvalue())):
            t0 = time.monotonic()
            r = _upload(c, blob, name)
            j = r.json() if r.content else {}
            out[name] = {"bytes": len(blob), "upload": r.status_code, "upload_s": round(time.monotonic() - t0, 1),
                         "error": j.get("error_code")}
            if r.status_code == 201:
                out[name]["id"] = j["id"]
        for name, o in out.items():
            if "id" in o:
                st, secs = wait_dataset(c, o.pop("id"), 1800)
                o |= {"state": st, "wait_s": secs}
    print(json.dumps({"step": "upload", "csv_rows": i, "results": out, "rss_before": before.get("VmRSS"),
                      "rss_peak": s.peak, "mem_after": mem()}))


def rows() -> None:
    """Page through /rows of every dataset (fills the JSONL memory LRU and the disk LRU), timing each page."""
    out = {}
    with Sampler() as s, client() as c:
        for did in [v for k, v in state().items() if k in ("cap", "big")]:
            t = []
            for off in (0, 5000, 40000, 0):
                t0 = time.monotonic()
                r = c.get(f"/api/v1/datasets/{did}/rows", params={"limit": 50, "offset": off}, headers=hdr())
                t.append((r.status_code, round(time.monotonic() - t0, 2)))
            out[did[:8]] = t
    print(json.dumps({"step": "rows", "pages": out, "rss_peak": s.peak, "mem_after": mem()}))


def queue_upload() -> None:
    """Upload a ~9.5 MiB CSV (its ingest is the longest job here) and print the dataset id (hard-kill test)."""
    import csv as _csv
    import io
    buf = io.StringIO()
    w = _csv.writer(buf)
    w.writerow(list(row(0)))
    for i in range(70000):
        w.writerow(list(row(i).values()))
    with client(300) as c:
        r = _upload(c, buf.getvalue().encode(), "kill.csv")
    print(ok(r)["id"])


def refresh() -> None:
    """Queue a refresh of /big and print the job id (graceful-shutdown test)."""
    with client() as c:
        print(ok(c.post(f"/api/v1/datasets/{state()['big']}/refresh", headers=hdr(write=True)))["job_id"])


def poll() -> None:
    """N clients poll GET /datasets every 5 s (the console's Data page cadence) for SECONDS, each from its own IP."""
    n, secs = int(os.environ.get("CLIENTS", "50")), float(os.environ.get("POLL_SECONDS", "60"))
    lat, codes, lock = [], {}, threading.Lock()
    end = time.monotonic() + secs

    def one(i: int):
        time.sleep(i * 5 / n)  # spread like real tabs
        with client(60) as c:
            while time.monotonic() < end:
                t0 = time.monotonic()
                try:
                    code = c.get("/api/v1/datasets", headers=hdr(f"198.51.100.{i + 1}")).status_code
                except httpx.HTTPError as e:
                    code = type(e).__name__
                with lock:
                    lat.append(time.monotonic() - t0)
                    codes[str(code)] = codes.get(str(code), 0) + 1
                time.sleep(max(0.0, 5 - (time.monotonic() - t0)))
    before = mem()
    with Sampler() as s, ThreadPoolExecutor(n) as ex:
        list(ex.map(one, range(n)))
    q = statistics.quantiles(lat, n=20) if len(lat) > 1 else [0] * 19
    print(json.dumps({"step": "poll", "clients": n, "seconds": secs, "requests": len(lat), "codes": codes,
                      "p50_s": round(statistics.median(lat), 3) if lat else None, "p95_s": round(q[18], 3),
                      "max_s": round(max(lat), 3) if lat else None, "rss_before": before.get("VmRSS"), "rss_peak": s.peak}))


def slowloris() -> None:
    """N connections each send a POST with Content-Length 4096 and then 1 byte every 2 s. While they hang, livez and an
    authenticated GET are timed. BodyLimit should end each after BODY_SECONDS (20 s); past READING slow
    bodies the rest get 503 at once, while livez and the GET stay 200."""
    n, hold = int(os.environ.get("CONNS", "150")), float(os.environ.get("HOLD", "45"))
    host, port = BASE.split("//")[1].split(":")
    results, lock = {}, threading.Lock()

    def one(i: int):
        s = socket.create_connection((host, int(port)), timeout=hold + 30)
        req = (f"POST /api/v1/briefs HTTP/1.1\r\nHost: x\r\nX-Origin-Auth: {ORIGIN}\r\nX-Client-IP: 192.0.2.{i % 250 + 1}\r\n"
               "Content-Type: application/json\r\nContent-Length: 4096\r\n\r\n").encode()
        s.sendall(req)
        t0, got = time.monotonic(), b""
        s.setblocking(False)
        while time.monotonic() - t0 < hold + 20:
            try:
                chunk = s.recv(4096)
                if not chunk:
                    break
                got += chunk
                if b"\r\n\r\n" in got:
                    break
            except BlockingIOError:
                pass
            try:
                s.send(b" ")
            except OSError:
                break
            time.sleep(2)
        status = got.split(b" ")[1].decode() if got.startswith(b"HTTP/") else "no-response"
        with lock:
            results.setdefault(status, []).append(round(time.monotonic() - t0, 1))
        s.close()
    probes = []

    def probe():
        time.sleep(5)
        with client(30) as c:
            for _ in range(int(hold // 5)):
                for path, h in (("/api/v1/livez", {}), ("/api/v1/datasets", hdr("203.0.113.99"))):
                    t0 = time.monotonic()
                    try:
                        code = c.get(path, headers=h).status_code
                    except httpx.HTTPError as e:
                        code = type(e).__name__
                    probes.append((path.rsplit("/", 1)[1], code, round(time.monotonic() - t0, 2)))
                time.sleep(5)
    before = mem()
    with Sampler() as s:
        threads = [threading.Thread(target=one, args=(i,)) for i in range(n)] + [threading.Thread(target=probe)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    summary = {k: {"n": len(v), "after_s_min": min(v), "after_s_max": max(v)} for k, v in results.items()}
    print(json.dumps({"step": "slowloris", "conns": n, "results": summary, "probes": probes,
                      "rss_before": before.get("VmRSS"), "rss_peak": s.peak}))


def bigbody() -> None:
    """A 3 MiB body chunked (no Content-Length) and one with Content-Length: both must be 413 FILE.TOO_LARGE."""
    def gen():
        for _ in range(48):
            yield b"x" * 65536
    with client() as c:
        a = c.post("/api/v1/briefs", headers=hdr(write=True) | {"Content-Type": "application/json"}, content=gen())
        b = c.post("/api/v1/briefs", headers=hdr(write=True) | {"Content-Type": "application/json"}, content=b"x" * 3 * 2**20)
    print(json.dumps({"step": "bigbody", "chunked": [a.status_code, a.json().get("error_code")],
                      "content_length": [b.status_code, b.json().get("error_code")]}))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "serve":
        serve(int(sys.argv[2]))
    elif cmd == "mem":
        print(json.dumps(mem()))
    else:
        {"setup": setup, "exports": exports, "ingest": ingest, "refresh": refresh, "poll": poll,
         "slowloris": slowloris, "bigbody": bigbody, "upload": upload, "rows": rows, "queue_upload": queue_upload}[cmd]()
