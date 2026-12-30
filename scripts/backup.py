"""Backups (P0, ADR-0012 §4): daily encrypted pg_dump to the backup bucket, and a restore rehearsal.

  backup.py backup          pg_dump the platform DB -> AES-256-GCM -> PUT to the backup target, keep KEEP newest
  backup.py restore-check   newest dump of the platform DB -> empty scratch DB -> compare with live -> drop scratch DB,
                            then open one offsite dataset file and compare it with the live object
Dataset files (raw/, data/ in S3_BUCKET_RAW, read with the app's S3_* token) go to the backup target, incrementally by
key (they are write-once).

Target: one, the backup bucket (BACKUP_S3_ENDPOINT, _BUCKET, _ACCESS_KEY, _SECRET_KEY, _REGION; review H6: the app token
cannot write it, the backup token cannot touch the app bucket). Not set: SKIPPED outside production, FAILED in
production. https only, except a loopback endpoint outside production (local rehearsal). BACKUP_KEY (base64, 32
bytes) never leaves .env; without it the dumps cannot be read, so keep a copy off the server. Success times go to
Valkey (udcp:backup:last_ok, udcp:backup:restore_ok) for the Grafana alert. Postgres is reached through
`docker compose exec` ($COMPOSE), so the dump uses the server's own pg_dump version.

Render + Neon (ADR-0016 §5, active): GitHub Actions (.github/workflows/backup.yml) runs `backup` daily with PG_DUMP_DSN,
Neon's direct (non-pooled) URL as the read-only role udcp_backup. Then the runner's own pg_dump/psql are used instead of
`docker compose exec` (point-in-time restore is Neon's own), and the usage store is that DSN. BACKUP_PUBKEY (base64 X25519
public key) seals each object for that key alone (X25519 + HKDF-SHA256 + AES-256-GCM, format UDCPBK2), so GitHub never
holds a key that opens a backup. The private key stays offline:
  backup.py keygen <private key file>   new key pair: the private key goes to the file (0600), the public key is printed
  restore-check reads it from BACKUP_PRIVKEY_FILE (operator PC, local compose stack for the scratch DB).
Old UDCPBK1 objects (BACKUP_KEY, symmetric) still open with BACKUP_KEY. Without BACKUP_PUBKEY, BACKUP_KEY seals (local development).
  backup.py usage-check   free-plan counters (platform.free_*) and the database size vs caps; exit 1 if any is at 80% or more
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
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from udcp.s3probe import sign

MAGIC, MAGIC2, KEEP, SCRATCH = b"UDCPBK1\n", b"UDCPBK2\n", 14, "udcp_restore_check"
OBJ, OBJ_PREFIXES = "obj/", ("raw/", "data/")  # offsite: obj/<app key>.enc, one sealed copy per dataset file
DBS = [os.environ.get("PG_DATABASE", "udcp")]
if not all(re.fullmatch(r"[a-z0-9_]+", d) for d in DBS):
    sys.exit("backup: PG_DATABASE must be [a-z0-9_]+")
ROOT = Path(__file__).resolve().parents[1]  # compose paths in $COMPOSE are relative to the repo root
PROD = os.environ.get("APP_ENV") == "production"  # there a missing KEK or offsite copy is a failed backup
COMPOSE = shlex.split(os.environ.get("COMPOSE") or "docker compose -f infrastructure/docker/compose.yaml --env-file .env")
DSN = os.environ.get("PG_DUMP_DSN", "")  # Neon direct URL (udcp_backup): local pg_dump/psql instead of compose
if DSN:  # the usage store (udcp.db, freetier) is the same database, as the same read-only role
    os.environ.setdefault("DATABASE_URL", re.sub(r"^postgres(ql)?://", "postgresql+psycopg://", DSN))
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
        sql(DBS[0], f"select platform.free_set_backup_level({int(n)})")
        print(f"backup: free tier: backups on R2 {n:,} bytes")


def aead() -> AESGCM:
    key = base64.b64decode(os.environ.get("BACKUP_KEY", ""), validate=True)
    if len(key) != 32:
        sys.exit("backup: BACKUP_KEY must be 32 random bytes in base64 (.env)")
    return AESGCM(key)


def _kdf(shared: bytes, eph: bytes, pub: bytes) -> AESGCM:
    return AESGCM(HKDF(SHA256(), 32, salt=eph + pub, info=b"udcp-backup-v2").derive(shared))


def _b64key(value: str, what: str) -> bytes:
    try:
        raw = base64.b64decode(value.strip(), validate=True)
    except ValueError:
        raw = b""
    if len(raw) != 32:
        sys.exit(f"backup: {what} must be 32 bytes in base64 (backup.py keygen)")
    return raw


def seal(name: str, data: bytes) -> bytes:
    """The object name is the AAD: no swapping files. BACKUP_PUBKEY set: only its private key opens the result."""
    nonce = os.urandom(12)
    if not (pub_b64 := os.environ.get("BACKUP_PUBKEY", "")):
        return MAGIC + nonce + aead().encrypt(nonce, data, name.encode())
    pub = _b64key(pub_b64, "BACKUP_PUBKEY")
    eph = X25519PrivateKey.generate()  # one key per object: the AES key is never reused
    e = eph.public_key().public_bytes_raw()
    return MAGIC2 + e + nonce + _kdf(eph.exchange(X25519PublicKey.from_public_bytes(pub)), e, pub).encrypt(
        nonce, data, name.encode())


def _privkey() -> X25519PrivateKey:
    path = os.environ.get("BACKUP_PRIVKEY_FILE", "")
    if not path:
        sys.exit("backup: this backup is sealed to a public key; set BACKUP_PRIVKEY_FILE (offline private key)")
    if os.stat(path).st_mode & 0o077:
        sys.exit("backup: BACKUP_PRIVKEY_FILE must be readable by its owner only (chmod 600)")
    return X25519PrivateKey.from_private_bytes(_b64key(Path(path).read_text(), "BACKUP_PRIVKEY_FILE"))


def unseal(name: str, blob: bytes) -> bytes:
    if blob.startswith(MAGIC2):
        n = len(MAGIC2)
        e, nonce, ct = blob[n:n + 32], blob[n + 32:n + 44], blob[n + 44:]
        k = _privkey()
        aes = _kdf(k.exchange(X25519PublicKey.from_public_bytes(e)), e, k.public_key().public_bytes_raw())
        return aes.decrypt(nonce, ct, name.encode())
    if not blob.startswith(MAGIC):
        raise ValueError("not a UDCP backup")
    return aead().decrypt(blob[len(MAGIC):len(MAGIC) + 12], blob[len(MAGIC) + 12:], name.encode())


def keygen(path: str) -> int:
    """New backup key pair. The private key file is created 0600 and never overwritten; keep it offline only."""
    k = X25519PrivateKey.generate()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(base64.b64encode(k.private_bytes_raw()).decode() + "\n")
    print(f"BACKUP_PUBKEY={base64.b64encode(k.public_key().public_bytes_raw()).decode()}")
    return 0


def _run(args: list[str], stdin: bytes | None = None) -> bytes:
    r = subprocess.run(args, input=stdin, capture_output=True, cwd=ROOT)
    if r.returncode:
        raise RuntimeError(f"postgres: {r.stderr.decode(errors='replace')[-400:]}")
    return r.stdout


def pg(cmd: str, stdin: bytes | None = None, service: str = "postgres") -> bytes:
    """Run a shell line in a stack container (postgres: as the admin user, its env holds the credentials)."""
    return _run([*COMPOSE, "exec", "-T", service, "sh", "-c", cmd], stdin)


# Keep at or above backup.yml's pg_dump: pg_restore only promises to read dumps up to its own version, and the local server
# may be older. A newer client restores into an older server (checked: 18 into 17).
RESTORE_IMAGE = "postgres:18"
# Neon's platform role cloud_admin owns default privileges that grant to neon_superuser; neither role exists elsewhere.
NEON_ONLY = re.compile(r"\d+; \d+ \d+ DEFAULT ACL \S+ DEFAULT PRIVILEGES FOR [A-Z ]+ cloud_admin")


def restorable(toc: str) -> str:
    """`pg_restore -l` output without Neon's own default-privilege entries; every other line stays as it is."""
    return "".join(line for line in toc.splitlines(keepends=True) if not NEON_ONLY.fullmatch(line.rstrip()))


