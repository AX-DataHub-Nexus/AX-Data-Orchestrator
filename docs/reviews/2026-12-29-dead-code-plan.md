# 데드코드 삭제 계획 (2026-12-29)

읽기 전용 분석이다. 이 문서 말고는 아무것도 바꾸지 않았다. 삭제는 다른 에이전트의 편집이 끝난 뒤에 한다.
분석 시점: 브랜치 `feat/p1-p2-connectors-webhooks-e2e`, `e6be15d` + 커밋 안 된 작업 트리. 편집이 진행 중이므로 삭제 직전에 아래 grep을 다시 돌린다.

도구: knip, depcheck, `tsc --noUnusedLocals`, vulture, deptry, git grep, 라우트/정의 교차 확인 스크립트.
분류: SAFE(참조 없음 또는 결정으로 삭제 확정), DECISION(사용자가 고른다), KEEP(죽어 보이지만 필요하다).

## 0. 합계

| 구분 | 파일 | 줄 | 의존성 |
|---|---|---|---|
| SAFE 파일 삭제 | 17 | 3,760 (woff2 3개 3,137 포함, 텍스트 약 623) | 0 |
| SAFE 부분 편집 | 약 8개 파일 + 문서 | 약 120 (추정) | dev 중복 1 (`httpx`) |
| DECISION 파일 | 67 (+API 라우트 2) | 약 8,500 | 1 (`greenlet`) |

런타임에서 안 쓰는 npm/Python 의존성은 없다. API와 콘솔의 코드 자체에는 데드코드가 거의 없다(죽은 함수는 `Logo` 1개).

## 1. SAFE

### 1.1 OpenBao 잔재 (사용자 삭제 승인)
근거: `udcp/`와 `tests/`에 Transit 코드와 테스트가 없다. 픽스처를 읽는 코드가 없고 compose와 bootstrap만 서로 참조한다. ADR-0015 §4가 삭제를 정했다.

| 대상 | 작업 |
|---|---|
| `infrastructure/openbao/config.hcl` (15줄) | 파일 삭제 |
| `infrastructure/docker/compose.yaml` `openbao-fixture` 서비스(137행부터 `keycloak:` 앞까지) | 블록 삭제 |
| `scripts/bootstrap-env.sh` 12행 `OPENBAO_FIXTURE_TOKEN`, 45행, 100-101행, 117행 주석의 `/OpenBao` | 삭제/수정 |
| `.env.example`의 `OPENBAO_FIXTURE_*`(있으면) | 삭제 |
| `Makefile` `fixtures` 주석의 `+ OpenBao Transit` | 수정 |
| `apps/api-server/udcp/rekey.py:58` 주석의 `Transit` | 수정 |
| `README.md`, `README.ko.md`, `README.ja.md`, `README.zh-CN.md` 21행, 63행 | 수정 |
| `docs/operations/infrastructure.md:36`, `retry-recovery.md:64`, `live-verification.md:65` | 현재 사실로 수정(Transit 어댑터는 없다) |

위험: 낮음. 로컬에 떠 있는 픽스처 컨테이너는 서비스를 지우기 **전에** `make down`으로 내린다(지운 뒤에는 고아 컨테이너가 남는다).

### 1.2 Keycloak 잔재
근거: 로그인은 API가 Google OIDC로 직접 한다. `udcp/`와 `control-center/src`에 `keycloak` 참조가 0건이다. ADR-0015 §3과 P2 표가 아래 파일의 삭제를 명시하고, ADR-0016은 §3을 유지한다.

| 대상 | 작업 |
|---|---|
| `infrastructure/keycloak/` (12개, realm + 테마 + 폰트, 약 855KB) | 삭제 |
| `scripts/keycloak-sync.py` (235줄) | 삭제. `make keycloak-sync`만 참조한다 |
| `compose.yaml` `keycloak` 서비스, postgres의 `KEYCLOAK_DB_PASSWORD` env | 삭제 |
| `Makefile` `.PHONY`의 `keycloak-sync`, 타깃, `db-roles`의 `-e KEYCLOAK_DB_PASSWORD` | 삭제 |
| `scripts/bootstrap-env.sh` `KEYCLOAK_*` 전부, 113행 안내의 `make keycloak-sync` | 삭제/수정. `GOOGLE_*`, `DEV_LOGIN_PASSWORD`는 남긴다 |
| `.env.example` 33-36행, `BFF_BACKCHANNEL_URL`(67행), 94행 근처 주석의 "at Keycloak" | 삭제/수정 |
| `infrastructure/postgres/init/roles.psql` 21행, 111행 이하 keycloak 롤/DB 블록 | 삭제 |
| `AGENTS.md`의 `make keycloak-sync`, README 4개, `PRODUCT.md:23`, `docs/operations/{deploy,live-verification}.md`, `docs/security/security-architecture.md:6`, `docs/architecture/01-system-architecture.md:56` | 현재 사실로 수정 |

