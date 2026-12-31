# 보안 · 권한 아키텍처 — 산출물 10

상태: 초안 · 근거: 지시서 3편 + 프로토타입 보안 리뷰(2026-12-16, ecc:security-reviewer)

## 1. 신원과 인증
- **사용자**: Google OIDC를 API가 직접 처리한다(BFF, PKCE, 봉인된 세션 쿠키; ADR-0015 §3). MFA는 Google 계정 쪽 정책을 따른다. UDCP는 비밀번호를 저장하지 않는다(개발 환경의 dev 로그인만 예외).
- **서비스와 Open API 소비자**: `api_clients`에 키 해시(SHA-256, 256비트 랜덤 원문)와 만료일, 폐기 상태, 스코프, 쿼터를 둔다. 비교는 상수 시간으로 한다.
- 세션은 짧은 액세스 토큰(15분)과 refresh 토큰으로 운영한다. 브라우저에는 HttpOnly·Secure·SameSite=Lax 쿠키를 쓰고 CSRF 토큰을 함께 둔다.

## 2. 권한 (RBAC + 리소스 grant)
워크스페이스 역할은 구현과 같은 4개다(2026-12-23 결정: 문서를 구현에 맞춘다). 역할 검사는 라우터가 아니라 서비스 계층에서 다시 한다(S3).

| 롤 | 핵심 권한 |
|---|---|
| owner | 전체. 마지막 owner는 나가거나 강등될 수 없다(UT002) |
| admin | 멤버 초대·역할 변경, 감사 조회, 연결 관리 |
| editor | 연결 생성·수정·확인, 키 **입력과 교체**(조회 불가), 파이프라인 작성 |
| viewer | 조회 |

- 세분화가 필요해지면(분석가의 SQL 읽기 전용, 데이터 분류 등급) 역할을 늘리지 않고 리소스 grant로 더한다.
- **키는 쓰기 전용이다(2026-12-23 결정)**: 저장한 키를 다시 보여 주는 기능(reveal)은 두지 않는다. AGENTS.md Hard rule 2(비밀은 브라우저로 가지 않는다)와 충돌하기 때문이다. "사용(use)"은 커넥터 내부 메모리에서만 일어나고, 키를 잃어버리면 새 키로 교체한다.
- **4-eyes**: 연결 승인, Change Request, 운영 환경 secret 회전은 요청자와 승인자가 달라야 한다(reveal은 없다).
- 데이터 접근: `datasets.classification`과 사용자 clearance를 비교한다. restricted 열은 마스킹된 뷰로만 노출한다.

## 3. Secrets Vault (봉투 암호화)
- **암호화 구조**: secret 버전마다 DEK(AES-256-GCM, 96비트 랜덤 nonce)를 새로 만든다. DEK는 KEK로 wrap한다.
  - KEK는 개발 환경에서 `.env` 키링을 쓴다.
  - 운영 환경은 Render 비밀 파일 `udcp_kek`에 키링(`kid:base64,kid:base64`, 첫 키가 현재 키)을 둔다(ADR-0016 §6). 앱은 `UDCP_KEK_FILE`(`/etc/secrets/udcp_kek`)만 읽는다. 파일이 없거나, 그룹 쓰기·기타 권한이 있거나, `dev-` 키가 있거나, `UDCP_VAULT_KEYS_PRODUCTION`이 보이면 시작을 거부한다.
  - 평문 KEK는 API 프로세스(인프로세스 워커 포함) 메모리에 있다. api 침해는 DB 접근 범위 안의 모든 비밀 복호화와 같다. KEK의 오프라인 사본(Render 밖)을 반드시 둔다(검토 C2).
  - **KEK는 DB와 DB 백업 어디에도 두지 않는다.**
