#!/usr/bin/env bash
# prodsim: emulate the Render free + Neon + Cloudflare Pages production locally and measure it (scripts/prodsim/README.md).
#   scripts/prodsim/run.sh smoke|full     runtime, Neon, Pages proxy and backup checks on a throwaway stack
#   scripts/prodsim/run.sh suite          make fixtures, make test, make test-clean, make e2e (dev stack)
# Everything it starts is named zz-prodsim-* and removed on exit. It never reads .env or .local/ (suite: the Makefile does).
set -uo pipefail
# run a private copy: bash reads a script as it goes, so editing run.sh during a 30-minute run would break it
if [ -z "${PRODSIM_COPY:-}" ]; then c=$(mktemp -t zz-prodsim-run.XXXXXX); cp "$0" "$c"; PRODSIM_COPY="$c" PRODSIM_HERE="$(cd "$(dirname "$0")" && pwd)" exec bash "$c" "$@"; fi
trap 'rm -f "$PRODSIM_COPY"' EXIT
MODE=${1:-smoke}
HERE=$PRODSIM_HERE
ROOT=$(cd "$HERE/../.." && pwd)
WORK=$(mktemp -d -t zz-prodsim.XXXXXX)
chmod 700 "$WORK"
IMG=zz-prodsim-api:latest
P_PG=25432 P_KV=26379 P_S3=28333 P_APP=28900 P_SRC=28990 P_TLS=28443 P_PAGES=28788
NET=zz-prodsim
DB=zz_prodsim
PY="uv run --project $ROOT/apps/api-server --no-sync python"
log() { printf '\n== %s %s\n' "$(date +%H:%M:%S)" "$*"; }
res() { printf 'RESULT %s\n' "$*"; }
pw() { openssl rand -hex 24; }
LOG=${TMPDIR:-/tmp}/zz-prodsim-$MODE.log
exec > >(tee "$LOG") 2>&1  # kept after the run (the work dir is removed)
[ "$MODE" = suite ] || [ "$MODE" = smoke ] || [ "$MODE" = full ] || { echo "usage: $0 smoke|full|suite"; exit 2; }

# ---- full test suite on the dev stack ----------------------------------------------------------------------------
if [ "$MODE" = suite ]; then
  cd "$ROOT"
  COMPOSE="docker compose -f infrastructure/docker/compose.yaml --env-file .env"
  mine=$(comm -13 <($COMPOSE ps --services --status running | sort) <($COMPOSE --profile fixtures config --services | sort) \
         | grep -vxE 'postgres|valkey|s3' || true)  # fixture services not already running: ours to stop afterwards
  pids=()
  stop_suite() {
    for p in "${pids[@]}"; do kill -TERM -- "-$p" 2>/dev/null; done  # each was started with setsid: its whole group
    [ -n "$mine" ] && $COMPOSE --profile fixtures stop $mine >/dev/null 2>&1 && $COMPOSE --profile fixtures rm -f $mine >/dev/null 2>&1
    rm -rf "$WORK" "$PRODSIM_COPY"
  }
  trap stop_suite EXIT
  log "fixtures (starting: ${mine:-none})"; make fixtures >"$WORK/fixtures.log" 2>&1; res "fixtures exit=$?"
  log "make test"; make test 2>&1 | tee "$WORK/test.log" | tail -n 60; res "make test exit=${PIPESTATUS[0]}"
  log "make test-clean"; make test-clean; res "test-clean exit=$?"
  # own API (8001) and Vite (5174) so a dev stack on 8000/5173 is neither stopped nor reused; jobs are run by whichever
  # worker serves the shared dev DB (one is started only if none is running)
  E2E_API=8001 E2E_UI=5174
  for port in $E2E_API $E2E_UI; do ss -ltn | grep -q ":$port " && { res "e2e SKIPPED (port $port in use)"; exit 0; }; done
  pgrep -f "udcp.worker" >/dev/null || { setsid make worker >"$WORK/worker.log" 2>&1 & pids+=($!); }
  (cd apps/api-server && set -a && . ../../.env && set +a && UDCP_EGRESS_ALLOWLIST=127.0.0.1:$PG_PORT exec setsid uv run uvicorn udcp.main:app --host 127.0.0.1 --port $E2E_API) \
    >"$WORK/api.log" 2>&1 & pids+=($!)
  printf '%s\n' "import base from '$ROOT/apps/control-center/vite.config.ts'" \
    "const c = typeof base === 'function' ? base({ mode: 'development', command: 'serve' }) : base" \
    "export default { ...c, root: '$ROOT/apps/control-center', server: { ...c.server, port: $E2E_UI, strictPort: true, proxy: { '/api': 'http://127.0.0.1:$E2E_API' } } }" \
    >"$WORK/vite.config.mjs"
  (cd apps/control-center && exec setsid npx vite --config "$WORK/vite.config.mjs") >"$WORK/ui.log" 2>&1 & pids+=($!)
  for i in $(seq 120); do curl -sf http://127.0.0.1:$E2E_API/api/v1/livez >/dev/null && curl -sf http://127.0.0.1:$E2E_UI/ >/dev/null && break; sleep 1; done
  export E2E_BASE_URL=http://127.0.0.1:$E2E_UI
  log "make e2e"; make e2e 2>&1 | tail -n 60; res "make e2e exit=${PIPESTATUS[0]}"
  exit 0
