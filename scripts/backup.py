"""Backups (P0, ADR-0012 §4): daily encrypted pg_dump to the backup bucket, and a restore rehearsal.

  backup.py backup          pg_dump the platform DB -> AES-256-GCM -> PUT to the backup target, keep KEEP newest
  backup.py restore-check   newest dump of the platform DB -> empty scratch DB -> compare with live -> drop scratch DB,
                            then open one offsite dataset file and compare it with the live object,
                            then recover a throwaway Postgres to "now" from WAL-G (base backup + archived WAL)
  backup.py restore-latest udcp_rehearsal   newest platform dump -> a new DB on the $COMPOSE Postgres (staging only)
PITR (WAL-G, production Postgres image only): Postgres archives WAL continuously; `backup` adds a base backup, keeps 7.
Dataset files (raw/, data/ in S3_BUCKET_RAW, read with the app's S3_* token) go to the backup target, incrementally by
key (they are write-once).

Target: one, the backup bucket (BACKUP_S3_ENDPOINT, _BUCKET, _ACCESS_KEY, _SECRET_KEY, _REGION; review H6: the app token
cannot write it, the backup token cannot touch the app bucket). Not set: SKIPPED outside production, FAILED in
production. https only, except a loopback endpoint outside production (local rehearsal). BACKUP_KEY (base64, 32
bytes) never leaves .env; without it the dumps cannot be read, so keep a copy off the server. Success times go to
Valkey (udcp:backup:last_ok, udcp:backup:restore_ok) for the Grafana alert. Postgres is reached through
`docker compose exec` ($COMPOSE), so the dump uses the server's own pg_dump version.
Free plans (UDCP_FREE_TIER_GUARD=on, ADR-0015 §8): every request is charged before it is sent (R2 class A/B on
*.r2.cloudflarestorage.com targets, egress bytes on all), each upload to R2 is size-checked against the storage cap,
and the R2 backup level is measured each run. At a cap the run stops with "SKIPPED (무료 한도)", exit 2, no last_ok.
"""
import base64
import hashlib
import html
import os
import random
import re
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import httpx
import redis
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from udcp.s3probe import sign

MAGIC, KEEP, SCRATCH = b"UDCPBK1\n", 14, "udcp_restore_check"
OBJ, OBJ_PREFIXES = "obj/", ("raw/", "data/")  # offsite: obj/<app key>.enc, one sealed copy per dataset file
DBS = [os.environ.get("PG_DATABASE", "udcp")]  # Keycloak is gone (ADR-0015 §3)
if not all(re.fullmatch(r"[a-z0-9_]+", d) for d in DBS):
    sys.exit("backup: PG_DATABASE must be [a-z0-9_]+")
ROOT = Path(__file__).resolve().parents[1]  # compose paths in $COMPOSE are relative to the repo root
PROD = os.environ.get("APP_ENV") == "production"  # there a missing KEK or offsite copy is a failed backup
COMPOSE = shlex.split(os.environ.get("COMPOSE") or "docker compose -f infrastructure/docker/compose.yaml --env-file .env")
GUARD = os.environ.get("UDCP_FREE_TIER_GUARD") == "on"
if GUARD:
    from udcp import freetier  # importing it meters every httpx request (freetier.install)
    from udcp.errors import UdcpError
    freetier.reserve.set(True)  # backups may use the egress reserve the app stops short of
else:
    class UdcpError(Exception):
        pass


def r2(t: dict) -> bool:
    return ".r2.cloudflarestorage.com" in t["endpoint"]


def targets() -> list[dict]:
    """The backup bucket (BACKUP_S3_*), or [] when it is not configured."""
    e = os.environ
    if not e.get("BACKUP_S3_ENDPOINT"):
        return []
    ep = e["BACKUP_S3_ENDPOINT"]
    loopback = re.match(r"http://(127\.0\.0\.1|localhost)(:\d+)?(/|$)", ep) and not PROD
    if not ep.startswith("https://") and not loopback:
        sys.exit("backup: BACKUP_S3_ENDPOINT must be https:// (signed requests and the dump leave the server)")
    return [{"name": "offsite", "endpoint": ep, "bucket": e["BACKUP_S3_BUCKET"], "access": e["BACKUP_S3_ACCESS_KEY"],
             "secret": e["BACKUP_S3_SECRET_KEY"], "region": e.get("BACKUP_S3_REGION", "us-east-1")}]


