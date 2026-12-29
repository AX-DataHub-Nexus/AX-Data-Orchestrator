# ADR-0017 운영자 콘솔(/admin): 허용 목록 이메일 + 읽기 전용 SECURITY DEFINER 함수 — 상태: **제안 (2026-12-29)**

사용자 지시(2026-12-29): "내부 어드민 페이지가 없네 어드민 페이지도 만들고".
운영은 가입이 열린 무료 플랜이다(ADR-0016). 운영자는 누가 가입했는지, 어느 한도에 가까운지 화면에서 봐야 한다. 지금까지는 워커 쪽 CLI(`python -m udcp.admin`, udcp_system)만 있었고, 운영(Render)에서는 셸이 없어 못 쓴다.

## 결정
1. **누가 운영자인가**: `UDCP_PLATFORM_ADMINS`(쉼표로 나눈 이메일, 대소문자 무시). 검증된 Google 로그인 이메일(email_verified)과 맞아야 한다. 코드에 이메일을 두지 않는다. 비어 있으면 아무도 아니다. API 토큰은 해당하지 않는다.
2. **운영자가 아니면 404**(`VAL.NOT_FOUND`), 403이 아니다. 경로가 있는지도 드러내지 않는다. 로그인하지 않으면 다른 경로처럼 401.
3. **교차 테넌트 읽기는 udcp_app으로 SECURITY DEFINER 함수만 쓴다**(마이그레이션 0038). 함수는 NOLOGIN `udcp_owner`가 소유하고 `search_path`를 고정하며 udcp_app에만 EXECUTE를 준다. 쓰기는 없다.
   - `admin_tenants()`: 워크스페이스별 slug·상태·생성 시각·만든 사람 이메일·멤버 수·저장 바이트(최대 500).
   - `admin_signups(since)`: 처음 약관에 동의한 시각 기준 가입자(user_sub, 시각, 멤버십 이메일, 만든 워크스페이스 수, 최대 200).
   - `admin_jobs(since)`: 종류·상태별 작업 수(개수만).
   - owner에게 `platform.jobs` SELECT 정책(`owner_admin_read`)을 더한다. owner는 로그인할 수 없어 정의자 함수만 이 정책을 쓴다. tenants·memberships·dataset_versions·consents는 이미 owner가 읽는다(0003, 0032, 0034).
   - 무료 플랜 사용량은 기존 `freetier.usage()`(0032 함수), 메일 수는 Valkey 카운터를 쓴다.
   - 거절한 안: API 요청 처리에 udcp_system 사용(AGENTS.md가 금지, BYPASSRLS가 요청 경로로 들어온다). BYPASSRLS 읽기 전용 새 역할(연결 풀이 하나 더 생기고, 모든 표를 읽을 수 있어 범위가 넓다).
   - 한계: DB는 "운영자인지"를 API에 맡긴다(memberships_of와 같은 신뢰 모델). udcp_app으로 SQL을 실행할 수 있는 공격자는 이 집계와 이메일을 읽을 수 있다. 화면에 보이는 열만 돌려주는 것으로 범위를 줄인다.
4. **동작은 정지/재개 하나**: 상태 머신에 이미 있는 tenant `ACTIVE ↔ SUSPENDED`만. `tenant_session`(RLS) 안에서 `transition()`과 감사 이벤트(`tenant.suspended`/`tenant.resumed`, actor `operator:<sub>`)를 한 트랜잭션에 쓴다. CLI도 같은 함수(`platform_admin.set_tenant_state`)를 쓴다.
5. **감사**: 감사 로그는 워크스페이스마다 체인이라 워크스페이스 없는 읽기는 넣을 곳이 없다. 읽기는 앱 로그(`udcp.platform_admin`, 운영자 sub와 trace id)에 남긴다. 정지/재개는 해당 워크스페이스 감사 로그에 남는다.
6. **메일 수**: `mail._deliver`가 성공한 발송의 수신자 수(To+Bcc, Brevo 기준)를 Valkey `udcp:mail:sent:<UTC 일>`에 더한다(2일 TTL, 실패해도 메일은 막지 않음). 화면은 Brevo 무료 300/일과 비교한다.

## 결과
- 콘솔 `/admin`: 요약(워크스페이스 수, 7일 가입, 24시간 실패), 무료 플랜 미터(Render 송신, R2 A/B, R2 저장, 오늘 메일), 24시간 작업, 7일 가입자, 워크스페이스 목록과 정지/재개. Neon CU-시간·송신은 앱이 볼 수 없어 Neon 콘솔 안내만 한다.
- 페이지를 열 때만 DB를 읽는다(폴링 없음): Neon이 잠들 수 있다(ADR-0016 §3).
- 운영 반영: 0038을 Neon에 적용하는 것과 Render에 `UDCP_PLATFORM_ADMINS`를 넣는 것은 사용자 승인 뒤 리드가 한다(AGENTS.md 규칙 3).
- 다음: 대기자 목록·가입 허용 목록 관리, 크레딧 조정·환불, 사람 차단(block)을 화면으로. 읽기 감사를 플랫폼 감사 표로 옮길지 결정.

## 개정 v2 (2026-12-29, 마이그레이션 0040)
사용자 지시: "사이드바에 대시보드 / 회원 / 이용률 등 … 테이블 / 상세 페이지 / 모달 / 토스트 … 어드민 콘솔은 내꺼 계정만 들어갈 수 있게".