fi

# ---- throwaway stack ----------------------------------------------------------------------------------------------
CPUS=0.1; [ "$MODE" = smoke ] && CPUS=${SMOKE_CPUS:-0.5}  # smoke checks the tooling; only full measures at Render's 0.1
IDLE_MIN=6; [ "$MODE" = smoke ] && IDLE_MIN=1
cleanup() {
  log cleanup
  [ -n "${SRC_PID:-}" ] && kill "$SRC_PID" 2>/dev/null
  [ -n "${PAGES_PID:-}" ] && kill -TERM -- "-$PAGES_PID" 2>/dev/null  # npx -> wrangler -> workerd: the whole group
  docker rm -f zz-prodsim-api zz-prodsim-boot zz-prodsim-pg zz-prodsim-kv zz-prodsim-s3 zz-prodsim-tls >/dev/null 2>&1
  docker volume ls -q --filter name=zz-prodsim | xargs -r docker volume rm >/dev/null 2>&1
  docker network rm $NET >/dev/null 2>&1
  rm -rf "$WORK" "$PRODSIM_COPY"
  echo "removed: containers zz-prodsim-*, volumes zz-prodsim-*, network $NET, $WORK (throwaway DB $DB went with the container)"
}
trap cleanup EXIT

ADMIN_PW=$(pw) OWNER_PW=$(pw) S3_KEY=$(openssl rand -hex 10) S3_SECRET=$(pw) ORIGIN_SECRET=$(pw)
export PG_APP_PASSWORD=$(pw) PG_READER_PASSWORD=$(pw) PG_MIGRATOR_PASSWORD=$(pw) PG_SYSTEM_PASSWORD=$(pw) PG_BACKUP_PASSWORD=$(pw)
url() { echo "postgresql+psycopg://$1:$2@127.0.0.1:$P_PG/$DB"; }

log "build $IMG from apps/api-server/Dockerfile"
t0=$(date +%s); docker build -q -f "$ROOT/apps/api-server/Dockerfile" -t $IMG "$ROOT" >/dev/null || { res "build FAILED"; exit 1; }
res "build ok in $(( $(date +%s) - t0 ))s, image $(docker image inspect -f '{{.Size}}' $IMG | awk '{printf "%.0f MB", $1/1e6}')"

log "throwaway Postgres 17 / Valkey 25 MB noeviction / SeaweedFS S3 (official upstream images from compose.yaml)"
docker network create $NET >/dev/null
docker run -d --name zz-prodsim-pg --network $NET -p 127.0.0.1:$P_PG:5432 -e POSTGRES_USER=zzadmin -e POSTGRES_PASSWORD="$ADMIN_PW" \
  -e POSTGRES_DB=postgres postgres:17.12 -c shared_preload_libraries=pg_stat_statements -c log_connections=on \
  -c pg_stat_statements.track=all >/dev/null
docker run -d --name zz-prodsim-kv --network $NET -p 127.0.0.1:$P_KV:6379 valkey/valkey:8.1.13 \
  valkey-server --maxmemory 25mb --maxmemory-policy noeviction --save "" --appendonly no >/dev/null
printf '{"identities":[{"name":"prodsim","credentials":[{"accessKey":"%s","secretKey":"%s"}],"actions":["Admin","Read","Write","List","Tagging"]}]}' \
  "$S3_KEY" "$S3_SECRET" >"$WORK/s3.json"; chmod 644 "$WORK/s3.json"
docker run -d --name zz-prodsim-s3 --network $NET -p 127.0.0.1:$P_S3:8333 -v "$WORK/s3.json:/etc/seaweedfs/s3.json:ro" \
  chrislusf/seaweedfs:4.58 server -dir=/data -s3 -s3.port=8333 -s3.config=/etc/seaweedfs/s3.json -master.volumeSizeLimitMB=256 >/dev/null