- **AAD**: `tenant:connection:environment:version`. 행을 복사하거나 다른 환경으로 옮기면 복호화가 실패한다.
- **환경 분리**: 각 서버 프로세스는 자기 `APP_ENV`의 키링만 로드한다. 개발 서버는 운영 secret을 복호화할 수 없다.
- **회전**: 새 버전을 만들면 이전 버전은 superseded가 된다.
- **폐기**: ciphertext와 wrapped DEK를 파기하고(crypto-shred), 연결 상태를 NOT_CONFIGURED로 바꾼다.
- **rekey**: KEK 교체 시 DEK만 다시 wrap한다.
- **운영 KEK 회전 절차**
  1. Render 비밀 파일 `udcp_kek`를 `k2:새키,k1:옛키`로 바꾸고, 오프라인 사본도 갱신한다.
  2. 수동 배포로 재시작한다(새 파일은 재시작해야 읽는다).
  3. Render Shell에서 `python -m udcp.rekey`를 돌려 "0 could not be opened"를 확인한다.
  4. `k2:새키`만 남기고 1·2단계처럼 다시 배포한다.
  5. 옛 버전은 비활성화만 한다. 남은 백업이 모두 rekey 이후에 만들어졌을 때 옛 kid를 파기한다(가장 오래 남는 사본 기준, 검토 H6). 먼저 파기하면 그 백업의 비밀을 열 수 없다.
  - 오프라인 사본도 같은 규칙이다: 새 키링으로 바꿀 때 옛 kid를 지우지 않고, 남은 백업이 모두 rekey 이후 것이 될 때까지 함께 보관한다.
- **동시성**: secret 쓰기는 연결 단위 `SELECT … FOR UPDATE` 아래에서 한다. 회전형 refresh_token이 유실되는 것을 막기 위해서다(리뷰 M5).
- **마스킹**: 기본은 `••••••••`이고, 끝 4자리는 길이가 32자 이상일 때만 표시한다(리뷰 L1).

### 3.1 수용한 위험: API 프로세스 안의 udcp_system (ADR-0016 §2, AGENTS.md 예외)
- `UDCP_INPROCESS_WORKER=1`(운영 Render)이면 워커가 API 프로세스의 스레드로 돈다. 기본값은 꺼짐이다.
- API에서 원격 코드 실행이나 환경 변수 덤프가 생기면 `DATABASE_URL_SYSTEM`(테넌트 생성·purge, 대체 경로에서는 전 테넌트 읽기·쓰기)과 KEK가 함께 넘어간다. 신뢰하지 않는 수집 데이터도 같은 프로세스에서 파싱한다.
- 지키는 것: import 계약(라우터 → worker/provisioning 금지, lint-imports), `tests/test_hosting.py`(API 프로세스에 provisioning·worker가 올라오지 않음, 동적 import 금지 정적 검사).
- 유출 의심 시: 새 `PG_SYSTEM_PASSWORD`로 `roles.psql`을 다시 적용(직접 엔드포인트) → Render의 `DATABASE_URL_SYSTEM` 갱신 → 재배포 → 감사 로그와 tenants 변경 확인 → KEK 회전(`rekey`).
- 워커를 따로 돌릴 무료 호스트가 생기면 프로세스를 다시 나누고 이 예외를 없앤다.

## 4. 프로토타입 보안 리뷰 → 구현 필수 요구사항
리뷰 대상이던 `prototypes/integration-hub-fastapi`는 2026-12-29에 삭제했다(git 이력에만 남는다). 아래 항목은 `apps/api-server` 구현의 **Phase 2 완료 조건**으로 그대로 유효하다.