def restore(dump: bytes) -> None:
    """The dump into SCRATCH on the compose Postgres, with RESTORE_IMAGE's client in that container's network (its
    loopback is trusted). Everything goes through stdin and a tmpfs, so no plaintext dump is written to disk."""
    toc = _run(["docker", "run", "--rm", "-i", RESTORE_IMAGE, "pg_restore", "-l"], dump).decode()
    keep = restorable(toc)
    print(f"restore-check: left out {len(toc.splitlines()) - len(keep.splitlines())} Neon-only default privilege entries")
    container, user = _run([*COMPOSE, "ps", "-q", "postgres"]).decode().strip(), pg('printf %s "$POSTGRES_USER"').decode()
    lst = keep.encode()
    _run(["docker", "run", "--rm", "-i", "--network", f"container:{container}", "--tmpfs", "/tmp", RESTORE_IMAGE, "sh", "-c",
          f"head -c {len(lst)} > /tmp/toc && exec pg_restore -h 127.0.0.1 -U {shlex.quote(user)} -d {SCRATCH} "
          "--exit-on-error -L /tmp/toc"], lst + dump)


def sql(db: str, query: str) -> bytes:
    """One query, unaligned output. The platform DB is PG_DUMP_DSN when set (runner's psql), else the compose Postgres."""
    if DSN and db == DBS[0]:
        r = subprocess.run(["psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-d", DSN, "-c", query], capture_output=True)
        if r.returncode:
            raise RuntimeError(f"psql: {r.stderr.decode(errors='replace')[-400:]}")
        return r.stdout
    return pg(f'psql -X -q -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d {db} -c {shlex.quote(query)}')