for i in $(seq 60); do docker exec zz-prodsim-pg pg_isready -U zzadmin -q && break; sleep 1; done
sleep 2
for i in $(seq 60); do docker exec zz-prodsim-s3 wget -q -O /dev/null http://127.0.0.1:9333/cluster/status && break; sleep 1; done
sleep 3
echo "s3.bucket.create -name zz-prodsim-raw" | docker exec -i zz-prodsim-s3 weed shell >/dev/null 2>&1
psu() { docker exec -i zz-prodsim-pg psql -X -q -v ON_ERROR_STOP=1 -U zzadmin "$@"; }

log "Neon-like role path: neondb_owner (LOGIN CREATEDB CREATEROLE, not superuser, no BYPASSRLS) runs roles.psql"
psu -d postgres -c "create role neondb_owner login createdb createrole password '$OWNER_PW'" || exit 1
docker exec -e PGPASSWORD="$OWNER_PW" zz-prodsim-pg psql -X -q -h 127.0.0.1 -U neondb_owner -d postgres -c "create database $DB" || exit 1
psu -d $DB -c "create extension pg_stat_statements" # Neon lets neon_superuser members create it; here only a superuser can
roles() {
  docker exec -i -e PGPASSWORD="$OWNER_PW" -e PG_APP_PASSWORD -e PG_READER_PASSWORD -e PG_MIGRATOR_PASSWORD -e PG_SYSTEM_PASSWORD \
    -e PG_BACKUP_PASSWORD zz-prodsim-pg psql -X -q -v ON_ERROR_STOP=1 -h 127.0.0.1 -U neondb_owner -d $DB -f - \
    <"$ROOT/infrastructure/postgres/init/roles.psql" >"$WORK/roles.log" 2>&1
  rc=$?; sed 's/^/  roles.psql: /' "$WORK/roles.log"; res "roles.psql as non-superuser neondb_owner exit=$rc"
}
roles
if [ $rc != 0 ] && grep -q pg_read_all_data "$WORK/roles.log"; then
  # Whether Neon's neondb_owner holds ADMIN on pg_read_all_data is unverified (REAL-CHECKS.md N3). The HINT's path (grant
  # to udcp_backup elsewhere, rerun) fails again: GRANT re-checks ADMIN even when the membership exists. So emulate the
  # other case, neondb_owner WITH ADMIN on pg_read_all_data, and rerun.
  psu -d $DB -c "grant pg_read_all_data to udcp_backup"; roles; res "  ^ rerun after the HINT's operator grant (exit 0 = HINT path works)"
  psu -d $DB -c "grant pg_read_all_data to neondb_owner with admin option, inherit false"
  roles; res "  ^ rerun with neondb_owner holding ADMIN on pg_read_all_data (emulated)"
fi
[ $rc = 0 ] || exit 1
psu -d $DB -At -c "select rolname||' bypassrls='||rolbypassrls||' read_all='||pg_has_role(rolname,'pg_read_all_data','member') from pg_roles where rolname in ('udcp_system','udcp_backup') order by 1" | sed 's/^/RESULT role /'

log "alembic upgrade head as udcp_migrator (separate container, not the measured one)"
t0=$(date +%s)
docker run --rm --network host -e APP_ENV=production -e DATABASE_URL_MIGRATOR="$(url udcp_migrator "$PG_MIGRATOR_PASSWORD")" -e DATABASE_URL_APP="$(url udcp_app "$PG_APP_PASSWORD")" -e DATABASE_URL_SYSTEM="$(url udcp_system "$PG_SYSTEM_PASSWORD")" $IMG alembic upgrade head \
  >"$WORK/migrate.log" 2>&1; rc=$?
tail -n 3 "$WORK/migrate.log" | sed 's/^/  /'
res "alembic upgrade head exit=$rc in $(( $(date +%s) - t0 ))s, head=$(psu -d $DB -At -c 'select version_num from platform.alembic_version')"
[ $rc = 0 ] || exit 1
res "system/backup policies (migration 0035 fallback): $(psu -d $DB -At -c "select count(*) from pg_policies where 'udcp_system' = any(roles) or 'udcp_backup' = any(roles)")"