| ID | 위협 | 필수 대책 | 검증 테스트 |
|---|---|---|---|
| S1 (Critical) | **SSRF와 자격증명 유출**: secret 입력 권한만 있는 사용자가 endpoint, token_url, DB host를 공격자 서버로 바꾸면 저장된 키가 그 서버로 전송된다. 이는 reveal 권한 분리를 우회하는 것이다 | ① endpoint, token_url, host를 바꾸면 **승인을 해제하고 secret을 다시 입력**받는다. ② 연결 시점에 resolve한 IP를 검증하고 그 IP로 고정한다(DNS rebinding 방지). HTTP는 global IP만 허용하고, 내부 DB와 Redis는 `egress_allowlist`(host:port)로 허용한다. ③ redirect를 따라가지 않는다. ④ precheck 결과에 resolve한 IP를 노출하지 않는다 | `tests/security/ssrf_*`: 169.254.169.254, 127.0.0.1, `[::ffff:127.0.0.1]`, DNS rebinding, 302 redirect |
| S2 (Critical) | **SQL read-only 우회**: 문자열 파서는 주석, `$$` 인용, `E'\''`로 우회할 수 있다. 세션 단위 read-only는 `SET … off`로 해제된다. 부작용이 있는 함수도 막지 못한다 | **DB 권한으로 강제**한다. SELECT 전용 롤을 쓰고, 롤 수준의 read-only를 설정한다(로컬 환경 `udcp_reader`로 검증 완료). 문장 수 제한은 파서 라이브러리(pglast 등)로 하고 단일 SELECT만 허용한다. 서버 측 LIMIT, named cursor, statement_timeout을 건다. MySQL은 SELECT 전용 계정, `START TRANSACTION READ ONLY`, `max_execution_time`을 쓴다 | `tests/security/sql_guard_*` 우회 코퍼스 |
| S3 (High) | 승인과 RBAC 우회: 미승인 연결도 test가 가능하다. analyst가 dataset params로 임의 SQL, DELETE, 다른 bucket에 접근할 수 있다 | 서비스 계층에서 권한을 재확인한다(라우터에만 의존하지 않는다). REST 수집은 GET/HEAD만 허용하고, GraphQL은 mutation을 거부한다. bucket과 prefix는 연결 설정의 allowlist로 제한한다 | 권한 매트릭스 테스트 |
| S4 (High) | OAuth state 재사용과 login CSRF | nonce를 서버에 저장하고 한 번만 쓰게 한다. state의 user와 콜백의 세션 user가 같은지 확인한다. PKCE를 쓴다. `authorize_params`가 state와 redirect_uri를 덮어쓰지 못하게 한다. authorization_url은 https만 허용한다 | 재사용·교차 사용자 테스트 |
| S5 (High) | 로그 redaction 누락: traceback, httpx URL 쿼리, 필터가 없는 handler | logger 수준이 아니라 **record factory 수준에서 redact**한다(`exc_text` 포함). HTTP 클라이언트 로그는 WARNING 이상만 남긴다. query string으로 키를 보내는 방식은 Provider가 요구할 때만 허용한다 | 비밀값을 심어 둔 canary 문자열이 로그와 DB 전체에서 0건 검색되어야 함 |
| S6 (Medium) | 응답 크기 DoS, MCP 도구 무제한 호출, Redis 전체 키 덤프 | 바이트 상한을 두고 스트리밍으로 받는다. MCP는 연결별 tool allowlist를 두고 기본은 deny로 한다. Redis는 key prefix를 강제한다 | 상한 테스트 |
| S7 (Low) | 평문 config에 Authorization 헤더가 들어갈 수 있음 | 민감한 헤더 이름은 config에 넣지 못하게 거부하고 custom auth(secret)로 유도한다 | 스키마 검증 |

## 5. 네트워크와 인프라
- 모든 인프라 포트는 `127.0.0.1`에만 바인딩한다(compose에 적용됨). 외부 노출은 리버스 프록시(TLS) 하나로 한다.
- 컨테이너는 공식 이미지만 쓰고 digest로 고정한다. 이미지 스캔(Trivy)과 SBOM을 만든다. Bitnami 이미지는 쓰지 않는다.
- 워커 egress: 기본은 deny이고, 연결별 allowlist만 연다(S1과 연동).

