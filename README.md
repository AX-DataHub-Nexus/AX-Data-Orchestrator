# Nexus

**English** | [한국어](README.ko.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md)

Nexus (codename UDCP) is an AI-assisted data platform. You connect data sources (HTTP APIs, databases, S3 and more), process them with pipelines, and publish the results as datasets with their own OpenAPI document. An AI data assistant helps you find sources and shape the data. Everything runs inside multi-tenant workspaces: metadata is isolated with Postgres row-level security, data layers with a schema per tenant.

> Status: under active development. Progress is tracked in [docs/architecture/roadmap.md](docs/architecture/roadmap.md) and [docs/context/progress.md](docs/context/progress.md).

## Stack

| Area | Technology |
|---|---|
| Backend (API) | Python 3.12+, FastAPI, SQLAlchemy 2, Alembic, psycopg 3 |
| Database | PostgreSQL 18 with RLS (`FORCE`, `app.tenant_id`), separate DB roles (migrator, app, system) |
| Cache / sessions | Valkey 8 |
| Worker | `udcp.worker` (same codebase): job dispatch, leases, reaper, scheduled refreshes, outbox relay |
| Console | React 19, Vite 8, TypeScript 7, Tailwind CSS 4, Three.js 0.188, React Flow (`@xyflow/react`), Playwright |
| Object storage | S3-compatible: SeaweedFS locally, Cloudflare R2 in production |
| Auth | Google OIDC handled by the API (BFF), sealed session cookies; a local dev login exists in development only |
| AI | Free-tier providers with failover (Groq, Cerebras, OpenRouter, Mistral, Gemini, Cohere, NVIDIA); BYOK workspace keys (Anthropic, OpenAI, Gemini, ...) |
| Secrets | Envelope encryption (tenant DEK, KEK from an env keyring in development, a secret file in production) |
| Observability | OpenTelemetry, Prometheus, Loki, Tempo, Grafana (local); Grafana Cloud via OTLP (production) |
| CI | GitHub Actions, Dependabot |

## Architecture

```mermaid
flowchart LR
  U[Browser] --> C[Console<br/>React + Vite]
  C -- /api --> A[API<br/>FastAPI]
  A --> G[Google OIDC]
  A --> P[(Postgres 18<br/>RLS + schema per tenant)]
  A --> V[(Valkey<br/>sessions, rate limits)]
  A --> AI[AI providers<br/>free:auto / BYOK]
  W[Worker] --> P
  W --> S[(S3: SeaweedFS / R2)]
  W --> SRC[Data sources<br/>HTTP, DB, S3]
  A --> S
  Client[API clients] -- token --> A
```

Sources are ingested by the worker into immutable RAW objects in S3, then into versioned datasets. Datasets are served to API clients with workspace API tokens and a per-dataset OpenAPI document. The design is in [docs/architecture/01-system-architecture.md](docs/architecture/01-system-architecture.md).

## Directory structure

