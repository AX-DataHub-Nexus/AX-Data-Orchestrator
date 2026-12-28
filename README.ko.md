# Nexus

[English](README.md) | **한국어** | [日本語](README.ja.md) | [简体中文](README.zh-CN.md)

Nexus(코드명 UDCP)는 AI가 함께 일하는 데이터 플랫폼입니다. HTTP API, 데이터베이스, S3 같은 데이터 소스를 연결하고, 파이프라인으로 가공한 뒤, 결과를 데이터셋마다 OpenAPI 문서가 딸린 API로 내보냅니다. AI 데이터 비서는 소스를 찾고 데이터를 다듬는 일을 돕습니다. 모든 작업은 멀티 테넌트 워크스페이스 안에서 이루어지며, 메타데이터는 Postgres 행 수준 보안(RLS)으로, 데이터 계층은 테넌트별 스키마로 격리합니다.

> 상태: 개발 중입니다. 진행 상황은 [docs/architecture/roadmap.md](docs/architecture/roadmap.md)와 [docs/context/progress.md](docs/context/progress.md)에 기록합니다.

## 기술 스택

| 영역 | 기술 |
|---|---|
| 백엔드(API) | Python 3.12+, FastAPI, SQLAlchemy 2, Alembic, psycopg 3 |
| 데이터베이스 | PostgreSQL 17, RLS(`FORCE`, `app.tenant_id`), DB 롤 분리(migrator, app, system) |
| 캐시·세션 | Valkey 8 |
| 워커 | `udcp.worker`(같은 코드베이스): job 디스패치, lease, reaper, 예약 새로 고침, outbox relay |
| 콘솔 | React 19, Vite 8, TypeScript 7, Tailwind CSS 4, Three.js 0.188, React Flow(`@xyflow/react`), Playwright |
| 오브젝트 스토리지 | S3 호환: 로컬은 SeaweedFS, 운영은 Cloudflare R2 |
| 인증 | API가 직접 처리하는 Google OIDC(BFF), 봉인된 세션 쿠키. 로컬 개발용 로그인은 개발 환경에서만 동작 |
| AI | Gemini, 선택형 자체 호스팅 freellmapi 라우터, 워크스페이스 BYOK 키(Anthropic, OpenAI, Gemini 등) |
| 비밀 관리 | 봉투 암호화(테넌트 DEK, KEK는 키링 또는 OpenBao/Vault Transit) |
| 관측 | OpenTelemetry, Prometheus, Loki, Tempo, Grafana(로컬), OTLP로 Grafana Cloud(운영) |
| CI | GitHub Actions, Dependabot |

## 아키텍처

```mermaid
flowchart LR
  U[브라우저] --> C[콘솔<br/>React + Vite]
  C -- /api --> A[API<br/>FastAPI]
  A --> G[Google OIDC]
  A --> P[(Postgres 17<br/>RLS + 테넌트별 스키마)]
  A --> V[(Valkey<br/>세션, 요청 한도)]
  A --> AI[AI 제공자<br/>Gemini / freellmapi / BYOK]
  W[워커] --> P
  W --> S[(S3: SeaweedFS / R2)]
  W --> SRC[데이터 소스<br/>HTTP, DB, S3]
  A --> S
  Client[API 클라이언트] -- 토큰 --> A
```

워커는 소스 데이터를 S3의 불변 RAW 객체로 적재한 뒤 버전이 있는 데이터셋으로 만듭니다. 데이터셋은 워크스페이스 API 토큰과 데이터셋별 OpenAPI 문서로 API 클라이언트에 제공됩니다. 자세한 설계는 [docs/architecture/01-system-architecture.md](docs/architecture/01-system-architecture.md)에 있습니다.

## 디렉터리 구조