def no_target(what: str) -> bool:
    """No backup target: FAILED in production, SKIPPED elsewhere (AGENTS rule 1). Returns True if that is a failure."""
    print(f"{what}: {'FAILED' if PROD else 'SKIPPED'} (BACKUP_S3_ENDPOINT not set)")
    return PROD


uploaded = 0  # bytes this run has put on R2: the storage level is measured once at the start (review H-2)


def r2_add(n: int) -> None:
    """Refuse an upload that would take R2 past the storage cap, counting everything this run already uploaded."""
    global uploaded
    freetier.check_storage(None, uploaded + n)
    uploaded += n  # counted before the upload: a failed PUT only makes the check stricter


def s3(t: dict, method: str, key: str = "", body: bytes = b"", q: str = "") -> httpx.Response:
    url = f"{t['endpoint'].rstrip('/')}/{t['bucket']}" + (f"/{quote(key, safe='/-_.~')}" if key else "") + q
    if GUARD and r2(t):
        if method == "PUT" and body:
            r2_add(len(body))
        freetier.charge_s3("LIST" if "list-type" in q else method)
    h = sign(method, url, t["region"], t["access"], t["secret"], payload_sha256=hashlib.sha256(body).hexdigest())
    return httpx.request(method, url, headers=h, content=body or None, timeout=httpx.Timeout(120, connect=5), trust_env=False)


def keys(t: dict, prefix: str) -> list[str]:
    """Every key under prefix (ListObjectsV2 pages of 1000 until the store says it is done)."""
    out, token = [], ""
    while True:
        q = f"?list-type=2&prefix={quote(prefix, safe='')}" + (f"&continuation-token={quote(token, safe='')}" if token else "")
        r = s3(t, "GET", q=q)
        r.raise_for_status()
        out += [html.unescape(k) for k in re.findall(r"<Key>([^<]+)</Key>", r.text)]
        token = html.unescape(m.group(1)) if (m := re.search(r"<NextContinuationToken>([^<]+)<", r.text)) else ""
        if "<IsTruncated>true</IsTruncated>" not in r.text or not token:
            return sorted(out)  # names carry a UTC stamp, so sorted = oldest first


def bucket_bytes(t: dict) -> int:
    """Total size of every object in the target's bucket (ListObjectsV2 <Size>, paged)."""
    total, token = 0, ""
    while True:
        r = s3(t, "GET", q="?list-type=2" + (f"&continuation-token={quote(token, safe='')}" if token else ""))
        r.raise_for_status()
        total += sum(int(n) for n in re.findall(r"<Size>(\d+)</Size>", r.text))
        token = html.unescape(m.group(1)) if (m := re.search(r"<NextContinuationToken>([^<]+)<", r.text)) else ""
        if "<IsTruncated>true</IsTruncated>" not in r.text or not token:
            return total


def measure_r2() -> None:
    """Record what the backups keep on R2, so the storage cap (datasets + backups) sees it (platform.free_usage)."""
    if GUARD:
        n = sum(bucket_bytes(t) for t in targets() if r2(t))
        pg(f'psql -X -q -U "$POSTGRES_USER" -d {DBS[0]} -c "select platform.free_set_level(\'r2_backup_bytes\', {int(n)})"')
        print(f"backup: free tier: backups on R2 {n:,} bytes")


def aead() -> AESGCM:
    key = base64.b64decode(os.environ.get("BACKUP_KEY", ""), validate=True)
    if len(key) != 32:
        sys.exit("backup: BACKUP_KEY must be 32 random bytes in base64 (.env)")
    return AESGCM(key)


def seal(name: str, data: bytes) -> bytes:
    nonce = os.urandom(12)
    return MAGIC + nonce + aead().encrypt(nonce, data, name.encode())  # the object name is the AAD: no swapping files


def unseal(name: str, blob: bytes) -> bytes:
    if not blob.startswith(MAGIC):
        raise ValueError("not a UDCP backup")
    return aead().decrypt(blob[len(MAGIC):len(MAGIC) + 12], blob[len(MAGIC) + 12:], name.encode())


def pg(cmd: str, stdin: bytes | None = None, service: str = "postgres") -> bytes:
    """Run a shell line in a stack container (postgres: as the admin user, its env holds the credentials)."""
    r = subprocess.run([*COMPOSE, "exec", "-T", service, "sh", "-c", cmd], input=stdin, capture_output=True, cwd=ROOT)
    if r.returncode:
        raise RuntimeError(f"postgres: {r.stderr.decode(errors='replace')[-400:]}")
    return r.stdout


