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
