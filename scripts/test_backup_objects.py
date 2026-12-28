"""Self-check for backup.py's dataset-file copy (fake in-memory S3, no network).
Run: cd apps/api-server && uv run python ../../scripts/test_backup_objects.py"""
import base64
import os
import sys
from pathlib import Path

import httpx

os.environ.update(S3_ACCESS_KEY="a", S3_SECRET_KEY="s", S3_BUCKET_RAW="raw", BACKUP_KEY=base64.b64encode(os.urandom(32)).decode(),
                  BACKUP_S3_ENDPOINT="https://offsite.invalid", BACKUP_S3_BUCKET="b", BACKUP_S3_ACCESS_KEY="a",
                  BACKUP_S3_SECRET_KEY="s", APP_ENV="test")
sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1] / "apps/api-server")]
import backup  # noqa: E402

store: dict[str, dict[str, bytes]] = {"raw": {}, "b": {}}

# H6: one target, the backup bucket with the backup token; the app bucket is only read, with the app token
assert [t["bucket"] for t in backup.targets()] == ["b"] and backup.source()["bucket"] == "raw"


def fake_s3(t, method, key="", body=b"", q=""):
    b = store[t["bucket"]]
    if method == "PUT":
        b[key] = body
    elif method == "DELETE":
        b.pop(key, None)
    elif key not in b:
        return httpx.Response(404, request=httpx.Request(method, "https://x"))
    return httpx.Response(200, content=b.get(key, b""), request=httpx.Request(method, "https://x"))


real_s3 = backup.s3
backup.s3 = fake_s3
backup.keys = lambda t, prefix: sorted(k for k in store[t["bucket"]] if k.startswith(prefix))

store["raw"].update({"raw/t1/d/1.json": b"r1", "data/t1/d/1.jsonl": b"d1", "other/x": b"skip"})
assert backup.objects() == 0
assert sorted(store["b"]) == ["obj/data/t1/d/1.jsonl.enc", "obj/raw/t1/d/1.json.enc"]
assert backup.unseal("obj/raw/t1/d/1.json.enc", store["b"]["obj/raw/t1/d/1.json.enc"]) == b"r1"

sealed = dict(store["b"])
assert backup.objects() == 0 and store["b"] == sealed  # incremental: nothing re-copied

assert backup.objects_check()
store["b"]["obj/raw/t1/d/1.json.enc"] = backup.seal("obj/raw/t1/d/1.json.enc", b"tampered")
store["b"].pop("obj/data/t1/d/1.jsonl.enc")
backup.random.choice = lambda names: "obj/raw/t1/d/1.json.enc"
assert not backup.objects_check()

del store["raw"]["raw/t1/d/1.json"]  # a purge propagates (small count)
assert backup.objects() == 0 and "obj/raw/t1/d/1.json.enc" not in store["b"]

store["b"].update({f"obj/raw/t/{i}.enc": b"x" for i in range(50)})  # mass vanish: refuse, keep copies
assert backup.objects() == 1 and len(store["b"]) >= 50
os.environ["BACKUP_S3_ENDPOINT"] = "http://evil.example"  # plain http off-host: refused
try:
    backup.targets()
    raise AssertionError("http endpoint accepted")
except SystemExit:
    pass
os.environ["BACKUP_S3_ENDPOINT"] = "http://127.0.0.1:18333"  # loopback rehearsal outside production
assert backup.targets()[0]["endpoint"] == "http://127.0.0.1:18333"
backup.PROD = True
try:
    backup.targets()
    raise AssertionError("http endpoint accepted in production")
except SystemExit:
    pass
del os.environ["BACKUP_S3_ENDPOINT"]  # no target: FAILED in production, SKIPPED elsewhere, nothing dumped
backup.pg = lambda *a, **k: (_ for _ in ()).throw(AssertionError("dumped without a target"))
assert backup.backup() == 1 and backup.restore_check() == 1
backup.PROD = False
assert backup.backup() == 0 and backup.restore_check() == 0 and backup.objects() == 0
# H-2: each R2 upload is checked against the cap together with everything uploaded earlier in the same run
checked: list[int] = []


class FakeFreetier:
    def check_storage(self, tenant, n):
        checked.append(n)
        if n > 10:
            raise backup.UdcpError("cap")

    def charge_s3(self, op):
        pass

    def charge(self, counter, n):
        pass


backup.GUARD, backup.freetier, backup.uploaded = True, FakeFreetier(), 0
backup.httpx.request = lambda *a, **k: httpx.Response(200, request=httpx.Request("PUT", "https://x"))
r2t = {"endpoint": "https://acc.r2.cloudflarestorage.com", "bucket": "b", "access": "a", "secret": "s", "region": "auto"}
real_s3(r2t, "PUT", "k1", b"x" * 4)
real_s3(r2t, "PUT", "k2", b"x" * 4)
try:
    real_s3(r2t, "PUT", "k3", b"x" * 4)  # 4 alone fits, 12 in total does not
    raise AssertionError("cap not enforced across uploads")
except backup.UdcpError:
    pass
assert checked == [4, 8, 12]
backup.uploaded, checked[:] = 0, []
backup.pg = lambda cmd, *a, **k: b"20" if "pg_database_size" in cmd else b"OK\n"
try:
    backup.pitr_base()  # base backup size checked before wal-g runs
    raise AssertionError("pitr base backup not size-checked")
except backup.UdcpError:
    pass
assert checked == [20]
print("test_backup_objects: PASS")
