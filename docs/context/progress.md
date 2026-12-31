# 진행 기록

## 2026-12-16 — Phase 0 설계 · Phase 1a 환경

**한 일**
- P0 분석: 프로젝트 폴더가 비어 있었다. 기존 UDCP 코드, 하네스, A1–A17 정의가 없었다.
- 지시서 3편을 비판적으로 검토했다(docs/architecture/00, 11 §1).
- 설계 산출물 12종을 작성했다. AI Provider 실제 지원 범위를 웹 조사와 로컬 확인으로 정리했다(10).
- 독립 리뷰 2회를 받았다.
  - ecc:architect: HIGH 9건 → 04, ERD, retry-recovery, 11에 반영
  - ecc:security-reviewer: Critical 3건, High 3건 → security-architecture §4 S1–S7 필수 요구사항으로 반영
- 초기 환경을 구축했다: compose core와 observability, 최소 권한 Postgres 롤과 스키마, 비밀 자동 생성 스크립트.

**검증**
- `make verify`: 17 PASS / 0 FAIL / 0 SKIPPED. mock은 쓰지 않았다(실제 컨테이너 접속).

**결정 대기**
- ADR-0002 백엔드 런타임
- ADR-0007 테넌시
- Airbyte 채택 여부
- 용량 목표(ADR-0008)
- git init

**미검증 또는 미착수**
- 애플리케이션 코드(api-server, worker, control-center)
- 모든 AI Provider 실제 호출: API 키가 없다. Codex만 ChatGPT 로그인으로 설치되어 있다.
- Antigravity CLI는 미설치다.

## 2026-12-16 (2) — 결정 반영 · Phase 1b 골격

**사용자 결정**: 권장안(FastAPI)으로 진행한다. 멀티 테넌트로 간다(ADR-0007 채택). Airbyte를 진행한다. API Key 발급은 사용자가 별도로 진행한다. git init을 수행한다(커밋은 하지 않았다).

**한 일**
- `apps/api-server` 골격을 만들었다.
  - config: APP_ENV 검증
  - redact: LogRecord factory 방식
  - errors: 05 공통 모델, problem+json
  - db: `tenant_session`
  - state_machine: 낙관적 잠금, 이력, outbox, lease fencing용 `extra_where`
  - main: traceparent → X-Trace-Id, health, meta
- `database/migrations` 0001을 추가했다.
  - 테이블: platform.tenants, jobs, state_transitions, outbox, idempotency_keys
  - 모든 테이블에 RLS ENABLE과 FORCE를 걸었다. 정책은 `nullif(current_setting('app.tenant_id', true), '')::uuid`이며, 테넌트 미설정 시 fail-closed다.
- Makefile에 `migrate`, `api`, `test`를 추가했다.

**검증 (실제 로컬 Postgres, mock 없음)**
- `make migrate`: 0001 head. 5개 테이블 모두 relrowsecurity와 relforcerowsecurity가 true다. udcp_app은 superuser도 BYPASSRLS도 아니다.
- `make test`: **27 PASS / 0 FAIL / 0 SKIPPED**. 검증한 항목:
  - 상태 머신 정의 닫힘(10개 머신)
  - job 전이 전수 비교
  - 이력과 outbox 동시 기록
  - 동시 전이 중 정확히 하나만 성공(실제 행 잠금 경합)
  - lease fencing
  - 테넌트 간 조회, 수정, 삽입 차단
  - 테넌트 미설정 시 0행 및 쓰기 거부
  - 풀링된 커넥션에 테넌트 컨텍스트 누수 없음
  - 500 응답에 원문 예외와 비밀 미노출, trace_id 전파
  - 로그 redaction canary

**Airbyte: 설치됨, 실제 HTTP 확인**
- abctl은 `airbytehq.github.io`가 차단되어 실패했다. 대신 helm v3.19.0과 kubectl을 체크섬 검증 후 `~/.local/bin`에 설치했다. 그 뒤 검증된 로컬 chart(`.local/airbyte-2.6.1.tgz`)를 abctl이 만든 kind 클러스터 `airbyte-abctl`에 직접 설치했다.
  - values: `infrastructure/airbyte/values.yaml`(tracking off)
- 첫 설치는 Docker CDN 연결 리셋으로 이미지 pull이 지연되어 helm `--wait` 25분 제한을 넘겼다. 호스트에서 이미지를 받아 `ctr import`로 노드에 넣은 뒤 `helm upgrade`를 했고, 릴리스는 revision 2 `deployed`다.
- 파드 10개가 모두 Running 또는 Completed다.
- `make airbyte-ui`: 127.0.0.1:18001 port-forward. `GET /`는 200, `GET /api/v1/health`는 200 `{"available":true}`.
- 관리자 비밀번호는 클러스터 Secret에만 있다. 문서와 로그에는 남기지 않는다.
- 남은 위험: kind가 호스트 `0.0.0.0:18000`에 바인딩되어 있다. 현재 ingress가 없어 응답은 없지만 LAN에 노출되는 포트다. 다시 설치할 때 `127.0.0.1`로 바꿔야 한다.
- ELv2 라이선스 법무 검토는 그대로 미해결이다(ADR-0007).

**Control Center 골격**
- 위치: `apps/control-center`
  - 공식 Vite react-ts 템플릿: React 19, TS 7
  - Tailwind 4
  - health 화면 1개
  - 오류 시 05 모델의 `error_message`(한국어)와 trace_id를 표시한다.
- `make types`: FastAPI `app.openapi()`를 `packages/types/openapi.json`으로 내보낸 뒤 `api.ts`를 생성한다.
  - 서버 없이 동작한다.
  - openapi-typescript가 TS 7과 peer 충돌을 일으켜, 강제 설치 대신 `npx`로 격리 실행한다.
- 검증
  - `npm run build`(tsc 포함) 통과
  - 실제 기동 후 `127.0.0.1:5173/api/v1/health`가 Vite 프록시 → API → Postgres를 거쳐 200 HEALTHY를 반환하고 X-Trace-Id를 전파한다.
  - 브라우저 렌더링은 확인하지 않았다.

**남은 일**
- 0001 이후 connections, secrets(vault) 테이블
- 이미지 digest 고정

## 2026-12-16 (3) — 에이전트 도구 연동

| 도구 | 출처, 고정 버전 | 범위 | 상태 |
|---|---|---|---|
| grill-me (mattpocock-skills 1.3.1) | 공식 마켓플레이스 anthropics/claude-plugins-official, sha 49dd158 | user | 설치됨. `/grill-me`는 사용자만 호출할 수 있다 |
| prompt-master 1.8.2 | github.com/nidhinjs/prompt-master @b9f82f6, 마크다운만 | `~/.claude/skills` | 설치됨. 내용 검토 완료 |
| archify | github.com/tt-a1i/archify @694919b | `~/.claude/skills` | 설치됨. 외부 전송은 명시적 PR attach(gh)뿐이다 |
| Spec Kit (`specify` v1.5.1) | github/spec-kit 태그 v1.5.1, `uv tool` | 프로젝트 `.specify/`, `.claude/skills/speckit-*` | 설치됨. 기존 파일 충돌 0건. constitution은 AGENTS.md Hard rules에 연결했다 |
| ECC 2.2.3 | affaan-m/ECC | user | 이미 전체 활성화 상태: skill 427개, agent 72개, hook 8개 |
| gstack 1.112.0.0 (“gasack”) | github.com/garrytan/gstack @eb51608. Bun 1.4.5는 GitHub 릴리스에서 sha256을 검증해 받았다 | `~/.claude/skills/gstack`, `--prefix`(`/gstack-*`, 내장 `/ship`과 충돌 회피), Core pack 10개 | 설치됨. telemetry off. Chromium과 sudo 폰트 설치는 생략(`--no-browser`). hook 2개 추가: PreToolUse destructive-guard, Stop timeline. **codex_reviews=enabled**: gstack 리뷰 skill을 실행하면 코드가 Codex(OpenAI)로 전송된다 |

- 위 도구는 실제 호출 결과를 검증하지 않았다. 설치와 등록만 확인했다(skill 목록에 노출됨).

## 2026-12-16 (4) — 비판적 점검 · 롤 분리(리뷰 §3.1·§3.2 반영)

**점검**
- 리포트: `docs/reviews/2026-12-16-critical-review.md`
- 근거: 실제 실행 + 독립 리뷰 3회(아키텍처, 보안, DB)
- 결론: 토대 P0 4개 — DB 롤, 인증, job 처리, 수집 경로.

**구현**
- `infrastructure/postgres/init/roles.psql`: 멱등 롤 모델. 첫 부팅과 `make db-roles`가 같은 파일을 쓴다. 비밀번호는 `\getenv`로 읽는다(argv 노출 없음).
  - 롤 5개: owner, migrator, app, system, reader
  - 롤 타임아웃: app은 statement 15s, lock 5s, idle-in-tx 30s
- 기존 DB 이전: `REASSIGN OWNED BY udcp_app TO udcp_owner`.
- `.env`: 기존 비밀번호를 회전하지 않고 `PG_MIGRATOR_PASSWORD`, `PG_SYSTEM_PASSWORD`만 추가했다(`bootstrap-env.sh`가 누락 키만 추가).
- Alembic은 migrator로 접속해 `SET ROLE udcp_owner`로 실행한다.
- 마이그레이션 0002
  - `platform.current_tenant()`: 테넌트 미설정 시 raise
  - tenants는 SELECT 전용 정책. 생성은 `udcp.provisioning.create_tenant`(system 롤)로만 한다.
  - 테이블별 최소 권한
  - lease 쌍 CHECK, tenants.state CHECK
  - 인덱스 교정: 디스패치, tenant-leading, FK, 만료
- API: SQLSTATE `UT001` → `TENANT.CONTEXT_MISSING`.

**검증 (실제 실행)**
- `alembic` 0002 upgrade → downgrade → upgrade 왕복 성공
- `make test`: **36 PASS / 0 FAIL**. 추가한 검증:
  - 앱 롤로 RLS 해제, 정책 삭제, DDL, 이력 수정, outbox 삭제가 모두 거부된다.
  - 앱 롤의 GRANT는 무효다.
  - 앱 롤은 테넌트를 생성할 수 없다.
  - 테넌트 미설정 시 오류가 난다.
  - DB state CHECK가 definitions.json과 일치한다.
  - API 오류 매핑이 동작한다.
- `make verify`: **20 PASS / 0 FAIL**. 추가: system 접속, migrator DDL, 앱 DDL 거부, 앱 RLS 해제 거부.
- 빈 볼륨 첫 부팅: 일회용 컨테이너로 확인. 롤 5개 생성, 스키마 소유자 udcp_owner.

**남은 P0**: 인증(Principal 의존성), `transition()` 확장과 디스패처, outbox relay, 수집 경로 ADR

## 2026-12-16 (5) — 제품 범위 확정(ADR-0008) · 단계 1 계정·워크스페이스 백엔드

**결정**: 사용자 지시에 따라 MVP가 아닌 완제품 범위의 공개 가입형 SaaS로 간다(ADR-0008). 로드맵을 다시 썼다. 인증을 Phase 8에서 단계 1로 옮겼다. Airbyte는 ELv2 법무 결론 전까지 고객 경로에서 보류한다(사용자 결정 대기).

**구현**
- Keycloak 26.8.3(공식 이미지)과 Mailpit v1.35.1(개발용 SMTP)을 compose core에 추가했다. 둘 다 127.0.0.1에만 바인딩한다.
  - Keycloak 전용 DB와 롤을 만들었다. UDCP 스키마에는 접근할 수 없다.
  - realm `udcp`: 가입, 이메일 인증 필수, 비밀번호 12자 이상, 무차별 대입 방어, refresh 회수, 한국어 기본.
  - `udcp-console`: public + PKCE S256, password grant 꺼짐.
  - `udcp-dev-tests`: 개발 전용 confidential 클라이언트. 운영 realm에는 존재하면 안 된다.
- 마이그레이션 0003
  - `memberships`(RLS)
  - `provision_tenant` / `memberships_of`: SECURITY DEFINER. 앱 롤은 이 두 함수로만 테넌트를 만들고 조회한다.
- API
  - `udcp/auth.py`: JWKS 기반 RS256 검증(iss, aud, exp, sub 필수, alg 고정), email_verified 요구, `X-Tenant-Id`는 멤버십으로만 허용.
  - `udcp/tenants.py`: `GET /me`, `POST /tenants`(사용자당 10개 제한), `GET /tenants/current`.
- 오류 모델
  - 404/405와 DB 오류(23505, 22023, 40001/40P01, UT001)를 공통 코드로 매핑했다.
  - 검증 오류에서 입력값 반향을 제거했다(리뷰 H3).
  - 500 응답에도 X-Trace-Id를 단다.
  - catalog에 5개 코드를 추가했다(70개).

**검증 (실제 Keycloak, 실제 Postgres, mock 없음)**
- `make test`: **45 PASS / 0 FAIL**
  - 신규 인증 테스트
    - 모든 비공개 라우트가 401을 반환한다.
    - 위조 RS256 토큰과 HS256 토큰을 거부한다.
    - 미인증 이메일에는 토큰이 발급되지 않는다.
  - 신규 워크스페이스 테스트
    - 가입부터 워크스페이스 생성, 현재 워크스페이스 조회까지의 흐름이 동작한다.
    - 중복 slug는 409다.
    - 다른 사용자의 워크스페이스에 들어가면 403이다.
    - 워크스페이스가 여럿이면 선택해야 한다.
  - 그 외: 422 응답에 입력한 비밀이 반향되지 않는다.
  - 테스트 사용자는 매번 삭제한다(잔여 0).
- 0003 upgrade → downgrade → upgrade 왕복 성공.
- `make verify`: **24 PASS / 0 FAIL**(Keycloak issuer, JWKS, console password grant 거부, Mailpit 추가).

**단계 1 남은 일**
- 팀 초대와 역할 관리
- MFA, 소셜 로그인
- 콘솔 로그인 UI(PKCE)
- 감사 로그(해시 체인)
- 토큰과 세션 회수 흐름
- CI

## 2026-12-16 (6) 단계 1: Google 전용 SSO, 초대·역할, 감사 로그, 콘솔 UI

**결정**: 가입과 로그인은 Google 소셜 로그인만 쓴다(사용자 결정).

**구현**
- Keycloak `make keycloak-sync`
  - 자체 가입과 비밀번호 재설정을 끈다.
  - 브라우저 흐름은 Identity Provider Redirector(google)만 쓴다.
  - Google IdP는 `.env`의 GOOGLE_CLIENT_ID/SECRET이 있을 때만 등록하고, 없으면 SKIP한다.
- 마이그레이션 0004
  - 멤버 email 컬럼, 마지막 소유자 보호 트리거(UT002)
  - 초대 테이블: 토큰은 sha256만 저장, 수락은 SECURITY DEFINER 함수로만 한다(UT003).
  - 감사 로그: 테넌트별 해시 체인, `audit.first_broken_seq()`로 위변조를 검출한다.
- API
  - 멤버 조회, 초대(Mailpit 메일, 링크의 토큰은 URL fragment에만 담긴다), 초대 취소·수락
  - 역할 변경, 내보내기·나가기
  - 감사 로그 조회(체인 무결성 포함)
- 콘솔(apps/control-center)
  - oidc-client-ts PKCE, 토큰은 메모리에만 둔다.
  - 화면: 랜딩(Google로 시작), /callback, /invite, 첫 워크스페이스 생성, 워크스페이스 전환, 멤버·초대, 감사 로그
  - 시작 시 iframe silent 로그인은 쓰지 않는다. Keycloak CSP(frame-ancestors 'self')가 막기 때문이다. 토큰 갱신은 refresh token으로 한다.

**검증 (실제 Keycloak, 실제 Postgres, 실제 Mailpit, mock 없음)**
- `make test`: **50 PASS / 0 FAIL**(초대·수락·역할 규칙·감사 체인 위변조 검출 포함)
- 0004 upgrade → downgrade → upgrade 왕복 성공
- `make verify`: **24 PASS / 0 FAIL**
- 콘솔: `npm run build` 성공, oxlint 오류 0(경고 3)
- 브라우저: 랜딩 화면이 콘솔 오류 없이 렌더링된다.
- Keycloak authorize(kc_idp_hint=google)는 400을 반환한다. Google IdP가 아직 없어서 막힌 것으로, 의도한 fail-closed 동작이다.

**미검증 (UNVERIFIED)**
- Google 로그인 E2E: GOOGLE_CLIENT_ID/SECRET 입력과 `make keycloak-sync` 후 확인한다.
- 로그인 후 콘솔 화면: 실제 브라우저로 확인하지 않았다. API 흐름은 테스트로 검증했다.

**단계 1 남은 일**
- MFA: Google 2단계 인증에 의존하므로 정책을 문서화해야 한다.
- 토큰과 세션 회수
- CI
- BFF 전환(공개 출시 전)
- 테스트 잔여 데이터 정리

## 2026-12-16 (7) 개발용 로그인, 랜딩·콘솔 디자인, Airbyte 제외, 1단계 마무리

**사용자 결정**
- 개발 서버에서는 Google 로그인을 건너뛴다.
- 랜딩 사이트를 만들고, Datadog 느낌으로 디자인한다.
- Airbyte는 뺀다.
- gstack codex_reviews는 끈다.
- 2단계 인증은 권장안대로 한다.

**구현**
- 개발용 로그인(ADR-0010)
  - `APP_ENV=development`이고 Google 자격증명이 없을 때만 Keycloak 이메일·비밀번호 가입과 로그인을 켠다.
  - 인증 메일은 Mailpit으로 간다.
- 디자인
  - ui-ux-pro-max 추천에서 가져온 것: 앱 셸, 고밀도 대시보드 구조, 대비 4.5:1 이상.
  - 사용자 요청으로 바꾼 것: 어두운 잉크 바탕과 보라 강조색.
  - 토큰은 `src/index.css` `@theme`에 있다.
  - 대비 계산값: 본문 16:1, 보조 글자 7.2:1, 흐린 글자 4.75:1, 보라 버튼 위 흰 글자 5.3:1.
- 랜딩(`/`): 히어로(예시 데이터로 표시한 제품 화면), 작동 방식 3단계, 기능(사용 가능과 준비 중 구분), 보안, CTA.
- 콘솔(`/app`)
  - 사이드바와 상단 경로 표시. 모바일에서는 가로 메뉴.
  - 화면: 개요(실제 데이터 KPI, 시작하기 체크리스트, 최근 활동), 멤버, 감사 로그(로그 테이블)
  - 경로마다 주소가 따로 있어 링크로 바로 열린다.
- 로그인 버그 수정: React StrictMode에서 인가 코드를 두 번 교환해 400이 나던 문제를 고쳤다.
- 세션 정책
  - access token 5분, refresh token 1회 사용, 세션 유휴 30분·최대 10시간
  - 로그아웃 시 토큰 폐기
  - 사용자가 Keycloak 계정 콘솔에서 기기를 직접 관리
- Airbyte 제외(ADR-0009)
  - 문서, Makefile, `infrastructure/airbyte/`를 정리했다.
  - kind 컨테이너는 멈추기만 했다. 삭제는 승인 대기다.
- gstack: `codex_reviews disabled`. 외부로 코드를 보내지 않는다.
- 테스트 데이터
  - 테스트 slug 접두사를 `zz_test_`로 바꿨다.
  - `make test-clean`(개발 DB 전용)을 `make test` 끝에 자동 실행한다.
  - 기존 잔여 워크스페이스 253개를 정리했다.
- 테스트가 잔여 데이터에 기대던 문제를 고쳤다.
  - 빈 테이블에서는 RLS 정책 함수가 평가되지 않는다.
  - 보안 영향은 없다. 행이 없어 보여 줄 데이터가 없고, 쓰기는 행마다 검사되기 때문이다.
- CI: `.github/workflows/ci.yml`(web build·lint, api는 실제 compose 스택으로 verify, test, 타입 동기화 확인)과 `make ci`.

**검증 (실제 서비스, mock 없음)**
- `make test`: **53 PASS**. 깨끗한 DB에서 테스트 파일 6개를 각각 단독으로 돌려도 모두 PASS.
- 추가 테스트: refresh 1회 사용, 폐기 후 갱신 불가, 내보낸 멤버의 기존 토큰 거부
- `make verify`: **25 PASS**(개발 로그인 정책 검사 추가)
- `make ci` 로컬 실행 PASS
- 브라우저 E2E(실제 Keycloak 폼 로그인)
  - 진행: 랜딩 → 로그인 → 첫 워크스페이스 생성 → 개요 KPI → 멤버 초대
  - 결과: 모두 성공
  - 정리: E2E 계정과 워크스페이스는 삭제했다.
- GitHub Actions: 아직 push하지 않았다. 원격에서 실행된 적이 없다(UNVERIFIED).

**남은 일**
- Google 로그인 E2E: 자격증명 대기
- Keycloak 로그인 화면 테마: 현재 기본 테마
- BFF 전환(공개 출시 전)
- 2단계(Vault·Integration Hub)

## 2026-12-16 (8) 단계 2a: Vault·연결 허브, 랜딩·콘솔 재디자인

**한 일**
- Vault (`udcp/vault.py`)
  - AES-256-GCM 봉투 암호화를 쓴다. 키 버전마다 DEK를 따로 만들고, 그 DEK를 환경별 KEK 키링(`UDCP_VAULT_KEYS_<ENV>`)으로 감싼다.
  - AAD는 `tenant:connection:env:version`이다.
  - 재래핑(KEK 교체), 마스킹 힌트(32자 이상일 때만 끝 4자), crypto-shred를 지원한다.
  - production 키링은 거부한다. KMS/OpenBao 어댑터는 TODO다.
- Egress 가드 (`udcp/egress.py`)
  - 주소는 한 번만 확인하고 IP를 고정한다.
  - 공인 주소만 허용한다. NAT64, 6to4, Teredo, IPv4-mapped 주소는 막는다.
  - 리다이렉트는 따라가지 않는다. 응답은 64KB, 전체 15초로 제한한다.
  - Host 헤더는 위조할 수 없다.
- 연결 API (`udcp/connections.py`)
  - 프리셋 10개와 사용자 지정 REST를 지원한다.
  - 연결을 저장하면 실제로 호출해 보고, 결과(7가지)는 상태 기계로만 반영한다.
  - S1: 엔드포인트나 헤더를 바꾸면 키를 파기하고 `NOT_CONFIGURED`로 되돌린다.
  - S7: 전송용 헤더와 민감 헤더는 거부한다.
  - 테스트 도중 키나 설정이 바뀌면 결과를 반영하지 않는다(superseded).
- 마이그레이션
  - 0005: connections, secret_versions, RLS FORCE.
  - 0006 하드닝:
    - 복합 FK
    - app 역할의 키 자료 UPDATE/DELETE 권한 회수
    - SECURITY DEFINER shred/delete 함수
    - `guard_state` 트리거(UT004)
  - 왕복(down 0005 → up head) 확인.
- 보안 리뷰(ecc:security-reviewer)
  - Critical: 없음.
  - Medium 4건 모두 수정: Host 헤더 위조, 낡은 결과 덮어쓰기, 전체 데드라인, 터널 주소.
- 디자인
  - Toss풍 화이트 테마, Pretendard, SVG 로고.
  - Emil Kowalski 스킬(@8660ace, MIT)을 `~/.claude/skills`에 설치했다.
  - Impeccable 흐름을 따랐다: PRODUCT.md(인터뷰 없이 작성, 추정 표시), `.impeccable/surfaces/` 방향 계약.
- 랜딩
  - 히어로: cobe 2(MIT) WebGL 지구본. 드래그로 돌릴 수 있고, 데이터 흐름 아크와 앵커 라벨이 있으며, 모션 줄이기 설정을 따른다.
  - 사용자 요청 반영: 입체감 강화, 흐름 예시를 각진 선으로, "모든 데이터(API·DB to DB) 연동 플랫폼" 포지셔닝.
  - DB·S3·GraphQL·웹훅·MCP는 `곧 열려요`로 표시한다.

**검증**
- `make test`: **104 PASS**
- 실제 공급자에 잘못된 키로 호출(anthropic, openai, github): AUTH_FAILED 3 PASS
- `npm run build` PASS, oxlint 에러 0
- `impeccable detect`: 지적 0건
- first-viewport 검사(1440, 390) 모두 PASS

**남은 일 (2b)**
- OAuth2 연결
- DB·S3 커넥터
- GraphQL, MCP, 웹훅
- 키 열람 4-eyes 승인
- 키 만료 관리
- 테넌트별 `/test` 호출 제한
- KMS 어댑터
- SNI 불일치 테스트
- 환경 간 키링이 다른지 시작 시 확인

**추가 (8-1) 사용자 피드백 반영**
- 히어로
  - "예시 화면" 칩을 뺐다.
  - 지구본 라벨에는 숫자를 넣지 않는다.
  - PostgreSQL·S3 라벨은 "곧 열려요"로 표시한다(규칙 1).
- 지구본 입체감
  - 조명 shading 1, 블루 그림자, 마커 높이를 적용했다.
  - 회전은 ±0.45rad로만 흔들고, 드래그한 뒤에는 제자리로 돌아온다.
  - 경로마다 옅은 트랙을 깔고 그 위로 펄스가 흐른다.
- 흐름도
  - 둥근 노드로 되돌렸다.
  - 연결선은 90도로 꺾이고 모서리를 10px 둥글렸다.
  - 모바일은 세로 레이아웃으로 바꿨다.
- 콘솔 문구: "서비스 연결"을 "데이터 연결"로 바꿨다.
- Impeccable finish review
  - 남은 지적은 모두 처리했다.
  - 땅 점 색은 사용자의 입체감 요청에 따라 유지한다.
  - DESIGN.md와 `.impeccable/design.json`을 작성했다.
- 콘솔 E2E(테스트 계정)
  - 워크스페이스 생성
  - GitHub 잘못된 키 → AUTH_FAILED("키가 맞지 않아요"), 힌트는 끝 4자리만 표시
  - 이후 계정, 워크스페이스, 자격증명 파일을 삭제했다.

## (8-2) 2026-12-17 Airbyte 잔여물 삭제 · 랜딩 평면 지도/애니메이션
- Airbyte 잔여물 삭제(사용자 승인): abctl 컨테이너, kind 네트워크, ~/.airbyte, .local/airbyte-*, abctl 바이너리, airbyte/kindest 이미지 → 약 17GB 회수. `docker images | grep -E 'airbyte|kindest'` 결과 0건.
- 히어로: 3D 지구본 → 평면 점 지도(cobe flatten)를 전면 배경으로. 마스크로 가장자리를 페이드.
  - 경로를 펄스로 표현하고, 펄스가 허브에 도착하면 허브가 커진다.
  - 출처 위치는 극지방과 서울 대척점을 피했다. 평면 투영에서 선이 찢어지기 때문. 남극 조각이 보이지 않도록 하단을 일찍 페이드했다.
- 애니메이션
  - 스크롤 등장(순차), 연결선 그리기, 체크 표시 그리기, 단계 구분선 채우기
  - 연결 서비스 마키
  - reduced-motion을 존중한다.
- 흐름도: 포트 원을 끝점에 두고 행을 노드 중심에 맞췄다. 선 마감 문제를 고쳤다.
- 검증: tsc, oxlint 0 error, build OK. 브라우저(1854px)에서 육안 확인: 엇나간 선 없음, 핀 4개가 읽힘, 흐름도 정상.

## (8-3) 2026-12-17 GitHub 첫 푸시 · CI 통과
- 원격: github.com/Tuki-Dev-Ops/AX-Data-Orchestrator (public). `main`에 푸시했다(사용자 승인).
  - 커밋 작성자는 Tuki-Dev-Ops의 noreply 주소다.
  - `.env`와 `.local/`은 제외했다. `.env.example`은 키 이름만 담는다.