# ---- secrets: what Render may do with /etc/secrets ----------------------------------------------------------------
echo "prodsim-1:$(openssl rand -base64 32)" >"$WORK/udcp_kek"
openssl rand -base64 48 >"$WORK/udcp_session_secret"
chmod 600 "$WORK/udcp_kek" "$WORK/udcp_session_secret"
mkvol() {  # name mode owner: a volume holding both secret files as root would write them
  docker volume create "zz-prodsim-sec-$1" >/dev/null
  docker run --rm --user 0 --entrypoint sh -v "zz-prodsim-sec-$1:/s" -v "$WORK:/in:ro" $IMG -c \
    "cp /in/udcp_kek /in/udcp_session_secret /s/ && chown $3 /s/* && chmod $2 /s/* && chmod 755 /s"
}
cat >"$WORK/app.env" <<EOF
APP_ENV=production
UDCP_INPROCESS_WORKER=1
UDCP_WORKER_SLOTS=1
WEB_CONCURRENCY=1
UDCP_SWEEP_EVERY=3600
UDCP_DB_NULLPOOL=1
UDCP_MAX_RAW_MB=10
UDCP_XLSX_MAX_ROWS=15000
UDCP_JSONL_CACHE_MB=16
DATABASE_URL_APP=$(url udcp_app "$PG_APP_PASSWORD")
DATABASE_URL_SYSTEM=$(url udcp_system "$PG_SYSTEM_PASSWORD")
VALKEY_HOST=127.0.0.1
VALKEY_PORT=$P_KV
UDCP_SECRET_SOURCE=render
UDCP_KEK_FILE=/etc/secrets/udcp_kek
UDCP_SESSION_SECRET_FILE=/etc/secrets/udcp_session_secret
UDCP_ORIGIN_SECRET=$ORIGIN_SECRET
CONSOLE_URL=https://prodsim.invalid
GOOGLE_CLIENT_ID=prodsim-not-a-real-client
GOOGLE_CLIENT_SECRET=prodsim-not-a-real-secret
S3_ENDPOINT=http://127.0.0.1:$P_S3
S3_REGION=us-east-1
S3_BUCKET_RAW=zz-prodsim-raw
S3_ACCESS_KEY=$S3_KEY
S3_SECRET_KEY=$S3_SECRET
MAIL_TRANSPORT=brevo
MAIL_FROM=Nexus <no-reply@prodsim.invalid>
UDCP_FREE_TIER_GUARD=on
UDCP_FREE_EGRESS_SOFT_MB=3000
UDCP_FREE_EGRESS_MB=3500
UDCP_FREE_EGRESS_RESERVE_MB=4000
UDCP_SIGNUP=invite
UDCP_SIGNUP_ALLOW=prodsim@example.com
UDCP_BILLING=off
UDCP_EGRESS_ALLOWLIST=127.0.0.1:$P_SRC
EOF
chmod 600 "$WORK/app.env"
# UDCP_EGRESS_ALLOWLIST is harness-only: lets the in-process worker read the local 10 MiB source on 127.0.0.1.

run_api() {  # name volume -> container on the host network, Render free limits
  docker run -d --name "$1" --network host --memory=512m --memory-swap=512m --cpus=$CPUS --env-file "$WORK/app.env" \
    -e PORT=$P_APP -v "$2:/etc/secrets:ro" $IMG >/dev/null
}
boot() {  # name -> seconds until livez answers, or "exited <code>: <last log line>"
  local t0=$(date +%s.%N)
  for i in $(seq 900); do
    curl -sf -o /dev/null "http://127.0.0.1:$P_APP/api/v1/livez" && { echo "$(echo "$(date +%s.%N) - $t0" | bc | xargs printf '%.1f')s"; return 0; }
    [ "$(docker inspect -f '{{.State.Running}}' "$1")" = false ] && {
      echo "exited $(docker inspect -f '{{.State.ExitCode}}' "$1"): $(docker logs "$1" 2>&1 | grep -E 'Error|error|refuse|must' | tail -n 1 | cut -c1-200)"; return 1; }
    sleep 0.5
  done
  echo "no livez after 450s"; return 1
}

log "boot with secret files 0444 root:root, 0400 root:root, 0440 root:1000 (Render's actual mode/owner is unverified)"
for v in "0444 0:0" "0400 0:0" "0440 0:1000"; do
  set -- $v; name=${1}_${2/:/-}
  mkvol "$name" "$1" "$2"
  run_api zz-prodsim-boot "zz-prodsim-sec-$name"
  res "boot secrets $1 owner $2: $(boot zz-prodsim-boot)"
  docker rm -f zz-prodsim-boot >/dev/null
done