1. **운영자는 한 명**: 결정 1을 강화한다. `UDCP_PLATFORM_ADMINS`에 주소가 둘 이상이면 `UDCP_PLATFORM_ADMINS_ALLOW_MANY=1`이 없는 한 **아무도 운영자가 아니다**(fail closed, 오류 로그). 세션이 id_token의 `email_verified`를 기록하고(`Principal.email_verified`), 그것이 참이어야 한다. 이 필드가 없는 예전 세션은 다시 로그인해야 한다. 개발 환경이 아니면 계정이 `google:`이어야 한다. 그 밖의 사람은 모든 `/api/v1/admin/*`에서 404, 로그인 안 하면 401.
2. **감사(결정 5 대체)**: 앱 로그만으로는 부족하다고 판단했다. Render 무료 로그는 보관 기간이 짧고, 화면에서 볼 수 없고, 지울 수 있다. 플랫폼 수준 표 `platform.admin_actions`(운영자 sub, 동작, 대상, 사유, trace id)를 두고 SECURITY DEFINER `admin_log()`로만 추가한다. 고치거나 지우는 함수는 없다. 남는 것: 회원·워크스페이스 상세 열람, 세션 강제 종료, 정지/재개, 작업 취소, 사용량 CSV. 워크스페이스를 바꾸는 동작은 기존처럼 그 워크스페이스 감사 로그에도 남는다. 화면 "운영자 기록"에서 본다.
3. **읽기(결정 3 확장)**: 0040의 정의자 함수 19개. 모두 owner 소유, `search_path` 고정, udcp_app만 EXECUTE, 보이는 열만, DB에서 페이지(한 번에 최대 200행, 사용량 CSV만 5000행). owner에게 audit_events, state_transitions, datasets, pipelines, ai_usage, credit_balances의 SELECT 정책을 더한다(0038과 같은 이유). 작업 오류는 `result->>'error_code'`만 돌려주고 payload, 결과, 메시지는 돌려주지 않는다. udcp_system은 계속 요청 경로에 없다.
4. **동작(결정 4 확장)**: 정지/재개(tenant 상태 머신), 아직 시작하지 않은 작업(QUEUED, RETRYING) 취소(job 상태 머신, datasets.cancel_run과 같은 규칙), 세션 강제 종료(`session.end_all`, 운영자 자신은 안 됨). 모든 동작은 사유 모달을 거친다. FAILED는 상태 머신의 종료 상태라 "다시 실행"은 없다. 계정 차단 목록과 해제는 ADR-0018의 `/admin/account-blocks` API를 쓴다. 해제도 사유와 함께 운영자 기록에 남는다(`member.unblocked`). 그 API가 배포되기 전에는 화면이 404를 보고 숨긴다. 운영자가 직접 차단하는 기능은 아직 없다("준비 중").
5. **메일**: `count_sent`가 날짜별 합계(15일 보관), 오늘 종류별 수(초대/알림), 최근 50건(시각, 종류, 받는 사람 수)을 Valkey에 남긴다. 주소와 본문은 남기지 않는다.
6. **화면**: `/admin/...` 전용 셸(데스크톱은 왼쪽 사이드바, 모바일은 서랍). 대시보드(KPI, 30일 가입 추이, 무료 플랜 미터, 알림: 미터 80% 초과, 실패 작업 급증, Valkey 끊김), 이용률(CSV), 메일, 시스템 상태(구성 요소, 커밋, 마이그레이션 head와 코드의 최신 번호), 회원(검색·정렬·가입일·워크스페이스 유무 필터, 상세), 차단 목록, 가입 관리(방식, 허용 목록, 대기자), 워크스페이스(목록, 상세: 멤버·개수·저장·작업·상태 이력), 작업(목록, 상세), 감사 로그(교차 워크스페이스, 상세 대화상자), 운영자 기록. 결과는 토스트(lib/toast.tsx)로 알린다.
- 한계: 회원의 이메일은 멤버십에만 있어서, 워크스페이스가 없는 사람은 이메일 없이 보인다. 로그인 기록은 따로 남기지 않는다. 지금 유효한 세션(최대 10시간)만 보인다.
- 운영 반영: 0040을 Neon에 적용하는 것은 사용자 승인 뒤 리드가 한다(AGENTS.md 규칙 3).

## 보안 리뷰 반영 (2026-12-29)

- **Neon API 키는 운영 API에 두지 않는다.** 미터 3개를 위해 프로젝트를 관리할 수 있는 키를 API 프로세스에 두는 것은 "migrator/owner/backup 비밀번호를 두지 않는다"는 원칙과 어긋난다. 저장 크기는 `pg_database_size`로 보여 준다.
- **기록이 먼저다.** 차단 해제는 같은 트랜잭션에서, 세션 종료는 실행 전에 `platform.admin_actions`에 남긴다. 회원·워크스페이스·감사·대기자 목록 조회도 남긴다.
- **한계:** `udcp_app`으로 임의 SQL을 실행할 수 있는 공격자는 `admin_log`로 가짜 기록을 추가할 수 있다. 이 표는 지울 수 없을 뿐, 위조까지 막지는 않는다.
- **0040 되돌리기:** downgrade는 `platform.admin_actions`를 지운다. 먼저 내보내거나, 코드만 되돌리고 스키마는 남긴다. 배포는 0040을 적용한 뒤에 한다.