# RLS tables the current role would dump as empty: it has no BYPASSRLS and no permissive SELECT/ALL policy (database
# review H1; roles.psql + migration 0035 add backup_read where Neon refuses BYPASSRLS). Empty result = complete dump.
RLS_GAPS = ("select coalesce(string_agg(n.nspname || '.' || c.relname, ' ' order by 1), '') from pg_class c "
            "join pg_namespace n on n.oid = c.relnamespace where c.relkind in ('r', 'p') and c.relrowsecurity "
            "and not exists (select from pg_roles where rolname = current_user and (rolsuper or rolbypassrls)) "
            "and not exists (select from pg_policy p where p.polrelid = c.oid and p.polpermissive "
            "and p.polcmd in ('r', '*') and (0 = any(p.polroles) or exists (select from unnest(p.polroles) r "
            "where pg_has_role(current_user, r, 'MEMBER'))))")


def rls_guard(db: str, what: str) -> None:
    """Stop loudly instead of writing a dump (or comparing counts) that silently misses rows hidden by RLS."""
    if gaps := sql(db, RLS_GAPS).decode().strip():
        sys.exit(f"{what}: FAILED this role would read RLS tables as empty (no BYPASSRLS, no SELECT policy): {gaps}")


def dump(db: str) -> bytes:
    rls_guard(db, "backup")
    if not DSN:
        return pg(f'pg_dump -Fc -U "$POSTGRES_USER" -d {shlex.quote(db)}')
    # --enable-row-security: without BYPASSRLS (Neon fallback, migration 0035) pg_dump would refuse RLS tables; with
    # BYPASSRLS it changes nothing. Neon says: always pg_dump over the direct (non-pooled) connection.
    r = subprocess.run(["pg_dump", "-Fc", "--enable-row-security", "-d", DSN], capture_output=True)
    if r.returncode:
        raise RuntimeError(f"pg_dump: {r.stderr.decode(errors='replace')[-400:]}")
    return r.stdout


def mark(key: str, kind: str) -> None:
    """Record a success for alerting: platform.ops_mark (the operator console) and Valkey (Grafana). Never fails the run."""
    try:
        sql(DBS[0], f"select platform.ops_mark('{kind}')")
    except (RuntimeError, OSError) as e:
        print(f"backup: WARNING could not record {kind} in the database ({type(e).__name__}; is migration 0041 applied?)")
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