**같이 고쳐야 하는 테스트**: `apps/api-server/tests/test_db_connections.py:46`은 reader에게 CONNECT 권한이 없는 `keycloak` DB를 `PERM.DENIED` 검사에 쓴다. 롤 블록만 지우면 새 볼륨(CI 포함)에서 이 케이스가 실패한다. 테스트용 DB를 만들어 `REVOKE CONNECT`한 픽스처로 바꾼다. 케이스를 그냥 지우면 검증 범위가 줄어든다.
위험: 중간(위 테스트). 로컬의 기존 `keycloak` DB와 롤은 남아도 해가 없다. DROP은 사용자 승인 없이 하지 않는다.

### 1.3 콘솔
| 대상 | 근거 | 위험 |
|---|---|---|
| `apps/control-center/README.md` (32줄) | Vite 템플릿 원문. 프로젝트 내용 없음 | 없음 |
| `apps/control-center/public/brand/nexus-logo.svg`, `nexus-mark.svg` | `git grep` 참조 0건(`nexus-logo-white.svg`, `routes.svg`만 `Login.tsx`가 쓴다). 원본은 `brand/`에 있다 | 낮음(외부에서 URL로 직접 쓰면 404) |
| `src/lib/icons.tsx`의 `Logo` 함수 | knip + grep: 호출 0건 | 없음. `Mark`는 `Wordmark`가 쓰므로 남긴다. 위 주석의 "public/brand/*.svg" 문구도 맞춘다 |

선택(정리만, 줄 수 변화 없음): 파일 안에서만 쓰는 `export` 키워드 제거. `currentSlug`, `parseBlocks`, `parseInline`, `Span`, `src/lib/api.ts`의 타입 9개(`AuditEvent`, `Coverage`, `Operation`, `Suggestion`, `ForeignKey`, `Purpose`, `CatalogGroup`, `CreditPack`, `Topup`). `Console.tsx`의 `Item`은 `CatalogBrowser.tsx`와 이름이 겹치는지만 확인했으니 knip을 다시 돌려 판단한다.

### 1.4 API
- `pyproject.toml` dev 그룹의 `httpx>=0.27`: 런타임 의존성에 `httpx>=0.28`이 이미 있다. 지운 뒤 `uv lock`.

### 1.5 삭제가 아니라 재생성이 필요한 것
`packages/types/openapi.json`, `api.ts`가 낡았다. 코드에 없는 `POST /api/v1/auth/backchannel-logout`(Keycloak 설명 포함)이 남아 있고, 새 라우트(`/me/consents`, `/me/export`, `/me/notifications`, `/tenants/current/export`, `DELETE /me/sessions` 등)가 빠져 있다. 모든 편집이 끝난 뒤 `make types`를 돌린다. 안 하면 CI의 "OpenAPI types are up to date"가 실패한다.

## 2. DECISION (사용자가 고른다)

| # | 대상 | 근거 | 지우면 | 권장 |
|---|---|---|---|---|
| D1 | `prototypes/integration-hub-fastapi/` (17개, 1,734줄) | 어떤 코드도 import하지 않는다. AGENTS.md는 "참고 전용", 보안 문제 S1-S7 있음 | AGENTS.md, README 4개, security-architecture §4, 00-gap 문서의 언급을 고친다. git 이력에는 남는다 | 삭제 |
| D2 | GCP 선택지: `infrastructure/gcp/`(10), `compose.prod.yaml`, `compose.staging.yaml`, `caddy/Caddyfile`, `monitoring/otel-agent.yaml`, `docker/web.Dockerfile`, `docker/postgres.Dockerfile`, `postgres/walg/`(2). 18개, 약 840줄 | ADR-0016에서 비활성. **ADR-0016 230행은 "지우지 않고 남긴다"고 정했다** | ADR-0016 개정 필요. 함께 고칠 곳: `Makefile`의 `verify-prod`/`prod-config`, `verify-env.sh:53`(안 고치면 `make verify` 실패), `backup.py`의 WAL-G/compose 경로와 `test_backup_objects.py`, `freetier.py`의 NIC 경로, `vault.py`의 `/run/udcp/kek` 기본값, `.env.example` 운영 절, `deploy.md` GCP 절, `apps/api-server/Dockerfile` 주석 | 사용자 말("필요한 것만")대로면 삭제. 다만 별도 작업으로, database/security 검토를 거친다. `backup.py`는 지금 다른 작업 대상이다 |
| D3 | `.specify/`(21개, 3,027줄) + `.claude/skills/speckit-*`(9개, 2,406줄) | 제품 코드가 참조하지 않는다. `specs/` 디렉터리가 없어 산출물을 만든 적이 없다 | 개발 도구만 사라진다 | speckit을 안 쓰면 둘 다 삭제 |
| D4 | `.impeccable/`(추적 2개, 525줄) | 디자인 도구 메타데이터. surface 문서는 Keycloak 가입을 적은 옛 내용 | 도구 설정만 사라진다 | 도구를 안 쓰면 삭제 |
| D5 | `POST /api/v1/assistant/messages`(비스트리밍), `GET /api/v1/meta/state-machines` | 콘솔은 `/messages/stream`만 쓴다. 둘 다 테스트만 호출한다 | 테스트를 고쳐야 한다. 외부 API 사용자가 있으면 깨진다 | 유지(공개 API 가능성) |
| D6 | `pyproject.toml`의 `greenlet` | 코드에 async SQLAlchemy/greenlet 사용 0건. `1bc4fbf`(tracing)에서 추가, 이유 기록 없음 | 빼고 `uv lock`, `make test`와 Docker 빌드로 확인 | 검증 통과하면 삭제 |

