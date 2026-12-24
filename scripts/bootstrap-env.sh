#!/usr/bin/env bash
# Generate a local .env with random secrets (development only). Never commit .env.
# Usage: scripts/bootstrap-env.sh [--force]
set -euo pipefail
cd "$(dirname "$0")/.."

rand() { openssl rand -base64 "$1" | tr -d '/+=\n' | head -c "$2"; }

if [[ -f .env && "${1:-}" != "--force" ]]; then
  # Existing env: only add keys introduced later (no rotation). --force regenerates and rotates everything.
  added=0
  for k in PG_MIGRATOR_PASSWORD PG_SYSTEM_PASSWORD KEYCLOAK_DB_PASSWORD KEYCLOAK_ADMIN_PASSWORD KEYCLOAK_DEV_TEST_CLIENT_SECRET MYSQL_FIXTURE_PASSWORD MYSQL_FIXTURE_ROOT_PASSWORD CLICKHOUSE_FIXTURE_PASSWORD MONGO_FIXTURE_PASSWORD ES_FIXTURE_PASSWORD OPENBAO_FIXTURE_TOKEN KEYCLOAK_BFF_CLIENT_SECRET KEYCLOAK_DIRECTORY_CLIENT_SECRET DEV_LOGIN_PASSWORD; do
    grep -q "^$k=" .env || { echo "$k=$(rand 32 32)" >> .env; added=$((added+1)); }
  done
  # SQL Server rejects a password without upper, lower, digit and symbol classes: the suffix guarantees them
  grep -q "^MSSQL_FIXTURE_PASSWORD=" .env || { echo "MSSQL_FIXTURE_PASSWORD=$(rand 32 28)aA1-" >> .env; added=$((added+1)); }
  # Oracle: an unquoted password starts with a letter and stays within 30 characters
  grep -q "^ORACLE_FIXTURE_PASSWORD=" .env || { echo "ORACLE_FIXTURE_PASSWORD=Ox$(rand 32 24)" >> .env; added=$((added+1)); }
  echo ".env exists: added $added missing key(s); use --force to rotate every local password"
  exit 0
fi

PG_ADMIN_PASSWORD=$(rand 32 32)
PG_APP_PASSWORD=$(rand 32 32)
PG_READER_PASSWORD=$(rand 32 32)
PG_MIGRATOR_PASSWORD=$(rand 32 32)
PG_SYSTEM_PASSWORD=$(rand 32 32)
KEYCLOAK_DB_PASSWORD=$(rand 32 32)
KEYCLOAK_ADMIN_PASSWORD=$(rand 24 24)
KEYCLOAK_DEV_TEST_CLIENT_SECRET=$(rand 32 32)
KEYCLOAK_BFF_CLIENT_SECRET=$(rand 32 32)
KEYCLOAK_DIRECTORY_CLIENT_SECRET=$(rand 32 32)
DEV_LOGIN_PASSWORD=$(rand 32 32)
VALKEY_PASSWORD=$(rand 32 32)
S3_ACCESS_KEY=udcp$(rand 12 12)
S3_SECRET_KEY=$(rand 48 40)
GRAFANA_ADMIN_PASSWORD=$(rand 24 20)
MYSQL_FIXTURE_PASSWORD=$(rand 32 32)
MYSQL_FIXTURE_ROOT_PASSWORD=$(rand 32 32)
CLICKHOUSE_FIXTURE_PASSWORD=$(rand 32 32)
MONGO_FIXTURE_PASSWORD=$(rand 32 32)
MSSQL_FIXTURE_PASSWORD=$(rand 32 28)aA1-
ES_FIXTURE_PASSWORD=$(rand 32 32)
ORACLE_FIXTURE_PASSWORD=Ox$(rand 32 24)
OPENBAO_FIXTURE_TOKEN=$(rand 32 32)
VAULT_KEK_DEV="dev-k1:$(openssl rand -base64 32)"
BACKUP_KEY="$(openssl rand -base64 32)"

umask 077
cat > .env <<EOF
# Generated $(date -u +%FT%TZ) by scripts/bootstrap-env.sh — LOCAL DEVELOPMENT ONLY
COMPOSE_PROJECT_NAME=udcp
APP_ENV=development

# host ports (host already uses 5432/6379/3306)
PG_PORT=15432
VALKEY_PORT=16379
S3_PORT=18333
OTEL_GRPC_PORT=14317
OTEL_HTTP_PORT=14318
# Ops metrics push for Grafana alerts (udcp/metrics.py); empty = off. Alert mail goes to UDCP_ALERT_EMAIL (dev: Mailpit).
UDCP_OTLP_URL=http://127.0.0.1:14318
UDCP_ALERT_EMAIL=ops@example.com
PROMETHEUS_PORT=19090
LOKI_PORT=13100
GRAFANA_PORT=13000