def mark(key: str) -> None:
    try:
        redis.Redis(host=os.environ.get("VALKEY_HOST", "127.0.0.1"), port=int(os.environ.get("VALKEY_PORT", "6379")),
                    password=os.environ.get("VALKEY_PASSWORD") or None, socket_timeout=2).set(key, int(time.time()))
    except redis.RedisError as e:
        print(f"backup: could not record {key} for alerting ({type(e).__name__})")


def store(t: dict, name: str, blob: bytes, prefix: str, make_bucket: bool = False) -> bool:
    """One copy to one target. An unreachable target fails only itself: the other copy is still written."""
    try:
        if make_bucket:
            s3(t, "PUT", "")  # make the bucket if it is not there yet (an existing bucket answers 409, ignored)
        r = s3(t, "PUT", name, blob)
        print(f"backup: {t['name']}: {name} {len(blob):,} bytes {'OK' if r.status_code == 200 else f'FAILED {r.status_code}'}")
        if r.status_code != 200:
            return False
        for old in keys(t, prefix)[:-KEEP]:
            s3(t, "DELETE", old)
        return True
    except httpx.HTTPError as e:
        print(f"backup: {t['name']}: {name} FAILED ({type(e).__name__})")
        return False


def source() -> dict:
    """The app's own bucket (raw/ and data/ dataset files), read with the app token (S3_*)."""
    e = os.environ
    return {"name": "objects", "endpoint": e.get("S3_ENDPOINT") or f"http://127.0.0.1:{e.get('S3_PORT', '18333')}",
            "bucket": e["S3_BUCKET_RAW"], "access": e["S3_ACCESS_KEY"], "secret": e["S3_SECRET_KEY"],
            "region": e.get("S3_REGION", "us-east-1")}