# ---- measured runtime ---------------------------------------------------------------------------------------------
log "measured container: --memory=512m --memory-swap=512m --cpus=$CPUS, secrets 0440 root:1000"
run_api zz-prodsim-api zz-prodsim-sec-0440_0-1000
res "boot (cold, $CPUS CPU): $(boot zz-prodsim-api)"
CID=$(docker inspect -f '{{.Id}}' zz-prodsim-api)
export PID=$(docker inspect -f '{{.State.Pid}}' zz-prodsim-api) CGROUP=/sys/fs/cgroup/system.slice/docker-$CID.scope
export BASE=http://127.0.0.1:$P_APP ORIGIN=$ORIGIN_SECRET STATE=$WORK/state.json SRC=http://127.0.0.1:$P_SRC
sleep 20
res "idle memory after boot: $($PY "$HERE/load.py" mem)"

$PY "$HERE/load.py" serve $P_SRC >"$WORK/src.log" 2>&1 & SRC_PID=$!
docker run --rm --network host --env-file "$WORK/app.env" -v zz-prodsim-sec-0440_0-1000:/etc/secrets:ro \
  -v "$HERE/seed.py:/srv/seed.py:ro" -e PYTHONPATH=/srv/apps/api-server $IMG python /srv/seed.py >"$WORK/sid" 2>"$WORK/seed.err" || { cat "$WORK/seed.err"; exit 1; }
export SID=$(tail -n 1 "$WORK/sid")
sleep 2; cat "$WORK/src.log"

log "origin lock and body limit, direct to the container"
res "no X-Origin-Auth -> $(curl -s -o /dev/null -w '%{http_code}' $BASE/api/v1/datasets) (want 404), livez -> $(curl -s -o /dev/null -w '%{http_code}' $BASE/api/v1/livez) (want 200), docs -> $(curl -s -o /dev/null -w '%{http_code}' -H "X-Origin-Auth: $ORIGIN" $BASE/api/v1/docs) (want 404)"

log "setup: workspace, REST connection, 15000-row dataset"
$PY "$HERE/load.py" setup | tee -a "$WORK/results.jsonl" || exit 1
$PY "$HERE/load.py" bigbody | tee -a "$WORK/results.jsonl"
log "(a) concurrent CSV/XLSX export at the 15000-row cap"; $PY "$HERE/load.py" exports | tee -a "$WORK/results.jsonl"
log "(b) ingest of a source just under 10 MiB"; $PY "$HERE/load.py" ingest | tee -a "$WORK/results.jsonl"
log "(b2) upload: ~9.5 MiB CSV in parts, the same zipped, a zip bomb"; $PY "$HERE/load.py" upload | tee -a "$WORK/results.jsonl"
$PY "$HERE/load.py" rows | tee -a "$WORK/results.jsonl"
res "JSONL disk cache: /tmp fs=$(docker exec zz-prodsim-api stat -f -c %T /tmp) size=$(docker exec zz-prodsim-api sh -c 'du -sm /tmp/udcp-jsonl-* 2>/dev/null | cut -f1' | tr '\n' ' ')MiB cgroup anon/file/shmem MiB=$(awk '$1=="anon"||$1=="file"||$1=="shmem"{printf "%s=%.0f ", $1, $2/1048576}' "$CGROUP/memory.stat") mem=$($PY "$HERE/load.py" mem)"
log "(c) 50 polling clients"; POLL_SECONDS=60 $PY "$HERE/load.py" poll | tee -a "$WORK/results.jsonl"
log "(d) slowloris: 150 slow-body connections"; $PY "$HERE/load.py" slowloris | tee -a "$WORK/results.jsonl"
res "after load: OOMKilled=$(docker inspect -f '{{.State.OOMKilled}}' zz-prodsim-api) restarts=$(docker inspect -f '{{.RestartCount}}' zz-prodsim-api) running=$(docker inspect -f '{{.State.Running}}' zz-prodsim-api) mem=$($PY "$HERE/load.py" mem)"
res "memory.events: $(tr '\n' ' ' <"$CGROUP/memory.events" 2>/dev/null)"