- 깨끗한 DB에서 CI가 실패해 고쳤다.
  - 0006: FK 검증이 FORCE RLS 아래에서 current_tenant()를 호출해 예외가 났다. 마이그레이션 트랜잭션 안에서 FK를 추가하는 동안만 FORCE를 해제하고 다시 켰다.
  - 확인: 임시 DB(udcp_cifresh, 확인 후 삭제)에서 0001→0006 OK. FORCE=t 두 테이블 모두. 로컬 make test 104 PASS.
- packages/types: 2a 연결 엔드포인트에 맞춰 OpenAPI 타입을 다시 생성했다(추가분만).
- CI run 49944921696: api ✓ / web ✓.
- 남은 일: Actions의 Node 20 지원 종료 경고 → checkout/setup-node/setup-uv 버전 업.

## (9) 2026-12-17 2b-1 PostgreSQL 연결 · CI Node 24
- CI: actions를 Node 24 메이저로 올렸다(checkout v7, setup-node v7, setup-uv v10.4.2). run 49945587065에서 api ✓ web ✓, Node 20 경고 0건.
- PostgreSQL 연결 (프리셋 `postgresql`, kind=postgres, 인증은 기존 basic을 재사용해 마이그레이션 없음)
  - 설정: host / port / database / sslmode. sslmode는 verify-full(기본) / require / disable.
  - 연결 테스트는 로그인만 하고 쿼리는 보내지 않는다.
  - egress.pin으로 IP 고정(hostaddr). 사설 주소와 sslmode=disable은 allowlist에 있을 때만 허용한다.
  - libpq 하드닝: sslcertmode=disable, passfile=/dev/null, gssencmode=disable, require_auth=scram(md5는 verify-full일 때만), PG* 환경변수 제거.
  - host·port·sslmode가 바뀌면 비밀번호를 파기한다(SECRET_BOUND).
  - 결과 분류는 libpq 메시지로 한다. 영어 메시지만 지원하고, 그 외는 DB.CONNECTION_FAILED로 떨어진다(shortcut으로 표시).
- 보안 리뷰(ecc:security-reviewer)
  - High 2건 수정: 로그인 후 쿼리 무기한 대기, 서버가 인증 방식을 고르는 문제.
  - Medium 1건 수정: PG* 환경변수.
  - Low(테넌트별 /test 제한)는 2b 다음 항목으로 남겼다.
- UI: 연결 추가 폼에 DB 입력란을 추가했다. 랜딩, 소스 화면, PRODUCT.md에서 PostgreSQL을 '곧 열려요'에서 '연결 가능'으로 바꿨다.
- 검증: make test **117 PASS**, 1 SKIPPED(anthropic 네트워크). 실제 로컬 Postgres 로그인 결과 5종(CONNECTED, AUTH_FAILED, VAL.INVALID_CONFIG, PERM.DENIED, TLS_FAILED)과 egress 차단 4종을 확인했다. tsc와 build OK.
  - github 실호출 테스트는 이 네트워크의 DNS64(64:ff9b::/96) 응답 때문에 가드가 차단해 SKIPPED였다. 설계대로의 동작이다.
- 미검증: 브라우저에서 DB 폼으로 실제 저장·테스트해 보는 E2E. 외부 TLS(verify-full) DB에 실제로 연결해 보는 것(접근 가능한 외부 DB가 없음).
- 2b 남은 일: MySQL, S3, GraphQL, MCP, 웹훅, OAuth2, 4-eyes reveal, 만료, 테넌트별 /test 제한, KMS 어댑터, SNI 불일치 테스트, 키링 환경 분리 확인.

## (9-1) 2026-12-17 2b-2 테넌트별 연결 확인 횟수 제한
- `/connections/{id}/test`: 워크스페이스당 60초에 10회까지 허용한다. 초과하면 429와 새 코드 `RATE.TEST_LIMITED`("연결 확인을 너무 자주 했어요…")를 돌려준다.
  - 기존 RATE.LIMITED는 "자동으로 재시도"라는 안내 문구가 맞지 않아 새 코드를 만들었다. catalog.json과 05 문서를 갱신했다.
- shortcut: 프로세스 안에서 세는 창이다. API 워커가 N개면 실제 한도는 N배가 된다. 수평 확장할 때 Valkey로 옮긴다.
- 검증: make test **118 PASS**(제한 초과 429, 다른 워크스페이스는 영향 없음).

## (9-2) 2026-12-17 2b-3 MySQL 연결
- 프리셋 `mysql`(kind=mysql). 드라이버는 PyMySQL(MIT)이다. sslmode는 verify-full(기본)과 disable(allowlist에서만)만 허용한다.
  - require 모드는 받지 않는다. caching_sha2의 전체 인증 경로가 TLS 안에서 비밀번호 원문을 보내므로, 인증서 확인 없는 TLS에서는 중간자가 비밀번호를 얻을 수 있다.
- 보안 장치
  - egress.pin으로 고정한 IP에 소켓을 직접 열어 넘긴다(재조회 없음). TLS는 시스템 CA로 호스트명까지 확인한다.
  - mysql_clear_password, dialog, old_password 플러그인을 거부한다.
  - TLS가 아닐 때 서버가 준 공개키로 비밀번호를 암호화하는 경로를 거부한다.
  - local_infile=False.
  - 로그인 교환은 최대 1MB.
  - 10초 벽시계 데드라인. TLS가 원래 소켓을 detach해도 dup 소켓으로 끊을 수 있다.
- 결과: 평문(disable)에서는 서버 캐시가 비었거나 비밀번호가 틀리면 공개키 경로로 넘어가 거부된다. 그래서 둘 다 VAL.INVALID_CONFIG로 보인다. 평문에서는 둘을 구분할 수 없어 감수한다.
- 테스트 픽스처: compose `fixtures` 프로필에 `mysql-fixture`(공식 mysql:8.4, tmpfs, 127.0.0.1:13306)를 추가했다. `make fixtures`로 띄우고 CI에서도 실행한다.
  - .env에 MYSQL_FIXTURE_* 키를 추가했다(bootstrap-env가 랜덤 생성). .env.example은 키만 담는다.
- 보안 리뷰
  - High 1건 수정: TLS 이후 데드라인이 무효가 되는 문제.
  - Medium 2건 수정: 평문에서 공개키 경로, 메모리 상한.
  - Low: DNS 조회가 데드라인 밖에 있는 문제는 HTTP·PG와 같은 방식이라 그대로 두었다.
- UI: MySQL 폼(포트 3306, 보안 연결 선택지 2개). 랜딩, 소스 화면, PRODUCT.md에서 MySQL을 '연결 가능'으로 바꿨다.
- 검증: make test **129 PASS**, 1 SKIPPED(anthropic 네트워크). 실제 MySQL 8.4로 확인한 것: 결과 코드, 캐시가 빈 상태의 평문 로그인 거부, 캐시가 찬 상태의 fast path CONNECTED, 자체 서명 인증서에서 verify-full 시 TLS_FAILED, 조금씩 보내는 서버를 1.5초에 끊는 데드라인.

## (9-3) 2026-12-17 2b-4 S3 호환 저장소 연결
- 프리셋 `s3`(kind=s3). 인증은 basic을 재사용한다(username=액세스 키 ID, password=시크릿 키).
  - 설정: bucket, region(기본 us-east-1, UI 기본 ap-northeast-2), endpoint(선택). endpoint가 비면 AWS virtual-hosted, 있으면 path-style.
- 연결 테스트: SigV4로 서명한 `GET ?list-type=2&max-keys=1` 1회. 드라이버는 추가하지 않았다(s3probe.py, 직접 구현).
  - egress.get을 쓴다: IP 고정, 리다이렉트 없음, 64KB 상한.
  - 응답에서는 `<Code>`만 읽는다. 객체 이름은 반환하지 않는다. SigV4는 시크릿 키를 보내지 않는다.
- 검증
  - AWS 문서의 서명 예시값(known-answer)이 일치한다.
  - 로컬 SeaweedFS에 실제 서명 요청: CONNECTED, 시크릿 오류 → AUTH_FAILED, 키 ID 오류 → AUTH_FAILED, 버킷 없음 → VAL.INVALID_CONFIG.
  - 사설 endpoint 차단, 설정 검증.
  - make test **137 PASS**.
- UI: S3 폼(버킷, 리전, 엔드포인트, 액세스 키 ID/시크릿 키 라벨). 랜딩, 지도, 소스 화면, PRODUCT.md에서 S3를 '연결 가능'으로 바꿨다.
- 미검증: 실제 AWS S3 호출(자격증명 없음, SKIPPED), PERMISSION_DENIED(읽기 권한이 제한된 계정이 없음, 단위 테스트로만 확인).
- 보안 리뷰(S3): Critical·High 없음.
  - Medium 2건 수정: 2xx라도 ListBucketResult가 없으면 연결로 치지 않는다(규칙 1). AWS에서 bucket·region을 바꾸면 키를 파기한다.
  - Low 수정: endpoint의 `?`·`#` 거부, RequestTimeTooSkewed 매핑.
  - 재검증: make test **138 PASS**.

## (9-4) 2026-12-17 2b-5 무료 플랜 호환 서비스 프리셋 · 내부 DB 결정 · 사설 CA
- 결정: ADR-0011. 내부 DB는 PostgreSQL 17을 유지한다. 사용자 소스는 서비스별이 아니라 프로토콜 계열(PG wire, MySQL wire, S3 API, HTTP)로 지원한다.
- 프리셋 30종으로 확장. 실제 구현은 기존 PG, MySQL, S3 프로브를 재사용한다.
  - PG 계열: Neon, Supabase, Aiven, CockroachDB, YugabyteDB.
  - MySQL 계열: MariaDB, TiDB, Aiven.
  - S3 계열: AWS, R2, B2, Tigris, GCS, Supabase Storage, Storj, OCI, Wasabi, MinIO.
  - 프리셋마다 기본값(포트, sslmode, endpoint, region), 입력 힌트, 안내 문구를 둔다.
- egress: DNS64/NAT64 환경에서 `64:ff9b::/96`은 내장된 IPv4로 판정한다. 그전에는 AWS, Tigris, Storj, GitHub가 막혀 있었다.
- 사설 CA(ca_pem, 6000자 이하): PG는 임시 파일을 쓰고, require일 때 verify-ca로 명시한다. MySQL은 cadata를 쓴다. CA를 바꾸면 비밀번호를 파기한다.
- 검증
  - make test **151 PASS**, 0 SKIPPED.
  - 실제 잘못된 키로 6개 S3 서비스(AWS, B2, GCS, Tigris, Storj, OCI)를 호출해 모두 AUTH_FAILED를 받았다.
  - 브라우저 E2E로 Supabase 폼(5432, 암호화만, 풀러 안내, CA 입력란)과 GCS 폼(endpoint와 auto 리전 자동 채움)을 확인했다.
- 미검증
  - R2, Wasabi 실제 호출: 이 네트워크에서는 R2는 실제 계정이 있어야 하고, Wasabi는 DNS가 실패한다.
  - Neon, Supabase 같은 실제 외부 DB 로그인: 프로토콜만 로컬 PG와 MySQL로 검증했다.