## 3. KEEP

| 대상 | 이유 |
|---|---|
| `database/migrations/versions/*` | 이력. 삭제 금지 |
| `docs/adr/*`, `docs/reviews/*`, `docs/context/progress.md` | 결정과 기록. 옛 Keycloak/OpenBao/Airbyte 언급도 남긴다 |
| `functions/api/[[path]].ts`, `public/_headers`, `_routes.json` | knip 오탐. Cloudflare Pages가 파일 이름으로 읽는다 |
| `pretendard`, `tailwindcss` | depcheck 오탐. `index.css`가 `@import`한다 |
| `uvicorn`, `alembic`, `pyjwt`, `email-validator`, `dnspython`, `pyyaml`, `opentelemetry-*` | deptry 오탐. CLI, 패키지 이름과 import 이름 차이, `EmailStr`로 쓴다 |
| vulture가 지적한 라우트 함수, 예외 핸들러, validator, HTMLParser 메서드, 드라이버 속성 | 프레임워크가 호출한다 |
| `udcp/rekey.py` | `make rewrap` 진입점 |
| `packages/shared/errors/catalog.json`의 코드에서 안 쓰는 코드 33/102개 | 오류 모델 계약(docs/architecture/05). 예정 기능용 |
| `packages/state-machine/definitions.json` | `state_machine.py`와 마이그레이션이 읽는다 |
| `packages/types/` | 콘솔은 import하지 않지만 CI가 API 계약 변경을 잡는 데 쓴다 |
| `/api/v1/health`, `/auth/callback`, `livez` | verify, Google 리디렉션, Render 헬스 체크 |
| `/me/consents`, `/me/export`, `/me/notifications`, `/tenants/current/export` | 콘솔 호출은 아직 0건이지만 지금 개발 중(`test_account.py`, 0034). 편집이 끝난 뒤 UI 연결 여부를 확인한다 |
| `mailpit`, `02-demo-data.sql` | 메일 테스트, E2E(`console.spec.ts`의 `demo_sales`) |
| `compose.yaml`의 DB 픽스처들 | 연결 테스트가 실제 서버를 쓴다 |
| `scripts/{ai-eval,dev-credits,backup,test_backup_objects}.py`, `evals/`, `test-clean.sql` | Makefile 또는 자체 검사 |
| `tests/idp.py`, `e2e_session.py`, `test_session.py`의 `kc_idp_hint` 부정 검사 | 현재 OIDC 검증 |
| `brand/`(17개) | 브랜드 원본 |
| `public/brand/logos/*`, `index.css` 클래스, `icons.tsx` 아이콘 | 모두 사용 중 |
| `dist/`, `test-results/`, 캐시, `__pycache__` | git에 없다(ignore됨). 커밋된 산출물 없음 |

Airbyte 잔재는 코드와 인프라에 없다(AGENTS.md와 ADR-0009의 설명만 있다). `directory.py`, `test_directory.py`, `tests/kc.py`는 이미 삭제됐다.

## 4. 실행 순서

1. 다른 에이전트 편집 종료와 커밋 확인, `make down`.
2. 배치 1: OpenBao(1.1). `make up fixtures && make verify test`.
3. 배치 2: Keycloak(1.2, 테스트 수정 포함). `make env`(기존 `.env`는 키만 추가), `make db-roles verify test`. 새 볼륨 확인은 CI에서 한다(`down -v` 금지).
4. 배치 3: 콘솔과 의존성(1.3, 1.4). `npm run build && npx oxlint`, `uv lock`, `make ci`.
5. `make types`(1.5), 승인된 DECISION 항목.