log "graceful shutdown with a running ingest, then recovery after restart"
JOB=$($PY "$HERE/load.py" refresh)
jobstate() { psu -d $DB -At -c "select state||' attempt='||attempt from platform.jobs where id = '$JOB'"; }
for i in $(seq 240); do s=$(jobstate); [[ $s == RUNNING* ]] && break; sleep 0.5; done
res "job before stop: $s"
sleep 0.5
t0=$(date +%s.%N); docker stop -t 30 zz-prodsim-api >/dev/null; t1=$(date +%s.%N)
res "docker stop -t 30 (Render grace emulated): $(echo "$t1 - $t0" | bc | xargs printf '%.1f')s, exit=$(docker inspect -f '{{.State.ExitCode}}' zz-prodsim-api) (137 = killed at the grace limit), job after stop: $(jobstate)"
docker logs zz-prodsim-api 2>&1 | grep -E "Shutting down|Waiting for|Finished server|shutdown|Killed|lease" | tail -n 6 | sed 's/^/  /'
docker start zz-prodsim-api >/dev/null
res "boot after restart: $(boot zz-prodsim-api)"
export PID=$(docker inspect -f '{{.State.Pid}}' zz-prodsim-api)
t0=$(date +%s)
for i in $(seq 200); do s=$(jobstate); [[ $s == COMPLETED* || $s == FAILED* || $s == CANCELLED* ]] && break; sleep 3; done
res "job recovery: $s after $(( $(date +%s) - t0 ))s from restart"

log "hard kill (Render's SIGKILL after its grace) during an upload ingest, then lease recovery"
UP=$($PY "$HERE/load.py" queue_upload)
JOB=$(psu -d $DB -At -c "select id from platform.jobs where dataset_id = '$UP' order by created_at desc limit 1")
for i in $(seq 240); do s=$(jobstate); [[ $s == RUNNING* ]] && break; sleep 0.5; done
res "upload job before kill: $s"
docker kill -s KILL zz-prodsim-api >/dev/null; res "after SIGKILL: $(jobstate)"
docker start zz-prodsim-api >/dev/null
res "boot after kill: $(boot zz-prodsim-api)"
export PID=$(docker inspect -f '{{.State.Pid}}' zz-prodsim-api)
t0=$(date +%s)
for i in $(seq 200); do s=$(jobstate); [[ $s == COMPLETED* || $s == FAILED* || $s == CANCELLED* ]] && break; sleep 3; done
res "job recovery after SIGKILL: $s after $(( $(date +%s) - t0 ))s from restart (lease 60 s)"

log "Neon: idle DB activity for $IDLE_MIN min (statements by app/system roles, new connections), livez every 60 s"
sleep 15
psu -d $DB -At -c "select pg_stat_statements_reset()" >/dev/null
since=$(date -u +%Y-%m-%dT%H:%M:%SZ)
for m in $(seq "$IDLE_MIN"); do curl -s -o /dev/null "$BASE/api/v1/livez"; sleep 60; done
psu -d $DB -At -F ' | ' -c "select r.rolname, s.calls, left(regexp_replace(s.query, '\s+', ' ', 'g'), 90) from pg_stat_statements s
  join pg_roles r on r.oid = s.userid where r.rolname like 'udcp_%' order by s.calls desc limit 8" | sed 's/^/  /'
res "idle ${IDLE_MIN}min: statements=$(psu -d $DB -At -c "select coalesce(sum(calls),0) from pg_stat_statements s join pg_roles r on r.oid=s.userid where r.rolname like 'udcp_%'") new_connections=$(docker logs --since "$since" zz-prodsim-pg 2>&1 | grep -c 'connection authorized: user=udcp_') open_now=$(psu -d $DB -At -c "select string_agg(usename||':'||state, ',') from pg_stat_activity where usename like 'udcp_%'")"
res "pgbouncer: SKIPPED (no Docker Official Image for PgBouncer; pgbouncer/, edoburu/, bitnami/ are third-party, AGENTS.md rule 7)"

# ---- Cloudflare Pages proxy (wrangler pages dev) -----------------------------------------------------------------
log "Pages: wrangler pages dev -> https (Caddy internal CA) -> container"
printf '{\n auto_https disable_redirects\n admin off\n}\nhttps://localhost:%s {\n tls internal\n reverse_proxy 127.0.0.1:%s\n}\n' \
  $P_TLS $P_APP >"$WORK/Caddyfile"; chmod 644 "$WORK/Caddyfile"  # no :80 redirect listener (often taken on a dev host)
docker run -d --name zz-prodsim-tls --network host -v "$WORK/Caddyfile:/etc/caddy/Caddyfile:ro" caddy:2.11.9 >/dev/null
for i in $(seq 30); do docker exec zz-prodsim-tls test -f /data/caddy/pki/authorities/local/root.crt && break; sleep 1; done
sleep 2
docker exec zz-prodsim-tls cat /data/caddy/pki/authorities/local/root.crt >"$WORK/caddy-root.crt"
cat /etc/ssl/certs/ca-certificates.crt "$WORK/caddy-root.crt" >"$WORK/ca.pem"
# harness-only trust: workerd verifies the upstream certificate with SSL_CERT_FILE; the Function source is unchanged
(cd "$ROOT/apps/control-center" && SSL_CERT_FILE="$WORK/ca.pem" NODE_EXTRA_CA_CERTS="$WORK/caddy-root.crt" exec setsid npx -y wrangler@4 pages dev dist \
   --port $P_PAGES --ip 127.0.0.1 --binding RENDER_ORIGIN=https://localhost:$P_TLS --binding ORIGIN_SECRET="$ORIGIN_SECRET" \
   --compatibility-date=2026-12-01 >"$WORK/pages.log" 2>&1) & PAGES_PID=$!