```text
.
├── apps/
│   ├── api-server/          # FastAPI API and worker (package `udcp`), tests, Dockerfile
│   └── control-center/      # Console (React + Vite), Playwright E2E in e2e/
├── database/migrations/     # Alembic migrations
├── packages/
│   ├── shared/errors/       # shared error codes
│   ├── state-machine/       # state machine definitions (definitions.json)
│   └── types/               # OpenAPI document and generated TypeScript types (make types)
├── infrastructure/
│   ├── docker/              # local compose file (the API image is apps/api-server/Dockerfile)
│   ├── postgres/            # init scripts (DB roles)
│   └── monitoring/          # OTel, Prometheus, Tempo, Grafana config
├── scripts/                 # env bootstrap, verify, backup, AI eval, test cleanup
├── docs/                    # design docs, ADRs, operations, security (see docs/README.md)
├── AGENTS.md                # rules for coding agents and contributors
└── Makefile                 # all dev commands (`##` comments describe each)
```

## Quick start (local development)

Prerequisites: Docker (with Compose), Python 3.12+ and [uv](https://docs.astral.sh/uv/), Node.js 22+ (CI uses Node 26).

```sh
make env        # generate the local .env and S3 credentials (once; never commit .env or .local/)
make up         # core services: postgres, valkey, s3 (plus mailpit); make up-obs adds observability
make migrate    # apply DB migrations
make verify     # real connectivity and privilege checks; all must PASS
```

Then run these three in separate terminals:

```sh
make api        # API on http://127.0.0.1:8000 (Swagger UI: /api/v1/docs, outside production)
make worker     # background worker
cd apps/control-center && npm install && npm run dev   # console on http://127.0.0.1:5173 (or: make ui)
```

The console dev server proxies `/api` to the API on port 8000.

Local ports (defaults written by `make env`, bound to 127.0.0.1): Postgres 15432, Valkey 16379, S3 18333, Mailpit UI 18025, Grafana 13000, Prometheus 19090.

Other commands:

| Command | What it does |
|---|---|
| `make test` | API tests against the real local Postgres; removes test workspaces afterwards |
| `make e2e` | Console E2E (Playwright); needs `make api`, `make worker` and `npm run dev` running |
| `make fixtures` | Throwaway source DBs for connection tests (MySQL, ClickHouse, MongoDB, SQL Server, Elasticsearch, Oracle) |
| `make ci` | Everything CI checks (ruff, import boundaries, migrate, verify, test, console build and lint) |
| `make types` | Regenerate `packages/types/api.ts` from OpenAPI |
| `make down` | Stop the stack |

> Warning: never run `docker compose down -v` casually. It deletes the data volumes.

### Optional: free AI providers

Set any of `GROQ_API_KEY`, `CEREBRAS_API_KEY`, `OPENROUTER_API_KEY`, `MISTRAL_API_KEY`, `GEMINI_API_KEY`, `COHERE_API_KEY`, `NVIDIA_API_KEY` in `.env` (free-tier keys). The default model becomes `free:auto`: the API tries those providers in that order and moves on when one is rate-limited or down (`apps/api-server/udcp/freechain.py`). `UDCP_AI_FREE_MODEL` overrides it; an OpenAI-compatible router of your own works as `UDCP_AI_FREE_MODEL=openai:<model>` with `UDCP_AI_OPENAI_URL` and `OPENAI_API_KEY`.

Without any of them, AI features report "not configured".

## Configuration

All settings are environment variables. [.env.example](.env.example) lists every name with a comment; `make env` creates `.env` for local use. Never put secret values in code, docs, issues or chat.

## Deployment

Production is moving to a no-card free setup: Cloudflare Pages (console), Render (API), Neon (Postgres) and Cloudflare R2 (storage). The decision record is [docs/adr/ADR-0016-no-card-hosting.md](docs/adr/ADR-0016-no-card-hosting.md) (in progress). Steps are in [docs/operations/deploy.md](docs/operations/deploy.md); the earlier GCP option ([ADR-0015](docs/adr/ADR-0015-free-split-hosting.md)) was dropped and its files deleted. Production must stay within free plans ([ADR-0012](docs/adr/ADR-0012-free-tier-operations.md)). Deployments need explicit approval.

## Security

- Security architecture: [docs/security/security-architecture.md](docs/security/security-architecture.md)
- Secrets never go in code, docs, logs or the browser. They are stored with envelope encryption, and keys are write-only (no reveal).
- To report a vulnerability, do not open a public issue. Use GitHub's private vulnerability reporting on this repository, or contact the maintainers privately.

## Contributing

1. Create a branch from `main` and open a pull request.
2. CI (`.github/workflows/ci.yml`) must pass. Run `make ci` locally first.
3. Reviews are requested automatically through [CODEOWNERS](.github/CODEOWNERS): `api`, `console` and `infra` teams.
4. Follow [AGENTS.md](AGENTS.md): state changes go through the state machine, errors use the common error model, and nothing is marked done until a real test passes.

## License

License: not yet decided.