PG_ADMIN_USER=udcp_admin
PG_ADMIN_PASSWORD=${PG_ADMIN_PASSWORD}
PG_DATABASE=udcp
PG_APP_PASSWORD=${PG_APP_PASSWORD}
PG_READER_PASSWORD=${PG_READER_PASSWORD}
PG_MIGRATOR_PASSWORD=${PG_MIGRATOR_PASSWORD}
PG_SYSTEM_PASSWORD=${PG_SYSTEM_PASSWORD}

VALKEY_PASSWORD=${VALKEY_PASSWORD}

S3_ACCESS_KEY=${S3_ACCESS_KEY}
S3_SECRET_KEY=${S3_SECRET_KEY}
S3_BUCKET_RAW=udcp-raw
# Backups (make backup): encryption key, keep a copy off the server. Second store: BACKUP_S3_ENDPOINT/_BUCKET/_ACCESS_KEY/_SECRET_KEY.
BACKUP_KEY=${BACKUP_KEY}

GRAFANA_ADMIN_PASSWORD=${GRAFANA_ADMIN_PASSWORD}

# MySQL used only as a source for connection tests (make fixtures). Throwaway data.
MYSQL_FIXTURE_PORT=13306
MYSQL_FIXTURE_PASSWORD=${MYSQL_FIXTURE_PASSWORD}
MYSQL_FIXTURE_ROOT_PASSWORD=${MYSQL_FIXTURE_ROOT_PASSWORD}
CLICKHOUSE_FIXTURE_PORT=18123
CLICKHOUSE_FIXTURE_PASSWORD=${CLICKHOUSE_FIXTURE_PASSWORD}
MONGO_FIXTURE_PORT=27018
MONGO_FIXTURE_PASSWORD=${MONGO_FIXTURE_PASSWORD}
MSSQL_FIXTURE_PORT=14333
MSSQL_FIXTURE_PASSWORD=${MSSQL_FIXTURE_PASSWORD}
ES_FIXTURE_PORT=19200
ES_FIXTURE_PASSWORD=${ES_FIXTURE_PASSWORD}
ORACLE_FIXTURE_PORT=11521
ORACLE_FIXTURE_PASSWORD=${ORACLE_FIXTURE_PASSWORD}
OPENBAO_FIXTURE_PORT=18200
OPENBAO_FIXTURE_TOKEN=${OPENBAO_FIXTURE_TOKEN}

# Identity (Keycloak realm "udcp"). Dev test client is for automated tests only and never exists in production realms.
KEYCLOAK_PORT=18080
MAILPIT_PORT=18025
MAILPIT_SMTP_PORT=11025
KEYCLOAK_DB_PASSWORD=${KEYCLOAK_DB_PASSWORD}
KEYCLOAK_ADMIN_PASSWORD=${KEYCLOAK_ADMIN_PASSWORD}
KEYCLOAK_DEV_TEST_CLIENT_SECRET=${KEYCLOAK_DEV_TEST_CLIENT_SECRET}
KEYCLOAK_BFF_CLIENT_SECRET=${KEYCLOAK_BFF_CLIENT_SECRET}
KEYCLOAK_DIRECTORY_CLIENT_SECRET=${KEYCLOAK_DIRECTORY_CLIENT_SECRET}
DEV_LOGIN_PASSWORD=${DEV_LOGIN_PASSWORD}
# Google OAuth client (Web application) — fill in yourself, never paste into chat. Then: make keycloak-sync
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=

# Secrets Vault KEK keyring for this environment (first = current). Production: KMS/OpenBao, never .env.
UDCP_VAULT_KEYS_DEVELOPMENT=${VAULT_KEK_DEV}
EOF

mkdir -p .local/seaweedfs
cat > .local/seaweedfs/s3.json <<EOF
{"identities":[{"name":"udcp","credentials":[{"accessKey":"${S3_ACCESS_KEY}","secretKey":"${S3_SECRET_KEY}"}],
  "actions":["Admin","Read","Write","List","Tagging"]}]}
EOF
# Readable by the non-root seaweedfs container user; the directory itself stays owner-only (umask 077).
chmod 644 .local/seaweedfs/s3.json
echo "wrote .env and .local/seaweedfs/s3.json"
