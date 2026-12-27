"""Backups (P0, ADR-0012 §4): daily encrypted pg_dump to two S3-compatible stores, and a restore rehearsal.

  backup.py backup          pg_dump each database -> AES-256-GCM -> PUT to every configured target, keep KEEP newest
  backup.py restore-check   newest dump of the platform DB -> empty scratch DB -> compare with live -> drop scratch DB

Targets: this server's S3 (S3_* vars, bucket BACKUP_BUCKET) and an off-server one (BACKUP_S3_ENDPOINT, _BUCKET,
_ACCESS_KEY, _SECRET_KEY, _REGION); a missing second target is reported SKIPPED, not OK. BACKUP_KEY (base64, 32
bytes) never leaves .env; without it the dumps cannot be read, so keep a copy off the server. Success times go to
Valkey (udcp:backup:last_ok, udcp:backup:restore_ok) for the Grafana alert. Postgres is reached through
`docker compose exec` ($COMPOSE), so the dump uses the server's own pg_dump version.
"""
import base64
import hashlib
import os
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
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from udcp.s3probe import sign

MAGIC, KEEP, SCRATCH = b"UDCPBK1\n", 14, "udcp_restore_check"
DBS = [os.environ.get("PG_DATABASE", "udcp"), "keycloak"]
if not all(re.fullmatch(r"[a-z0-9_]+", d) for d in DBS):
    sys.exit("backup: PG_DATABASE must be [a-z0-9_]+")
ROOT = Path(__file__).resolve().parents[1]  # compose paths in $COMPOSE are relative to the repo root
PROD = os.environ.get("APP_ENV") == "production"  # there a missing KEK or offsite copy is a failed backup
COMPOSE = shlex.split(os.environ.get("COMPOSE") or "docker compose -f infrastructure/docker/compose.yaml --env-file .env")


def targets() -> list[dict]:
    e = os.environ
    out = [{"name": "local", "endpoint": e.get("S3_ENDPOINT") or f"http://127.0.0.1:{e.get('S3_PORT', '18333')}",
            "bucket": e.get("BACKUP_BUCKET", "udcp-backups"), "access": e["S3_ACCESS_KEY"], "secret": e["S3_SECRET_KEY"],
            "region": e.get("S3_REGION", "us-east-1")}]
    if e.get("BACKUP_S3_ENDPOINT"):
        if not e["BACKUP_S3_ENDPOINT"].startswith("https://"):
            sys.exit("backup: BACKUP_S3_ENDPOINT must be https:// (signed requests and the dump leave the server)")
        out.append({"name": "offsite", "endpoint": e["BACKUP_S3_ENDPOINT"], "bucket": e["BACKUP_S3_BUCKET"],
                    "access": e["BACKUP_S3_ACCESS_KEY"], "secret": e["BACKUP_S3_SECRET_KEY"],
                    "region": e.get("BACKUP_S3_REGION", "us-east-1")})
    return out


def s3(t: dict, method: str, key: str = "", body: bytes = b"", q: str = "") -> httpx.Response:
    url = f"{t['endpoint'].rstrip('/')}/{t['bucket']}" + (f"/{quote(key, safe='/-_.~')}" if key else "") + q
    h = sign(method, url, t["region"], t["access"], t["secret"], payload_sha256=hashlib.sha256(body).hexdigest())
    return httpx.request(method, url, headers=h, content=body or None, timeout=httpx.Timeout(120, connect=5), trust_env=False)


def keys(t: dict, prefix: str) -> list[str]:
    r = s3(t, "GET", q=f"?list-type=2&prefix={quote(prefix, safe='')}")
    r.raise_for_status()
    return sorted(re.findall(r"<Key>([^<]+)</Key>", r.text))  # names carry a UTC stamp, so sorted = oldest first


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


def backup() -> int:
    stamp, failed = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"), 0
    for db in DBS:
        # shortcut: the dump is held in memory; stream it (multipart upload) once a dump nears the server's RAM
        name = f"pg/{db}/{stamp}.dump.enc"
        blob = seal(name, pg(f'pg_dump -Fc -U "$POSTGRES_USER" -d {shlex.quote(db)}'))
        for t in targets():
            failed += not store(t, name, blob, f"pg/{db}/", make_bucket=True)
    # OpenBao (production KMS) keeps the KEK in its own volume: without it the dumps' secrets cannot be opened.
    # Its storage is sealed by the Shamir keys, which stay with the operators, never in a backup.
    running = subprocess.run([*COMPOSE, "--profile", "prod", "ps", "-q", "openbao"], capture_output=True, cwd=ROOT).stdout.strip()
    if running:
        name = f"bao/{stamp}.tar.enc"
        blob = seal(name, pg("tar -C /openbao -cf - file", service="openbao"))
        for t in targets():
            failed += not store(t, name, blob, "bao/")
    elif PROD:  # e.g. COMPOSE without compose.prod.yaml: without the KEK no stored secret could be opened again
        failed += 1
        print("backup: openbao: FAILED not found (pass COMPOSE with compose.prod.yaml, docs/operations/deploy.md §6)")
    else:
        print("backup: openbao: SKIPPED (not running here; development keeps the KEK in .env)")
    if len(targets()) < 2:
        failed += PROD
        print(f"backup: offsite: {'FAILED' if PROD else 'SKIPPED'} (BACKUP_S3_ENDPOINT not set) — one copy only")
    if not failed:
        mark("udcp:backup:last_ok")
    return 1 if failed else 0


def _open_one() -> bool:
    """Unseal one restored connection secret: proves the dump and the KEK (keyring or Transit) still fit together."""
    from udcp import vault
    from udcp.config import APP_ENV
    row = pg(f'psql -X -At -F "|" -U "$POSTGRES_USER" -d {SCRATCH} -c "select tenant_id, connection_id, version, kek_id, '
             f"encode(wrapped_dek, 'hex'), encode(ciphertext, 'hex') from platform.secret_versions "
             f"where status = 'current' and environment = '{APP_ENV}' order by created_at desc limit 1\"").decode().strip()
    if not row:
        print("restore-check: secret: SKIPPED (no stored secret to open)")
        return True
    t, c, v, k, w, ct = row.split("|")
    if PROD and not os.environ.get("UDCP_TRANSIT_ADDR"):  # OpenBao is reachable only inside the stack network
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
    (rv, rt), (lv, lt) = got[SCRATCH], got[db]
    missing = sorted(set(lt) - set(rt))
    print(f"restore-check: {name}: migration {rv} (live {lv}), {len(rt)} tables, "
          f"{sum(int(n) for n in rt.values()):,} rows (live {sum(int(n) for n in lt.values()):,})")
    restored, live = sum(int(n) for n in rt.values()), sum(int(n) for n in lt.values())
    short = live > 0 and restored < live // 2  # the live DB moves on after the dump; half is a truncation, not drift
    if rv != lv or missing or short or not opened:
        print(f"restore-check: FAILED {'migration differs ' if rv != lv else ''}{'missing ' + ' '.join(missing) + ' ' if missing else ''}"
              f"{'too few rows ' if short else ''}{'' if opened else 'a restored secret could not be opened'}")
        return 1
    print("restore-check: PASS")
    mark("udcp:backup:restore_ok")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd not in ("backup", "restore-check"):
        sys.exit(__doc__)
    sys.exit(backup() if cmd == "backup" else restore_check())