for i in $(seq 120); do curl -sf -o /dev/null "http://127.0.0.1:$P_PAGES/" && break; sleep 1; done
P=http://127.0.0.1:$P_PAGES
C="--path-as-is -s -o /dev/null -w %{http_code}"
CK="Cookie: __Host-udcp_sid=$SID"
TH="X-Tenant-Id: $(python3 -c "import json;print(json.load(open('$STATE'))['tenant'])")"
res "pages /api/v1/datasets with cookie -> $(curl $C -H "$CK" -H "$TH" $P/api/v1/datasets) (want 200 through the proxy)"
kind() { curl --path-as-is -s -D "$WORK/h" -o "$WORK/b" -w '%{http_code}' "$1"; grep -q 'id="root"' "$WORK/b" && printf ' spa' ; grep -qi '^x-trace-id' "$WORK/h" && printf ' api'; grep -q '"status"' "$WORK/b" && printf ' json'; }
for path in "//evil.com/api/v1/livez" "/api//evil.com/api/v1/livez" "/api/v1/..%2f..%2fx" "/api/%2F%2Fevil.com/api/v1/livez" "/api/v1/%2e%2e/%2e%2e/x" "/api\\evil.com" "/%2fapi/v1/livez"; do
  res "pages path $path -> $(kind "$P$path") (spa = index.html, api = reached the container)"
done
res "pages forged X-Origin-Auth/X-Client-IP: datasets with forged auth and no cookie -> $(curl $C -H 'X-Origin-Auth: forged' -H 'X-Client-IP: 1.2.3.4' $P/api/v1/datasets) (want 401: the Function replaced the forged secret, the API saw no session)"
res "pages /api/v1/docs -> $(curl $C $P/api/v1/docs) ; /api/v1/openapi.json -> $(curl $C $P/api/v1/openapi.json) ; /api/v1/redoc -> $(curl $C $P/api/v1/redoc)"
head -c 3000000 /dev/zero | curl -s -o /dev/null -w "RESULT pages chunked 3 MB body -> %{http_code} (Function checks Content-Length only; API BodyLimit should answer 413)\n" \
  -H "Transfer-Encoding: chunked" -H "X-CSRF: 1" -H "$CK" -H "$TH" -H 'Content-Type: application/json' --data-binary @- $P/api/v1/briefs
head -c 3000000 /dev/zero | curl -s -o /dev/null -w "RESULT pages 3 MB body with Content-Length -> %{http_code} (want 413 from the Function)\n" \
  -H "X-CSRF: 1" -H "$CK" -H 'Content-Type: application/json' --data-binary @- $P/api/v1/briefs
res "pages /api/v1/auth/login -> $(curl --path-as-is -s -D - -o /dev/null "$P/api/v1/auth/login?next=/app" | grep -ciE '^(set-cookie|location)') Location/Set-Cookie lines (redirect: manual passes them on)"
curl --path-as-is -s -D - -o /dev/null "$P/api/v1/auth/login?next=/app" | grep -iE '^(HTTP|location|set-cookie)' | sed -E 's/=([^;]{6})[^;]*/=\1…/' | sed 's/^/  /'
res "pages /api response security headers: $(curl --path-as-is -s -D - -o /dev/null -H "$CK" -H "$TH" $P/api/v1/datasets | grep -ciE '^(strict-transport-security|x-content-type-options|x-frame-options|content-security-policy|cache-control: no-store|referrer-policy)')/6"
res "pages SPA fallback /app/w/x/data -> $(curl $C $P/app/w/x/data) $(curl --path-as-is -s $P/app/w/x/data | grep -c '<div id="root"')x root div"
res "pages missing /assets/x.js -> $(curl $C $P/assets/x.js), cache-control: $(curl --path-as-is -s -D - -o /dev/null $P/assets/x.js | grep -i '^cache-control' | tr -d '\r' | cut -c1-80), content-type: $(curl --path-as-is -s -D - -o /dev/null $P/assets/x.js | grep -i '^content-type' | tr -d '\r')"
res "pages / static security headers: $(curl --path-as-is -s -D - -o /dev/null $P/ | grep -ciE '^(strict-transport-security|x-content-type-options|x-frame-options|content-security-policy|permissions-policy|referrer-policy)')/6"
grep -iE "error|✘" "$WORK/pages.log" | head -n 5 | sed 's/^/  pages.log: /'

