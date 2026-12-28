#!/usr/bin/env bash
# UNTESTED: not run against real GCP yet (needs the VM, its service account and the two secrets).
# Host-side, once at boot (udcp-secrets.service): fetch from Secret Manager into tmpfs (ADR-0015 §4, review C1):
#   udcp-kek            -> /run/udcp/kek             KEK keyring (kid:base64,...), mounted into api and worker
#   udcp-session-secret -> /run/udcp/session_secret  session sealing secret (>= 32 bytes), mounted into api only
# Files are 0400, uid 10001, written atomically. Containers never reach the metadata server
# (udcp-metadata-block.service); only this host script does.
# Env: GCP_PROJECT (required), APP_UID (default 10001). Paths and secret names are fixed.
# Never add `set -x`: the payloads would land in the journal.
set -euo pipefail
: "${GCP_PROJECT:?set GCP_PROJECT}"
APP_UID=${APP_UID:-10001}
DIR=/run/udcp
MD=http://metadata.google.internal/computeMetadata/v1
CURL=(curl -fsS --max-time 20 --retry 3)

# Payload checks. They exit non-zero with a fixed message and never print the payload.
KEYRING_CHECK='
import base64, sys
raw = sys.stdin.buffer.read().decode().strip()
items = [p.strip() for p in raw.split(",") if p.strip()]
kids = [i.partition(":")[0] for i in items]
def key_ok(b):
    try:
        return len(base64.b64decode(b, validate=True)) == 32
    except ValueError:
        return False
ok = items and len(set(kids)) == len(kids) and all(k and not k.startswith("dev-") and key_ok(b)
                                                   for k, _, b in (i.partition(":") for i in items))
if not ok:
    sys.exit("fetch: udcp-kek is not a kid:base64(32 bytes) keyring with unique kids")
sys.stdout.write(raw)
'
# session.py strips whitespace and needs >= 32 bytes left
SESSION_CHECK='
import sys
raw = sys.stdin.buffer.read().strip()
if len(raw) < 32:
    sys.exit("fetch: udcp-session-secret is shorter than 32 bytes")
sys.stdout.buffer.write(raw)
'

token=$("${CURL[@]}" -H 'Metadata-Flavor: Google' "$MD/instance/service-accounts/default/token" |
  python3 -c 'import json, sys; print(json.load(sys.stdin)["access_token"])')
[ -d "$DIR" ] || install -d -m 0700 -o root -g root "$DIR"

fetch() {  # fetch <secret name> <file under $DIR> <python check>
  local tmp
  tmp=$(mktemp "$DIR/.$2.XXXXXX")
  # The token goes on stdin (curl -H @-), not argv, so it never shows in ps.
  if printf 'Authorization: Bearer %s\n' "$token" |
    "${CURL[@]}" -H @- "https://secretmanager.googleapis.com/v1/projects/$GCP_PROJECT/secrets/$1/versions/latest:access" |
    python3 -c 'import base64, json, sys; sys.stdout.buffer.write(base64.b64decode(json.load(sys.stdin)["payload"]["data"]))' |
    python3 -c "$3" > "$tmp"; then
    chown "$APP_UID:$APP_UID" "$tmp"
    chmod 0400 "$tmp"
    mv -f "$tmp" "$DIR/$2"
    echo "fetch: wrote $DIR/$2 (mode 0400, uid $APP_UID)"
  else
    rm -f "$tmp"
    return 1
  fi
}

fetch udcp-kek kek "$KEYRING_CHECK"
fetch udcp-session-secret session_secret "$SESSION_CHECK"