- 보안 리뷰: Critical·High 없음.
  - Medium 수정: SIIT `::ffff:0:0:0/96`을 터널 범위에 추가했다.
  - Low 수정: CA가 있으면 verify-ca를 명시한다. S3 endpoint 경로에서 `..`, `%`, `\`, 공백을 거부한다.
- 다음: 2b-6 Redis, MongoDB, ClickHouse. 2b-7 SQL Server, Oracle, Elasticsearch/OpenSearch.

## (9-5) 2026-12-17 브랜드 Nexus · 공개 사이트를 페이지별로 분리
- 이름: 제품 브랜드를 **Nexus**로 바꿨다(사용자 지정). 코드, DB 역할, realm id는 내부 이름 `udcp`를 그대로 쓴다.
  - Keycloak realm displayName과 메일 발신자 이름을 Nexus로 바꿨다(realm-udcp.json, 로컬 realm).
- 로고: N 한 획이 출발 노드(왼쪽 아래)에서 도착 노드(오른쪽 위)로 이어지는 마크를 블루 그라데이션 타일 위에 올렸다.
  - 워드마크는 Pretendard Bold(OFL)를 윤곽선 path로 변환했다. 텍스트 노드는 없다.
  - 파일: lib/icons.tsx(Logo, Wordmark), public/favicon.svg, public/brand/nexus-{mark,logo}.svg.
- 공개 사이트를 경로별 페이지로 나눴다(pages/site/*, Landing.tsx가 경로에 따라 페이지를 고른다).
  - `/` 홈, `/services/connect` 데이터 연결, `/services/agent` AI Agent(곧 열려요), `/services/automation` 데이터 가공 자동화(곧 열려요), `/integrations` 연결 서비스, `/security` 보안, 그 밖의 경로는 404.
  - 헤더: 서비스 드롭다운(데이터 연결 · AI Agent · 데이터 가공 자동화), 연결 서비스, 보안. 모바일 메뉴가 있다.
  - 푸터: 4열(브랜드 · 서비스 · 알아보기 · 시작하기)과 하단 바.
  - 연결 서비스 섹션: 카테고리 아이콘과 연결 방식을 표시한 타일을 두 줄 마키로 반대 방향으로 흘리고, 곧 열려요 목록을 둔다.
- 규칙 1: 준비 중인 기능에는 모두 '곧 열려요'를 붙였다. 연결 서비스 문구는 "연결 방식을 실제 서버로 검증"으로 한정했다(R2, Wasabi, 호스팅 DB는 서비스별 실제 호출 미검증).
- 검증: tsc와 vite build 통과, oxlint 신규 경고 0. 브라우저에서 1440px(홈, 드롭다운, AI Agent, 데이터 연결)과 390px(모바일 메뉴, 연결 서비스)를 확인했고 가로 넘침은 없었다.

## (9-6) 2026-12-17 로그인 테마 · 서비스 페이지 다듬기
- Keycloak 로그인 테마 `nexus`(infrastructure/keycloak/themes/nexus): 공식 keycloak.v2를 상속하고 CSS, 이미지, 문구만 덮어쓴다.
  - 1024px 이상에서는 왼쪽에 브랜드 패널(블루 그라데이션, 흰 로고, 경로 그림, 태그라인)을 두고, 오른쪽에 폼을 둔다. 모바일은 한 열.
  - Pretendard 서브셋(OFL, 라이선스 동봉), 56px 소프트 입력란, 16px 라운드 버튼을 쓴다. darkMode는 끈다.
  - compose에 테마를 읽기 전용으로 마운트했다. keycloak-sync가 realm에 loginTheme=nexus와 displayName=Nexus를 적용한다.
  - 사고와 복구: kcadm `-s smtpServer.fromDisplayName=...`가 smtpServer 맵 전체를 덮어쓴 것처럼 보여, 저장소 realm 파일의 값으로 즉시 다시 넣었다. 전체 realm JSON에서 host mailpit, port 1025, 발신자 Nexus를 확인했다. 앞으로 맵 필드는 전체 값으로만 갱신한다.
- 서비스 페이지(홈 제외): 가운데 정렬 히어로에 은은한 블루 워시를 깔고, 예시 화면을 창 프레임에 담았다.
  - 헤어라인 기능 그리드(Features), 단계(Steps), 블루 CTA 패널을 공통 블록으로 만들었다.
  - 보안 페이지에 보관소와 활동 기록 예시를 추가하고, 연결 서비스 페이지에 카테고리 바로가기를 넣었다.
  - 홈은 사용자 요청대로 그대로 두었다.
- 검증: tsc와 vite build 통과. 로그인 화면은 1440px과 390px, AI Agent 페이지는 1440px 전체를 캡처해 확인했다.

## (9-7) 2026-12-17 2b-6 Redis(Valkey) · ClickHouse 연결
- Redis 계열(kind=redis): Redis, Upstash Redis, Valkey, Aiven for Valkey.
  - 프로브는 RESP를 직접 구현했다(dbprobe.probe_redis). egress.pin으로 고정한 IP에 우리 소켓으로 접속한다. TLS는 호스트 이름을 검증하고, 자체 CA(ca_pem)를 쓸 수 있다.
  - 보내는 명령은 `AUTH user pass`와 `PING` 두 개뿐이다. 응답이 정확히 `+OK`와 `+PONG`일 때만 CONNECTED로 본다.
  - 10초 전체 데드라인(타이머가 dup한 소켓을 끊는다), 응답 한 줄 4096바이트 상한을 둔다. 평문 서버에 TLS로 접속하면 TLS_FAILED로 분류한다.
  - Redis Cloud 무료 플랜은 TLS가 없어 평문 금지 규칙(허용 목록 밖)에 걸리므로 프리셋에서 뺐다.
- ClickHouse 계열(kind=clickhouse): ClickHouse, ClickHouse Cloud.
  - HTTP 인터페이스로 `SELECT 1`을 보낸다. 자격증명은 헤더(X-ClickHouse-User/Key)에 넣고 URL에는 넣지 않는다. 공용 egress.get을 쓴다.
  - 본문이 정확히 `1`일 때만 CONNECTED로 본다. Code 516/192/194 → AUTH_FAILED, 497 → PERMISSION_DENIED, 81 → VAL.INVALID_CONFIG.
- MongoDB는 보류했다. pymongo는 고정 IP 접속과 SNI 분리를 지원하지 않아 DNS 재바인딩 방어(egress 규칙)를 지킬 수 없다. 자체 OP_MSG와 SCRAM 구현으로 별도 단계에서 진행한다.
- 픽스처: clickhouse/clickhouse-server:25.8(공식 이미지, fixtures 프로필, tmpfs). Redis는 core의 Valkey를 쓴다.
- 보안 리뷰(ecc:security-reviewer, Critical/High 없음) 반영:
  - M1 공용 egress.get: httpx 타임아웃은 동작별이라 느린 TLS·헤더로 데드라인을 넘길 수 있었다. trace 훅으로 소켓을 잡아 15초 타이머가 끊는다. 끊긴 뒤의 EOF도 타임아웃으로 본다.
  - M2 `Accept-Encoding: identity`와 iter_raw로 압축 폭탄이 64KB 상한 전에 풀리지 않게 했다.
  - M3 비밀번호 없는 Redis(`without any password configured`)는 CONNECTED가 아니라 VAL.INVALID_CONFIG다. 키를 검증한 것이 아니기 때문이다.
  - L1·L3 Redis 데드라인을 DNS 전에 시작하고, 접속 직후부터 try로 감싸 fd 누수를 막았다.
  - L4 헤더에 실을 수 없는 ClickHouse 자격증명(제어문자·비ASCII) → VAL.INVALID_CONFIG.
  - L5 CONNECTED는 `X-ClickHouse-*` 응답 헤더가 있을 때만(아무 HTTP 서버나 `1`을 돌려줄 수 있다).
  - 남은 Low: L6 포트 스캔 오라클(테스트 제한 10회/분으로 완화), L7 Redis 6 미만 AUTH username.
- 검증: make test **171 PASS**, 0 SKIPPED.
  - egress: 느린 헤더 → 데드라인 안에 타임아웃, gzip 응답은 풀지 않고 원본 바이트만 받는다.
  - 실제 Valkey: CONNECTED, 잘못된 비밀번호 → AUTH_FAILED, 평문 서버에 TLS → TLS_FAILED.
  - TLS 가짜 서버(자체 서명, IP SAN): ca_pem이 있으면 CONNECTED, 없으면 TLS_FAILED.
  - 오작동 서버: 응답 없음 → TIMEOUT, 끝없는 줄 → 상한, HTTP 응답 → UNEXPECTED.
  - 실제 ClickHouse: CONNECTED, AUTH_FAILED, 없는 DB → VAL.INVALID_CONFIG.
- 미검증: Upstash, Aiven, ClickHouse Cloud 실제 호출(계정 없음). 콘솔 폼의 브라우저 E2E.

## (9-8) 2026-12-17 2b-6b MongoDB 연결
- MongoDB 계열(kind=mongodb): MongoDB, MongoDB Atlas, FerretDB.
  - pymongo는 접속 주소를 스스로 정해(IP 고정·SNI 분리 불가) egress 규칙을 지킬 수 없다. 그래서 필요한 명령 세 개(saslStart, saslContinue, ping)만 OP_MSG로 직접 만든다(udcp/mongoprobe.py).
  - BSON은 보내는 데 필요한 타입만 쓰고, 응답 읽기는 길이·깊이(8)·메시지 64KB 상한으로 막았다.
  - 인증은 SCRAM-SHA-256이다. 서버 서명(v=)이 맞아야만 CONNECTED다. 비밀번호를 모르는 서버는 통과할 수 없다(규칙 1). 반복 횟수는 4096–100000으로 제한해 CPU 폭탄을 막는다. 비ASCII 비밀번호는 SASLprep을 거친다(bidi 규칙은 미적용, 코드에 shortcut 표기).
  - 소켓·TLS·데드라인은 Redis와 같은 dbprobe._dial을 쓴다(이번에 Redis 프로브에서 공통으로 뽑았다).
  - mongodb+srv(Atlas): `srv` 설정이면 `_mongodb._tcp.<host>` SRV를 조회한다. 대상은 조회한 이름의 상위 도메인 아래여야 한다(SRV 규격의 하이재킹 방지). 그 대상을 egress.pin으로 고정한다. srv는 SECRET_BOUND에 넣었다.
  - database는 인증 데이터베이스다(기본 admin). 결과 코드: 18/11 → AUTH_FAILED, Atlas 8000 bad auth → AUTH_FAILED, 13 → PERMISSION_DENIED, 334(SHA-1 전용 사용자) → VAL.INVALID_CONFIG.
- 픽스처: mongo:8.0(공식 이미지, fixtures 프로필, tmpfs, 포트 27018). MONGO_FIXTURE_PASSWORD는 make env가 만든다.
- dnspython을 명시 의존성으로 올렸다. email-validator가 이미 끌어오던 것이라 새 패키지는 없다.
- 콘솔 폼: MongoDB 종류, mongodb+srv 토글(켜면 포트 칸이 숨는다), 인증 데이터베이스(선택). 사이트 Connect·연결 서비스 페이지에 MongoDB 방식을 추가하고 '곧 지원'에서 뺐다.
- 보안 리뷰(ecc:security-reviewer): Critical/High 없음. 거짓 CONNECTED 경로도 없음.
  - 반영 M1: getaddrinfo가 데드라인을 무시했다. egress.pin이 DNS를 별도 스레드로 돌리고 최대 5초(DNS_TIMEOUT)만 기다리게 했다. 모든 DB 프로브와 REST에 적용된다.
  - 반영 L3: 자격증명의 짝 없는 서로게이트 → UNEXPECTED가 아니라 VAL.INVALID_CONFIG.
  - 보류: 공개 접미사 상위 도메인(x.co.uk) SRV — 호스트는 테넌트가 직접 고른 곳이라 자격증명이 테넌트가 지목한 곳 밖으로 가지 않는다. SRV 조회로 내부 DNS 존재 여부를 알 수 있는 점 — 기존 호스트 조회와 같은 수준이다. 사용자 이름 SASLprep — MongoDB 드라이버 규격은 사용자 이름을 prep하지 않는다.
- 검증: make test **191 PASS**, 0 SKIPPED.
  - 실제 MongoDB 8.0: CONNECTED, 틀린 비밀번호·없는 사용자·다른 인증 DB → AUTH_FAILED, 평문 서버에 TLS → TLS_FAILED.
  - 가짜 서버: 무응답 → TIMEOUT, HTTP 응답 → UNEXPECTED, SCRAM 없는 ok → UNEXPECTED, 위조한 서버 서명 → UNEXPECTED, 반복 1억 → 거절.
  - 단위: SRV 상위 도메인 규칙, SASLprep(RFC 4013 예), BSON 왕복, 무작위 바이트 300건(hypothesis)에서 정해진 예외로만 실패.
- 미검증: Atlas·FerretDB 실제 호출(계정 없음), 실제 SRV 조회, TLS 성공 경로(dbprobe._dial은 Redis TLS 테스트로 검증), 콘솔 폼의 브라우저 E2E.

## (9-9) 2026-12-17 서비스 로고 · 페이지 디자인 · Google 전용 로그인 페이지
- 로고: Simple Icons 16.41.0(CC0 데이터)에서 필요한 25개 경로만 src/lib/brands.ts로 옮겼다(새 의존성 없음). 상표는 각 소유자의 것이고, "연결된다"는 표시로만 쓴다.
  - Simple Icons에 없는 브랜드는 기억으로 다시 그리지 않고 중립 이니셜 타일로 둔다: AWS(S3), Oracle, OpenAI, Slack, Microsoft(SQL Server), Valkey, Aiven, YugabyteDB, Tigris, Storj, Firecrawl, Bright Data. 공식 로고를 쓰려면 각 브랜드 가이드에서 받은 파일과 사용 조건을 확인해야 한다.
  - 흰 바탕 대비가 3:1 미만인 색(Neon, Supabase, Cloudflare, Upstash, ClickHouse)은 짙은 타일 위에 둔다.
  - 적용: 사이트 서비스 타일(홈 마키, 연결 서비스), Connect 방식별 서비스 칩, 곧 열려요 목록(회색조), 콘솔의 연결 목록과 서비스 선택 목록.
- 페이지: 공통 Features를 같은 크기 카드 격자에서 "왼쪽 고정 제목 + 오른쪽 줄 목록"으로 바꿨다. Connect·Agent·Automation·Security에 함께 적용되고, 7개 방식의 외톨이 카드도 사라졌다.
- 로그인: /login 페이지(왼쪽 브랜드 패널, 오른쪽 "Google로 계속하기" 하나). 헤더의 로그인·무료로 시작하기, 로그인 없이 /app 진입은 모두 이 페이지로 온다. next는 /app 경로만 허용한다(열린 리디렉트 방지).
  - 서버 쪽 정책은 그대로다(ADR-0008, keycloak-sync): 운영은 Google만, 개발에서 Google 키가 없을 때만 Keycloak 비밀번호 폼이 보인다.
- 검증: tsc·vite build 통과, oxlint 경고 4건(기존). 브라우저 확인: /login 1440·390, Connect 전체 화면.
- 미검증: 실제 Google 로그인(GOOGLE_CLIENT_ID/SECRET 없음 → SKIPPED).

## (9-10) 2026-12-17 실제 계정·키 확인 목록 · 2b-7 SQL Server
- 계정·API 키가 있어야 확인할 수 있는 항목을 docs/operations/live-verification.md 한곳에 모았다(DB 11, 파일 저장소 9, API 9, 플랫폼 설정 3). 서비스 키는 콘솔(Vault)로, 플랫폼 키(Google OAuth 등)는 `.env`로 넣는다.
- SQL Server 계열(kind=sqlserver): SQL Server, Azure SQL Database.
  - 드라이버(pymssql, pytds, ODBC)는 소켓을 스스로 열어 egress 규칙을 지킬 수 없다. 그래서 TDS 7.4 PRELOGIN과 LOGIN7만 직접 만든다(udcp/mssqlprobe.py).
  - TLS는 TDS 방식대로 PRELOGIN 패킷 안에서 핸드셰이크한다(ssl.MemoryBIO). 검증은 다른 프로브와 같은 기본 컨텍스트(시스템 루트 또는 연결의 CA, 호스트 이름)다. dbprobe._dial에 tls=False를 추가해 소켓·데드라인만 공유한다.
  - verify-full에서 서버가 암호화를 못 하면(NOT_SUP/OFF) 비밀번호를 보내지 않고 TLS_FAILED다. disable은 허용 목록의 내부 주소만이고, 그때 서버가 암호화를 요구하면 VAL.INVALID_CONFIG다.
  - CONNECTED는 LOGINACK이 있고 ERROR가 없으며 DONE 상태에 오류 비트가 없을 때만이다. 오류 번호: 18456 등 → AUTH_FAILED, 4060·40532 → VAL.INVALID_CONFIG, 916·40615(Azure 방화벽) → PERMISSION_DENIED.
  - 알려진 한계(코드에 shortcut): Azure SQL의 Redirect 라우팅 응답은 따라가지 않는다(Azure 안의 클라이언트에만 해당). 지금은 NET.UNEXPECTED_RESPONSE다.
- 픽스처: mcr.microsoft.com/mssql/server:2022-latest(Microsoft 공식 이미지, Developer 에디션, fixtures 프로필). compose에 ACCEPT_EULA=Y를 넣었다. Developer 에디션은 개발·테스트 용도로만 쓸 수 있다. 비밀번호는 SQL Server 복잡도 규칙에 맞게 make env가 만든다.
- 보안 리뷰(ecc:security-reviewer): Critical/High 없음. 반영: DONE 토큰 길이 확인과 오류 비트 검사, 18486(계정 잠김) 매핑. 보류: _dial(tls=False) 호출자 강제(호출자는 mssqlprobe 하나뿐), 핸드셰이크 중 레코드 분할 시 데드라인까지 대기(이미 10초로 제한).
- 검증: make test **213 PASS**, 0 SKIPPED.
  - 실제 SQL Server 2022: CONNECTED, 틀린 비밀번호·없는 사용자 → AUTH_FAILED, 없는 DB → VAL.INVALID_CONFIG(4060), 자체 서명 인증서 → TLS_FAILED.
  - TDS 안 TLS 핸드셰이크 + 암호화된 LOGIN7: 인증서 신뢰만 테스트에서 풀고 CONNECTED·AUTH_FAILED 확인.
  - 가짜 서버: 무응답, TDS 아님, 암호화 강요, 암호화 불가(다운그레이드 거부), LOGINACK 없음, DONE 오류, 잘린 DONE, Azure 방화벽 40615. 단위: LOGIN7 배치, 긴 비밀번호 패킷 분할, 토큰 파서 무작위 300건.
- 콘솔 폼·사이트: SQL Server 종류(데이터베이스 선택, 비우면 master), Connect·연결 서비스 페이지에 SQL Server 방식 추가, '곧 열려요'에서 뺐다. 로고는 Simple Icons에 없어 이니셜 타일이다.
- 미검증: Azure SQL 실제 호출(계정 없음), 공인 인증서를 쓰는 SQL Server에 verify-full로 접속.

## (9-11) 2026-12-23 비판적 점검 · 2단계 보안 잔여(키 만료, 키링 시작 검사, SNI 테스트)
- 환경 복구: 저장소가 `~/Documents/CDP`에서 `~/AX-Data-Orchestrator`로 옮겨졌고 `.env`와 `.local/`이 없었다. 실행 중인 스택은 예전 경로 기준이었다.
  - `make env`로 새로 만든 뒤, 볼륨에 이미 들어간 값(PG 관리자·롤 비밀번호, Keycloak DB·관리자·테스트 클라이언트, Grafana)만 실행 중인 컨테이너 설정에서 화면 출력 없이 옮겼다. 볼륨은 지우지 않았다.
  - Vault KEK는 새로 만들었다. 예전 개발용 연결의 키는 더 이상 열 수 없다(개발 데이터, 연결을 다시 만들면 된다).
- 키 만료(04: NOT_CONFIGURED [secret.expired])
  - 마이그레이션 0007: `secret_versions.expires_at`(선택). udcp_app은 status만 UPDATE할 수 있어 버전마다 고정이다. 왕복(0006 ↔ 0007) 확인.
  - API: 키 입력에 `expires_at`(시간대 필수, 미래, 10년 이내). 목록에 `secret_expires_at`. 봉인되는 비밀에는 들어가지 않는다.
  - 연결 확인 시 만료된 키는 쓰지 않는다. 모든 버전을 파기하고 NOT_CONFIGURED로 전이하고 감사(`secret.expired`)를 남긴 뒤 커밋하고 AUTH.EXPIRED를 돌려준다. 외부 호출은 0회다.
  - 콘솔: 키 입력란 아래 '키 만료일(선택)', 목록에 '키 만료 D-n'.
  - shortcut: 만료를 미리 감지하는 스케줄러는 없다. 지금 키를 쓰는 곳은 연결 확인뿐이라 사용 시점 검사로 충분하다. 3단계 워커가 생기면 `udcp_system` 주기 작업으로 옮긴다.
- 키링 시작 검사: 앱 시작(lifespan)에서 자기 환경 키링을 읽고, 다른 환경의 `UDCP_VAULT_KEYS_*`가 프로세스에 보이면 기동을 거부한다. 첫 키 저장 때 500이 나던 것을 기동 실패로 앞당겼다.
- SNI 검증 테스트(test_egress_tls.py): 고정한 IP로 접속해도 인증서는 테넌트가 준 호스트 이름으로 검증한다. 다른 이름의 인증서와 고정 IP(127.0.0.1)용 인증서는 모두 hostname mismatch로 거부된다. 테스트 CA만 신뢰 목록에 넣었다.
- 보안 리뷰(ecc:security-reviewer): Critical/High 없음.
  - 반영 M1: 만료된 연결을 동시에 확인하면 FOR SHARE 잠금 승격으로 데드락이 날 수 있었다. 연결 확인의 첫 조회를 FOR UPDATE로 바꾸고 두 스레드 테스트를 추가했다.
  - 반영 Low: 만료일은 최소 5분 뒤부터 받는다(저장 직후 확인이 바로 실패하지 않게). CONNECTED 상태에서도 만료 전이가 되는지 테스트했다. 콘솔 안내에 '그날 자정 전까지 쓴다'를 명시했다.
  - 보류 M2: 키를 여는 곳이 연결 확인 하나뿐이라 공용 헬퍼와 만료 스케줄러는 3단계 워커와 함께 만든다(위 shortcut).
  - 보류 M3: 시작 검사는 lifespan에서만 돈다(`--lifespan off`나 별도 워커는 건너뛴다). 워커 프로세스를 만들 때 같은 검사를 넣는다. APP_ENV 기본값(development)도 그때 필수로 바꾼다.
- 검증: make test **227 PASS**, 0 SKIPPED. make verify 25 PASS. 콘솔 build 통과, oxlint 경고 4건(기존).
- 미검증: 콘솔 만료일 입력의 브라우저 E2E.

**비판적 점검 (결정 필요)**
- 가장 큰 공백은 3단계 데이터 코어다. 커넥터 10종은 연결 확인만 하고 데이터를 한 줄도 읽지 않는다. outbox 테이블에 이벤트가 쌓이지만 relay가 없고, job 디스패처·reaper·워커 프로세스가 없다. 커넥터를 더 늘리기보다 3단계를 먼저 시작해야 제품 가치(가공 → 표)가 생긴다.
- reveal(키 열람)은 AGENTS.md Hard rule 2(비밀은 브라우저로 가지 않는다)와 충돌한다. 지금처럼 키는 쓰기 전용으로 두고 로드맵에서 reveal을 빼는 쪽을 권한다. 4-eyes는 연결 승인·운영 키 회전에만 쓴다.
- 보안 문서의 역할(integration_engineer, security_officer 등)과 구현 역할(owner/admin/editor/viewer)이 다르다. 문서를 구현에 맞출지, 역할을 추가할지 정해야 한다.
- 연결 확인 횟수 제한은 프로세스별이다(코드에 shortcut). API를 여러 워커로 띄우기 전에 Valkey로 옮겨야 한다.
- 운영(production)은 KMS 어댑터가 없어 기동할 수 없다(의도된 차단). 출시 전에 필요하다.

## (10) 2026-12-23 결정 반영 · 3a 워커(디스패처, reaper, 키 만료 스윕)
**사용자 결정**: 권장안대로 진행한다.
- 키는 쓰기 전용이다. reveal(키 열람)은 두지 않는다(Hard rule 2). security-architecture §2, ERD, 로드맵에서 뺐다. 4-eyes는 연결 승인·운영 키 회전에만 남긴다.
- 역할은 구현에 맞춘다: owner, admin, editor, viewer. 세분화가 필요하면 역할 대신 리소스 grant로 더한다(security-architecture §2).
- 3단계를 워커부터 시작한다.

**한 일**
- `udcp/worker.py`(`make worker`, udcp_system으로 접속, API 프로세스와 분리)
  - 디스패치: 실행할 때가 된 QUEUED job을 `FOR UPDATE SKIP LOCKED`로 하나 점유한다. INITIALIZING 전이와 lease(60초)·attempt 증가를 한 트랜잭션에서 한다. 핸들러가 있는 kind만 가져가므로 버전이 다른 워커끼리 큐를 나눠 쓸 수 있다.
  - 실행 중 상태 쓰기는 모두 `lease_owner = me and lease_until > now()`로 펜싱한다. lease를 잃은 워커는 결과를 쓰지 못하고 LEASE_LOST로 끝난다. heartbeat가 20초마다 lease를 늘린다.
  - 결과: UdcpError는 카탈로그의 retryable로 RETRYING/FAILED를 정한다. 모르는 예외는 시도 횟수가 남으면 재시도한다. result에는 오류 코드와 예외 타입 이름만 남기고 메시지는 남기지 않는다. 재시도 백오프는 5초에서 두 배씩, 최대 5분.
  - reaper(30초 주기): lease가 끝난 INITIALIZING/RUNNING → RETRYING(시도 소진 시 FAILED), 사유 RECOVERY.LEASE_EXPIRED. 때가 된 RETRYING → QUEUED.
  - 키 만료 스윕: 만료된 current 키를 테넌트와 상관없이 파기하고, 연결을 NOT_CONFIGURED로 전이하고, 감사(`secret.expired`, 주체 system:worker)를 남긴다. 리뷰 M2(스케줄러 없음)를 해결했다.
  - 시작할 때 API와 같은 키링 검사를 한다(리뷰 M3). `APP_ENV`는 이제 기본값이 없다. 빠지면 import 단계에서 기동을 거부한다.
- DB 리뷰(ecc:database-reviewer): Critical 없음.
  - 반영 H4: 만료 스윕이 조회와 잠금 사이에 커밋된 키 교체를 보지 못하면 **새 키까지 파기**할 수 있었다. 잠금 뒤 같은 버전이 아직 current이고 만료됐는지 다시 확인하고, 그 버전 이하만 파기한다. 테스트 추가.
  - 반영 H2·H3: heartbeat가 DB 일시 오류로 멈추면 실행 중인 job이 다른 워커에 넘어가 중복 실행될 수 있었다. heartbeat와 메인 루프가 예외를 기록하고 계속 돈다.
  - 반영 M1·M2·M3·M5·M6: 실패한 행은 그 회차에서 건너뛴다(뒤 행 굶김 방지, 정렬 고정). heartbeat는 실행 중 상태일 때만 lease를 늘린다. 핸들러는 payload가 아니라 Job을 받는다(테넌트는 job.tenant_id만 믿는다). 만료 조회 인덱스(마이그레이션 0008, 왕복 확인). 스윕은 별도 스레드에서 돈다.
  - 반박 H1: system_engine()은 이미 @cache라 엔진을 매번 만들지 않는다. M4: 0002에서 디스패치 인덱스를 (priority, next_attempt_at)으로 이미 바꿨다.
  - 남은 것: 테넌트 간 공정성이 없다(한 테넌트의 대량 job이 다른 테넌트를 밀어낼 수 있다). 핸들러에 취소 신호를 주지 않는다. 실제 핸들러가 생길 때 다룬다.
- 검증: make test **238 PASS**, 0 SKIPPED(워커 11건: 성공 경로와 전이 이력, kind 필터, 재시도·백오프·재큐·시도 소진, 재시도 불가·예상 밖 예외, lease를 잃은 워커의 쓰기 차단, reaper, 동시 점유 3스레드 중복 0, 만료 스윕, 교체 경합, heartbeat 일시 오류). `make worker` 실제 기동 확인(핸들러 0개). 테스트 뒤 잔여 job·테넌트 0.
- 아직 없는 것(정직 표기): 등록된 실제 핸들러가 없다. 다음 단계는 첫 실제 job인 "연결 → RAW(S3 불변) 적재"다. outbox relay는 소비자(SSE 등)가 생길 때 만든다. deadline_at → TIMEOUT, 체크포인트, DLQ도 남았다.

## (11) 2026-12-23 데이터 비서 흐름 (니즈 → 리서치 → 연결 → 데이터셋 → 방향 제안)
**사용자 요청**: "1. 채팅으로 원하는 내용을 기입 2. 분석 3. 외부, API, OPENAPI 등 리서치 4. 데이터 파이프라인 및 연결 5. 1번의 원하는 니즈의 활용용 데이터를 제공 6. 3번의 각각 모든 데이터를 확인 후, 더 좋은 방향성을 제공". 추가: "1번 대화는 기능중 하나고, 이건 유로 플랜일 경우에만 사용 가능하게, 2번은 시작할때 튜토리얼 같은거 알려주는 UI 가 있어야해".
- 해석: 대화는 pro 플랜 전용 기능이다. 같은 흐름을 모든 플랜이 화면으로 쓸 수 있다. 처음 들어오면 단계 안내(튜토리얼)를 띄운다.

**한 일**(설계: docs/architecture/12)
- 마이그레이션 0009: `tenants.plan`(free/pro), `briefs`, `datasets`, `dataset_versions`(앱 롤은 추가만 가능). 셋 다 RLS FORCE이고 복합 FK로 테넌트를 고정한다. 왕복을 확인했다.
- `research.py`: OpenAPI 3.x·Swagger 2.0 분석, 니즈 커버리지 순위, 연결 초안.
- `profile.py`: 행 평탄화, 열 프로필, 방향 제안.
- `storage.py`: S3 write-once.
- `datasets.py`: 니즈·데이터셋 API, 적재 핸들러, 미리보기, CSV.
- `assistant.py`: Claude Messages API 도구 루프. pro 전용이고, 쓰기는 제안만 한다. 서버 측 거절 폴백을 켰다.
- 콘솔:
  - 데이터셋 화면: 니즈, 리서치, 데이터셋, 방향 제안
  - AI 비서 화면: 무료 플랜에는 안내를 보여 준다.
  - 첫 방문 튜토리얼: 5단계이고, 메뉴의 "사용 방법"으로 다시 볼 수 있다.
  - 홈 체크리스트에 데이터셋 단계를 넣었다.
- 보안 리뷰(ecc:security-reviewer) 반영:
  - H1: AI로 가는 열 표본·문자열 min/max를 뺐다. 표본 행은 안전 열만 보이게 기본 차단한다.
  - H2: YAML 별칭 거부, 1MB 상한, `str()` 펼침 제거.
  - M3: 깊은 중첩과 이상한 모양은 `VAL.INVALID_SPEC`/`DATA.NO_RECORDS`로 바꾼다.
  - M4: 비서 시간당 30회 한도.
  - M5: 데이터셋당 적재 하나.
  - M6: 감싸기 이스케이프, 모든 도구 결과를 감싼다.
  - M7: `research.fetched` 감사, 비서 감사에 보낸 데이터셋·호스트를 남긴다.
  - L8: 제안을 같은 모델로 검증한다.
  - L10: CSV 숫자를 보존한다.
  - L11: allOf 20개 상한.
  - 남김: L9는 의도대로 뷰어도 읽기·내보내기를 할 수 있다. L12 S3 object lock은 운영 버킷 정책에서 다룬다. L13은 경로의 쿼리를 허용하는 것이 의도다. 토큰 예산은 결제가 생길 때 다룬다.
- 검증:
  - make test **265 PASS**, 0 SKIPPED.
  - 콘솔 build 통과. oxlint 경고는 기존 4건 그대로다.
  - `make worker` 기동 확인(kinds=['dataset.ingest']). make types 재생성.
- 정직 표기:
  - 실제 AI 호출은 **SKIPPED**다(ANTHROPIC_API_KEY 없음). 비서 테스트는 로컬 가짜 Messages 서버(**mock**)다.
  - 브라우저에서 화면을 직접 눌러 보지 않았다.
  - 플랜 변경 화면은 없다. 지금은 DB에서 바꿔야 한다.

## (12) 2026-12-23 데이터 브라우저, 메뉴 재구성, 개발 로그인, 로고, 커스텀 드롭다운
- 데이터셋 = 연결된 데이터 모아 보기 (사용자 지시: 니즈·API 기능이 아니라 실제 연결 데이터를 모아 보는 화면).
  - `udcp/browse.py`: `GET/POST /api/v1/connections/{id}/catalog`. 연결 테스트와 같은 로그인·egress pin·TLS·마감 시간 위에서 고정 읽기 전용 목록 쿼리를 보낸다.
    - Postgres/MySQL/SQL Server/ClickHouse: 스키마·테이블·열. Postgres 열 목록은 information_schema 기준이라 권한 있는 테이블만 나온다.
    - MongoDB: DB·컬렉션.
    - Redis: 키 공간 수와 db0 키 샘플 100개.
    - S3: 최상위 폴더와 객체. 정규식 파싱이라 XML 엔티티를 쓰지 않는다.
    - HTTP: 기본 주소와 데이터셋 경로. 외부 호출은 하지 않는다.
  - 마이그레이션 0010: `connections.catalog/catalog_at`. udcp_app에는 이 두 열의 update 권한만 준다. 설정이 바뀌면 캐시를 지운다. 새로 고침은 편집자만, 조회는 멤버 누구나 할 수 있다. 감사 로그 `connection.catalog_refreshed`에는 개수만 남긴다.
  - SQL Server 프로브에 SQL batch와 NVARCHAR 행 리더(`_query`)를 추가했다. 알 수 없는 토큰이나 타입이 오면 실패로 닫는다.
  - 테스트 `tests/test_browse.py`는 실제 픽스처 7종을 대상으로 15개 모두 통과했다. 전체 `make test` 281 통과.
- OpenAPI 리서치를 데이터셋에서 데이터 연결 화면의 'OpenAPI로 연결' 카드로 옮겼다. 데이터셋 화면의 니즈 폼과 API 경로 데이터셋 폼은 뺐다. 니즈(briefs) API는 그대로 두었고 AI 비서가 쓴다.
- 메뉴: 시작/데이터/AI 분석/관리 카테고리로 나누고 메뉴마다 용도 한 줄을 붙였다. '사용 방법' 버튼은 없앴다. 튜토리얼은 첫 실행 때만 뜨고 같은 메뉴 정의로 카테고리별 단계를 보여 준다(`udcp.tutorial.v2`).
- 정직 표기:
  - 브라우저에서 확인한 것: 튜토리얼, 메뉴, 로컬 Postgres 목록, OpenAPI 카드.
  - 로컬 Postgres 목록은 API를 `UDCP_EGRESS_ALLOWLIST=127.0.0.1:15432`로 띄워서 확인했다. 기본 설정에서는 사설 주소를 막는다(설계대로).
  - 남은 일: AI 비서 채팅 UI 재설계, '곧 열려요' 커넥터(GraphQL·웹훅·MCP·Oracle·Elasticsearch).

## (13) 2026-12-23 — 테이블 관계·튜닝, 에이전트, 구독(결제), 기기 관리, 연결 가이드, 화면 상태
- 테이블 용도 추정(browse.purpose)과 관계 뷰(TableView): 외래키 들어오는/나가는 표, 삭제 규칙별 영향, 연쇄 삭제 범위. 휴대폰에서는 세로 목록.
- 최적화·보안 튜닝(tuning.py): Postgres 점검 → 소유자·관리자가 '적용'을 입력해야 실행. 서버가 다시 점검해서 일치하는 항목만, 되돌리는 SQL 함께. 테스트: test_tuning 2개(실제 DB).
- 'AI 비서' → '에이전트'. 채팅형 전체 화면, 연결·카탈로그에서 뽑은 추천 질문. 실제 AI 호출은 ANTHROPIC_API_KEY가 없어 SKIPPED.
- 구독(billing.py, 마이그레이션 0011): subscriptions(상태 머신 PENDING/ACTIVE/PAST_DUE/CANCELED, guard_state), payments(기록 전용), ai_usage(월 사용량, 원자적 차감).
  - 토스페이먼츠 자동결제: authKey → billingKey(볼트로 봉인) → 첫 결제 → ACTIVE. 갱신·실패(3회 후 해지)·해지 예약은 워커.
  - tenants.plan은 워커(udcp_system)가 구독 상태에서 맞춘다. API는 쓰지 않는다.
  - 키 없음: development는 provider 'mock'(화면·기록에 '모의' 표기, 돈 이동 없음), 그 외 환경은 BILLING.NOT_CONFIGURED(SKIPPED).
  - 테스트: test_billing 4개(모의 결제·갱신·해지·플랜 반영·쿼터·미설정). 실제 토스 호출은 키가 없어 SKIPPED(검증 안 됨).
  - 브라우저: 모의 결제 → 약 6초 뒤 프로 플랜 반영 확인.
- 보안·기기 관리(/me/devices, /me/sessions/{id}): 사용자 본인 토큰으로 Keycloak Account API 중계(관리자 자격 없음). 테스트 1개(실제 Keycloak).
- 공개 사이트 /docs: 커넥터별 연결 가이드와 FAQ. 내용은 probe/browse 코드 동작에 맞춰 작성.
- 화면 상태: 공통 Skeleton/Empty/ErrorBox(다시 시도), 페이지 오류 가드, 없는 주소·권한 없음 화면. 로딩 중 '0명'/'연결 없음'이 잠깐 보이던 문제 수정.
- 레이아웃: 콘솔 본문 grid 열이 내용 따라 늘던 문제(모바일 가로 넘침) 수정, 페이지 이동 시 스크롤 맨 위로.
- 검증: make test 289 passed, npm run build 성공, oxlint 경고만(set-state-in-effect 등).

## (14) 2026-12-23 — P0: 에이전트 DB 조회, 결제 보안 수정, 분산 제한, 카드 변경·영수증, 약관, KMS 어댑터, CSP
- 보안 리뷰(ecc:security-reviewer) 반영: confirm은 행 잠금 아래에서 상태 재확인 후 결제(중복 결제·롤백 방지), 주문번호 결정적(재시도 시 Toss Idempotency-Key 재사용), httpx 로그 WARNING(빌링키 URL 노출 차단), 미결제 구독은 수동 플랜을 내리지 않음, 0012로 udcp_app INSERT 열 제한·plan UPDATE 회수, mock 구독은 development 밖에서 결제 거부, 포기한 결제의 키 파기, 튜닝 적용 전 시작 감사 + sql/rollback 기록, 기기 relay 404→VAL.NOT_FOUND.
- 에이전트 도구 get_catalog, query_connection(Postgres 계열만, 한 문장, read-only 세션 5초, stream으로 100행, PII·소량 문자열 마스킹, 감사에 connections_queried). 실제 로컬 Postgres로 검증.
- 호출 제한을 Valkey로(udcp/ratelimit.py, t:{tid}:rl:*, 장애 시 프로세스 창으로 폴백). 실제 Valkey로 검증.
- 카드 변경(/billing/card, /card/confirm; PAST_DUE면 즉시 재시도), 결제별 영수증 링크(0013 receipt_url). mock으로만 검증, Toss 실호출 SKIPPED.
- 공개 /terms /privacy /refund(초안, 사업자 정보 자리표시자), 푸터 사업자 정보, 가입 동의 문구.
- 고정 출구 IP: EGRESS_IPS → 공개 /api/v1/meta/egress → 연결 가이드·DB 연결 모달 표시. 실제 고정 IP는 인프라 결정 대기.
- vault Transit 어댑터(OpenBao/Vault Transit API, kek_id transit:<key>, AAD=associated_data, rewrap으로 키링→Transit 이전). MOCK Transit 서버로만 검증, 실제 OpenBao/KMS SKIPPED.
- 콘솔 프로덕션 빌드에 CSP(meta) 추가. vite preview에서 위반 없음 확인.
- make test 299 PASS, tsc·build OK. 남음: SSH 터널(또는 온프렘 에이전트), BFF 세션, 배포·백업·알림, MySQL 조회, Google·Toss·Anthropic 실검증(키 필요).

### (15) 2026-12-23 — REST API 연결 통합, 에이전트 키 없음 에러 분리, 튜닝 REVOKE 오탐
- "OpenAPI 문서로 연결"을 REST API 양식 안의 '문서로 자동 채우기'로 합침(Swagger Petstore 실문서로 채우기 확인). 프리셋 이름 "REST API", 코드 아이콘.
- ANTHROPIC_API_KEY 없음은 AI.NOT_CONFIGURED(관리자 문의, 재시도 없음)로 분리. 실제 Anthropic 호출은 여전히 SKIPPED(키 없음).
- 튜닝: 다른 역할이 준 권한의 REVOKE는 경고만 내고 바뀌지 않음 → 적용 후 재스캔해 남아 있으면 PERM.DENIED로 기록(테스트 추가).
- 진행 중: 워크스페이스 삭제(0014_tenant_lifecycle.py 작성, 미적용). API/워커/화면 미구현.
- 데이터셋 표 보기: 연결 관계 그림 대신 ERD 카드(PK/FK/IX, 타입, 열마다 쉬운 말 설명은 이름·타입 추정, 이어진 표 한 문장). Postgres 열 목록을 information_schema → pg_attribute로 바꿔 권한 없는 표도 구조(이름·타입)는 보임(값은 읽지 않음).
- 워크스페이스 삭제 진행 중: tenant 상태 머신·TENANT.DELETION_SCHEDULED·auth.tenant_any 추가(0014 미적용이라 동작 변화 없음). make test 301 PASS.

### (16) 2026-12-23 — P1: 워크스페이스 삭제·계정 삭제, ERD 설명 패널
- 워크스페이스 삭제: 0014(tenant 상태 머신 ACTIVE→DELETION_SCHEDULED→DELETED, 7일 유예), 소유자+slug 입력, 유예 중 모든 API 409 TENANT.DELETION_SCHEDULED·작업 미실행·갱신 결제 중지, 복구 시 삭제가 멈춘 갱신만 재개. 워커 purge_tenants: S3 객체·연결·키·데이터셋·멤버 삭제, 구독 해지+키 파기, 결제·감사·AI 사용량은 보존, 이름·slug 익명화 묘비. 실DB 테스트.
- 계정 삭제: DELETE /me(살아 있는 워크스페이스의 유일한 소유자면 TENANT.LAST_OWNER) → Keycloak kc_action=delete_account. keycloak-sync 5단계 실제 적용(OK). Keycloak 화면 자체의 실제 삭제 클릭은 미확인.
- 보안 리뷰 반영: 복구 시 갱신 재개, 삭제 예정 워크스페이스 작업 미실행, 탈퇴 시 복구 불가 안내. 미해결: Keycloak 계정 화면에서 바로 탈퇴하면 소속이 남는 문제(관리자 권한 없이 감지 불가), 결제사 쪽 빌링키 폐기(Toss 연동 후).
- 데이터셋 ERD: 행 안 설명 제거, 오른쪽 설명 패널(쉬운 말 설명·담는 값·이어진 표). 행 미리보기는 사용자 요청으로 제거.
- make test 306 PASS, build OK.

## 2026-12-23 (17) 예약 동기화 · 에이전트 DB 변경 · 데이터 진단 리포트 · 가이드 분리
- 예약 동기화: 0015(datasets.sync_every_hours 1/6/24, next_sync_at), PUT /datasets/{id}/schedule(편집자), 워커 sync_datasets(ACTIVE 워크스페이스, 진행 중 적재 있으면 건너뜀, 다음 시각은 지금 기준). 데이터셋 상세에 '자동 새로고침' 선택.
- 에이전트 DB 변경: propose_sql 도구(제안만) → 콘솔 SqlCard에서 소유자·관리자가 정확한 문장 확인 + '실행' 입력 → POST /connections/{id}/sql. 연결 계정 권한으로 한 문장만(prepare=True, 다문장은 서버가 거부), 위험 문장(DROP/TRUNCATE/WHERE 없는 DELETE·UPDATE) 경고, 감사 sql_started/sql_executed(redact). Postgres 계열만.
- 원인 기록: '로컬 Postgres' 연결은 UDCP 자체 메타 DB를 읽기 전용 계정으로 붙인 것이라 변경이 거부됨(코드가 막은 것 아님). 진단은 이제 소유자가 아니면 미리 OWNER_REQUIRED로 표시.
- 데이터 진단(구 최적화·보안 튜닝): 적용 기능 UI 제거(사용자 요청), 최적화·고도화·튜닝·보안 4관점(쓰이지 않는 인덱스, 변경 시각 열, 큰 표 파티셔닝 추가), 관점·항목별 접기, 리포트 PDF(브라우저 인쇄 → PDF 저장, 라이브러리 없음). 적용 API(/tuning/apply)는 남아 있으나 UI에서 쓰지 않음.
- 연결 가이드: /docs(시작하기), /docs/databases, /docs/storage, /docs/api, /docs/security, /faq 별도 페이지.
- make test 308 PASS, tsc·build OK.
- 보안 리뷰 반영: 빈 SQL 422, 위험 판정을 '확인된 안전 문장 외 전부 경고'로 바꿈(주석·문자열·$$ 제거 후 판정), 감사 로그 문자열 값 가림, AI 설명 '검증되지 않음' 표시, 위험 문장은 연결 이름 입력. 미반영: 승인을 서버에서 제안과 묶기(토큰 인증이라 CSRF 없음, 관리자는 같은 계정 권한을 이미 가짐), 하향된 플랜의 예약 동기화, 실패 반복 시 예약 자동 해제.
- (18) P0 마무리 2026-12-23: BFF 세션(ADR-0010 개정) — 브라우저 토큰 제거, HttpOnly 쿠키, Valkey 봉인 저장, CSRF 헤더, Keycloak 세션 서버 종료, oidc-client-ts 제거. 로컬 OpenBao Transit 실제 검증(fixtures 프로필). make test 316 PASS, make verify 26 PASS, build OK. 미확인: backchannel logout 실제 전달(dev 네트워크상 불가).
- (19) 2026-12-23: 남은 P0 결정을 ADR-0012로 기록(SSH 터널 우선, 단일 VM 공인 IP를 출구 IP로, 무료 VM+compose, 매일 pg_dump 2곳+복구 리허설, Grafana 알림, 같은 서버 OpenBao). 키: ANTHROPIC_API_KEY 설정, 인증 200 확인, 대화 호출은 크레딧 부족 400(미연결). 토스 결제위젯 문서 키는 자동결제 API에서 NOT_FOUND_MERCHANT라 넣지 않음(dev는 mock 유지). Google 값은 OAuth 클라이언트가 아닌 API 키라 넣지 않음.
- (20) 2026-12-23: 에이전트 멀티 AI — Claude + OpenAI 호환(OpenAI, Gemini, Grok, 직접 지정 서버) 같은 도구 루프, GET /assistant/models(실제 모델 목록, 10분 캐시), 에이전트 화면 'AI 모델' 선택(브라우저에 기억), 감사 로그에 사용 모델 기록. 테스트는 가짜 서버 MOCK(test_assistant 9 PASS). 실제: Anthropic 모델 목록 호출 성공, 대화는 크레딧 부족. 다른 Provider 키 없음(SKIPPED).
- (21) 2026-12-23: 데이터셋 '연결된 데이터'에 목록/다이어그램 전환 — 표 상자와 외래 키 선(pages/Diagram.tsx, 라이브러리 없음), 폭 맞춤·확대/축소·크게 보기, 상자 누르면 표 상세. 브라우저 확인(로컬 Postgres 표 19, 관계 23). 앞 80개 표까지만 그림.
- (22) 2026-12-23: Google OAuth 클라이언트 적용(.env, make keycloak-sync: identity provider google created). 실제 흐름: /api/v1/auth/login → Keycloak → broker → accounts.google.com 로그인 화면 200(client_id 일치, redirect_uri 127.0.0.1:18080 broker endpoint, mismatch 없음). dev-login 404(Google 설정 시 꺼짐). 사람이 Google 계정으로 끝까지 로그인하는 것은 미확인. 데이터셋 도구 영역(보기·찾기·용도) 간격 정리.
- (23) 2026-12-23: 토스 API 개별 연동 테스트 키 적용(.env). 실제 호출: 우리 시크릿 키로 /v1/billing/authorizations/issue → NOT_FOUND_BILLING(키 인증 통과, 가짜 authKey라 거절), 틀린 키 → UNAUTHORIZED_KEY. API·worker 재시작, test_billing 10 PASS. 카드 등록 화면에서 끝까지 결제하는 흐름은 미확인. 보안 키(웹훅용)는 쓰는 코드가 없어 저장하지 않음.
- (24) 2026-12-23: Gemini·OpenAI 키 적용. Gemini 실제 도구 호출 성공, OpenAI는 결제 미활성(429). Perplexity(Router) 추가, Grok 유지. test_assistant 9 PASS.
- (25) 2026-12-23: BYOK — platform.ai_keys(0016, RLS, vault 봉인, key_id별 AAD), /assistant/keys 저장·삭제(실제 확인 후 저장), 모델 목록은 워크스페이스 키 우선(서버 env 키는 개발만), 결제 꺼진 키는 AI.KEY_BILLING_INACTIVE. 보안 리뷰 반영: 열 수 없는 키는 그 Provider만 끔, 키 형식 검증, 보기 전용은 외부 AI 불가, test-clean에 ai_keys, 입력 키 즉시 지움. 미반영(문서화): KEK 회전 시 ai_keys rewrap 작업 없음(secret_versions도 같음), 요청당 unseal 반복.
- (26) 2026-12-23: 내부 무료 모델 — Ollama(compose ai 프로필), nexus-agent = Qwen3 4B Instruct(thinking 모델은 CPU에서 너무 느려 제외), make ai-models. 실제 API 대화 27초 성공. ADR-0013(용도별 운영·성장 루프), make ai-eval(평가 세트 12건): nexus-agent 83%, Gemini flash-lite 100%, OpenAI 결제 꺼짐 SKIPPED. 학습은 GPU 없어 SKIPPED. 세션 테스트는 Google 설정 시 테스트 사용자 토큰으로 세션 생성(6 PASS, 비밀번호 화면 흐름 1건 SKIPPED). make test 314 PASS.
- (27) 2026-12-23: 데이터 가공(파이프라인) — platform.pipelines(0017, RLS), /pipelines CRUD·run·export.csv, 메모리 DAG 실행(소스: 데이터셋·PG 표·SQL, 변환: filter/select/rename/sort/limit/aggregate/join/union, AI, 출력). 화면은 n8n식 블록(@xyflow/react, MIT): 데이터 고르기 → 'AI에게 맡기기' → 결과. 데이터셋 다이어그램 제거.
- (28) 2026-12-23: AI 단계 — 한국어 지시 → AI가 단계 계획(JSON)만 만들고 실행은 서버에서. 보내는 것은 열 이름·타입과 가린 표본 5행. 계획은 노드에 저장돼 재실행·CSV는 AI 호출 없음. 실제: Gemini로 "지역별 매출 합계를 큰 순으로" → aggregate+sort, 손계산과 일치.
- (29) 2026-12-23: 에이전트 화면 상단 모델 선택(ChatGPT식), 다른 화면으로 가도 에이전트·가공 화면 유지(마운트 유지, 브라우저 확인). Ollama·nexus-agent 제거(ADR-0013 철회), 무료 모델 = Gemini. ollamadata 볼륨은 삭제 승인 대기.
- (30) 2026-12-23: 구독 → 크레딧 충전(ADR-0014). 0018_credits(credit_balances·credit_ledger·topups, subscriptions·tenants.plan 삭제), 토스 일반 결제, 무료 모델 월 30건, 모델별 크레딧 가격, BYOK 무료, 보기 전용은 무료 사용량만. 크레딧 화면·에이전트/가공 모델 가격 표시. 보안 리뷰 반영: 최종 거절 코드만 FAILED, 충전 횟수 제한, 보기 전용 경합 시 크레딧 차감 차단, 0 이하 가격 거부, CSV(GET)는 AI 호출 안 함(VAL.PREVIEW_REQUIRED), 잘못된 노드 설정 500 방지. make test 320 PASS(1 SKIPPED), build OK. 실제: 토스 샌드박스 결제창 열림(상품명·금액 확인), 카드사 본인인증 단계에서 중단 → 결제 완료·confirm 실제 호출은 미확인(가짜 토스 서버 테스트로만 확인, MOCK). 미반영: AI 실패 자동 환불, 잔액-원장 DB 트리거, 표본 가림 강화(숫자 ID 열).
- (31) 2026-12-23: P0-1 SSH 터널(ADR-0012 §1) — udcp/sshtunnel.py(paramiko, 연결마다 Ed25519, 개인키는 연결 시크릿과 함께 봉인, 공개키만 화면), PostgreSQL 계열만. 첫 테스트는 배스천 지문을 돌려주고(NET.SSH_HOST_KEY_UNVERIFIED) PUT /connections/{id}/ssh-host-key로 고정(마지막 테스트에서 같은 배스천에 본 지문만, 바꾸기는 replace=true + 소유자·관리자). 터널은 프로브 동안만, 루프백 리스너는 한 연결만 받음, 전체 10초 기한·세션 130초 상한, paramiko 로그 끔. 실제 확인: OpenSSH(공식 alpine 이미지 임시 컨테이너, 확인 후 삭제)를 거쳐 compose Postgres 로그인·조회 성공, 지문은 ssh-keygen 출력과 일치, 잘못된 사용자 AUTH.SSH_KEY_REJECTED, 지문 불일치 NET.SSH_HOST_KEY_CHANGED, AllowTcpForwarding no → NET.SSH_FORWARD_DENIED. 테스트: 프로세스 내 paramiko SSH 서버(실제 프로토콜)로 test_ssh_tunnel 2 PASS. 보안 리뷰 반영(지문 고정 범위, 기한, 로그, hint). 미반영: 다른 DB 종류, 테넌트별 동시 터널 수 제한.
- (32) 2026-12-23: AI 키 정책 — 운영자 키는 Gemini만, Claude·GPT·Grok·Perplexity는 워크스페이스 키(BYOK)만(서버 강제). 모델 선택에 Provider 로고(Simple Icons 16.41.0 Perplexity, svgl.app xAI 파일). 무료 안내는 데이터 가공 화면으로 이동, '1. 데이터 고르기'는 지금 연결된 데이터만, 가공 블록 이름 'AI Agent' / '다른 옵션'. 자주 묻는 질문을 별도 페이지(site/Faq.tsx)로: 검색(주소 ?q= 유지), 분류 탭, 서비스별 질문 60여 개.
- (33) 2026-12-23: AI는 Gemini만 — 채팅·가공 AI 단계 모두 서버에서 FREE_MODEL 강제(`assistant.MODEL_CHOICE=False`), 에이전트·가공 화면의 모델 선택 제거(에이전트 상단엔 'Gemini · 무료 N건 남음' 표시만). 충전 1:1(보너스 제거, 약관·FAQ 문구 정리). `make dev-credits`(scripts/dev-credits.py): 개발 DB에서 워크스페이스마다 10,000 크레딧까지 grant — 실행 확인(2곳 0→10000, 재실행 시 변화 없음).
- (34) 2026-12-23: P0 마무리(ADR-0012 §3~§6).
  - KEK 교체: udcp/rekey.py + `make rewrap`. secret_versions는 udcp_system(0006에서 udcp_app의 키 재작성 금지), ai_keys는 udcp_app(RLS). 열 수 없는 행은 세고 종료 코드 1. 실제 DB 테스트(test_rewrap_job_moves_stored_keys_to_the_new_kek) PASS, 로컬 실행 0건 이동/0건 실패.
  - 백업: scripts/backup.py + `make backup`/`make restore-check`. udcp·keycloak DB pg_dump → AES-256-GCM(객체 이름이 AAD) → 로컬 S3(udcp-backups), 외부 S3는 BACKUP_S3_* 없으면 SKIPPED, 14개 보관. 실제 실행: 백업 2건 업로드, 복구 리허설 PASS(마이그레이션 0018 일치, 표 20개), 임시 DB 삭제 확인.
  - 알림: udcp/metrics.py가 OTLP/HTTP로 API 요청·5xx 수, 워커 신호, 백업·리허설 시각, 디스크·메모리, 인증서 만료를 수집기로 보냄(UDCP_OTLP_URL 있을 때만, 테스트는 끔). Grafana 규칙 7개 + 이메일 contact point(dev: Mailpit). 실제 확인: Prometheus에 지표 7개 도착, 워커를 멈추자 '[FIRING:1] 워커 정지' 메일이 Mailpit에 도착.
  - 운영 compose: compose.prod.yaml(api·worker·web(Caddy+콘솔)·openbao·keycloak start), apps/api-server/Dockerfile, web.Dockerfile, Caddyfile, openbao config, .dockerignore, docs/operations/deploy.md. 확인: `make prod-config` OK, 두 이미지 빌드, API 이미지가 compose 네트워크의 DB에 접속, `caddy validate` OK. 실제 서버 배포·TLS 발급·OpenBao 초기화는 미실행(승인 필요).
  - UI: 크레딧 화면을 '설정'(탭: 크레딧·AI 가격·충전 내역·사용 내역)으로, 빈 상태를 공용 Empty로 통일, Select 드롭다운이 빈 목록일 때 안내 줄 표시·트리거보다 넓게 펼침.
- (35) 2026-12-24: P1 진행.
  - 실패 알림(P1-1): udcp/notify.py가 outbox를 읽어 가져오기 실패·키 만료·만료 임박(7일)을 소유자·관리자에게 메일(Bcc), Valkey로 하루 1회 중복 제거, 1시간 지난 이벤트는 메일 없이 처리 표시. 실제 확인: Mailpit에 도착, 보기 전용에겐 안 감, 기술 상세 없음(test_notify).
  - 에이전트 대화 저장·실시간 답변(P1-2): 0019 conversations/conversation_messages(RLS, 본인만), POST /assistant/messages/stream(SSE: status·delta·done·error), 지난 대화 목록·열기·지우기. 화면은 fetch 스트림 파서(lib/api.ts stream)와 '지난 대화' 창. 실제 Gemini 스트림 호출 PASS(test_real_gemini_streams_an_answer). 파서는 브라우저에서 잘린 이벤트·error·끊김을 MOCK fetch로 확인. 로그인(Google)을 할 수 없어 화면 끝까지의 수동 확인은 못 함.
  - 보안 리뷰 반영: 메일 제목 한 줄로(이름의 줄바꿈), 메일 실패가 다른 메일을 막지 않고 중복 키 해제, Valkey 장애 시 만료 임박 메일 반복 방지, 스윕 500건 제한, 스트림 동시 16개 제한(RATE.LIMITED)·브라우저가 떠나면 다음 단계에서 중단·15초 keepalive, 저장 전 비밀 패턴 가림, 대화 180일 보관(워커 삭제), 하루 지난 제안 카드는 다시 열면 글만, 메시지 500개까지 조회. 미반영: 저장된 AI 답을 다음 대화에서 신뢰 턴으로 재사용(이전 클라이언트 history와 같은 권한), 사용자 단위 RLS, 평문 SMTP(운영은 SMTP 설정 확인 필요).
  - API 토큰(P1-3): 0020 api_tokens(SHA-256만 저장, editor/viewer만, 최대 1년, 만든 사람이 나가면 무효), api_token_lookup(SECURITY DEFINER), /api-tokens 만들기·목록·폐기(소유자·관리자), 감사 행위자 token:<id>. 토큰은 tenant 의존성만 통과, /me·워크스페이스 생성 등 계정 라우트는 거부. 설정 화면 'API 토큰' 탭. test_apitokens PASS. SSO: Google SSO 유지, 회사별 SSO는 운영자 작업으로 결정(deploy.md).
  - Keycloak 계정 삭제 정리(P1-4): udcp/directory.py + keycloak-sync 9단계 udcp-directory(읽기 전용 view-users + kc-admin-api 범위 — Keycloak 26.8은 이 범위 없으면 401). 워커가 6시간마다 404인 계정의 멤버십·대화 삭제, 마지막 소유자는 남김, 404 외 응답이면 중단. 실제 Keycloak 테스트 PASS(쓰기 시도 403 확인).
  - make test 331 PASS(1 SKIPPED), test-clean, make types, build OK.
- (36) 2026-12-24: P1 잔여 + P2.
  - 에이전트 SQL 승인 서버 결속: /connections/{id}/sql에 proposal_id 필수. 본인 대화(0021 owner-only RLS)의 1일 이내 제안, 같은 연결, 같은 문장일 때만 실행. idempotency_keys로 제안당 1회(두 번째는 CONFLICT.DUPLICATE_RUN). API 토큰은 editor/viewer라 실행 불가(MANAGERS).
  - MySQL 실행·진단: 승인 SQL 실행(pymysql, 다중 문장 서버 거부), 진단 스캔(기본키 없음·겹치는 인덱스·미사용 인덱스·넓은 권한·평문 연결, 문장 없는 조언만). SQL Server는 제외: T-SQL 배치는 여러 문장을 막을 방법이 없고 TDS 클라이언트가 NVARCHAR 결과만 읽음.
  - 커넥터 5종(곧 열려요 → 정식): GraphQL(POST {__typename}, **mock 서버로만 검증**), Elasticsearch(공식 9.2.3 픽스처, basic·API 키 실제 PASS), MCP(공식 레퍼런스 서버 server-everything, Streamable HTTP initialize 실제 PASS, SSE 응답 해석), Oracle(python-oracledb thin, 공식 Oracle Free lite 픽스처, 로그인·오류 코드·데이터 목록 실제 PASS; TCPS 성공 경로는 픽스처에 TLS가 없어 미검증, 평문 리스너에 TLS 요청 시 실패만 확인; 리스너 리다이렉트는 고정 안 된 호스트로 못 감), 웹훅 받기(0022 webhook_events, POST /api/v1/hooks/{id}, HMAC-SHA256 GitHub 형식, 본문 해시로 1회 저장, 30일 보관, 첫 이벤트에 CONNECTED, 새 오류 코드 NET.NO_EVENTS).
  - 예시 데이터: preset sample(가상 주문 200·고객 50, 고정 시드, 외부 호출 없음). 연결→데이터셋→가공 흐름 실제 PASS.
  - 공개 상태 페이지: GET /api/v1/status(구성 요소별 UP/DOWN만, 15초 캐시, 단일 갱신), 워커가 Valkey에 살아 있음 키, 사이트 /status.
  - UI E2E: Playwright(apps/control-center/e2e, make e2e). 테스트 사용자+zz_test_ 워크스페이스+실제 BFF 세션(tests/e2e_session.py, development에서만). 투어, 예시 데이터 연결, 웹훅 주소, API 토큰 1회 표시·폐기, 지난 대화, 상태 페이지 6 PASS.
  - 정리: 제가 만든 Keycloak 테스트 계정 t-e7fb95dade@example.com 삭제(워크스페이스는 삭제 예약, 유예 후 워커가 지움).
  - 보안 리뷰 반영: 웹훅 서명 형식 검사(비ASCII 헤더 500 방지), 서명 전 사전 한도(훅 id당 600/분), 검증된 이벤트만 훅 한도에 계산, Oracle 리다이렉트 차단, status 단일 갱신, E2E 헬퍼 development 가드.
  - make test 353 PASS(1 SKIPPED), make e2e 6 PASS, test-clean, make types, build OK.
- (37) 2026-12-24: 12-16 리뷰(docs/reviews/2026-12-16-critical-review.md §4)의 남은 P1.
  - 이미지 digest 고정: compose.yaml·compose.prod.yaml·두 Dockerfile의 외부 이미지 20개를 `버전@sha256`으로(버전은 실행 중 바이너리에서 확인: postgres 17.12, valkey 8.1.13, seaweedfs 4.58, collector 0.167.0, prometheus 3.17.0, loki 3.7.11, tempo 3.0.0, grafana 13.4.0, python 3.13.18, node 22.24.0, caddy 2.11.9). 스택 재생성 후 컨테이너 17개 모두 digest 사용, make verify FAIL 0.
  - 상태 기계 검증(04 §4): (from, to) 전수 검사를 job만에서 정의 전체로. 유한 표라 전수가 속성 기반 표본보다 강하다. 동시 전이·종료 상태 테스트는 기존.
  - 모듈 경계(ADR-0003): import-linter 계약 2개, make ci·CI에 lint-imports. ① udcp.main이 직접·간접으로 udcp.provisioning(udcp_system)을 못 가져옴 ② 하위 모듈(errors·db·vault·egress·probe류 등)이 기능 모듈·진입점을 못 가져옴. 일부러 members→provisioning을 넣어 BROKEN 확인.
  - 추적(ADR-0008): udcp/tracing.py, OTel SDK(UDCP_OTLP_URL 있을 때만). API 요청·SQLAlchemy·httpx(AI·REST 커넥터) span → Tempo, 로그(이미 가려진 레코드) → Loki에 trace_id. X-Trace-Id와 감사 trace_id가 Tempo trace id와 같음, 들어온 traceparent를 이음. 워커는 jobs.trace_id로 job span을 요청 trace에 붙임. 내보내기 직전에 모든 문자열 속성·이벤트·상태를 redact(), URL은 origin만. 실제 확인: Tempo에 요청 trace 도착, traceparent 이어짐, 스크립트로 job span+DB span+httpx span이 같은 trace(httpx가 API로 traceparent 전달해 API span까지 연결), Tempo 저장본에 넣은 비밀 0건, Loki에 trace_id 붙은 로그(비밀 가려짐). greenlet 추가(SQLAlchemy 계측이 asyncio 모듈을 불러서 없으면 기동 실패). 한계: 워커의 system engine DB span 없음(provisioning이 create_engine을 먼저 가져옴), 예외 메시지 속 개인정보(이메일 등)는 Tempo에 남을 수 있음(운영자 전용).
  - 보안 리뷰 반영: 워커가 로그 가림(redact.install)을 설치하지 않아 가려지지 않은 로그가 stdout(기존)과 Loki(새로)로 나갈 수 있었음 → 워커 main()과 tracing.setup() 모두에서 설치, list 속성 속 문자열도 가림, 회귀 테스트. 미반영(정책): 바깥 요청(AI·테넌트 호스트)에 traceparent가 붙음(무작위 값, 비밀 아님), 클라이언트가 보낸 traceparent로 자기 job의 trace id를 고를 수 있음(Tempo는 운영자 전용), LoggingHandler가 `extra` 속성을 가리지 않고 보냄(현재 provider 이름 하나뿐).
  - make test 365 PASS·1 FAIL(MySQL 픽스처 재생성 직후 test_browse mysql 1건, 단독·파일 단위 재실행 50 PASS), test-clean, make types 변경 없음.
- (38) 2026-12-24: 12-16 리뷰 §5~§7 잔여.
  - 상태 기계 테스트: (37)의 전수 검사는 allowed()를 재구현해 실패할 수 없었음(리뷰 §7) → 04 §2.4 job 표와 tenant 삭제 흐름을 손으로 옮긴 정답표와 비교하도록 교체.
  - 정적 검사: ruff(F·E9만, 스타일 제외) dev 의존성·설정, make ci·CI에 연결. 위반 2건(테스트의 미사용 변수, fixture 이름 가림) 수정.
  - DB 풀 명시: API 엔진 pool_size 10 + overflow 10, 대기 10초(max_connections 100 예산 주석).
  - Postgres log_parameter_max_length=0(리뷰 M6, slow query 로그에 바인드 값 안 남김). 재생성 후 `show` 0 확인. --data-checksums는 initdb 시점만 가능해 볼륨 재생성 필요 — 미실행(승인 필요).
  - openapi-typescript를 7.13.0으로 고정(리뷰 M7). apps/api-server/.python-version 3.13(Docker 이미지와 같음). README.md(처음 실행 순서).
  - .claude/settings.json: .env·.local/ Read/Edit deny(리뷰 H5, Hard rule 2). .env.example은 읽기 허용. 적용은 세션 규칙 목록에 나타난 것으로 확인(실제로 읽어 보는 확인은 하지 않음).
  - API 전용 env: 운영 compose는 이미 프로세스별 비밀만 전달(API에 system·migrator·admin 없음). 로컬 make api/test만 .env 전체를 읽음 — 개발 한정으로 둠.
  - make test 358 PASS(1 SKIPPED), test-clean, ruff·lint-imports 통과.
- (39) 2026-12-24: 3단계 deadline TIMEOUT(04 §2.4). claim 때 시도마다 deadline_at = now()+15분(모든 kind 공통, shortcut 주석). 워커 sweep의 time_out()이 기한 지난 RUNNING을 TIMEOUT→RETRYING(시도 남음)/FAILED로, 사유·result는 카탈로그의 TIMEOUT.JOB_DEADLINE(재시도 가능), lease 해제, 백오프. reaper처럼 비펜싱 전이라 늦게 끝난 원래 워커의 결과 쓰기는 CONFLICT.STATE_CHANGED(테스트로 확인). 한계: 핸들러 스레드는 멈추지 않고, dataset.ingest의 데이터 쓰기 자체는 펜싱되지 않음(기존 reaper와 같은 위험). test_worker 12 PASS. 로드맵 2·3단계 상태를 실제와 맞춤.
- (40) 2026-12-24: 3단계 DB 소스 적재. DatasetIn에 sql(5000자). QUERY_KINDS(Postgres 계열) 연결은 sql 필수, source={"sql"}; HTTP/샘플은 path 필수; 그 밖의 종류는 VAL.INVALID_INPUT. ingest는 browse.readonly_query(읽기 전용 가드, 단일 문장)로 최대 1만 행(DB_ROWS), 값은 자르지 않음(full=True), RAW에 sql·columns·rows·truncated 저장, result에 truncated. HTTP 가져오기는 _fetch_http로 분리(동작 같음). 콘솔: 표 보기(TableView)에 편집자만 "데이터셋으로 가져오기"(select * from "스키마"."표"), 목록에 "SQL 조회". 확인: test_datasets 실제 Postgres(udcp_reader) — 300자 값 유지, NULL·날짜, 쓰기 SQL은 FAILED VAL.INVALID_INPUT. E2E(make e2e 7 PASS) — 실제 API·워커·콘솔로 mart.demo_sales 가져와 "SQL 조회 · N행" 확인. e2e는 이제 .env를 읽고(PG_READER_PASSWORD 없으면 SKIPPED), API에 UDCP_EGRESS_ALLOWLIST=127.0.0.1:$PG_PORT 필요. make types 재생성, make test 360 PASS(1 SKIPPED), ruff·lint-imports 통과. 한계: MySQL 등은 아직 거부, 1만 행 초과는 truncated로만 알림, 에이전트 propose_dataset은 여전히 path만 제안, ingest 쓰기 비펜싱(39와 같음).
  - 보안 리뷰(ecc:security-reviewer) 반영: HIGH 메모리 DoS — full=True라 값 길이 제한이 없고 20 MB 검사가 다 읽은 뒤였음 → readonly_query(max_bytes)가 읽는 중 누적 크기로 중단(테스트: MAX_RAW를 줄여 FAILED VAL.INVALID_INPUT). MEDIUM 비밀 수명 — _fetch_http 분리로 ingest가 네트워크 호출 내내 secret을 쥐던 것 → 호출자가 (url, headers)를 만들고 secret을 지운 뒤 전달. MEDIUM make e2e가 .env 전체를 Playwright에 넘기던 것 → PG_PORT·PG_READER_PASSWORD만. 그대로 둔 것: 편집자는 연결 로그인이 읽을 수 있는 모든 표를 마스킹 없이 데이터셋으로 저장할 수 있음(의도, 읽기 전용 로그인 전제), dataset 조회·내보내기 권한과 profile.analyze 메모리는 리뷰 범위 밖. make e2e 7 PASS, 관련 스위트 49 PASS, ruff·lint-imports 통과.
- (41) 2026-12-27: 3단계 HTTP 페이지 처리. DatasetIn에 page_param(쿼리 파라미터), next_path(응답 속 다음 커서 위치), max_pages(1~50, 1이면 안 함). next_path 없으면 페이지 번호 1,2,3…, 있으면 첫 요청은 그대로·이후 커서를 page_param으로. 빈 페이지, 커서 없음·반복, max_pages, 전체 20 MB에서 멈춤. 같은 기본 URL에서 쿼리만 바뀌어 egress 범위는 그대로. RAW는 여러 페이지면 받은 본문 그대로의 JSON 배열(한 페이지면 전과 같음). 에이전트 propose_dataset에도 세 필드(strict). MORE_PAGES 경고 문구를 "N행까지만…최대 페이지 수를 늘리면"으로. 테스트: 페이지 번호(2페이지+빈 페이지, RAW 3개), 커서(반복 커서에서 멈춤), max_pages 1, 커서에 파라미터 없으면 422. test_datasets+test_assistant 30 PASS, make types 재생성, ruff·lint-imports 통과. 전체 make test는 픽스처 컨테이너(MongoDB·SQL Server·ClickHouse)가 꺼져 있어 그 18개만 실패 → make fixtures 후 재실행. 한계: Link 헤더·다음 URL(전체 URL) 방식은 미지원(다른 호스트로 가는 SSRF 검토 필요), 콘솔에 페이지 설정 입력 UI 없음(에이전트 제안으로만).
- (42) 2026-12-27: 역할별 비판 리뷰 5개(DB·UI/모션·백엔드·아키텍처·성능) + 기획자·회의론자 토론 → docs/reviews/2026-12-27-role-review.md(판정표와 기초 결정 F1~F5). 합의된 P0·P1과 싼 P2를 조치:
  - 백엔드: egress 응답 버퍼 bytearray(bytes += 는 20 MB에서 수 초~35초). 0023 마이그레이션 — jobs.dataset_id 생성 열 + 부분 인덱스(최신 적재 조회, RLS에서 ->> 표현식 인덱스 대신), dataset_versions.content_sha256, udcp_app의 datasets·versions DELETE, audit_events(occurred_at) 인덱스, webhook_events FK에 tenant 포함(검증 중 FORCE RLS 잠시 해제). DELETE /datasets/{id}(진행 중 적재가 있으면 409, 버전·S3 객체·감사 기록; 이제 연결 삭제 가능). 적재 버전 insert를 lease 조건으로 펜싱(잃으면 S3 객체 지우고 CONFLICT.STATE_CHANGED). 같은 내용이면 새 버전 없음(unchanged), 데이터셋당 20개 유지. /rows 미리보기는 필요한 줄만 파싱하고 total은 row_count. HTTP가 MAX_ROWS에서 잘리면 truncated=True. 예약 새로고침은 연결이 NOT_CONFIGURED·DISABLED이거나 최근 3회 연속 FAILED면 스스로 끄고 감사 기록(dataset.schedule_paused) — 키 만료 메일의 "예약 새로고침이 멈춰요"가 이제 사실. 감사 목록 verify=false(개요의 6건 목록은 체인 재해시 안 함). run_graph의 삼킨 예외에 경고 로그(종류·노드만).
  - 개발 도구 버그: scripts/test-clean.sql이 FK 트리거를 끄고(replica) 지우면서 webhook_events를 빠뜨려 고아 행 20개가 남아 있었음(0023 FK 검증에서 발견) → test-clean에 추가, 로컬 개발 DB의 고아 행 삭제. test_browse MySQL 케이스는 caching_sha2 캐시가 비면(서버 재시작 직후) 평문 로그인을 우리 코드가 정당하게 거부(UnsafeAuth) → 다른 MySQL 테스트처럼 TLS 로그인 한 번으로 캐시 데움.
  - 콘솔: Select 목록을 position: fixed로(대화상자 스크롤러에 안 갇힘), 아래 공간이 없으면 위로, 바깥 스크롤·리사이즈에 닫힘, 마우스 선택 후 포커스 유지, 비활성 옵션에서 시작 안 함, 긴 옵션 title. 대화상자 등장 모션(@starting-style, 끝은 transform none이라 fixed 자식 안전), 제목 useId·줄바꿈. body overflow-wrap:anywhere(keep-all 유지). 모바일 헤더에 워크스페이스 전환. 데이터셋 삭제 버튼. 데이터 탭 줄 가로 넘침·transition-all 정리, 숨은 탭에서는 3초 폴링 안 함. 사이트·콘솔 지연 로딩(첫 JS 723 kB→262 kB, gzip 231→89 kB, 배포 뒤 청크 누락 시 한 번 새로고침).
  - 문서: AGENTS.md 상태, 12(대화 저장·Gemini·실제 호출·남은 것), 01(Idempotency-Key·SSE·/open/v1 미구현, 파이프라인 미리보기 실행), ADR-0007 보완(S3 경로·테넌트 스키마는 SQL Studio 때).
  - 확인: make test 364 PASS(1 SKIPPED, 픽스처 기동 상태), make e2e 7 PASS(대화상자 안 Select가 화면 안에 열림·Esc는 목록만 닫음·데이터셋 삭제 포함), ruff·lint-imports·tsc 통과, make types 재생성.
  - 보류(리포트 표 참고): 파일 분리·ENGINES·outbound.py, 비밀 로딩 공통화, 공용 Tabs(화살표 키·aria), 연결 행 펼침 모션, 콘솔 페이지 설정 입력, STAGING→STANDARD·계보·DLQ·증분·pipeline.run. 고아 S3 객체 정리 sweep 없음(삭제 실패 시 경고 로그만).
- (43) 2026-12-27: 사용자 승인으로 실행 — (1) df00d41 커밋·푸시. (2) Postgres 볼륨 재생성: compose에 POSTGRES_INITDB_ARGS=--data-checksums(initdb 때만 적용), udcp_pgdata 삭제 → make up·db-roles·migrate(0023)·keycloak-sync. `show data_checksums` = on, make verify 26 PASS·FAIL 0. Keycloak DB도 같은 볼륨이라 로컬 realm 사용자는 초기화됨(정책은 keycloak-sync로 복구, Google 로그인은 처음 로그인 때 다시 생김). 손으로 만들었던 mart.demo_sales가 저장소에 없어 E2E가 깨질 상황 → infrastructure/postgres/init/02-demo-data.sql(합성 60행, udcp_owner 소유라 udcp_reader SELECT)로 추가하고 현재 볼륨에 적용. (3) 쓰지 않는 udcp_ollamadata 볼륨 삭제(사용 컨테이너·compose 없음 확인). 새 DB에서 make test 364 PASS(1 SKIPPED), make e2e 7 PASS. 운영 compose(compose.prod.yaml)에는 checksum 플래그를 넣지 않음 — 운영 DB는 initdb 시점이 지나 효과가 없고 변경은 별도 승인 대상.
- (44) 2026-12-27: 3단계 잔여 + 공개 데이터 디렉터리(사용자 요청: "key 발급만 사용자에게 요청하고 그 값을 받아서 최적의 데이터를 만들어서 제공").
  - 실행 이력·취소: GET /datasets/{id}/runs(최근 20), POST /datasets/{id}/runs/{jid}/cancel(편집자, QUEUED·RETRYING만, 상태 기계 transition → CANCELLED, 감사 dataset.run_cancelled). RUNNING 취소는 없음(워커 펜싱 필요). DLQ는 실패 실행 목록 + 새로고침으로 대신(격리 큐 없음).
  - 스키마 드리프트: profile.drift — 직전 버전 대비 없어진 열·형식 바뀐 열(warn), 새 열(info), 제안 패널에 표시. 메일 알림 없음.
  - MySQL 적재·질의: browse.readonly_query가 MySQL 계열도(SSCursor, max_execution_time 5초, START TRANSACTION READ ONLY, 바이트 상한). 비서 query_connection도 MySQL로 넓어짐. TableView는 백틱 인용·MySQL 가져오기. 파이프라인 표 소스도 MySQL 인용.
  - 보안 리뷰 반영(MySQL): 파일(outfile·dumpfile·load_file)·힌트(/*+, max_execution_time)·sleep·benchmark·get_lock·for update/share·processlist 거부(주석 제거 후에도 검사), 오류 시에도 연결 강제 종료(남은 행을 읽지 않음). 키워드 거부는 임시 방편이며 읽기 전용 계정이 진짜 경계.
  - 공개 데이터 디렉터리: udcp/sources.py(15개, 프리셋으로 합침), 비서 도구 find_sources·propose_connection, 대화 속 연결 카드(발급 링크·승인 소요·키 입력 → POST /connections → 시험 → 성공 시 이어서 진행 메시지). 키 위치 key_query·key_in_path(경로 세그먼트의 {key} 한 번만), 200 오류 문서 error_markers, records_path 숫자 인덱스·단일 객체. 응답 본문에 되돌아온 키는 저장 전에 [REDACTED]. 리서치 에이전트 3개(국내 공공·국내 포털·해외)가 공식 문서로 조사, 결과와 뺀 이유는 12 §3a·sources.py 머리.
  - 실제 호출(egress 경유): World Bank 78행, Frankfurter 1,080행, BLS 120행, UN Comtrade 224행, ECOS·식품안전나라(공식 sample 키, 5행). 나머지 8개는 SKIPPED(사용자 키 필요).
  - P2(프론트 에이전트): 공용 Tabs(lib/tabs.tsx, WAI-ARIA, 화살표·Home·End), Data·Billing·FAQ 적용, "API에서 데이터셋 만들기" 폼(페이지 처리 입력 포함).
  - 보안 리뷰 반영(디렉터리): MEDIUM 되돌아온 키 저장 → 본문 가림 + 경로 세그먼트만, MEDIUM 모델이 고른 이름이 사용자 메시지로 자동 전송 → 고정된 소스 이름만, LOW find_sources 결과를 untrusted로 감쌈, 짧은 오류 표지를 "CODE":"…" 형태로 좁힘. 미반영: 소스별 성공 확인(목록에 없는 200 오류는 CONNECTED로 보일 수 있음).

## (45) 2026-12-27 출시 준비 점검 후속: 남용 방지·운영·정확성·콘솔·데드코드
- 검수: 리뷰어 8명 + 아키텍트 → 계획자·비판자 토론(판정: 공개 출시 전, 초대형 클로즈드 베타는 가능). 비판자가 새로 찾은 N1(운영 KEK 미백업)·N2(복구 리허설이 운영 키를 못 엶) 반영.
- 테스트 멈춤 원인: Postgres 결과를 20MB 한도로 중단할 때 스트림을 닫지 않아 연결 종료 rollback이 무한 대기 → browse.run이 stream을 닫음.
- 남용 방지: Caddy 본문 2MB, /auth/login IP당 10분 30회(RATE.LIMITED), 초대 워크스페이스당 하루 20건·대기 50건, 무료 AI 사용자당 30일 60회·서비스 하루 2000회(Valkey, shortcut 주석), 워크스페이스 생성은 사용자별 advisory lock으로 경쟁 상태에서도 상한 유지.
- 운영: backup.py 운영에서 OpenBao 없음·외부 S3 미설정은 실패, 복구 리허설의 키 열기는 워커 컨테이너에서. 워커가 Transit 토큰 renew-self(1시간) + udcp_transit_ok 지표·알림(봉인 포함). 워커 신호는 sweeper가 돈 뒤에만. Loki·Tempo 7일 보존(고정 이미지로 기동 확인), 관측 스택 메모리 한도(합계 약 9GiB), 운영에서 Mailpit 제외(!override)·데모 시드 제외, KC_DB_POOL_MAX_SIZE=20, 웹 빌드에 VITE_OIDC_AUTHORITY 필수, keycloak-sync가 개발 외 환경에서 udcp-dev-tests 삭제(운영 실행은 미검증), deploy.md에 마이그레이션 단계·cron COMPOSE·로그 회전·사용자 할 일 표, ADR-0012에 12GB 현실 반영, .env.example 운영 키 목록.
- 정확성: 웹훅은 연결 행 잠금 후 insert(교착 제거), AI 제공자 장애 시 무료 횟수·크레딧 환불(ledger 'refund').
- 콘솔: 세션 문구(HttpOnly 쿠키), 워크스페이스 전환 시 화면 재생성, EgressNote 오류 처리, 200 비JSON 응답을 실패로, 다운로드 401 로그아웃 처리, 로그인 복귀 시 쿼리 유지, 없는 색 토큰, index.html Excel 문구.
- 홈페이지(디자인 에이전트): 히어로·5단계 흐름·공개 데이터 15곳·연결 43개 파생·보안·요금·FAQ, 약관·처리방침의 Pro 플랜·자동결제·Anthropic 문구 제거, 사업자 정보는 BIZ 상수(비면 '준비 중').
- 데드코드: assistant.MODEL, dbprobe.SSLMODES, sample.PATHS, api.ts Brief·TuningResult, ui.tsx select.
- 마스킹 정책(사용자 승인 2026-12-27): 비서의 query_connection 결과는 문자열을 항상 가림(별칭·union all로 범주처럼 꾸미는 우회 차단). 숫자·불린·날짜는 통과, 저장된 데이터셋 미리보기는 범주 예외 유지.
- 남음(계정은 마지막에): 사업자·법적 정보, 도메인·메일·R2·Oracle 계정, S3 객체(raw/·data/) 외부 백업, 유료 충전 재조정(PENDING), 보존 정책(outbox·jobs·idempotency) 배치, 데이터셋 바이트 할당량, 버튼 중복 클릭 방지·확인 창.

## (46) 2026-12-28 비관적 재검수(에이전트 6개) 후속 — 커밋 c2cf30d 이후
- 과금: 무료 AI 횟수는 워크스페이스 할당 성공 뒤에만 Valkey 카운터 차감(거절 시 되돌림), 환불 UPDATE에 tenant_id 조건, 제공자 4xx(잘못된 요청)는 환불 안 함, 토큰을 쓴 턴은 환불 안 함.
- 날짜 고정 경로 제거: 연결 경로의 {today}·{yesterday}·{today-N}·{today_iso}·{yesterday_iso}·{hour_ago_date}·{hour_ago}를 요청마다 KST로 채움(기상청·OpenDART·Frankfurter 예시).
- MySQL/MariaDB: max_statement_time 거부, 주석 제거 뒤에도 금지어 검사, MariaDB 5초 제한, 시간 초과는 TIMEOUT.READ.
- 남용 방지: 사람별 초대 하루 한도, 데이터셋 워크스페이스당 30개·하루 실행 60회, 보관 버전 10개, API 토큰마다 분당 120회(RATE.LIMITED).
- 데이터셋: 뒤 페이지가 거절돼도 앞 페이지는 보관하고 '더 있음' 표시, 빈 응답이 기존 데이터를 덮지 않음(DATA.NO_RECORDS).
- 보존(0024): outbox 발행 후 7일, 멱등 키 만료 후 1일, 끝난 작업 90일(버전·재시도가 가리키는 작업과 데이터셋 마지막 수집 제외), 상태 이력 730일. 대화·웹훅 이벤트 삭제도 5천 행씩 배치. udcp_system에 state_transitions DELETE 권한.
- 워커: claim이 가장 오래 서비스받지 못한 워크스페이스부터(한 곳의 대량 큐가 다른 곳을 막지 않음). 정리 작업 실패 수 udcp_sweep_errors + 알림 udcp-sweep-failing. 실패 메일은 outbox를 다시 열어 FRESH 안에서 재시도.
- 백업: 대상 하나(로컬 S3)가 실패해도 다른 대상(외부) 복사는 계속.
- 콘솔: 멤버·토큰·제안 카드 중복 클릭 방지, 소유자 부여·토큰 폐기 확인, 초대 오류 시 '초대 없이 계속하기', 연결 카드 재시도는 키 비우면 재시험만, 데이터 탭 새로 고침, FAQ 사실과 맞춤, 튜닝 문구에서 없는 증분 동기화 약속 제거.
- 검토 후 그대로 둠: 비서가 받는 클라이언트 history(이전 답은 untrusted로 감싸고 도구 호출은 위조 불가, 저장 대화는 서버 사본).
- 남음: Gemini 실제 도구 루프(키 없음 SKIPPED), S3 객체 외부 백업(R2 계정), 유료 충전 PENDING 재조정, 공동 소유자 추가 후 강등으로 워크스페이스 개수 우회(created_by 필요), 프롬프트 주입 평가 세트, 경로 범위 페이지(ECOS 등), 숫자 문자열 형 변환, 행 API 500행 offset, 승인 카드 쉬운 말, 콘솔 MEDIUM(파이프라인 목록 갱신·Select 라벨·aria-live), 문서 드리프트(로드맵 KMS·4/5단계).

## (47) 2026-12-28 남은 코드 작업 마무리(계정 필요 항목 제외)
- **실제 Gemini 도구 루프 버그 수정**: 스트림 재조립에서 tool_calls의 `extra_content`(thought_signature)를 버려, 도구를 쓰는 모든 답이 두 번째 턴에서 Gemini 3에게 400으로 거절되고 있었음(직접 호출로 재현: 없으면 400, 있으면 200). 보존하도록 고치고 실제 호출 테스트 추가(list_connections → 답, PASS).
- 프롬프트 주입 평가 4건(scripts/evals, tag=injection, 하나라도 틀리면 모델 불합격): 실제 gemini-3.5-flash-lite 16/16.
- 워크스페이스 한도 우회 차단(0025): tenants.created_by + created_count, 공동 소유자 추가 후 강등해도 슬롯이 안 생김. 삭제 완료 시 created_by 비움.
- 유료 충전 재조정: 워커가 15분 넘은 PENDING을 Toss `GET /v1/payments/orders/{orderId}`로 확인해 DONE이면 크레딧, ABORTED·EXPIRED·CANCELED면 실패, Toss가 모르는 주문은 하루 뒤 실패. 금액이 다르면 AMOUNT_MISMATCH 실패 + 오류 로그. 확정 로직은 confirm과 공유(_settle). 가짜 Toss 서버로 테스트(MOCK). 주의: 위젯 키(gsk)로는 조회 불가, API 개별 연동 키(sk) 필요.
- 데이터: 200으로 온 오류 봉투(resultCode≠00, CODE+MESSAGE, error)를 한 행으로 저장하지 않음, 숫자 문자열 형 변환, 경로 범위 페이지({start}/{end}, page_size), 행 API offset.
- 콘솔: 승인 카드 한국어 항목명(값은 그대로), 비서 aria-live를 시작/끝 알림으로, 연결 카드 콜백이 최신 send 사용, Sources Select 접근 이름, 키 교체 뒤 이전 시험 결과 지움, 파이프라인 저장 안 한 변경 확인·탭 닫기 경고·돌아오면 목록 새로 고침.
- 문서: 로드맵 KMS 어댑터 ✅, 4·5단계 상태, 문서 12 수록 15곳·환불 ✅·도구 루프 PASS.
- 남은 알려진 한계: 비서 조회 결과 마스킹은 문자열만(숫자로 인코딩한 ascii(substr()) 같은 우회는 막지 않음), Excel·Parquet·레시피 URL·세분 스코프 미구현, OAuth2·4-eyes 미구현.

## (48) 2026-12-28 코드로 할 수 있는 잔여 작업("우선 코드로 할 수 있는거 다 끝내자")
- 비서 마스킹 우회 차단: 문자→숫자 함수(ascii·ord·unicode·get_byte·strpos·length·hashtext·hex·to_number·`::int` 캐스트 등)가 든 조회는 VAL.INVALID_INPUT(파라미터 테스트 PASS).
- 내보내기 Excel(xlsx, 표준 라이브러리만·인라인 문자열이라 수식 없음): 데이터셋·파이프라인 `export.{csv|xlsx}`, 콘솔 버튼.
- API 토큰 스코프(0026): datasets·pipelines·connections·briefs·assistant 중 선택, 밖의 경로는 PERM.DENIED. 콘솔 선택·표시.
- HTTP 페이지: 본문의 next URL(같은 출처만, 다른 호스트면 거기서 멈추고 capped), Link 헤더 rel="next"(`@link`).
- OAuth2 client credentials(0027): 토큰 URL·scope, 토큰은 메모리에만(만료 60초 전까지 재사용). 가짜 토큰 서버로 테스트(MOCK).
- 무료 AI 월 토큰 예산 UDCP_AI_FREE_TOKENS(기본 200만), 프로파일의 개인정보 열은 값 대신 모양(첫 글자+•)만.
- 파이프라인 결과를 데이터셋으로 저장(0028, connection_id 또는 source.pipeline_id 중 정확히 하나): 새로고침·버전·예약이 일반 데이터셋과 같음. 만든 사람의 현재 역할로 실행.
- 결과 웹훅 보내기(webhook_out 프리셋): 데이터셋 새로고침이 끝나면 서명된 JSON(id·dataset_id·version_id·rows, 행 데이터 없음)을 POST. 연결 확인은 서명된 ping. 실패하면 outbox를 다시 열어 FRESH 안에서 재전송(받는 쪽은 id로 중복 제거). 로컬 수신 서버로 테스트.
- 네이버 검색 프리셋: Client ID/Secret을 두 헤더로(pair_headers). 실제 openapi.naver.com에 틀린 키 → 401 AUTH_FAILED 확인, 맞는 키는 SKIPPED(키 없음).
- 검증: make test 427 PASS(1 SKIPPED), make e2e 7 PASS(웹훅 버튼 locator를 '웹훅 (받기)'로 좁힘), ruff·tsc·build·make types 통과.
- 하지 않음(이유): SQL Server·ClickHouse·Oracle 데이터셋 적재(로컬에 실제 DB가 없어 읽기 전용 경로를 검증할 수 없음), JSON-stat/SDMX 디코더(쓰는 프리셋 없음), Parquet(pyarrow 의존성 추가 필요), 4-eyes 연결 승인(상태 기계 변경, 정책 결정 필요), 레시피 URL·체크포인트/DLQ 화면·여러 제안 일괄 승인(다음 배치), STAGING→STANDARD 품질 규칙(리뷰에서 "소비자 없음"으로 보류).

## (49) 2026-12-28 f136451 푸시 후속
- 레시피 링크(파이프라인): 블록 구성을 URL 해시(#recipe=, base64url JSON)에 담아 복사. 해시는 서버로 가지 않음. 연 사람에게는 저장 전 새 파이프라인으로 열리고(저장 안 한 작업이 있으면 먼저 확인), 실행·저장은 그 사람 권한으로 서버가 다시 검사. 깨진 링크는 안내만. E2E 추가(8 PASS).
- 소개 사이트 스크롤 겹침 수정: 섹션 제목과 설명/링크가 각각 sticky라 섹션 끝에서 같은 자리에 포개짐(Home 보안 섹션, Shell 공통 섹션, Connect) → 하나의 sticky 묶음으로. 10개 페이지 × 1440/900px 스캔에서 sticky끼리 겹침 0(헤더 아래로 지나가는 것만 남음, 정상).
- 그대로 둠: DLQ 화면(데이터셋 실행 이력이 실패 원인·시도·취소·재가져오기로 이미 담당), 여러 제안 일괄 승인(SQL은 한 건씩 확인이 의도).

## (50) 2026-12-28 농수산 데이터·웹 표 수집·출처 카드·무료 모델 라우터
- 데이터셋 차트(Chart.tsx): 처음 500행 기준 선(날짜·숫자 가로축)/막대(상위 20), 계산 합계·평균·행 수, 나눠 보기 상위 3계열, 호버 툴팁.
- 웹 표 수집 엔진(webtable.py): robots.txt 준수(1시간 캐시, 5xx·접속 불가는 금지로 간주), UTF-8→선언 charset→cp949, 표→행(records_path table.N). web_page 프리셋, DATA.ROBOTS_DISALLOWED(422).
- 키 없는 농수산 소스: World Bank 3종, UN Comtrade HS03·HS10 실호출 통과(36/108/36, 108, 63행). KAMIS(p_cert_id/p_cert_key 쿼리)·data.go.kr 농수산 샘플 3종 추가(키 필요, 미검증).
- AI 비서: web_search(Gemini 검색 → 무료 키 429면 공공데이터포털 목록 검색), read_web_page. find_sources·web_search 결과는 채팅에 "출처 카드"(설명, 키 필요 여부, 키 발급·API 안내·원문 링크, https만, 실행 없음)로 표시.
- 무료 모델 라우터: freellmapi(자체 호스팅, MIT) provider 추가. UDCP_AI_FREE_MODEL=freellmapi:auto + UDCP_AI_FREELLMAPI_URL + FREELLMAPI_API_KEY로 켬. 워크스페이스 BYOK 대상 아님. 라우터 미실행이라 실호출 SKIPPED.
- Dependabot(매일 06:00 KST, 보안 별도 그룹, patch/minor 자동 병합). GitHub 설정(자동 병합 허용, main 규칙)은 사용자 몫.
- 막힘: .env 82행 SMTP 자리표시자 → make 계열과 초대 메일 테스트 실패. 서울 가락시장 API는 http만이라 제외.

## (51) 2026-12-28 에이전트 대화 보관 30일
- 대화 보관을 180일에서 마지막 메시지 후 30일로 줄임(worker.KEEP_CONVERSATIONS, 기존 스윕 expire_conversations 재사용, 새 스케줄러·마이그레이션 없음). 테스트: 29일 유지, 31일 삭제(메시지는 FK cascade).
- 답이 끝나기 전에 화면을 떠나면(페이지 이동·새 대화·다른 대화 열기 → 스트림 중단) 질문이 저장되지 않아 지난 대화에서 사라지던 문제 수정: 질문과 "답이 끝나기 전에 화면을 떠났어요" 안내를 저장.
- 남은 화면 쪽 원인(다른 에이전트가 Assistant.tsx 재설계 중이라 미수정): 에이전트 화면에 다시 들어오면 항상 빈 화면(cid가 컴포넌트 상태에만 있음), 지난 대화 목록을 불러오는 동안 "저장된 대화가 없어요"가 먼저 보임(setConvs([])).

## (52) 2026-12-28 연결 → 가공 → API 흐름, 에이전트 컨설팅, 보안 보강
- 결과 API: GET /datasets/{id}/openapi.json(OpenAPI 3.1, 프로필 기반 열 형식, 멤버만), 콘솔 /app/api-docs(Swagger 형식 문서·실행해 보기, 외부 스크립트 없음). 데이터셋 'API로 쓰기', 레시피 링크 복사 시 저장된 결과의 API 문서 주소 함께 복사.
- 데이터 가공: '자동 정리'(tidy) 단계(숫자·날짜 표준화, <날짜>_연/_월 생성, 빈 열·중복 제거, 키→날짜→글자→숫자 열 순서, 키/날짜 정렬). 데이터를 고르면 데이터 → 자동 정리 → AI → 결과로 자동 연결. 데이터셋 없는 API 연결은 '가져오기'로 안내. AI 단계 추천 문장을 실제 열 프로필로 만들고 열 이름은 쉬운 한국어로.
- DB 인덱스 자동 생성은 하지 않음: 결과는 파일(JSONL)이고, 연결된 DB의 인덱스는 기존 튜닝 제안(승인 후 실행, 규칙 3)으로.
- 에이전트: 여러 무료 모델(freellmapi) 검색 + 주소 실검증, 출처 카드(이미 연결됨·키 발급·API 안내), offer_choices 버튼과 질문형 답의 기본 다음 단계 버튼, 워크스페이스 AI 키가 있으면 그 AI로 대화·가공, Nexus 에이전트 토큰 표기.
- 보안 리뷰 반영: 웹 표 파서 크기 상한(열 200, 셀 20만), robots 캐시 상한, 수집 오류를 공통 코드로, web_search/read_web_page 편집자 이상, read_web_page는 사용자·검색 결과에 나온 주소만, AI 추천 발급 링크는 같은 호스트만, dev-login은 로컬 CONSOLE_URL·로컬 접속만.
- 남은 보안 항목(결정 필요): 가입 허용 범위(HIGH-1), API 토큰 scope가 도구 경유 데이터 접근까지 막지 못함(MEDIUM-4), 재초대 시 옛 토큰 부활, CSP 보강.
- 에이전트 대화 안 연결 흐름(2026-12-28): 출처 카드 '연결'이 대화 안에서 바로 입력 폼을 연다(디렉터리 preset은 그 preset의 키 이름·자리표시·아이디+키 쌍(KAMIS·네이버)·발급 링크·승인 안내, 디렉터리 밖 출처와 research_openapi 결과는 custom_rest 초안 폼, data.go.kr 목록 항목은 data_go_kr preset). 시험 CONNECTED 뒤 첫 sample로 채운 가져오기 카드 → 한 번 승인(POST /datasets) → 약 90초 상태 확인 → '데이터 가공하기'(/app/pipelines?dataset=, 데이터셋 → 자동 정리 → AI → 결과 자동 연결)·'API 문서'. 도구 루프 마지막 차례는 tool_choice none으로 모델이 직접 답한다. 감사 반영: _default_choice는 실패한 키 다음 키를 시도, offer_choices·_router_ask 입력 오류 방어, 새 파이프라인의 '데이터셋으로 저장' 활성화, 숨겨진 채 유지되는 에이전트·가공 화면이 돌아올 때 다시 읽기.

- 2026-12-28 클린코드·모듈화(동작 변경 없음): 콘솔의 Assistant·Pipelines·Data·Sources·TableView·Billing 화면을 `src/components/`로 분리, 복사 버튼(`lib/ui CopyButton`)과 curl 예시(`lib/api curlExample`) 중복 제거. 백엔드는 출처 검색을 `udcp/websearch.py`로 분리, pipelines `_source_rows`·`result_of`, datasets `_source_spec`·`column_names`로 정리.
- 2026-12-28 출시 감사 P0-9·P0-4: 워크스페이스 SUSPENDED 상태(ACTIVE↔SUSPENDED, 상태 머신·04 §2.7), API는 `TENANT.SUSPENDED`(403), worker는 기존 `state = 'ACTIVE'` 조건으로 점유·예약·웹훅을 멈춤. 운영자 CLI `python -m udcp.admin`(list·suspend·resume·credit adjust·refund, worker 컨테이너), 환불은 Toss 취소 성공 뒤 한 트랜잭션에서 차감·감사, 두 번째 실행은 아무것도 안 함(0030 `topups.refunded_amount`). 초대제 가입 `UDCP_SIGNUP=invite` + `UDCP_SIGNUP_ALLOW`(`TENANT.SIGNUP_CLOSED`). prod worker에 `TOSS_SECRET_KEY` 전달 누락 수정(그전에는 prod에서 top-up 대사가 돌지 않았음). 테스트 tests/test_admin.py(Toss는 mock).
- 2026-12-28 사용자 결정 반영: (1) `admin refund`에서 금액을 빼면 남은 크레딧만 환불한다. min(충전 크레딧, 잔액)을 그 충전 건의 원/크레딧 비율로 원 단위 내림해 Toss 부분 취소하고, 0이면 거절한다. 같은 Idempotency-Key로 재실행되면 Toss가 실제로 취소한 금액대로 장부에 반영한다. (2) Keycloak 계정 가입은 그대로 두고, 접근 통제는 워크스페이스 생성(`UDCP_SIGNUP=invite`)에서 한다(.env.example에 문서화). (3) 사업자등록이 없어 유료 판매가 불가하므로 `UDCP_BILLING=off|on`을 추가했다(코드·prod 기본값 off). off이면 충전 시작·확인을 `BILLING.DISABLED`(409)로 거절하고, `GET /api/v1/billing`이 `billing_enabled: false`, `packs: []`, `checkout.provider: null`을 준다. 무료 AI 한도와 운영자 지급 크레딧은 그대로 쓸 수 있다.
- 2026-12-28 출시 감사 보강(10항목): (1) `GET /datasets/{id}/rows`가 `version_id`를 주고 `?version=`으로 버전 고정(다른 데이터셋 버전은 404), JSONL은 프로세스 LRU(총 64 MB, data_key 기준, 쓰기 1회 객체라 무효화 없음)로 페이지마다 재다운로드하지 않음. OpenAPI 문서·API 문서 화면 반영. (2) CSV 내보내기는 한 줄씩 스트리밍, XLSX는 프로세스당 1개(바쁘면 `RATE.LIMITED`). (3) MEDIUM-4: API 토큰은 /assistant 전체 금지(`PERM.DENIED`), 파이프라인 실행은 원본 블록에 맞는 scope(`datasets`/`connections`)가 없으면 금지. (4) 파이프라인 PUT은 `row_version` 조건부 갱신(0031), 불일치는 `CONFLICT.CONCURRENT_UPDATE`(409), 콘솔이 불러온 버전을 보냄, `?id=`로 파이프라인 열기. (5) 워크스페이스 영구 삭제가 `raw/{tid}/`·`data/{tid}/`를 목록(S3 LIST)으로 지워 행 없는 객체도 제거(`storage.keys`). (6) 니즈·데이터셋·파이프라인 제안 승인은 proposal_id로 한 번만(`idempotency_keys`, 두 번째는 첫 결과 반환). (7) robots.txt: 같은 호스트 리디렉션 1회 따름, 네트워크 실패는 60초 캐시하고 NET 코드로. (8) web_search는 외부 출처가 필요할 때만, ai_keys 조회 1회로 묶음, 모델 목록은 timeout 10·재시도 없음·실패 60초 캐시·캐시 상한 500. (9) 새 버전 JSONL은 gzip(`.jsonl.gz`), 읽기는 매직 바이트로 gzip/평문 모두. (10) 에이전트 `propose_pipeline` 승인 카드(데이터셋 → 자동 정리 → AI(요청 문장) → 결과)를 만들고 /app/pipelines?id=로 엶.
- 2026-12-28 출시 감사 운영 항목(ops): (1) P0-2 `scripts/backup.py`가 데이터셋 파일(`raw/`, `data/`)을 외부 S3(R2)의 `obj/<키>.enc`로 파일별 AES-256-GCM 봉인해 증분 복사(키 기준 건너뜀, 원본 삭제는 10% 안전 한도 안에서 따라감), 외부 미설정은 SKIPPED(운영은 실패). `restore-check`가 무작위 파일 하나를 열어 SHA-256 대조. 자체 검사 `scripts/test_backup_objects.py`(가짜 S3) PASS. (2) PITR: 운영 Postgres 이미지 = 공식 postgres + WAL-G v3.0.10(sha256 고정, `infrastructure/docker/postgres.Dockerfile`), `archive_command=walg-archive`, `WALG_S3_PREFIX` 비면 SKIPPED, `walg-pitr-check`가 임시 인스턴스로 시점 복구 리허설. 일회용 SeaweedFS로 실제 base backup→WAL→시점 복구 PASS(amd64). Neon을 쓰면 Neon 시점 복구(무료 플랜 최대 6시간·변경 이력 1GB, Neon 요금제 문서로 확인). (3) compose.prod: 메모리 한도 합 9.75GiB, Keycloak 힙 고정, Postgres wal_level 기본값(우리 WAL을 읽는 코드 없음 확인)·max_connections 150, API `WEB_CONCURRENCY=2`, otel memory_limiter 400→200MiB(256m 한도보다 컸음). (4) Grafana 알림 2개(Loki 로그 기준 작업·도우미 예기치 않은 오류). 큐 적체·수집 실패율·AI 한도·p95·PG 연결 수는 지표가 없어 미구현. (5) deploy.md: unseal 런북(§4b), PITR(§6b), expand/contract(§8a), 스테이징 리허설(§8b, `compose.staging.yaml`, `backup.py restore-latest`), AI 데이터 확인표와 처리방침 붙여 넣을 문구(§9), UptimeRobot 상태 페이지(§10), 세금계산서·현금영수증 수동 절차(§11). Oracle 안은 검토 후 폐기(사용자 결정: e2-micro + Neon + Upstash + R2, ADR-0013 대기). 배포는 하지 않음.
- 2026-12-28 무료 한도 절대 초과 금지(ADR-0015 §8, 보안 검토 H1·C2 반영): `udcp/freetier.py` + 0032 `platform.free_usage`(Postgres 원장, SECURITY DEFINER 함수만, 사람→워크스페이스→전체, DB 오류는 거절). R2 Class A/B를 호출 전에 계수·거절(`storage.py`, `backup.py`). 밖으로 나가는 모든 httpx 요청은 전송 전에 송신 바이트를 계수. API 응답은 미들웨어로 계수(700MB에서 내려받기·토큰 중단, 850MB에서 health·로그인만). 워커가 호스트 NIC tx_bytes를 누적(`UDCP_NIC_TX_FILE`). 저장은 데이터셋 전체 + R2 백업 실측 8GB, 사람 500MB, 워크스페이스 250MB(`UDCP_STORAGE_QUOTA_MB` 기본 1024→250). 새 오류 `RATE.FREE_TIER_REACHED`(503). 지표는 운영 300초, `udcp_free_*_ratio`, `python -m udcp.admin usage`. 운영 `UDCP_SIGNUP` 기본값 invite. GCP 지출 차단 스위치 `infrastructure/gcp/billing-killswitch/`(예산 → Pub/Sub → 방화벽 차단 + VM 정지, 결제 중지는 수동). 트레이스·로그 OTLP exporter(requests 사용, 쉬는 상태 약 115MB/월)도 계수되는 세션으로 송신 한도에 넣음. 테스트 tests/test_freetier.py 13개 PASS(실 Postgres). 운영 프로젝트 ax-cdp-product. 스위치는 로컬 자체 검사(가짜 모듈)만 했고 GCP 실배포는 SKIPPED. Google 문서는 이 환경에서 열지 못해 확인 필요로 표시했다.
- 2026-12-28 ADR-0015 P0 측정(로컬 모의, 실제 e2-micro 아님): 운영 이미지와 컨테이너별 cgroup 한도(합계 824MiB, 0.5 vCPU)로 쉴 때 상주 약 586MiB(OS 추정 포함 약 790, 게이트 900 미만). 6만 행 XLSX 내보내기에서 api 256m가 OOM kill(최대 490 필요), worker는 MAX_RAW 20MiB 수집에서 최대 315/320. 판정은 스왑을 두면 들어간다(api 384m+zram, 데이터셋 상한 20MiB, valkey 16m). 추적·로그 OTLP 송신(쉴 때 월 약 115MB)이 §5 예산에 빠져 있었다. 빈 DB에서 마이그레이션 0025가 실패한다. 상세는 ADR-0015 "P0 측정 결과".
- 2026-12-28 ADR-0015 P1 비밀(보안 검토 C1·H4 중 비밀 부분): OpenBao Transit 코드(`_transit*`, `transit_ok`, 관련 테스트 3개)를 지우고 운영 키링을 파일(`UDCP_KEK_FILE`, 기본 `/run/udcp/kek`, 형식 `kid:base64,…` 첫 키가 현재)에서만 읽는다. 운영은 파일 없음·그룹/기타 읽기 권한·`dev-` 키·`UDCP_VAULT_KEYS_PRODUCTION` 존재 시 시작 거부. 지표 `udcp_transit_ok`→`udcp_kek_ok`(알림 `udcp-kek-down`), rekey `current_kek_id`는 키링 첫 kid, backup.py의 openbao tar 백업 제거. 호스트 스크립트 `infrastructure/gcp/secrets/`(fetch-kek.sh, block-metadata.sh, systemd 유닛 2개)는 가짜 curl로 로컬 자체 검사만 했고 실제 GCP 실행은 SKIPPED. 회전 절차는 security-architecture.md §3. tests/test_vault.py 25개 PASS. compose.prod.yaml(openbao 삭제, KEK 파일 마운트)과 `infrastructure/openbao/` 삭제는 남음.
- 2026-12-28 콘솔 감사 대기열(프런트): AI가 제안한 파이프라인 그래프(`graphError`: 블록 종류·필수 설정·선 양끝·입력 수·최종 결과 1개)와 AI 단계 계획(`planError`)을 노드 스키마로 검사해 맞지 않으면 한국어 오류를 보이고 적용하지 않음(model.ts, PipelineCard, Pipelines 실행). 미리보기에 저장됨/저장되지 않은 변경 표시. 드래그 중 재렌더 줄임(StepNode·Config·미리보기 표 memo, 핸들러 useCallback, Config는 id+data만 받음). 캔버스가 숨겨졌거나 입력칸에 포커스가 있으면 deleteKeyCode 끔. Pipelines refs 경고 해결. 데이터셋 미리보기와 파이프라인 미리보기에서 중첩 JSON을 한 줄 요약 + 눌러서 펼치기로 표시(`components/data/ValueCell.tsx`). FAQ·홈·로그인·데이터 가공·에이전트 문구에서 무료 베타 중 유료 충전을 약속하는 표현 제거(설정 화면은 기존 `billing_enabled` 분기 유지). tsc·oxlint·build 통과, 브라우저 확인은 안 함.
- 2026-12-28 백엔드 감사 대기열: 채팅은 이전 턴(사용자·비서)의 URL을 본 주소로 인정(`_known_urls`), web_search는 엔진 전체 20초 마감(`UDCP_AI_SEARCH_DEADLINE`, 늦은 엔진은 버림), 200+HTML 응답은 AI.PROVIDER_UNAVAILABLE, Gemini 400 잘못된·만료 키는 AI.AUTH_FAILED, 제안은 저장·응답 전 redact(바뀌는 SQL 제안은 버림), 기존 data.go.kr 연결(CONNECTED) 재사용 제안, AI SQL(query_connection·propose_sql)은 `UDCP_AI_SQL=1`일 때만. 데이터셋: write_mode replace(기본)/append/upsert(key_columns, source에 저장, 10만 행 초과 시 오래된 행부터 잘림), rows API `where=열=값`(열 이름은 버전 fields로 검증, 메모리 필터), 원본 새 버전 시 그 데이터셋을 읽는 파이프라인 데이터셋을 같은 트랜잭션에서 jobs로 갱신 예약(체인 5단계·순환 차단·일일 실행 한도), 0033으로 토큰 scope `datasets/<id>`(데이터셋별 토큰, 기존 경로 접두 검사 그대로), CSV 1000행 묶음 스트리밍, XLSX `UDCP_XLSX_MAX_ROWS`(기본 5만) 초과 시 VAL.EXPORT_TOO_LARGE(413, CSV 안내). 테스트 4개 파일 96 통과(실패 3: 초대 메일 SMTP 500, 로컬 freellmapi 키 401로 실제 무료 모델 2건).
- 2026-12-28 ADR-0015 P3 인프라·P4 관측(파일만, 실제 VM 미검증): `compose.prod.yaml`을 e2-micro용 단독 파일로 재작성(postgres 160m·valkey 16m `noeviction`+AOF·api 384m `WEB_CONCURRENCY=1`·worker 320m `UDCP_WORKER_SLOTS=1`·web 48m·otel-agent 48m = 976MiB, P0 측정값 기준, zram 512M+스왑 1G 전제; `archive_timeout=3600`; R2 앱 토큰/백업 토큰 분리; KEK `/run/udcp/kek`는 api·worker만 읽기 전용; 전 서비스 `cap_drop: ALL`·`no-new-privileges`, api·worker·web·valkey 읽기 전용 FS; Keycloak·OpenBao·S3·관측 스택 제거; freellmapi는 `--profile freellmapi`, 128m, 포트 없음). Caddyfile: `auth.` 블록 삭제, CSP 전체와 Permissions-Policy(검토 M2). `infrastructure/monitoring/otel-agent.yaml`(공식 core collector, `udcp_*` 지표만 Grafana Cloud로, 추적·로그는 버림, 로컬 실측 쉴 때 23MiB). `infrastructure/gcp/vm/bootstrap.sh`(Docker, journald 300M, zram+스왑, 코어 덤프 끔, unattended-upgrades, P1의 metadata-block·secrets 유닛 설치, NIC 타이머, 컨테이너 토큰 차단 자가 검사; shellcheck PASS). deploy.md §0~§5·§6d·§7·§10을 새 배치와 `ax-cdp-product` gcloud 명령표(전용 SA, IAP SSH, 80/443)로 개정. `Legal.tsx` 호스팅을 Google Cloud us-west1·Cloudflare R2로 바꾸고 국외 이전 세부 표(받는 자·국가·항목·목적·시기·보유 기간) 추가(`tsc -b` PASS). `make prod-config`를 단독 파일 검증으로 변경. 검증: `docker compose config -q` PASS(더미 env, 프로필 포함), Caddy validate PASS, otel-agent validate PASS. 남은 일: `backup.py` local 대상 제거(H6), roles.psql keycloak 줄(P2), 마이그레이션 0025 빈 DB 실패, walg-pitr-check 160m OOM 위험, openbao-fixture·`infrastructure/openbao/` 삭제(자동 모드가 막음).
- 2026-12-28 ADR-0015 P2 신원(로컬 발급자 PASS, Google 실로그인 SKIPPED): API가 Google OIDC를 직접 한다(`session.py` 재작성). 공급자는 코드 상수, id_token은 RS256·iss 두 변형·aud 단일값·azp·exp/iat(10분)·nonce·email_verified·PKCE·state 1회 사용·사전 쿠키 결속(H3). 봉인 키는 HKDF(sid, salt=서버 비밀 `UDCP_SESSION_SECRET_FILE`)(H2). 유휴 30분(SET XX로만 연장)·최대 10시간·사용자 색인 `bff:user:<h(sub)>`(HEXISTS로 검사, 기기 끊기·전체 로그아웃 `DELETE /me/sessions`·계정 삭제·`udcp.admin signout`)(H5). `nx_` 아닌 Bearer는 401, 운영에서 dev 값·Google 값 누락·http CONSOLE_URL·세션 비밀 없음이면 시작 거부(H4). Keycloak 코드 경로·`directory.py`·backchannel 삭제, `tests/kc.py`→`tests/idp.py`(세션 쿠키), `test_session.py`는 pytest 안의 로컬 OIDC 발급자로 음성 테스트 포함. roles.psql keycloak 줄은 `KEYCLOAK_DB_PASSWORD`가 있을 때만, backup.py keycloak 덤프·web.Dockerfile `VITE_OIDC_AUTHORITY` 제거. 남은 것: 개발 compose의 Keycloak·`make keycloak-sync`·realm 파일 삭제, compose.prod에 세션 비밀 마운트, 폴링이 유휴 타이머를 늘리지 않게 하기, step-up(D8), 영구 사용자 차단 표.
- 2026-12-28 P1 보안 검토 반영: 키링 오류 메시지가 키 원문 대신 항목 번호만 냄(`#n`), KEK 파일은 O_NOFOLLOW+fstat로 일반 파일·0400·소유자 확인, 비텍스트는 VaultError. 메타데이터 차단을 raw PREROUTING DROP + `RequiredBy=docker.service`(실패 시 Docker 미기동)로, `udcp-app.service`(KEK 뒤 compose up, 재시도) 추가, fetch-kek에 curl 시간 제한·재시도·고정 경로·kid 중복 거부. 회전 문서: rewrap은 worker 컨테이너에서, 오프라인 사본도 옛 kid 보존. tests/test_vault.py 28개 PASS, shellcheck PASS. 호스트 유닛은 GCP 실행 SKIPPED.
- 2026-12-28 콘솔 UI(백엔드 신규 기능 연결, tsc·lint·build 통과, 실제 화면 E2E 미실행): 데이터셋 만들기(API·DB 표 가져오기)에 새로 가져올 때 방식 바꾸기/이어붙이기/키로 갱신(`components/data/WriteMode.tsx`·`writeRules.ts`, 키 열은 열을 알면 체크박스, 모르면 쉼표 입력), API 토큰에 데이터셋 고르기(최대 20, '데이터셋' 범위와 서로 배타)·목록에서 `datasets/<id>`를 이름으로 표시, 에이전트 출처·연결 카드에 connection_id가 있으면 '기존 연결 사용'으로 키 없이 가져오기 단계로, 데이터셋 행 보기에 열=값 조건(최대 10)과 20행 페이지(버전 고정), XLSX 내보내기 VAL.EXPORT_TOO_LARGE면 오류 옆에 'CSV로 받기'(데이터셋·파이프라인). 데이터셋 수정 API가 없어 수정 화면은 없음.
- 2026-12-28 ADR-0015 H6·H-2·C1 백업/검사: `backup.py`의 `local` 대상 삭제, 대상은 `BACKUP_S3_*` 하나(없으면 SKIPPED, 운영은 FAILED; https만, 운영 아닐 때 loopback http 허용), 앱 버킷은 앱 토큰으로 읽기만, R2 업로드는 이번 실행 누적량+이번 크기로 저장 상한 검사(WAL-G 기본 백업 크기 포함). `walg-pitr-check` 임시 Postgres를 `shared_buffers=16MB`·`max_connections=5`·`hot_standby=off`·`autovacuum=off`로. `infrastructure/gcp/vm/check-metadata.sh`(bootstrap·`make verify`·`make verify-prod`가 공용, GCE 아니면 SKIPPED). 검증: `scripts/test_backup_objects.py` PASS, ruff PASS, shellcheck PASS, 로컬 rehearsal(DMI 가짜, 메타데이터 서버 없음)에서 busybox·exec 경로 PASS, 없는 컨테이너 FAIL. 실제 VM·R2·160m PITR 미검증.
- 2026-12-28 P1 세션 비밀: `fetch-kek.sh`가 `udcp-session-secret`도 받아 `/run/udcp/session_secret`(0400, uid 10001, 원자적, 32바이트 미만 거부, 값 출력 없음)에 쓴다. `vault.read_secret_file`(O_NOFOLLOW·fstat·일반 파일·0400·소유자)로 KEK와 세션 비밀이 같은 검사를 쓰고, 운영에서 세션 비밀이 개발 값이면 거부. deploy.md §1·§1b·§4에 비밀 생성·권한. 가짜 curl 자체 검사·shellcheck PASS, test_vault·test_session의 비밀 관련 34개 PASS. GCP 실행 SKIPPED.
- 2026-12-28 freetier 보안 검토 반영(출시 전 필수): C-1 토큰 요청이 만든 사람 몫을 넘으면 그 워크스페이스만 닫음(빈 주체 표시 제거), H-1 내려받기·토큰 동시 2개/프로세스 + 스트리밍 중 256KB마다 계수, M-4 월 한 번 계산, M-5 재시작 직후 Postgres에서 전체 송신 읽기(5초 캐시, 실패 시 거절), M-3 `/health`·`/auth/session` IP당 60/분·연결 시험 사람당 10/분(익명 소진은 수용으로 문서화), Class B 워크스페이스 몫, NIC 파일 5분 초과 시 오류, 0032 `free_nic` 음수 거절·`search_path`에 pg_temp. 킬스위치: VM 정지 먼저·세 호출 모두 시도 후 실패 시 예외·`--retry`·`--no-allow-unauthenticated`, `ACK_COST`(재개 후 같은 달 재정지 방지)와 재개 절차, 크레딧 `include-specified-credits FREE_TIER,DISCOUNT`[확인 필요], IAM 역할 분리(정지는 IAM 조건으로 VM 하나, get 제거), VM·기본 SA에 pubsub.publisher·Editor 금지. 테스트 test_freetier 20개 PASS, 관련 묶음(api·tracing·connections·ratelimit·tenancy·admin) 115 PASS / 1 FAIL(초대 메일 SMTP, 기존 문제). 0032는 로컬 dev DB에 함수만 CREATE OR REPLACE/ALTER로 다시 적용(0033 downgrade가 기존 테스트 행 때문에 실패해 downgrade/upgrade 불가, 새 DB 검사는 auto mode가 .env 읽기라며 차단).
- 2026-12-28 ADR-0015 P2 보안 검토 반영: /logout은 Valkey 실패 때 쿠키를 지우지 않고 AUTH.PROVIDER_UNAVAILABLE(콘솔이 실패를 알림), 콜백 실패는 현재 세션을 끊지 않음(M-2), 운영자 `udcp.admin block/unblock`(TTL 없는 `bff:block:<h(sub)>`, 로그 남김)(M-3), 콘솔 자동 새로고침은 `X-Poll: 1`로 유휴 타이머를 늘리지 않음(M-4), RedisError는 전역 처리기로 503, 20세션 초과는 가장 오래된 세션 축출, 로그인 한도는 IPv6 /64 단위, dev-login CSRF, JWKS cache_keys 끔. CI·`make ci`·verify-env의 Keycloak 단계 제거(dev compose의 Keycloak과 `make keycloak-sync` 대상은 남김). 로그인·세션 종료 감사는 테넌트 감사 표가 맞지 않아 앱 로그로만 기록.
- 2026-12-29 브랜드 키트 `brand/`: 정사각 로고(잉크·인버스, SVG + 256/512/1024 PNG, GitHub 조직 아바타용), 워드마크·로크업(라이트/다크, SVG + PNG 투명), README(용도·최소 크기·여백·색). 형상은 콘솔 마크와 동일해 public/brand·favicon 변경 없음. PNG는 Playwright Chromium으로 렌더, 512·256·32px·로크업·워드마크 눈으로 확인.
- 2026-12-29 ADR-0016 그룹 D(무료 한도·지표): freetier 송신 기본값 3000/3500/4000MB(Render 5GB), 사람·워크스페이스 몫 200MB, 월 경계 전부 UTC(UTC-8 제거), env 재정의·R2 카운터 유지, NIC 파일 없으면 앱 계수만(GCP 선택지), Neon CU-시간·송신은 추정만(모듈 문서). metrics push는 Postgres를 읽지 않고 프로세스 캐시 값(`freetier.cached_usage`)만 보냄(Neon 유휴 보장). tracing은 운영에서 `UDCP_OTLP_TRACES=on`일 때만 exporter 설치. ADR-0015 §8에 ADR-0016 포인터 한 줄. test_freetier·test_tracing 27 pass. `.env.example`의 옛 700/850/900 주석은 그룹 F 몫으로 남김.
- 2026-12-29 메일: `MAIL_TRANSPORT=smtp|brevo`(Brevo HTTPS API, `BREVO_API_KEY`, 10초·재시도 없음, freetier가 계수), 모든 메일 text+HTML(값 이스케이프, 인라인 스타일, 이미지·추적 없음), 제목 `[Nexus]`, 발송 실패는 `NET.MAIL_FAILED`(502, 재시도 가능; 초대는 롤백). 새 알림(outbox→`notify.relay`, 실패해도 본 작업 유지·다음 sweep 재시도): 초대 수락→초대한 사람, 구성원 제외→제외된 사람, 워크스페이스 삭제 예약→소유자(`delete_after` 포함). 테스트 `test_mail.py`, `test_members.py` 2건.
- 2026-12-29 문서: README를 영어(기본)·한국어·일본어·중국어 간체 4개 언어로 다시 작성(스택, 아키텍처, 디렉터리 구조, 로컬 실행, 설정, 배포, 보안, 기여, 라이선스 미정)하고 docs/README.{md,ko,ja,zh-CN}.md 목차 추가. ADR-0016 링크는 작성 중(파일 없음). 코드 변경 없음.
- 2026-12-29 워크스페이스별 콘솔 주소 `/app/w/<slug>/<page>`: 공유한 링크가 같은 워크스페이스를 연다. 코드는 `/app/<page>`로 이동하고 `nav.appUrl`이 현재 slug를 붙임. `/app`·옛 `/app/<page>` 링크는 마지막(없으면 첫) 워크스페이스로 쿼리·해시 유지해 이동, 전환기는 주소를 바꿈, 모르는/구성원 아닌 slug는 '워크스페이스를 찾을 수 없거나 접근 권한이 없어요'(다른 곳으로 대신 열지 않음). API는 그대로 X-Tenant-Id. 메일(notify)·토스 결제 복귀 주소도 slug 포함. E2E `workspace is in the address` 추가(미실행).
- 2026-12-29 CI 수정: lint-imports 2건 해소(계약 변경 없음). billing.reconcile_topups는 엔진을 인자로 받고 worker가 system_engine을 넘김(main→billing→provisioning 끊음). 예외→오류 코드 매핑을 egress.classify_exc로 내리고 connections·webtable이 공유, pii_column/PII/PEOPLE은 profile로 옮기고 browse가 재노출(profile→browse·connections 끊음). assistant /models: 열 수 없는 워크스페이스 AI 키(AI.NOT_CONFIGURED)를 "공급자 장애"로 세어 configured=true가 되던 문제 수정. test_assistant·billing·worker·browse·webtable·connections·datasets·tuning·pipelines 203 pass, mongodb/sqlserver/clickhouse 카탈로그 3건은 fixture 컨테이너 정지로 실패(인프라).
- 2026-12-28 ADR-0016 카드 없는 무료 호스팅(제안, 문서만, 코드 변경·가입·배포 없음): GCP e2-micro를 버리고 Cloudflare Pages(콘솔, `/api/*`는 Pages Function 프록시로 같은 출처 유지 + 원본 비밀 헤더) + Render Free(API와 워커를 한 프로세스로, `UDCP_INPROCESS_WORKER=1`, 512MB 상한 MAX_RAW 10MiB·XLSX 1.5만 행·LRU 16MB) + Neon Free(Singapore, 0.25 CU 고정, 풀러, 워커는 commit 이벤트로 깨고 다음 할 일까지 대기해 DB가 잠들게) + Render Key Value(Upstash 월 50만 명령은 폴링으로 소진 가능) + R2. 공식 한도를 URL과 함께 인용(Render Hobby 송신 5GB, 587 차단 → Brevo HTTPS API, 무료 워커·크론 없음; Neon 100 CU-시간·PITR 6시간·IP Allow 없음; Functions 하루 10만). 백업은 GitHub Actions 일일 pg_dump(공개키 봉인)로 R2 002. 카드가 없어 R2만 과금될 수 있음. freetier 송신 기본값 3000/3500/4000MB·UTC. 미확인: Neon BYPASSRLS 생성, Render 비밀 파일 권한, 유휴 연결의 정지 영향(P0).
- 2026-12-29 ADR-0016 그룹 E(콘솔·Pages, 배포 없음): `functions/api/[[path]].ts` 같은 출처 프록시(RENDER_ORIGIN, X-Origin-Auth 부착, 클라이언트 X-Origin-Auth·X-Client-IP 제거 후 CF-Connecting-IP로 X-Client-IP, redirect manual, Set-Cookie 그대로, no-store, docs 404, 2MB 413, 90초 무응답·연결 실패 502 NET.CONNECT_REFUSED 문제 JSON), `public/_routes.json`(/api/*만), `public/_headers`(Caddyfile CSP·HSTS·nosniff·Referrer·X-Frame-Options·Permissions-Policy, /assets immutable, index no-cache), functions/tsconfig를 tsc -b에 포함. Data 폴링 5초·/datasets만, Status 120초, Legal 위탁·국외 이전 표를 Render·Neon(싱가포르)·Cloudflare Pages/R2·GitHub·Brevo로. tsc·lint·build PASS, wrangler 4.177 pages functions build PASS, 로컬 가짜 원본 대상 자체 점검(헤더 교체·쿠키·302·404·413·502) PASS. 실제 Pages 배포·SPA 폴백은 미검증.
- 2026-12-29 ADR-0016 그룹 F(인프라·운영, 배포·가입 없음): Dockerfile 2단계(런타임에 uv 없음, 619→438MB), `$PORT`, `--no-proxy-headers`, GID 1000 그룹(rendersecrets), `MALLOC_ARENA_MAX=2`(빌드·import·그룹 확인 PASS). `render.yaml`(무료 웹 ax-cdp-product + 무료 KV noeviction, 비밀은 sync:false, 비밀 파일 udcp_kek·udcp_session_secret 주석; Blueprint 스펙 대조, KV는 connectionString만 주므로 VALKEY_HOST 수동). `scripts/backup.py`: `PG_DUMP_DSN`(Neon 직접, udcp_backup)이면 러너의 pg_dump/psql(`--enable-row-security`), WAL-G 건너뜀, `BACKUP_PUBKEY` 공개키 봉인(X25519+HKDF+AES-GCM, UDCPBK2), 복원은 `BACKUP_PRIVKEY_FILE`(0600), `keygen`, `usage-check`(80%면 실패); 기존 BACKUP_KEY 경로 유지. `.github/workflows/backup.yml`(매일 18:00 UTC+수동, environment backup·main만, SHA 고정, contents:read). roles.psql: udcp_backup(PG_BACKUP_PASSWORD 있을 때), 비슈퍼유저(Neon) 실행 가드(SUPERUSER/BYPASSRLS 생략, udcp_owner SET 멤버십, REASSIGN은 슈퍼유저만, pg_read_all_data 실패는 경고); 마이그레이션 0035(udcp_backup 함수 권한, BYPASSRLS 없는 롤만 using(true) 정책). GCP 파일 비활성 표시, deploy.md 상단에 Render+Neon+Pages 절차. 검사: test_backup_objects PASS(봉인 테스트 추가), ruff PASS, actionlint·shellcheck PASS, YAML 파싱 PASS, roles.psql 임시 postgres:17 컨테이너에서 슈퍼유저·비슈퍼유저 2회 실행 PASS, 0035 SQL 업·다운 PASS. 미검증: 실제 Neon·Render·Actions 실행, database-reviewer 검토(roles.psql·0035).
- 2026-12-29 ADR-0016 그룹 A·B(코드만, 배포 없음): `worker.start_inprocess`(UDCP_INPROCESS_WORKER=1, 기본 꺼짐·승인 필요, 앱 엔진 commit → `wake`, 쉴 때 `next_wait` 5초~UDCP_SWEEP_EVERY), MAX_RAW/XLSX/JSONL 캐시 env(운영 10MB/15000행/16MB), 수집·XLSX 공용 세마포어 `HEAVY`, `UDCP_DB_NULLPOOL=1`(앱 NullPool, system 1+1), `/api/v1/livez`, OriginLock(UDCP_ORIGIN_SECRET, 상수시간 비교, X-Client-IP는 통과 시만, Render 운영에서 32자 미만이면 시작 거부), 요청 본문 2MB 한도(413), redirect_slashes=False, 데이터셋 OpenAPI servers=CONSOLE_URL, /status 캐시 60초, vault Render 비밀 파일(운영+UDCP_SECRET_SOURCE=render+/etc/secrets 아래만 0440·다른 소유자 허용). tests/test_hosting.py 새로.
- 2026-12-29 기능 공백 MUST 백엔드(M1·M2·M3·M4·M8·M9, 마이그레이션 0034, 실제 로컬 Postgres·Valkey·Mailpit 테스트 7개 PASS): (M1) `platform.consents` append-only(앱은 `consent_add`·`consents_of` SECURITY DEFINER만, UPDATE·DELETE·INSERT 직접은 권한 없음), `GET/POST /me/consents`(terms·privacy·age14 모두 true, 현재 `UDCP_LEGAL_VERSION`=2026-12-28만), `GET /me`에 `consent_required`·`legal_version`, 동의 전 `POST /tenants`는 `AUTH.CONSENT_REQUIRED`(403). (M2) `GET /me/export`(프로필·동의·기기·소속·내가 했거나 나에 관한 감사 기록, 사람당 시간당 3회), `GET /tenants/current/export`(소유자만, 토큰 불가, 구성원·연결(키 없음)·데이터셋·파이프라인 정의, 5MiB 초과 `VAL.WORKSPACE_EXPORT_TOO_LARGE`, 감사 `data.exported`). (M3) `platform.notify_prefs`(RLS FORCE, 멤버십 FK cascade), `GET/PUT /me/notifications {job_failures}`, 작업 실패 메일만 선택 메일: 끈 관리자는 제외, 워크스페이스당 UTC 하루 20통(`UDCP_OPTIONAL_MAIL_PER_DAY`, Valkey 창) 초과는 로그 후 생략. 초대·키 만료·삭제 예약·구성원 메일은 그대로. 마케팅 동의 없음. (M4) `platform.signup_allow`(CLI `admin allow add|remove|list`, env `UDCP_SIGNUP_ALLOW`는 대체값), 막힌 이메일은 `platform.waitlist`(중복 없음, `admin waitlist`). (M8) `admin today`(24시간 새 워크스페이스·첫 동의 인원·대기 명단·실행 상태별·실패 종류별·선택 메일·백업/restore-check 나이·무료 한도 %, 주소 없음). (M9) `GET /audit-events?before_seq=` + `next_before_seq`. 남은 것: worker.py `PRUNE`에 waitlist 90일 줄 추가(다른 작업자 파일), 자동 중지 메일 자체가 없음(감사 기록만), 콘솔 화면(동의·내보내기·알림 토글·대기 명단 안내·더 보기), 처리방침에 대기 명단 90일 보관 문구.
- 2026-12-29 ADR-0016 A·B 보안 검토 반영: livez는 EgressMeter 제외(H1), BodyLimit bytearray+30초 본문 시간 한도(TIMEOUT.READ), uvicorn --limit-concurrency 40·--timeout-graceful-shutdown 10, wake는 Session after_commit(M3), next_wait에 lease_until(M4), 종료 공유 마감 15초, /status 워커 판정은 스레드 is_alive(M5), system 풀 1+2·pool_timeout 10·connect_timeout 10(L2), OriginLock이 websocket 거절(L4).
- 2026-12-29 에이전트 연결 폼(출처 무관): `udcp/connectform.py` 하나의 폼 모델(비밀 아닌 항목만: label·pattern·help·value, 경로 템플릿, 목록 위치) + 파생기(디렉터리 sample, OpenAPI 연산 → path/query 파라미터, read_web_page 표 → 수집 폼, 리서치 초안) + 수동 확인 오버라이드(data.go.kr 서비스경로·요청변수(serviceKey 입력 차단), KOSIS orgId·tblId·prdSe, Hugging Face dataset·config·split, AI Hub·서울 열린데이터광장은 access=guide). 파생 폼은 비신뢰 데이터: 항목 12개·값 300자 상한, OpenAPI pattern은 쓰지 않음(ReDoS), 이름 정규식, https만. `propose_connection`에 `values`(대화에서 뽑은 값) 추가: 형식 불일치·키처럼 보이는 값은 버리고 모델에 이름만 알림. `sources.py`: Hugging Face Dataset Viewer(키 없음, 실제 호출 200 확인) 추가, `GUIDES`(aihub, seoul) 추가(프리셋 아님, 연결·시험 불가). 콘솔: `components/assistant/{form.ts,ConnectForm.tsx}`(필드 단위 한국어 검증, 경로 조립, 가이드 명령·복사), ConnectionCard가 폼으로 가져오기(옛 sample 카드는 pathForm으로 호환), 수집(web_page) 연결, RunStatus에 분석 진행 표시(감속 모션 존중) → 분석 리포트(행·열·형식·빈 값·개인정보·키 후보·품질 제안, 실제 profile) → "AI에게 가공 제안 받기"(propose_pipeline)·실패 시 다시 가져오기. 에이전트 감사 반영: 디자인 F-1~F-3, 접근성 F-AS1~5·F-AC1~3·F-SEL1(Assistant), 성능: RichText memo, AiKeys lazy 청크, assistant.py `anthropic` 지연 import. 테스트: test_connectform 7개 + test_assistant 갱신, 관련 80개 PASS. 파일 업로드 경로는 아직 없음(가이드 출처는 내려받기 안내까지만).
- 2026-12-29 성능 감사 백엔드(B1~B4·C1 일부·D1): 지연 import(oracledb·paramiko·OTel SDK→`udcp/traceexport.py`), `import udcp.main` 190MiB→117MiB(이 중 anthropic 약 47MiB는 별도 작업분). `/rows`는 줄 단위 건너뛰기, 큰 버전은 임시 디스크 캐시(`UDCP_JSONL_DISK_MB`, 운영 64), XLSX 행 단위 기록+파싱 전에 `HEAVY` 획득(L3), 폴링 왕복 감소(Valkey PING 제거, `memberships_of` autocommit, 상세 조회 1질의 병합), `/audit-events` 체인 검증은 `verify=true`일 때만(콘솔은 후속 요청). `make test` 552 PASS·16 SKIPPED·20 FAIL(18: MongoDB·SQL Server·ClickHouse 픽스처 미기동, 2: 재실행 시 PASS).
- 2026-12-29 데드코드 삭제(사용자 승인, docs/reviews/2026-12-29-dead-code-plan.md) + DB 검토 반영: 파일 83개 약 11,770줄 삭제(OpenBao `infrastructure/openbao/`·openbao-fixture, Keycloak `infrastructure/keycloak/`·`scripts/keycloak-sync.py`·compose 서비스·env·roles.psql 블록, GCP 선택지 19개(`infrastructure/gcp/`, `compose.prod/staging.yaml`, Caddyfile, web/postgres Dockerfile, WAL-G, otel-agent), `prototypes/`, `.specify/`·speckit 스킬 9개, 콘솔 미사용 SVG 2개·템플릿 README·`Logo`). 코드: `nic_tick`·`UDCP_NIC_TX_FILE` 제거, `backup.py`의 WAL-G·`restore-latest`·worker 안 KEK 경로 제거(로컬·PG_DUMP_DSN·BK1/BK2 유지), 운영은 호스트와 무관하게 `UDCP_ORIGIN_SECRET` 필수, KEK 기본 경로 `/etc/secrets/udcp_kek`, `test_db_connections`의 PERM.DENIED는 관리자가 만든 `zz_test_no_connect` DB로. dev `httpx` 중복 제거, `greenlet`은 지우면 pytest 수집이 실패해 유지. DB 검토: H1 `backup.py` RLS 빈 표 감지 시 FAILED(backup·restore-check), H2 `database/migrations/rls_fallback.py`를 0035와 env.py(0035 이후 매 upgrade)가 실행, H3 udcp_backup 항상 NOLOGIN 생성·비밀번호 있을 때만 LOGIN, M1 roles.psql 끝 롤 불변식 검사, M2 `free_set_backup_level`(0036)·`free_set_level` 회수, M3 pg_read_all_data 실패 시 중단, M4 CI `roles-non-superuser` 잡, LOW 0036이 SECURITY DEFINER search_path에 pg_temp 추가. 검증: 일회용 postgres:17 superuser·non-superuser 각각 roles.psql 2회+upgrade head 2회+RLS_GAPS 빈 값+pg_dump PASS, M1 음성 검사 PASS, pytest 155 passed/5 skipped(MySQL 픽스처 미기동), test_backup_objects PASS, ruff·lint-imports·actionlint·compose config PASS.
- 2026-12-29 콘솔·사이트 감사 수정(디자인 A–E, 접근성 상위 항목, 프런트 성능)과 기능 MUST 콘솔 화면: brand Dialog `useConfirm`으로 `window.confirm` 전부 교체, `Field` 한국어 필드 오류, 입력 테두리 `field` 토큰, 카드 16px·패널 20px, 탭 ring, `.brand-panel` 단색, 모션 토글(`data-motion`), 슬러그 자동 생성, 메뉴 "API"(`/app/api-docs`, 토큰 이동), "사용량 · 결제", 온보딩 가공·API 공개 단계(튜토리얼 자동 열림 없음), 콘솔 페이지 지연 로딩, three.js/DataNetwork 삭제(Console 청크 427→53kB, three 544kB 제거), 공개 사이트 스플래시 없음. M1 동의 게이트(`pages/Consent.tsx`), M2 내 데이터·워크스페이스 내보내기, M3 작업 실패 메일 토글, M4 대기 명단 안내, M5 데이터셋 신선도 칩(`version_at` 기준, 자동 중지 플래그 없음), M6 도움말·최근 trace id, M7 공지 배너(`src/notice.ts`), M9 활동 기록 더 보기, 처리방침에 동의 기록·대기 명단 90일 보관. tsc·lint·build PASS. API 미기동이라 콘솔은 mock 응답으로만 화면 확인. 남은 것: Assistant 파일 2곳이 `lib/brandmark`에서 BrandMark를 가져오면 `icons.tsx` 재수출 삭제(index 90.8→77.7kB gzip), `make types`(코디네이터), 어시스턴트 접근성 항목.
- 2026-12-29 에이전트 연결 폼 3단계: (1) 카드가 처음부터 규격 항목+키 입력을 함께 보여 주고, 제출하면 연결 → 키 시험 → 통과 시 입력값으로 데이터셋 생성·분석까지 이어짐(ConnectionCard 단일 흐름, ImportCard 삭제). (2) 실시간 채우기: 같은 대화에서 같은 출처의 propose_connection은 첫 카드를 그 자리에서 갱신(`form.ts` mergeCards, 서버 prefill이 `filled` 표시, `useLiveValues`가 사용자가 직접 바꾼 값은 유지·지운 칸은 새 값으로). (3) 파일 업로드: `POST /datasets/upload`(본문=파일, 1.5MB 조각·upload_id, 전체 UDCP_MAX_RAW_MB, 2MB 본문 한도·Pages 프록시 대응), `udcp/filerows.py`(CSV/TSV(UTF-8·CP949), XLSX 첫 시트, JSON, JSONL, ZIP: 항목 200개·선언 크기·실제 압축 해제 예산·경로 조작·암호화 거부, 디스크에 풀지 않음), 마이그레이션 0037(datasets_has_source에 source ? 'upload' 허용), 작업자가 `raw/<t>/<d>/upload`를 읽어 버전 저장 후 임시본 삭제, 새로고침은 버전 RAW에서 다시 읽음. 오류 코드 VAL.FILE_TOO_LARGE·VAL.UNSUPPORTED_FILE 추가. 콘솔: UploadCard(가이드 카드 + 입력창 + 버튼), lib/api가 Content-Type 지정 허용. BrandMark 직접 import로 index 청크 90.80→77.70 kB gzip. 테스트: test_upload 4개 포함 관련 125개 PASS.

## 2026-12-29 운영 준비(ADR-0016): Neon 적용 (사용자 승인)
- Neon(aws-ap-southeast-1, PostgreSQL 18) DB `udcp`에 roles.psql 적용, `neondb` PUBLIC CONNECT 회수, `alembic upgrade head` → 0037. 확인: 롤 4개 풀러 로그인 OK, udcp_system·udcp_backup BYPASSRLS=t(Neon 허용), udcp_backup ∈ pg_read_all_data, RLS_GAPS 비어 있음.
- 비밀 값은 운영자 PC `~/.udcp/`(0600)에만 있다. GitHub `backup` 환경에 BACKUP_DSN 설정. R2 `cdp-product-002` 잠금 규칙 7일.
- Neon이 18이라 backup.yml을 postgresql-client-18로 바꿨다. 로컬 복원 리허설(postgres:17)은 18 덤프로 아직 안 해봤다.
- 남음: Render 서비스·비밀 파일, Pages 배포, R2 토큰, Brevo, Google 운영 리디렉션 URI, UptimeRobot.
- 2026-12-29 라이브(사용자 승인 "실제 라이브까지"): Render `srv-dcpgk3ui0phs73ct35ng`(free, singapore, 브랜치 feat/p1-p2-connectors-webhooks-e2e@53386dd, 자동 배포 끔), KV `red-dcpgd7mk1f9s73encarg`(free, noeviction), Pages `ax-cdp-product`(RENDER_ORIGIN·ORIGIN_SECRET 비밀). 확인: livez 200(직접·Pages), 직접 /me 404(OriginLock), Pages /status api·database·cache·worker UP, storage DOWN(R2 토큰 전), /auth/login → Google 302(PKCE, 운영 리디렉션). 실제 Google 로그인·메일·업로드는 아직 안 해봤다.
- 2026-12-29 prodsim 결함 2건 수정(fix/prodsim-findings): ① uvicorn `--limit-concurrency 40`이 유휴 keep-alive 연결까지 세서 느린 본문 150개에 livez가 503이었다. 옵션을 빼고 main.py에 InFlight(앱 안 요청 40, livez 제외, 넘치면 503 RES.CPU_THROTTLED)와 BodyLimit 본문 읽기 슬롯 40(2 MB × 40 = 80 MB 상한)을 넣었고 BODY_SECONDS를 30→20초로 줄였다. test_hosting 20개 PASS. 실제 부하 재측정(prodsim slowloris/poll)은 아직 안 했다. ② Pages에서 없는 /assets/*가 index.html + immutable 1년 캐시로 나갔다. public/assets/404.html을 두어 404(no-store)로 바꿨다. `wrangler pages dev`로 확인(없는 자산 404, 실제 자산 200 immutable, SPA 경로 200).
- 2026-12-29 prodsim(`make prodsim MODE=smoke|full|suite`, scripts/prodsim/): Render Free·Neon·Pages 로컬 흉내 측정. full = API e25ffe1 이미지, `--cpus=0.1 --memory=512m`, 자체 PG17·Valkey 25MB·SeaweedFS(모두 흉내). 결과: 비밀 파일 0444 root·0400 root는 기동 거부(설계대로), 0440 root:1000 기동. 콜드 기동 18~97초(호스트 부하에 따라 다름), 유휴 RSS 125MiB, 최대 RSS 304~327MiB(9.5MiB CSV 업로드 수집), OOM 0. 10MiB 수집 정점 228MiB. 내보내기는 freetier HEAVY_SLOTS=2와 xlsx 슬롯 1개로 막혀 정점 150MiB. 50개 폴링 클라이언트(keep-alive)에서 --limit-concurrency 40 때문에 503이 36~43%, 0.1 CPU에서 p95 21~25초. 느린 본문 연결 150개: 39개는 30초 뒤 504, 111개는 바로 503. **그동안 livez도 약 25초 503**(Render 헬스 체크·UptimeRobot 위험). SIGTERM 10.3초 종료, SIGKILL 뒤 lease 복구 65초(attempt 2 COMPLETED). 유휴 6분 SQL 0·새 연결 0, udcp_system 유휴 연결 1개는 유지. roles.psql(neondb_owner, ADMIN 없음)은 pg_read_all_data에서 멈추고, HINT대로 따로 GRANT한 뒤 다시 돌려도 또 실패한다(재실행 비멱등). Pages(wrangler): 경로 우회·헤더 위조·3MB(chunked 포함)·docs 404·302+Set-Cookie·보안 헤더 PASS. **없는 /assets/x.js가 index.html(200)에 immutable 1년 캐시로 나간다.** 백업 backup→restore-check PASS, 표 31개 행 수 일치, RLS 표 12개 0이 아님. PgBouncer는 공식 이미지가 없어 SKIPPED. make test 591 PASS / 1 FAIL(test_membership_mails_are_best_effort: 단독 실행은 PASS, 전체 실행에서 2회 FAIL. 순서 의존 또는 공유 워커 경합 의심). e2e 6 PASS / 3 FAIL: 투어·API 토큰 탭 2개는 콘솔 변경을 따라가지 않은 테스트, Postgres 가져오기는 공유 워커에 UDCP_EGRESS_ALLOWLIST가 없어서다. 계정이 필요한 점검: scripts/prodsim/REAL-CHECKS.md.
- 2026-12-29 PR #1 머지(9803e6d), Render 배포 브랜치 main. 첫 백업 성공: R2 cdp-product-002 `pg/udcp/20261229T015804Z.dump.enc`(166,985 B), 사용량 OK. 가입 open(사용자 결정). Brevo 발송 확인(messageId 수신, 도착은 사용자 확인 대기). 메일 HTML을 콘솔 토큰으로 재디자인, 알림 끝 콘솔 링크는 버튼.
- prodsim(흉내, 실계정 아님): OOM 0, 업로드 최대 RSS ~327 MiB, 백업·복원 행 수 일치. 고칠 것: `--limit-concurrency 40`이 keep-alive 연결을 세서 혼잡 시 livez 503, 없는 `/assets/*`가 index.html + immutable 1년 캐시.
- 2026-12-29 FreeLLMAPI 라우터 호스팅(feat/freellm-host): HF Docker Space용 `deploy/freellm-space/`(공식 이미지 v0.16.90 digest 고정)와 `scripts/freellm/space_deploy.sh`(UNTESTED, 자격 증명 없음). 휘발성 디스크 대책으로 라우터 DB 백업 대상 `GET/PUT /api/v1/system/freellm/backup`(bearer `UDCP_FREELLM_BACKUP_TOKEN`, 2 MiB, 30회/시간, R2 `system/freellm/db.backup`, OpenAPI 숨김, OriginLock은 이 경로만 통과). 계약은 라우터 `server/src/lib/db-backup.ts`에서 확인(PUT octet-stream 2xx, GET 200/404·204=없음). `UDCP_AI_FREELLMAPI_URL`이 있으면 기본 무료 모델 `freellmapi:auto`. 처리방침 4항·FAQ에 무료 공급자 반영. tests/test_freellm.py PASS(로컬 S3 실호출). Space·실라우터 연동은 SKIPPED.
- 2026-12-29: MIT LICENSE added; uptime workflow pings live livez every 5 min (GitHub Actions, public repo, free; keeps Render warm, Neon still suspends); repo topics/homepage set, release v0.1.0 tagged.
- 2026-12-29 e2e·복원 리허설(fix/e2e-and-restore): e2e 실패 원인은 모두 테스트 쪽. 투어는 이제 홈의 'Nexus 둘러보기'로만 열리고(자동 표시 없음), API 토큰은 결제 탭이 아니라 /app/api-docs#tokens에 있고 폐기 확인은 브라우저 confirm이 아니라 페이지 안 대화상자, teardown은 idp.User id 형식(google:zz-test-…)을 uuid로 검사해 세션을 안 지우고 있었다. Postgres 가져오기는 UDCP_EGRESS_ALLOWLIST 없이 뜬 공유 API에서 NET.EGRESS_BLOCKED(설계대로)라 연결 테스트로 먼저 확인해 SKIPPED로 남긴다. 상태 페이지 테스트는 워커가 떠 있어야 PASS. make e2e 8 PASS / 1 SKIPPED(공유 API에 allowlist 없음). 같은 DB에서 다른 세션의 make test → test-clean이 zz-test 동의 기록을 지우면 e2e가 동의 화면에 막힌다(동시 실행 금지). 복원 리허설: R2 cdp-product-002 최신 pg/udcp/20261229T015804Z.dump.enc(166,985B, UDCPBK2) → 덤프 166,917B(pg_dump 18.7) → postgres:18 pg_restore로 로컬 PG17 새 DB에 복원 exit 0, 표 31개 행 수 덤프와 일치(합계 30행), alembic 0037, RLS 정책 44개, 리허설 DB 삭제. Neon 전용 롤(cloud_admin→neon_superuser) 기본 권한 2줄은 TOC에서 빼야 복원된다; restore-check에는 아직 이 필터가 없다(후속). 절차: docs/operations/deploy.md R7-5.
- 2026-12-29 운영자 콘솔 /admin(ADR-0017, 마이그레이션 0038, 브랜치 feat/platform-admin): UDCP_PLATFORM_ADMINS 이메일만, 나머지 404. udcp_app + SECURITY DEFINER 읽기 함수 3개(워크스페이스·가입자·작업 수), 무료 플랜 미터, 오늘 메일 수(Valkey 카운터 새로 추가), 정지/재개(상태 머신·감사). 0038 Neon 적용과 Render 환경 변수는 승인 대기.
- 2026-12-29 무료 공급자 체인(feat/free-provider-chain): 호스팅 라우터 폐기(HF Docker Space 유료), API가 Groq→Cerebras→OpenRouter→Mistral→Google→Cohere→NVIDIA를 직접 호출(`free:auto`, udcp/freechain.py). 429·쿼터·키 오류는 Retry-After(없으면 60초) 동안 그 공급자를 쉬게 하고, 5xx·시간 초과·연결 오류는 바로 다음으로. 스트리밍은 첫 글자 전까지만 넘어감. 키가 하나라도 있으면 기본 모델, 없으면 예전 그대로. 웹 검색의 여러-AI 추천도 체인 앞 3곳으로. 라우터용 백업 엔드포인트·deploy/freellm-space·scripts/freellm·storage.overwrite·freellmapi 공급자 제거. 처리방침 4항·FAQ·deploy.md 9항 갱신. tests/test_freechain.py(가짜 HTTP) PASS.
- 2026-12-29 ADR-0018 대화 욕설 차단·보안 위반 계정 차단(feat/chat-moderation, 마이그레이션 0039, 운영 DB 미적용): 로컬 단어 목록+정규화(띄어쓰기·기호·늘임·리트·낱자·자음 약어, 오탐 허용 목록), 대화별 1회 경고·2회 OPEN→CLOSED(`AI.CONVERSATION_CLOSED`). 높은 신호(사용자가 적은 메타데이터·링크 로컬 주소를 egress가 거절, 빼내기 문구+공격 구문)만 즉시 `platform.account_blocks`(ID+이메일), 세션·토큰 해지, 대화·대기 실행 상태 기계로 정지, 운영자 메일. 낮은 신호는 감사+경고만. 운영자 API `/api/v1/admin/account-blocks`(UDCP_PLATFORM_ADMINS). 약관·처리방침 갱신(버전 2026-12-29). 로컬 make migrate/test는 worktree `.env` 링크가 막혀 못 돌림, CI에서 확인.
- 2026-12-29 보안 후속(fix/security-followups): /health DB 판정 5분 캐시·/status 5분(H3), 초대 메일 수신자별 3/일·서비스 200/일 상한과 삭제 예약 메일 일정당 1회(H4), 워크스페이스 생성 서비스 30/일(M5, `UDCP_TENANTS_SERVICE_PER_DAY`), backup.yml 비밀을 step env로(M6), IP 기반 rate limit 키 IPv6 /64 묶음. 각 테스트 추가.
- 2026-12-29 운영자 콘솔 v2(ADR-0017 개정, 마이그레이션 0040, 브랜치 feat/admin-console): /admin/... 사이드바 셸(모바일 서랍), 대시보드·이용률(CSV)·메일·시스템·회원(상세, 세션 강제 종료)·차단 목록(ADR-0018 API, 없으면 숨김)·가입 관리·워크스페이스(상세, 정지/재개)·작업(상세, 대기 작업 취소)·감사 로그·운영자 기록. 운영자 한 명만(email_verified 필수, 주소 2개 이상이면 거절), platform.admin_actions 감사 표, 정의자 함수 19개(DB 페이지). 대시보드에 Neon 사용량(컴퓨트·송신량은 Neon API, 15분 캐시; 저장은 pg_database_size, API의 저장 필드는 폐기돼 항상 0) — 보안 리뷰 결과 Neon 키는 프로젝트 관리 권한이 있어 운영 API에 넣지 않는다(키가 없으면 저장 미터만). 목록 조회도 운영자 기록에 남고, 기록이 실패하면 조치도 하지 않는다. 0040 Neon 적용은 승인 대기. 배포 뒤 운영자는 한 번 다시 로그인해야 /admin이 열린다(옛 세션에는 email_verified가 없음).
- 2026-12-29 모바일 모션(fix/mobile-motion): 원인 2개. (1) 홈 흐름도의 모바일판(visuals.tsx MobileFlow)이 정적 복사본이라 단계 등장·흐르는 점이 없었다 → `.rv` 단계 등장 + 연결선마다 `.join-dot`(transform/opacity만). (2) `.marquee:hover` 일시정지가 터치에서 탭 후 :hover가 남아 줄이 멈췄다 → `@media (hover: hover)`로 한정. Playwright Pixel 7(Chromium)·iPhone 13(WebKit, 시스템 라이브러리 일부를 사용자 캐시에 넣어 실행)에서 전후 확인, reduced-motion은 그대로 정지. e2e `home page motion on a phone` 추가. 실기기 미확인.
- 2026-12-29 약관 재동의 수정(fix/consent-existing-members): `consent_required`가 현재 LEGAL_VERSION 동의만 인정해 약관 버전이 오를 때마다 기존 회원이 가입 단계(약관 → 도메인)로 돌아갔다. 이제 한 번 동의한 사람은 막지 않고(어느 버전이든), `GET /me legal_updated`로 콘솔 위 배너만 보여 준다(약관 제3조의 화면 고지). 배너의 '동의하고 닫기'가 새 버전 동의를 기록한다. 새 처리 목적·제3자 제공처럼 별도 동의가 필요한 변경은 이 배너로 대신할 수 없다.
- 2026-12-29 무료 AI 공급자 약관 확인(docs/ai-provider-legal): 7곳의 법인·국가·학습 이용·보관·이용 제한을 공식 문서로 확인(docs/legal/ai-providers.md). 처리방침 4항·FAQ·deploy.md 9항을 공급자별 사실로 고침, 약관 버전 2026-12-30(국외 이전 국가·보관 기간 문구가 바뀜). 결정 필요: NVIDIA·Cohere 무료 키는 약관상 운영 이용 금지, Google 무료 등급은 개인정보 제출과 18세 미만 대상 서비스 금지, Cerebras는 상시 무료 없음, Mistral API는 종량제 필요. 체인 코드는 바꾸지 않음. 법률 검토 전.
- 2026-12-29 복원 점검·내부 오류 메일(fix/ops-restore-and-alerts, 마이그레이션 없음): `restore-check`가 Neon 전용 `cloud_admin` 기본 권한 항목만 목록에서 빼고 `postgres:18` 클라이언트로 복원(일회용 PG18 덤프 → PG17에서 필터 없으면 실패, 있으면 PASS, S3는 가짜; 실제 Neon 덤프 미검증). `udcp/alerts.py`: API 500과 작업의 최종 내부 오류를 `UDCP_PLATFORM_ADMINS`에게 메일(첫 건 즉시, 같은 오류 시간당 1통 모음, 하루 20통), 요청 경로는 큐에 넣기만 한다. 로컬 `make test`는 worktree에 `.env`가 없어 못 돌림, CI에서 확인. 절차: deploy.md R7-5·R7-6.
- 2026-12-29 다섯 모듈 설계(docs/ontology-adr, 문서만): ADR-0019 온톨로지 관리자(**채택** 2026-12-29, 권고안대로), architecture/13(모듈별 첫 버전, 위험한 가정, 무료 플랜 가능 여부), roadmap에 M0~M5 추가(모두 시작 전). 객체는 R2의 데이터셋 버전에서 로컬 SQLite 색인으로 푸는 안. 개발 PC 합성 10만 행 측정만 했고 Render 조건 측정은 안 했다. 컴퓨터 사용 에이전트는 Render에서 불가, 사용자 PC 실행기를 권고. Skyvern(AGPL-3.0)은 후보로만 적었고 실행해 보지 않았다. 독립 아키텍처 리뷰(조건부 수용)를 코드와 대조해 반영: 행 한도와 잘림, 바인딩과 게시의 경합, 색인 만들기, 상태 머신 정리, 첫 버전 범위 축소, M1을 M1a·M1b로 분리.
- 2026-12-29 웹 페이지 Markdown·Firecrawl 보조(feat/web-markdown, ADR-0005 갱신): read_web_page가 본문을 Markdown(메뉴·푸터·스크립트 제외, 표는 `[table.N]`으로 records_path와 연결, 12,000자 상한)으로 돌려준다. 내장 결과가 거의 빈 페이지만 Firecrawl `markdown`(1크레딧), 표 없는 목록에서 fields를 지정하면 `json`(5크레딧). UTC 달 450크레딧 상한(Postgres, 가드가 꺼져도 셈), 실패·한도·키 없음이면 내장 결과. 직접 만든 픽스처 3개에서 추정 토큰: 태그만 뗀 본문을 붙인 경우보다 35~55% 적음, 본문이 없던 예전 출력과는 뉴스 +3%·표 -27%·목록 +13%. 정확도는 측정 안 함. 테스트는 버리는 Postgres·Valkey·Mailpit에서 PASS(가짜 전송), 실제 Firecrawl 호출은 키가 없어 SKIPPED. 남은 일: 약관 5.d.1(상업적 이용) 확인, 처리방침 4항 행 추가 후 키 넣기.
- 2026-12-30 운영자 콘솔 v3 읽기 API(ADR-0017 개정 v3, 마이그레이션 0041, 브랜치 feat/admin-v3-api): 정지·취소를 운영자 기록과 한 트랜잭션으로, 차단이 API 토큰까지 막음, 알림 8종, 회원별 차단·로그인 상태, 백업 시각 `platform.ops_marks`, 활동 목록 59초 → 1 ms(로컬 합성 40만 건). test_platform_admin 17개 PASS, feat/admin-v3-ops와 시험 병합 후 관련 테스트 152 PASS·1 SKIPPED. 0041 Neon 적용은 승인 대기.
- 2026-12-30 /admin v3 동작·메일·백업(feat/admin-v3-ops, 0041 병합): 회원 직접 차단 API(`POST /api/v1/admin/members/{sub}/block`, 워크스페이스 없는 회원 포함, 운영자는 차단 안 됨), 해제는 Valkey 실패 시 되돌림, CLI unblock이 DB 차단도 해제, 메일 실패 수·마지막 사유, 정지된 워크스페이스 웹훅 건너뜀, 무료 AI 상태, 저장소 상태는 200/404만 UP, 백업 성공을 `platform.ops_mark`로 기록, usage-check에 DB 크기. 테스트는 버리는 Postgres·Valkey·Mailpit에서 PASS, S3가 필요한 테스트와 실제 Neon·Brevo·R2는 SKIPPED. 남은 일: 통합 뒤 `make types`.
- 2026-12-29 모바일 모션·길이(feat/site-cinetic, 로컬 커밋): Chromium·WebKit 폰 에뮬레이션에서 애니메이션은 실제로 돈다 → 사용자 폰은 `prefers-reduced-motion`이 켜져 있을 가능성이 크지만 기기에서 확인하지 못한 추정. 움직임 스위치를 `html[data-motion="reduce"]` 하나로 모으고(lib/motion.ts, 인라인 스크립트 없음) 줄임 설정 기기에만 공개 페이지에 "움직임 켜기/끄기"를 보여 준다(localStorage `udcp.motion`, 기본은 줄임). 콘솔 Assistant.tsx의 matchMedia는 아직 그대로. 긴 카드 묶음은 폰에서 옆으로 넘기는 줄(site/Shell.tsx SnapRow: 다음 카드가 보임, 44px 단추, 자동 넘김 없음)이나 2열로: 390px 기준 홈 10,587→8,060, 연결 6,359→3,483, 가공 3,903→3,098, 에이전트 4,330→3,346, 연결 서비스 6,152→4,407, 보안 3,756→2,676px. WebKit에서 스크롤바 스타일 때문에 페이지가 옆으로 12px 밀리던 것 수정. e2e는 끝없이 움직이는 점을 기다리다 실패하던 기존 테스트를 고치고 2개 추가. 실기기 미확인.
- 2026-12-29 홈 제품 영상(feat/site-cinetic, 로컬 커밋): 21.6초 무음 H.264 1440×1080, 약 620KB, `public/film/`. 원본은 `apps/control-center/film/`(film.html + render.mjs, ffmpeg은 저장소 밖). 화면은 내장 예시 데이터(sample.py)의 실제 행과 수량 합계로 재구성. Pages가 Range 요청에 206을 주지 않아(운영에서 확인) 받아서 blob으로 재생하고 CSP에 `media-src blob:` 추가. 화면에 보일 때만 받아 한 번 재생, 움직임 줄임이면 포스터와 재생 단추만. 표로 가져올 수 있는 연결(HTTP API, PostgreSQL·MySQL 방식, 파일, 웹 표)만 "표/API"로 말하도록 홈·연결·에이전트 문구와 흐름도(S3→올린 파일)를 고쳤다. 실제 iPhone Safari 재생은 미확인.
- 2026-12-30 예약·재시도·실패 메일(fix/reliable-schedules, 마이그레이션 없음): 작업이 끝날 때만 sweeper를 깨워 `UDCP_SWEEP_EVERY=3600`에서도 재시도가 약 5초 뒤 돈다(쉴 때 DB 호출 0). 메일 대상 기간은 최소 1시간, 점검 주기의 3배(운영 3시간). 예약은 사람이 고쳐야 하는 오류 3회에만 꺼지고 필수 메일 1통을 보낸다. 실패 메일은 원인별 할 일과 화면 링크를 담는다. 로컬 일회용 컨테이너로 확인, 운영 미배포.
- 2026-12-30 개인정보 열·CI 점검(fix/pii-and-ci-guards): `profile.pii_kind` 하나로 한국어·camelCase 열 이름과 주민등록번호·카드번호 값 모양을 판정하고 프로필·조회·가공 AI 단계·카탈로그가 같이 쓴다. AI 전송 전 열 이름도 다시 봐 예전 버전도 가려지고, 개인정보 날짜·숫자의 최소·최대값은 저장하지도 보내지도 않는다. 한계: 영문 약어(telno, cust_nm)와 뜻을 알 수 없는 이름의 열은 값 모양으로만 잡는다. CI: 운영 이미지를 빌드해 livez 200까지 확인하는 `image` 작업, `.python-version`을 운영과 같은 3.15로 맞추고 Dockerfile과 다르면 실패, 액션은 커밋 SHA로 고정. 약관 버전·무료 AI 공급자 표기가 코드와 같은지 보는 테스트 추가.
- 2026-12-30 고객 콘솔 흐름(feat/console-flow): 연결 → 데이터 보기 → 가공 → 결과 데이터셋이 끊기지 않게 이었다. 연결 정보 고치기, 데이터 화면 파일 올리기, 활동 기록의 사람 이름, 한도별 오류 문구, 휴대폰 옆으로 넘기기. 검증: API 699 passed·28 skipped, e2e 17/18(공개 홈 모션 1건 실패, 이 작업에서 고치지 않은 화면), 휴대폰 배치 4건은 MOCK.
- 2026-12-30 대화 속 깊은 조사(feat/chat-deep-research, 마이그레이션 없음): `find_data` 하나가 니즈 정리 → 조사 → 관련 출처 최대 3개를 한 메시지에서 끝낸다(architecture/12 §3b, 45초·페이지 6곳). 키 없으면 단추 하나(실제 환율 1,089행 PASS), 키는 기관이 요구하는 값만, 다른 사이트 엔드포인트에는 키 칸을 띄우지 않음. 평가 세트 16→31건(모델 점수는 SKIPPED). 가져온 뒤 '매일 새로 가져오기'. 웹 읽기 보안 검토 반영(닫는 태그 O(n²) 18.7초→0.3초, 512KB 상한, 밖으로 나가는 링크·가짜 표 표식 제거, Firecrawl에 알리는 주소 규칙·사람 몫 1/20). 남음: XML 전용 공공 API, 실제 키로 한 가져오기.
- 2026-12-30 온톨로지 M0 측정(feat/ontology-core, `scripts/ontology-bench.py`, 합성 자료, 로컬 컨테이너 0.1 CPU·512 MB, 3회씩. Render 실서버 아님): SQLite 색인 만들기 1만×6열 1.5~2.0초, 2만×20열 4.6~6.2초, 5만×6열 6.9~10.1초, 10만×6열 16.5~20.4초, 10만×20열 29.3~33.4초. 키 조회 p95 ≤0.11 ms, 관계 조회 p95 ≤0.36 ms, 10만 행 조건+정렬 훑기 0.2~0.5초, 유일성 확인 0.5~0.9초, 최대 메모리 144~158 MiB(다른 용도로 잡아 둔 125 MiB 포함). 메모리 한계(1 CPU로 따로 1회): 200만×6열은 디스크 임시 폴더에서 232 MiB로 성공, tmpfs에서는 OOM(137). 호스트 부하가 높을 때는 2배 넘게 느렸다(부하 25에서 10만×6열 29.5초). 판단: 색인 하나를 40만 칸으로 제한(ADR-0019 §5). Render 임시 폴더 종류·크기는 SKIPPED. M0의 다른 항목(문서 50개, 업무 20개, 조인 메모리)은 하지 않았다.
- 2026-12-30 M1a 일부: 잘림 표시(feat/ontology-core, 마이그레이션 0042, 운영 DB 미적용). `dataset_versions.truncated`(true=잘림, false=전부, null=모름). DB·파일(xlsx 격자 중단 포함)·파이프라인(원천 버전의 표시를 물려받음)·HTTP(마지막 쪽 뒤에 더 있음)가 적는다. append·upsert는 이전 표시를 이어받고, 내용이 같아 새 버전을 만들지 않을 때는 표시만 고치고 딸린 데이터셋을 다시 돌린다. 행 한도 올리기와 조인 결과 검증은 남았다.
- 2026-12-30 온톨로지 M0 다시 측정(위 M0 줄의 40만 칸 판단을 대신한다. 입력을 새로 만들고 같은 스크립트·같은 컨테이너 조건, 3회씩, 호스트 부하 8~29): 1만×6열 3.0~5.2초, 2만×20열 9.4~18.2초, 5만×6열 11.9~22.5초, 6만 6천×6열 16.4~31.0초, 10만×6열 25.2~43.9초, 10만×20열 41.0~70.7초, 최대 메모리 144~158 MiB. 부하 4~6에서 5만×8열(40만 칸) 9.4~9.9초. 40만 칸 안에서도 31초가 나와 **5만 행 그리고 40만 칸**으로 줄였다(`objindex.MAX_ROWS`). 붐비는 호스트에서는 이 한도 안에서도 22.5초까지 나왔다. Render 실서버 값은 여전히 SKIPPED.
- 2026-12-30 M2a 온톨로지 백엔드(feat/ontology-core, 마이그레이션 0042, 병합·배포·운영 DB 적용 안 함): 추출·검사·바인딩 작업, 제안 승인·수정·거절, 게시, 객체 읽기 API, 토큰 스코프 `ontology`, 생성 OpenAPI. 설계와 다른 점은 ADR-0019 §15, 화면용 경로 표는 architecture/13 §0. 테스트(버리는 Postgres·Valkey·S3·Mailpit): 전체 708 passed, 37 skipped(픽스처 없음), 5 failed. 실패 5건(`test_moderation` 1, `test_platform_admin` 4)은 이 작업 전 커밋 da48b12에서도 똑같이 난다. 0041 마이그레이션이 관리자 함수의 인자를 바꿨는데 그 함수를 부르는 새 코드는 feat/admin-v3-api에 있기 때문이다. 그 브랜치와 합친 뒤 다시 확인해야 한다. 0042 내리기·올리기 PASS(단, `ontology` 스코프 토큰이 남아 있으면 내리기가 거절된다). 추출 점수(규칙만, 직접 만든 정답 3개, 정밀도/재현율): 객체 1.00/1.00, 키 1.00/1.00, 관계 1.00/1.00, 규칙 0.77/0.94. 규칙은 90% 미달이고, 정답과 추출기를 같은 쪽이 만든 세트 셋뿐이라 약한 근거다. SKIPPED: 실제 AI 호출(키 없음, 가짜 응답으로만 시험), 생성한 클라이언트로 읽기, Render 임시 폴더.
- 2026-12-30 대화의 데이터 찾기를 실제 모델로 처음 평가(gemini-3.5-flash-lite, `make ai-eval`): 22/31(71%), '원달러 환율'도 결과 없음. 원인은 작은 모델이 이중 목록 `must`를 틀리는 것. 도구 인자를 `about`·`detail`로 바꾸고 `finddata.Need`가 장소·시간·열 이름을 걸러 냄, 대상만 맞는 출처는 모자란 점을 적어 표시. 다시 26/31(84%). 단, 막연한 요청 2건은 자기 데이터를 먼저 보는 것도 정답으로 넓혔고, 틀린 5건 중 2건은 공급자 503. 아파트 매매 건은 그 뒤에 고침(모델 없이 확인).
- 2026-12-30 온톨로지 화면 첫 버전(feat/ontology-ui, 백엔드 변경 없음): 콘솔 메뉴 '온톨로지'에서 데이터셋 고르기 → 초안 → 객체·관계·규칙 승인 → 검사 → 게시 → 객체 찾아보기·관계 지도까지. 제안은 미리 골라 두지 않고, 뷰어는 읽기만, 게시는 소유자·관리자만. API 토큰 범위에 '온톨로지만' 추가. 검증: tsc·build 통과, MOCK e2e 29개 PASS(1440·360px), 버리는 컨테이너의 실제 API로 주요 흐름·검사 실패·역할별 화면 PASS(CSV 2개, AI 키 없음). 미확인: 실제 AI로 다듬은 초안, 실기기, 미검증 표시와 새 데이터 거절은 MOCK만. 화면에 없는 것: 이전 판으로 되돌리기, 속성 빼기, 관계 직접 만들기.
- 2026-12-30 온톨로지 보안·DB 검토 반영(feat/ontology-core, 배포 안 함): 응답·정의·규칙·계산 속성·작업 시간 한도, 게시 정의를 한 번만 읽기, 접속 로그에서 객체 키와 조건 값 제거, 데이터셋 삭제·새로고침과 게시의 교착 해소, 실패한 바인딩 재시도, 권한 축소. **0042를 고쳤다**(운영 미적용, 로컬 DB는 0041로 내렸다 다시 올려야 한다). 한도 표와 최악 저장량은 ADR-0019 §16, 되돌리기 규칙은 operations/deploy.md §8. 올리기·내리기·올리기는 PostgreSQL 17.12와 18.7에서 PASS.
- 2026-12-30 XML 응답·키 오류 구분·실거래가(feat/chat-deep-research, 마이그레이션 없음): XML을 `profile.rows_from` 한 곳에서 JSON과 같은 행으로 읽는다. 아파트 매매 실거래가를 디렉터리에 추가(지역은 공식 법정동 코드로 찾거나 고르게 함). 공공데이터포털 거절을 키 모양·키 또는 미승인·미승인·만료·하루 한도·잠시 뒤로 나눠 안내. 마지막 쪽이 비어 있으면 적재가 실패하던 것도 고침. 실제 확인은 포털 페이지, 오류 코드 표, 틀린 키의 403(30번)까지. 올바른 키로 행을 받는 실제 호출은 **SKIPPED**(DATA_GO_KR_KEY 없음), 같은 길은 로컬 가짜 게이트웨이(MOCK)로 통과.
- 2026-12-30 파일 데이터 한 번에 가져오기(feat/chat-deep-research, 마이그레이션 없음, 배포 안 함): HTTP로 받은 CSV·TSV·`|`·XLSX·ZIP을 업로드와 같은 코드로 읽는다. 공공데이터포털 파일은 키 없이 단추 하나로, 매번 가장 새 파일을 받고 보안문자 앞에서는 멈춘다. 검색이 찾은 데이터 파일 주소, 세계 지진(USGS, 키 없음)도 추가. 데이터 이름에 지역·월을 넣고 고칠 수 있게 해 409를 해소. 실제 호출로 확인: 포털 파일 2건(14행, 14,788행), nasdaqlisted.txt 5,578행을 가짜 없이 시험→적재. 보안문자, 새 파일 교체, 화면(1440·360px)은 MOCK만. 한계: 1MB 넘는 XLSX·ZIP은 검색 단계에서 열을 미리 읽지 못해 빠진다. 파일 끝의 꼬리말 줄은 행으로 남는다.
- 2026-12-30 대화 화면 쓰기 쉽게(feat/agent-ux, 마이그레이션 없음, 배포 안 함): 키 없는 출처는 대화·연결 화면·데이터셋 화면에서 단추 하나로 연결·확인·가져오기까지, 끝나면 처음 5행과 다음 단계. 카드가 설명보다 먼저, 진행 문구와 초, 멈추기, 다시 묻기, 질문 고치기, 오류별 다음 할 일, 다시 연 대화의 카드 상태. 실제 확인: Frankfurter 환율 1,089행, World Bank 78행을 화면에서 가져옴(대화 답 문장은 모델 없이 넣은 MOCK). USGS 지진 7,817행. `e2e/assistant.mock.spec.ts` 13건은 MOCK 응답이다.
- 2026-12-30 운영 배포(사용자 승인, PR #26 → main 461e04c): 백업 성공(Actions 52748489046) → Neon 0039 → 0042(`alembic upgrade`, 종료 0) → Render API live → Pages 배포(파일 해시가 빌드와 같음). 확인: livez 200, 로그인 없는 API 401, Render 직접 접근 404, 로그인은 Google로 이동. CI 4개 통과. 로컬 전체 테스트는 부하 38에서 시간 재는 worker 테스트 1개 실패, 그 파일만 다시 돌려 20개 통과. 미확인: 로그인한 뒤의 운영 화면, 운영에서 실제 AI 대화. 약관 시행일 2027-01-06.
- 2026-12-30 대화 화면 쓰기 쉽게(feat/agent-ux, 마이그레이션 없음, 배포 안 함): 키 없는 출처는 대화·연결 화면·데이터셋 화면에서 단추 하나로 연결·확인·가져오기까지, 끝나면 처음 5행과 다음 단계. 카드가 설명보다 먼저, 진행 문구와 초, 멈추기, 다시 묻기, 질문 고치기, 오류별 다음 할 일, 다시 연 대화의 카드 상태. 실제 확인: Frankfurter 환율 1,089행, World Bank 78행을 화면에서 가져옴(대화 답 문장은 모델 없이 넣은 MOCK). `e2e/assistant.mock.spec.ts` 12건은 MOCK 응답이다.
- 2026-12-30 온톨로지: 실제 사용자가 아직 못 하는 일(feat/ontology-next, 가치 순. ADR-0019의 다음 단계와 화면 첫 버전의 남은 일을 기준으로 정함):
  1. 원본 열이 사라지거나 형식이 바뀌면 "검사를 통과하지 못했다"는 말만 보고, 어느 객체의 어느 열인지, 다음에 무엇을 누를지 모른다. 검사 작업이 죽으면 "확인하고 있어요"가 계속 남는다.
  2. 끊어진 관계나 규칙 위반이 몇 개인지, 어떤 객체인지 게시한 뒤에는 볼 수 없다.
  3. "가장 많이 주문한 고객은?"처럼 말로 물을 수 없다.
  4. 이전 판을 보거나, 무엇이 바뀌었는지 비교하거나, 되돌릴 수 없다.
  5. 휴대폰에서는 관계를 그림으로 볼 수 없다.
  6. API: 이름 속성이 없으면 제목이 URL용으로 바뀐 키, 건너뛴 이유에 문구 없음, 한도가 화면에 복사돼 있음. 저장량은 워크스페이스 하나가 최악 46MB.
  이번에는 1~6을 한다. 미루는 것: 관계 직접 만들기, 속성 추가, 동작과 변경 요청(M2b), 승인률 지표.

## 2026-12-31 조용한 실패 15건 수정 (브랜치 fix/silent-failures, 미배포)
- 재시도 중복 적재, 일부 페이지만 저장, 저장 중 다른 파이프라인에 덮어쓰기, 없는 열의 합계 0, 일부만 계산·가져온 사실 미표시, 채팅 잠금·가져오기 카드 멈춤, 업로드 전체 재전송 등을 고침.
- 검증: api-server 관련 테스트(실제 로컬 Postgres), console mock 브라우저 테스트(MOCK, API 없음). 운영 환경에서는 확인하지 않음.
- 2026-12-31 보안 후속(fix/security-1231, 마이그레이션 없음, 배포 안 함): API 토큰 허용 경로 목록(G-1), 에이전트의 이전 답에 나온 주소 불신(AG-9), 웹훅 시간 예산·재시도·자동 멈춤·시각 서명·저장 시 주소 검사(WH-1·3·4·7), 레시피 링크 공유 전 확인과 실행 전 확인(RU-3~5), 온톨로지 도구의 감사·가림 보강, import-linter 목록 보충. 기존 토큰이 연결·파이프라인 쓰기나 구성원·감사·결제 조회에 쓰이고 있으면 막힌다.
- 2026-12-31: Parquet 내보내기(데이터셋·가공 결과). `udcp/parquet.py`(표준 라이브러리), pyarrow 는 개발 의존성으로만 두고 다시 읽어 검증. 실서비스 배포 전.
- 2026-12-31 용량 안전장치(배포 전): DB 전체 크기 450MB(`UDCP_FREE_DB_MB`)부터 새 데이터·온톨로지 초안·워크스페이스를 거절, 예약 새로 고침도 하루 60회 한도에 포함(넘으면 그 회차만 건너뜀), 작업의 상태 이력은 90일만 보관(감사 기록 2년은 그대로). 실제 로컬 Postgres 테스트 185개 통과. 하지 않은 것: 백업 주기 조절(DB 180MB를 넘으면 필요).
- 2026-12-31 CI에 화면 mock 테스트 작업(`web-mock`)을 더함. API는 가짜다.