def backup() -> int:
    stamp, failed = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"), 0
    if not targets():
        return int(no_target("backup"))  # no last_ok mark, so the backup alert fires
    measure_r2()
    for db in DBS:
        # shortcut: the dump is held in memory; stream it (multipart upload) once a dump nears the server's RAM
        name = f"pg/{db}/{stamp}.dump.enc"
        blob = seal(name, dump(db))
        for t in targets():
            failed += not store(t, name, blob, f"pg/{db}/", make_bucket=True)
    # The KEK is never in a backup: production keeps it as a Render secret file plus an offline copy.
    failed += objects()
    measure_r2()
    if not failed:
        mark("udcp:backup:last_ok", "backup")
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
    rls_guard(db, "restore-check")  # the live counts below are read as this role too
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
        restore(dump)
        got = {}
        for d in (SCRATCH, db):  # db is the live one: PG_DUMP_DSN when set, the scratch copy is always local
            v = sql(d, "select version_num from platform.alembic_version").decode().strip()
            rows = sql(d, count).decode().strip()
            got[d] = (v, dict(p.split("=") for p in rows.split()))
        opened = _open_one()
    finally:
        pg(f'dropdb -U "$POSTGRES_USER" --if-exists {SCRATCH}')
    files_ok = objects_check()
    (rv, rt), (lv, lt) = got[SCRATCH], got[db]
    missing = sorted(set(lt) - set(rt))
    print(f"restore-check: {name}: migration {rv} (live {lv}), {len(rt)} tables, "
          f"{sum(int(n) for n in rt.values()):,} rows (live {sum(int(n) for n in lt.values()):,})")
    restored, live = sum(int(n) for n in rt.values()), sum(int(n) for n in lt.values())
    short = live > 0 and restored < live // 2  # the live DB moves on after the dump; half is a truncation, not drift
    if rv != lv or missing or short or not opened or not files_ok:
        print(f"restore-check: FAILED {'migration differs ' if rv != lv else ''}{'missing ' + ' '.join(missing) + ' ' if missing else ''}"
              f"{'too few rows ' if short else ''}{'' if opened else 'a restored secret could not be opened '}{'' if files_ok else 'a dataset file could not be opened'}")
        return 1
    print("restore-check: PASS")
    mark("udcp:backup:restore_ok", "restore_check")
    return 0


def usage_check() -> int:
    """Free-plan counters this month (the alert that replaces Grafana: a failed scheduled job mails the repo owner)."""
    from udcp import freetier
    from udcp.platform_admin import NEON_CAPS
    size = freetier._db("select pg_database_size(current_database()) as v").v
    bad = []
    for name, (used, cap) in (freetier.usage() | {"neon_storage_bytes": (size, NEON_CAPS["neon_storage_bytes"])}).items():
        print(f"usage: {name:<18} {used:>15,} / {cap:>15,}  {100 * used / cap:5.1f}%")
        bad += [name] if cap and used >= 0.8 * cap else []
    print(f"usage: {'FAILED at 80% or more: ' + ' '.join(bad) if bad else 'OK'}")
    return 1 if bad else 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "keygen" and len(sys.argv) == 3:
        sys.exit(keygen(sys.argv[2]))
    if cmd not in ("backup", "restore-check", "usage-check"):
        sys.exit(__doc__)
    try:
        sys.exit({"backup": backup, "restore-check": restore_check, "usage-check": usage_check}[cmd]())
    except UdcpError as e:  # a free-plan cap: stop here instead of paying (no last_ok mark, so the backup alert fires)
        print(f"{cmd}: SKIPPED (무료 한도: {e.entry['ko']} {e.detail})")
        sys.exit(2)
    except Exception as e:  # noqa: BLE001 -- the Actions log is public and driver errors carry the database host
        if os.environ.get("GITHUB_ACTIONS") != "true":
            raise
        print(f"{cmd}: FAILED ({type(e).__name__}, line {e.__traceback__.tb_next.tb_lineno if e.__traceback__.tb_next else '?'}). "
              "Run it on your own machine for the details.")
        sys.exit(1)