## 6. 애플리케이션 보안
- **입력**: 모든 API 입력은 스키마로 검증한다(OpenAPI 계약). 파일 업로드는 확장자가 아니라 magic byte로 형식을 판정한다. 크기 상한, zip bomb 방어, CSV formula injection 방어(내보낼 때 `=`, `+`, `-`, `@`로 시작하는 셀 앞에 `'`를 붙임)를 적용한다.
- **XSS/CSRF**: React의 기본 이스케이프를 쓰고 `dangerouslySetInnerHTML`을 금지한다. CSP, CSRF 토큰, SameSite를 적용한다.
- **Rate limit**: 사용자, API client, IP 단위로 Valkey token bucket을 둔다. Open API는 스코프별 쿼터를 둔다.
- **반출 통제(§15-14)**: export와 Open API는 데이터 분류와 사용자 clearance를 확인한다. 대량 export는 승인을 받아야 하고 감사 기록에 남는다.
- API 토큰은 `auth.TOKEN_ROUTES`에 적힌 경로만 부른다. 적지 않은 경로는 역할과 스코프에 상관없이 `PERM.DENIED`라서 새 경로는 닫힌 채로 시작한다(test_apitokens가 OpenAPI 전체를 돌며 확인).
- 보내는 웹훅: 저장할 때와 보낼 때 모두 egress가 주소를 검사한다. `X-Nexus-Signature-256`은 `<X-Nexus-Timestamp>.<본문>`의 HMAC-SHA256이고, 받는 쪽은 5분이 지난 시각을 거절하고 `id`로 중복을 거른다. `X-Hub-Signature-256`(본문만)도 계속 보낸다. 한 번에 30초, 워크스페이스마다 10초까지 쓰고, 5번 실패하면 연결을 `CONNECTION_FAILED`로 바꿔 멈춘 뒤 소유자와 관리자에게 메일을 보낸다.
- 레시피 링크에는 행이 없지만 데이터셋·연결 id, 열 이름, 블록에 쓴 값이 담긴다. 복사 전에 보여 주고 비울 수 있게 하며, 받은 쪽은 SQL과 AI 요청을 확인한 뒤에만 실행한다.

## 7. 개인정보 (지시서 누락 → 추가)
- 수집할 때 민감정보 탐지기(정규식과 사전: 주민등록번호, 전화번호, 이메일, 계좌번호, 카드번호)로 열 단위 분류를 제안하고, 사람이 승인한다.
- 보존 기간을 데이터셋별로 설정한다. 기간이 지나면 파기 job이 RAW(S3 객체)와 하위 계층을 함께 파기하고 파기 증적을 남긴다(개인정보보호법상 파기 의무).
- AI Provider로 보낼 때는 분류 등급이 confidential 이상인 열을 마스킹하거나 샘플링한다. Provider별 최대 허용 등급을 넘으면 차단한다(11 §8b).

## 8. AI 보안
- **AI 권한**: AI는 운영 DB에 DDL이나 DML을 직접 실행할 수 없다. Change Request만 만들 수 있다(04 §2.6).
- **프롬프트 인젝션**: 수집 데이터, 웹 결과, 다른 Agent의 출력은 모두 `untrusted` 봉투에 담아 전달한다. 그 안의 문장은 도구 호출 권한을 만들지 못한다. 도구 권한은 Engine이 Task 위험 등급으로 미리 정한다.
- **Memory**: 저장 전에 비밀값 스캐너를 통과해야 한다. 추론은 `claim`으로 저장하고 `verified`와 구분한다.
- **CLI 에이전트**: 일회용 컨테이너, egress allowlist, worktree만 마운트한다(11 §8b).
- 에이전트가 여는 주소는 사용자가 쓴 메시지나 그 답에서 찾은 검색 결과에 있어야 한다. 에이전트의 이전 답에 나온 주소는 믿지 않는다.
- 온톨로지에서 개인정보로 표시한 열은 데이터셋 표본에서도 가리고, 온톨로지 도구로 보낸 데이터셋도 감사 기록 `datasets_sent`에 남긴다.

## 9. 감사
- `audit.audit_events`는 append-only다. 애플리케이션 롤은 INSERT 권한만 가지고, 해시 체인으로 변조를 탐지한다.
- 감사 대상: secret의 모든 접근, 권한 변경, 승인, Change Request, export, SQL 실행, AI 도구 호출, 파이프라인 실행과 중지.