```text
.
├── apps/
│   ├── api-server/          # FastAPI API와 워커(패키지 `udcp`), 테스트, Dockerfile
│   └── control-center/      # 콘솔(React + Vite), e2e/에 Playwright E2E
├── database/migrations/     # Alembic 마이그레이션
├── packages/
│   ├── shared/errors/       # 공통 오류 코드
│   ├── state-machine/       # 상태 머신 정의(definitions.json)
│   └── types/               # OpenAPI 문서와 생성된 TypeScript 타입(make types)
├── infrastructure/
│   ├── docker/              # compose 파일(로컬, 스테이징, 운영)과 Dockerfile
│   ├── postgres/            # 초기화 스크립트(DB 롤), WAL-G
│   ├── monitoring/          # OTel, Prometheus, Tempo, Grafana 설정
│   ├── gcp/                 # GCP VM 부트스트랩, 비밀 유닛, 결제 킬스위치(ADR-0015, 비활성)
│   ├── caddy/               # 리버스 프록시 설정
│   ├── keycloak/            # 예전 Keycloak realm(로그인 경로에서 쓰지 않음)
│   └── openbao/             # OpenBao 설정(KEK용 KMS)
├── scripts/                 # env 생성, 점검, 백업, AI 평가, 테스트 정리
├── prototypes/              # 참고용, 운영 코드 아님
├── docs/                    # 설계 문서, ADR, 운영, 보안(docs/README.ko.md 참고)
├── AGENTS.md                # 코딩 에이전트와 기여자 규칙
└── Makefile                 # 모든 개발 명령(각 명령의 `##` 주석 참고)
```

## 빠른 시작(로컬 개발)

필요한 도구: Docker(Compose 포함), Python 3.12+와 [uv](https://docs.astral.sh/uv/), Node.js 22+(CI는 Node 26).

```sh
make env        # 로컬 .env와 S3 자격 증명 생성(한 번만, .env와 .local/은 커밋 금지)
make up         # 핵심 서비스: postgres, valkey, s3(mailpit, keycloak 포함). 관측까지 띄우려면 make up-obs
make migrate    # DB 마이그레이션 적용
make verify     # 실제 접속·권한 점검, 모두 PASS여야 함
```

그다음 터미널 세 개에서 각각 실행합니다.

```sh
make api        # API: http://127.0.0.1:8000 (Swagger UI: /api/v1/docs, 운영 환경 제외)
make worker     # 백그라운드 워커
cd apps/control-center && npm install && npm run dev   # 콘솔: http://127.0.0.1:5173 (또는 make ui)
```

콘솔 개발 서버는 `/api` 요청을 8000번 포트의 API로 넘깁니다.

로컬 포트(`make env`가 쓰는 기본값, 127.0.0.1에만 바인딩): Postgres 15432, Valkey 16379, S3 18333, Mailpit UI 18025, Grafana 13000, Prometheus 19090.

그 밖의 명령:

| 명령 | 하는 일 |
|---|---|
| `make test` | 실제 로컬 Postgres 대상 API 테스트, 끝나면 테스트 워크스페이스 삭제 |
| `make e2e` | 콘솔 E2E(Playwright). `make api`, `make worker`, `npm run dev`가 떠 있어야 함 |
| `make fixtures` | 연결 테스트용 임시 소스 DB(MySQL, ClickHouse, MongoDB, SQL Server, Elasticsearch, Oracle) |
| `make ci` | CI 검사 전부(ruff, import 경계, migrate, verify, test, 콘솔 빌드·린트) |
| `make types` | OpenAPI에서 `packages/types/api.ts` 다시 생성 |
| `make down` | 스택 중지 |

> 주의: `docker compose down -v`는 데이터 볼륨을 지웁니다. 함부로 실행하지 마세요.

### 선택: 무료 AI 모델 라우터

[freellmapi](https://github.com/tashfeenahmed/freellmapi)(MIT)를 OpenAI 호환 로컬 라우터로 직접 띄울 수 있습니다(예: `http://localhost:3001/v1`). `.env`에 아래 변수를 넣으면 API가 이 라우터를 씁니다.

- `UDCP_AI_FREE_MODEL`
- `UDCP_AI_FREELLMAPI_URL`
- `FREELLMAPI_API_KEY`

이 값들도 `GEMINI_API_KEY`도 없으면 AI 기능은 "설정되지 않음"으로 표시됩니다.

## 설정

모든 설정은 환경 변수입니다. [.env.example](.env.example)에 변수 이름과 설명이 모두 있고, `make env`가 로컬용 `.env`를 만듭니다. 비밀 값은 코드, 문서, 이슈, 채팅 어디에도 적지 마세요.

## 배포

운영 환경은 카드 등록이 필요 없는 무료 구성으로 옮기는 중입니다: Cloudflare Pages(콘솔), Render(API), Neon(Postgres), Cloudflare R2(스토리지). 결정 기록은 [docs/adr/ADR-0016-no-card-hosting.md](docs/adr/ADR-0016-no-card-hosting.md)(작성 중)입니다. 이전의 GCP e2-micro VM 1대 구성([ADR-0015](docs/adr/ADR-0015-free-split-hosting.md), [docs/operations/deploy.md](docs/operations/deploy.md))은 남겨 두었지만 쓰지 않습니다. 운영은 무료 플랜 안에서만 돌아가야 합니다([ADR-0012](docs/adr/ADR-0012-free-tier-operations.md)). 배포는 명시적인 승인이 있어야 합니다.

## 보안

- 보안 아키텍처: [docs/security/security-architecture.md](docs/security/security-architecture.md)
- 비밀은 코드, 문서, 로그, 브라우저에 두지 않습니다. 봉투 암호화로 저장하며, 키는 쓰기만 가능하고 다시 볼 수 없습니다.
- 취약점은 공개 이슈로 올리지 마세요. 이 저장소의 GitHub 비공개 취약점 신고 기능을 쓰거나 관리자에게 비공개로 연락해 주세요.

## 기여

1. `main`에서 브랜치를 만들고 풀 리퀘스트를 엽니다.
2. CI(`.github/workflows/ci.yml`)를 통과해야 합니다. 먼저 로컬에서 `make ci`를 돌려 보세요.
3. 리뷰어는 [CODEOWNERS](.github/CODEOWNERS)에 따라 `api`, `console`, `infra` 팀에 자동으로 요청됩니다.
4. [AGENTS.md](AGENTS.md)를 따릅니다: 상태 변경은 상태 머신으로만, 오류는 공통 오류 모델로, 실제 테스트가 통과하기 전에는 완료로 표시하지 않습니다.

## 라이선스

라이선스: 아직 정하지 않았습니다.