def objects() -> int:
    """Dataset files -> the backup target, sealed like the dumps.
    Objects are write-once, so a key already offsite is skipped: each run copies only what is new. A file purged here
    (retention, tenant deletion) is removed offsite too, so erasure holds; but a run that would remove more than a
    tenth of the copies looks like an accident or an attack on the source, so it removes nothing and fails."""
    if not targets():
        return 0  # backup() reports the missing target once
    dst, src = targets()[0], source()
    try:
        have = set(keys(dst, OBJ))
        want = {f"{OBJ}{k}.enc": k for p in OBJ_PREFIXES for k in keys(src, p)}
    except httpx.HTTPError as e:
        print(f"backup: objects: FAILED listing ({type(e).__name__})")
        return 1
    copied, failed = 0, 0
    for name in sorted(want.keys() - have):
        try:
            r = s3(src, "GET", want[name])
            r.raise_for_status()
            # shortcut: one whole object in memory at a time; stream (multipart) once single files near the VM's RAM
            ok = s3(dst, "PUT", name, seal(name, r.content)).status_code == 200
        except httpx.HTTPError:
            ok = False
        copied, failed = copied + ok, failed + (not ok)
    gone = sorted(have - want.keys())
    if len(gone) > max(10, len(have) // 10):
        failed += 1
        print(f"backup: objects: FAILED {len(gone)} of {len(have)} offsite copies have no source any more; "
              "nothing removed (check the bucket, then remove by hand if the purge was intended)")
        gone = []
    for name in gone:
        try:
            failed += s3(dst, "DELETE", name).status_code not in (200, 204, 404)
        except httpx.HTTPError:
            failed += 1
    print(f"backup: objects: {len(want)} files, {copied} copied, {len(gone)} removed offsite, "
          f"{'OK' if not failed else f'FAILED {failed}'}")
    return 1 if failed else 0


def objects_check() -> bool:
    """Open one offsite dataset file: download, unseal with BACKUP_KEY, compare with the live object."""
    if not targets():
        return not no_target("restore-check: objects")
    dst = targets()[0]
    try:
        names = keys(dst, OBJ)
        if not names:
            print("restore-check: objects: SKIPPED (no dataset file offsite yet)")
            return True
        name = random.choice(names)
        r = s3(dst, "GET", name)
        r.raise_for_status()
        body = unseal(name, r.content)
        live = s3(source(), "GET", name[len(OBJ):-len(".enc")])
    except (httpx.HTTPError, ValueError, InvalidTag) as e:
        print(f"restore-check: objects: FAILED ({type(e).__name__})")
        return False
    if live.status_code == 200 and hashlib.sha256(live.content).digest() != hashlib.sha256(body).digest():
        print(f"restore-check: objects: FAILED {name} differs from the live object")
        return False
    print(f"restore-check: objects: opened {name} ({len(body):,} bytes, "
          f"{'matches live' if live.status_code == 200 else 'live copy already purged'}) of {len(names):,}")
    return True


def pitr_base() -> int:
    """WAL-G base backup (the starting point for PITR; WAL itself is archived continuously by Postgres), keep 7."""
    if GUARD:  # wal-g sends outside httpx: charge the database's size (compression only makes it smaller) first
        size = int(pg(f'psql -X -At -U "$POSTGRES_USER" -d {DBS[0]} -c "select sum(pg_database_size(datname)) from pg_database"'))
        r2_add(size)  # the base backup lands in the R2 backup bucket
        freetier.charge("egress_bytes", size)
        freetier.charge_s3("PUT")  # at least one class A operation; wal-g's real count is not visible here
    out = pg('if [ -z "$WALG_S3_PREFIX" ] || ! command -v wal-g >/dev/null; then echo SKIPPED; else '
             'wal-g backup-push "$PGDATA" >/tmp/walg.log 2>&1 && wal-g delete retain FULL 7 --confirm >>/tmp/walg.log 2>&1 '
             '&& echo OK || { tail -3 /tmp/walg.log; echo FAILED; }; fi')
    line = out.decode(errors="replace").strip().splitlines()[-1:] or [""]
    if line[0] == "SKIPPED":
        print("backup: pitr: SKIPPED (WALG_S3_PREFIX not set or Postgres image without WAL-G, deploy.md §6b)")
        return 0
    print(f"backup: pitr: base backup {'OK' if line[0] == 'OK' else 'FAILED'}")
    return 0 if line[0] == "OK" else 1


def backup() -> int:
    stamp, failed = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"), 0
    if not targets():
        return int(no_target("backup"))  # no last_ok mark, so the backup alert fires
    measure_r2()
    for db in DBS:
        # shortcut: the dump is held in memory; stream it (multipart upload) once a dump nears the server's RAM
        name = f"pg/{db}/{stamp}.dump.enc"
        blob = seal(name, pg(f'pg_dump -Fc -U "$POSTGRES_USER" -d {shlex.quote(db)}'))
        for t in targets():
            failed += not store(t, name, blob, f"pg/{db}/", make_bucket=True)
    # The KEK is never in a backup: production keeps it in Secret Manager plus an offline copy (ADR-0015 review C2).
    failed += objects()
    try:
        failed += pitr_base()
    except RuntimeError as e:  # wal-g failed inside the container (pg() raises with the tail of stderr)
        failed += 1
        print(f"backup: pitr: FAILED ({str(e)[-200:]})")
    measure_r2()
    if not failed:
        mark("udcp:backup:last_ok")
    return 1 if failed else 0


def _open_one() -> bool:
    """Unseal one restored connection secret: proves the dump and the KEK keyring still fit together."""
    from udcp import vault
    from udcp.config import APP_ENV
    row = pg(f'psql -X -At -F "|" -U "$POSTGRES_USER" -d {SCRATCH} -c "select tenant_id, connection_id, version, kek_id, '
             f"encode(wrapped_dek, 'hex'), encode(ciphertext, 'hex') from platform.secret_versions "
             f"where status = 'current' and environment = '{APP_ENV}' order by created_at desc limit 1\"").decode().strip()
    if not row:
        print("restore-check: secret: SKIPPED (no stored secret to open)")
        return True
    t, c, v, k, w, ct = row.split("|")
    if PROD:  # the production keyring file (/run/udcp/kek) is mounted only into api and worker
        code = ("import sys; from udcp import vault; t, c, v, k, w, ct = sys.stdin.read().split('|'); "
                "vault.unseal(vault.Sealed(k, bytes.fromhex(w), bytes.fromhex(ct)), vault.aad(t, c, int(v)))")
        r = subprocess.run([*COMPOSE, "exec", "-T", "worker", "python", "-c", code], input=row.encode(),
                           capture_output=True, cwd=ROOT)
        if r.returncode:
            return False
        print("restore-check: secret: opened one restored key (in the worker)")
        return True
    try:
        vault.unseal(vault.Sealed(k, bytes.fromhex(w), bytes.fromhex(ct)), vault.aad(t, c, int(v)))
    except vault.VaultError:
        return False
    print("restore-check: secret: opened one restored key")
    return True


def restore_check() -> int:
    if not targets():
        return int(no_target("restore-check"))
    t, db = targets()[0], DBS[0]
    latest = keys(t, f"pg/{db}/")[-1:]
    if not latest:
        print("restore-check: FAILED no backup found")
        return 1
    name = latest[0]
    r = s3(t, "GET", name)
    r.raise_for_status()
    dump = unseal(name, r.content)
    count = ("select string_agg(schemaname || '.' || relname || '=' || n, ' ' order by 1) from ("
             "select schemaname, relname, (xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %I.%I', "
             "schemaname, relname), false, true, '')))[1]::text as n from pg_stat_user_tables "
             "where schemaname = 'platform') x")
    try:
        pg(f'dropdb -U "$POSTGRES_USER" --if-exists {SCRATCH} && createdb -U "$POSTGRES_USER" {SCRATCH}')
        pg(f'pg_restore -U "$POSTGRES_USER" -d {SCRATCH} --exit-on-error', stdin=dump)
        got = {}
        for d in (SCRATCH, db):
            v = pg(f'psql -X -At -U "$POSTGRES_USER" -d {d} -c "select version_num from platform.alembic_version"').decode().strip()
            rows = pg(f'psql -X -At -U "$POSTGRES_USER" -d {d} -c "{count}"').decode().strip()
            got[d] = (v, dict(p.split("=") for p in rows.split()))
        opened = _open_one()
    finally:
        pg(f'dropdb -U "$POSTGRES_USER" --if-exists {SCRATCH}')
    files_ok = objects_check()
    # the check prints PASS / SKIPPED / FAILED as its last line; `|| true` keeps that line when it exits non-zero
    pitr = pg('if command -v walg-pitr-check >/dev/null; then walg-pitr-check || true; '
              'else echo "SKIPPED (Postgres image without WAL-G)"; fi').decode(errors="replace").strip().splitlines()
    pitr_ok = bool(pitr) and not pitr[-1].startswith("FAILED")
    print(f"restore-check: pitr: {pitr[-1] if pitr else 'FAILED no output'}")
    (rv, rt), (lv, lt) = got[SCRATCH], got[db]
    missing = sorted(set(lt) - set(rt))
    print(f"restore-check: {name}: migration {rv} (live {lv}), {len(rt)} tables, "
          f"{sum(int(n) for n in rt.values()):,} rows (live {sum(int(n) for n in lt.values()):,})")
    restored, live = sum(int(n) for n in rt.values()), sum(int(n) for n in lt.values())
    short = live > 0 and restored < live // 2  # the live DB moves on after the dump; half is a truncation, not drift
    if rv != lv or missing or short or not opened or not files_ok or not pitr_ok:
        print(f"restore-check: FAILED {'migration differs ' if rv != lv else ''}{'missing ' + ' '.join(missing) + ' ' if missing else ''}"
              f"{'too few rows ' if short else ''}{'' if opened else 'a restored secret could not be opened '}{'' if files_ok else 'a dataset file could not be opened '}{'' if pitr_ok else 'point-in-time recovery failed'}")
        return 1
    print("restore-check: PASS")
    mark("udcp:backup:restore_ok")
    return 0


def restore_latest(db: str) -> int:
    """Newest platform dump -> a NEW database in the $COMPOSE Postgres (staging rehearsal, deploy.md §8b).
    Never overwrites: createdb fails if the database exists, and only the udcp-staging compose project is accepted."""
    if "udcp-staging" not in COMPOSE or not re.fullmatch(r"udcp_rehearsal[a-z0-9_]*", db):
        sys.exit("restore-latest: staging only (COMPOSE with `-p udcp-staging`, database name udcp_rehearsal*)")
    if not targets():
        sys.exit("restore-latest: BACKUP_S3_ENDPOINT not set")
    t = targets()[0]
    name = keys(t, f"pg/{DBS[0]}/")[-1]
    r = s3(t, "GET", name)
    r.raise_for_status()
    pg(f'createdb -U "$POSTGRES_USER" {db}')
    pg(f'pg_restore -U "$POSTGRES_USER" -d {db} --exit-on-error', stdin=unseal(name, r.content))
    print(f"restore-latest: {name} -> {db}")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "restore-latest" and len(sys.argv) == 3:
        sys.exit(restore_latest(sys.argv[2]))
    if cmd not in ("backup", "restore-check"):
        sys.exit(__doc__)
    try:
        sys.exit(backup() if cmd == "backup" else restore_check())
    except UdcpError as e:  # a free-plan cap: stop here instead of paying (no last_ok mark, so the backup alert fires)
        print(f"{cmd}: SKIPPED (무료 한도: {e.entry['ko']} {e.detail})")
        sys.exit(2)