# ---- backups -------------------------------------------------------------------------------------------------------
log "backup.py backup -> restore-check -> own restore with per-table counts (local S3, not R2)"
BK=(env -u DATABASE_URL PATH="$HERE/bin:$PATH" PG_DATABASE=$DB
    PG_DUMP_DSN="postgresql://udcp_backup:$PG_BACKUP_PASSWORD@127.0.0.1:$P_PG/$DB" PGPASSWORD="$PG_BACKUP_PASSWORD"
    BACKUP_S3_ENDPOINT=http://127.0.0.1:$P_S3 BACKUP_S3_BUCKET=zz-prodsim-backup BACKUP_S3_ACCESS_KEY="$S3_KEY" BACKUP_S3_SECRET_KEY="$S3_SECRET"
    S3_ENDPOINT=http://127.0.0.1:$P_S3 S3_BUCKET_RAW=zz-prodsim-raw S3_ACCESS_KEY="$S3_KEY" S3_SECRET_KEY="$S3_SECRET" S3_REGION=us-east-1
    APP_ENV=development VALKEY_HOST=127.0.0.1 VALKEY_PORT=$P_KV COMPOSE="$HERE/compose-shim.sh" BACKUP_PRIVKEY_FILE="$WORK/backup.key"
    PYTHONPATH="$ROOT/apps/api-server")
PUB=$("${BK[@]}" $PY "$ROOT/scripts/backup.py" keygen "$WORK/backup.key" | sed -n 's/^BACKUP_PUBKEY=//p')
"${BK[@]}" BACKUP_PUBKEY="$PUB" $PY "$ROOT/scripts/backup.py" backup 2>&1 | tail -n 8 | sed 's/^/  /'; res "backup.py backup exit=${PIPESTATUS[0]}"
"${BK[@]}" $PY "$ROOT/scripts/backup.py" restore-check 2>&1 | tail -n 8 | sed 's/^/  /'; res "backup.py restore-check exit=${PIPESTATUS[0]}"
psu -d postgres -c "create database ${DB}_restore"
"${BK[@]}" $PY -c "
import sys; sys.path.insert(0, '$ROOT/scripts'); import backup
t = backup.targets()[0]; name = backup.keys(t, 'pg/$DB/')[-1]
sys.stdout.buffer.write(backup.unseal(name, backup.s3(t, 'GET', name).content))" \
  | docker exec -i zz-prodsim-pg pg_restore -U zzadmin -d ${DB}_restore --exit-on-error; res "pg_restore into ${DB}_restore exit=$?"
COUNT="select n.nspname||'.'||c.relname||'='||(xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %I.%I', n.nspname, c.relname), false, true, '')))[1]::text||'='||c.relrowsecurity
  from pg_class c join pg_namespace n on n.oid = c.relnamespace where c.relkind in ('r','p') and n.nspname not in ('pg_catalog','information_schema') and n.nspname not like 'pg_toast%' order by 1"
psu -d $DB -At -c "$COUNT" >"$WORK/live.txt"; psu -d ${DB}_restore -At -c "$COUNT" >"$WORK/restored.txt"
res "restore compare: tables live=$(wc -l <"$WORK/live.txt") restored=$(wc -l <"$WORK/restored.txt") differing=$(diff "$WORK/live.txt" "$WORK/restored.txt" | grep -c '^[<>]') rls_tables=$(grep -c '=true$' "$WORK/restored.txt") rls_tables_nonzero=$(grep '=true$' "$WORK/restored.txt" | grep -vc '=0=true$') rows_restored=$(awk -F= '{s+=$2} END {print s}' "$WORK/restored.txt")"
diff "$WORK/live.txt" "$WORK/restored.txt" | head -n 10 | sed 's/^/  diff: /'
grep '=true$' "$WORK/restored.txt" | grep -v '=0=true$' | head -n 12 | sed 's/^/  rls: /'

log "summary"
grep -h '^RESULT' "$LOG"
echo "done ($MODE, commit $(git -C "$ROOT" rev-parse --short HEAD)$(git -C "$ROOT" diff --quiet || echo ' + uncommitted changes'))"
