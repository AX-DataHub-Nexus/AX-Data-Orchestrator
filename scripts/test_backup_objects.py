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

# ADR-0016: public-key sealing. The runner holds BACKUP_PUBKEY only; only the offline private key opens the object.
import contextlib  # noqa: E402
import io  # noqa: E402
import tempfile  # noqa: E402

from cryptography.exceptions import InvalidTag  # noqa: E402

d = tempfile.mkdtemp()
priv = f"{d}/backup.key"
assert backup.keygen(priv) == 0 and os.stat(priv).st_mode & 0o777 == 0o600
with contextlib.redirect_stdout(out := io.StringIO()):
    backup.keygen(f"{d}/k2")
assert out.getvalue().startswith("BACKUP_PUBKEY=") and "BACKUP_PUBKEY" not in Path(f"{d}/k2").read_text()
try:
    backup.keygen(priv)  # never overwrites a private key
    raise AssertionError("keygen overwrote a key")
except FileExistsError:
    pass
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey  # noqa: E402

k = X25519PrivateKey.from_private_bytes(base64.b64decode(Path(priv).read_text()))
os.environ["BACKUP_PUBKEY"] = base64.b64encode(k.public_key().public_bytes_raw()).decode()
old_key = os.environ.pop("BACKUP_KEY")
blob = backup.seal("pg/udcp/1.dump.enc", b"dump")
assert blob.startswith(backup.MAGIC2) and backup.seal("pg/udcp/1.dump.enc", b"dump") != blob  # fresh key each time
try:
    backup.unseal("pg/udcp/1.dump.enc", blob)  # no private key at hand (the runner): cannot open
    raise AssertionError("opened without the private key")
except SystemExit:
    pass
os.environ["BACKUP_PRIVKEY_FILE"] = priv
assert backup.unseal("pg/udcp/1.dump.enc", blob) == b"dump"
for bad in (lambda: backup.unseal("pg/udcp/2.dump.enc", blob),  # renamed object: AAD mismatch
            lambda: backup.unseal("pg/udcp/1.dump.enc", blob[:-1] + bytes([blob[-1] ^ 1]))):  # tampered
    try:
        bad()
        raise AssertionError("tampered or renamed backup opened")
    except InvalidTag:
        pass
os.environ["BACKUP_PRIVKEY_FILE"] = f"{d}/k2"  # the wrong private key
try:
    backup.unseal("pg/udcp/1.dump.enc", blob)
    raise AssertionError("opened with another key")
except InvalidTag:
    pass
os.chmod(priv, 0o644)
os.environ["BACKUP_PRIVKEY_FILE"] = priv
try:
    backup.unseal("pg/udcp/1.dump.enc", blob)
    raise AssertionError("world-readable private key accepted")
except SystemExit:
    pass
os.environ["BACKUP_KEY"] = old_key  # old UDCPBK1 objects still open with the symmetric key
del os.environ["BACKUP_PUBKEY"]
assert backup.unseal("x", backup.seal("x", b"v1")) == b"v1"
print("test_backup_objects: PASS")
