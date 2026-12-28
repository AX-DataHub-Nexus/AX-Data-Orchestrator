COMPOSE = docker compose -f infrastructure/docker/compose.yaml --env-file .env

.PHONY: e2e env up ai-eval fixtures up-obs down ps logs verify verify-prod db-roles keycloak-sync migrate api worker test types ui test-clean dev-credits rewrap backup restore-check prod-config ci

env:            ## generate local .env + S3 credentials (dev only)
	scripts/bootstrap-env.sh

up:             ## core: postgres, valkey, s3
	$(COMPOSE) --profile core up -d --wait

ai-eval:        ## agent eval (ADR-0013): make ai-eval MODELS="gemini:gemini-3.5-flash-lite openai:gpt-5-mini" [MIN=0.8]
	cd apps/api-server && set -a && . ../../.env && set +a && PYTHONPATH=. uv run python ../../scripts/ai-eval.py $(MODELS) --min $(or $(MIN),0)

fixtures:       ## throwaway source DBs for connection tests (MySQL, ClickHouse, MongoDB, SQL Server, Elasticsearch, Oracle Free) + OpenBao Transit
	$(COMPOSE) --profile fixtures up -d --wait

up-obs:         ## core + observability
	$(COMPOSE) --profile core --profile observability up -d --wait

down:
	$(COMPOSE) --profile core --profile observability --profile fixtures down

ps:
	$(COMPOSE) --profile core --profile observability ps

logs:
	$(COMPOSE) --profile core --profile observability logs -f --tail=100

verify:         ## real connectivity checks against the running stack
	scripts/verify-env.sh

verify-prod:    ## on the production VM: a running container cannot reach GCE metadata, DNS works (review C1); SKIPPED off GCP
	infrastructure/gcp/vm/check-metadata.sh $(or $(CONTAINER),udcp-api-1)

db-roles:       ## apply/refresh the DB role model on an existing DB (idempotent, local admin only)
	set -a && . ./.env && set +a && $(COMPOSE) exec -T -e PG_APP_PASSWORD -e PG_READER_PASSWORD -e PG_MIGRATOR_PASSWORD -e PG_SYSTEM_PASSWORD -e KEYCLOAK_DB_PASSWORD \
	  postgres sh -c 'psql -X -q -v ON_ERROR_STOP=1 -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -f /docker-entrypoint-initdb.d/roles.psql'

keycloak-sync:  ## apply identity policy (Google SSO only) to the running Keycloak realm (idempotent)
	set -a && . ./.env && set +a && python3 scripts/keycloak-sync.py

API = cd apps/api-server && set -a && . ../../.env && set +a && uv run

migrate:        ## apply DB migrations (local stack only; never run against production without approval)
	$(API) alembic upgrade head

api:            ## run the control-plane API on 127.0.0.1:8000
	$(API) uvicorn udcp.main:app --host 127.0.0.1 --port 8000 --reload

worker:         ## background worker as udcp_system: job dispatch, lease reaper, secret expiry sweep
	$(API) python -m udcp.worker

test:           ## api-server tests against the real local Postgres (needs make up + make migrate); cleans up after
	$(API) pytest -q; status=$$?; $(MAKE) --no-print-directory -C $(CURDIR) test-clean; exit $$status

prod-config:    ## validate the standalone production compose; prod-only names get placeholders (no deploy; docs/operations/deploy.md)
	env UDCP_PUBLIC_HOST=ax-cdp-product.203.0.113.7.sslip.io ACME_EMAIL=ops@example.com R2_ENDPOINT=https://example.r2.cloudflarestorage.com \
	  GOOGLE_CLIENT_ID=placeholder GOOGLE_CLIENT_SECRET=placeholder GRAFANA_OTLP_ENDPOINT=https://example.invalid/otlp GRAFANA_OTLP_AUTH=placeholder \
	  docker compose -f infrastructure/docker/compose.prod.yaml --env-file .env --profile freellmapi config --quiet && echo "prod-config: OK"

backup:         ## encrypted pg_dump (platform) to S3, keep 14 (ADR-0012 §4; run daily from cron)
	$(API) env COMPOSE="$(COMPOSE)" PYTHONPATH=. python ../../scripts/backup.py backup

restore-check:  ## restore rehearsal: newest backup -> scratch DB -> compare with live -> drop (monthly)
	$(API) env COMPOSE="$(COMPOSE)" PYTHONPATH=. python ../../scripts/backup.py restore-check

rewrap:         ## KEK rotation: re-wrap every stored key under the current KEK (new key first in the keyring)
	$(API) python -m udcp.rekey

dev-credits:    ## top every workspace up to 10,000 credits (development DB only)
	cd apps/api-server && set -a && . ../../.env && set +a && PYTHONPATH=. uv run python ../../scripts/dev-credits.py

e2e:            ## console E2E (Playwright) against the running stack: make api, make worker, npm run dev; cleans up after
	@# Playwright gets only PG_PORT and PG_READER_PASSWORD from .env, not every secret
	cd apps/control-center && PG_PORT=$$(. ../../.env && echo $$PG_PORT) PG_READER_PASSWORD=$$(. ../../.env && echo $$PG_READER_PASSWORD) npx playwright test; status=$$?; $(MAKE) --no-print-directory -C $(CURDIR) test-clean; exit $$status

test-clean:     ## delete workspaces created by tests (development DB only)
	@set -a && . ./.env && set +a && [ "$$APP_ENV" = development ] || { echo "test-clean: APP_ENV must be development"; exit 1; }
	@$(COMPOSE) exec -T postgres sh -c 'psql -X -q -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"' < scripts/test-clean.sql && echo "test-clean: OK"

ci:             ## everything CI checks, against the running local stack (make up first)
	cd apps/api-server && uv run ruff check udcp tests && uv run lint-imports
	$(MAKE) --no-print-directory migrate verify test
	cd apps/control-center && npm run build && npx oxlint

types:          ## OpenAPI -> packages/types/api.ts (no server needed)
	$(API) python -c "import json; from udcp.main import app; print(json.dumps(app.openapi(), indent=1))" > ../../packages/types/openapi.json
	npx -y openapi-typescript@7.13.0 packages/types/openapi.json -o packages/types/api.ts

ui:             ## Control Center dev server (proxies /api to make api)
	cd apps/control-center && npm run dev

