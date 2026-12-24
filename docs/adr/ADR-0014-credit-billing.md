# ADR-0014 구독 대신 크레딧 충전 — 상태: **채택 (2026-12-23, 사용자 지시)**

사용자 지시(2026-12-23): "BM 을 구독 말고 크레딧 충전형식으로 하자 구독도 지워".
기존 구독 결제(월 정기 결제, free/pro 플랜, `platform.subscriptions`, `tenants.plan`)를 대체한다. ADR-0013(내부 Ollama 모델)은 이 결정 전에 철회됐다(무료 모델 = Gemini).

## 1. 모델
- 1 크레딧 = 1원(부가세 포함). 플랜은 없다. 모든 워크스페이스가 같은 기능을 쓰고, AI만 돈이 든다.
- 충전 묶음: 5,000 · 10,000 · 30,000 · 50,000원, 낸 금액과 같은 크레딧(1:1, 보너스 없음, `billing.PACKS`). 2026-12-23 변경.
- AI 채팅과 데이터 가공의 AI 단계는 무료 모델(Gemini) 하나로만 동작(`assistant.MODEL_CHOICE = False`, 서버가 고른 모델을 무시). 화면의 모델 선택은 숨김. 여러 Provider 경로는 테스트로 유지.
- 개발 환경: `make dev-credits`가 ACTIVE 워크스페이스마다 10,000 크레딧까지 채움('grant' 원장 행, APP_ENV=development만).
- 무료 사용량: 매달 30건, 무료 모델(`UDCP_AI_FREE_MODEL`, 기본 `gemini:gemini-3.5-flash-lite`)에만, 운영자 키로.
- 모델별 가격: `UDCP_AI_CREDIT_MODELS`(기본 `gemini:gemini-3.5-flash-lite=5`). 0 이하 가격은 시작 시 거부한다(0은 무제한 무료, 음수는 크레딧 생성).
- **운영자 키는 무료 모델의 Provider(Gemini)에만 쓴다** (사용자 지시 2026-12-23: "전부다 사용자가 들고 있는 AI API Key로 받도록 제미나이 빼고"). Claude, GPT, Grok, Perplexity는 워크스페이스 자기 키(BYOK)로만 쓸 수 있다. 서버 `_gate`가 강제한다.
  - shortcut: 호출당 고정 가격. 긴 대화의 원가 차이가 커지면 토큰 기준으로 바꾼다.
- 워크스페이스 자기 키(BYOK)로 쓰는 AI는 크레딧이 들지 않는다. 보기 전용 멤버는 무료 사용량만 쓴다(크레딧·자기 키 불가).

## 2. 결제
- 토스페이먼츠 일반 결제(자동 결제 아님): POST /billing/topups(소유자·관리자) → 결제창 → 돌아와 POST /billing/topups/confirm.
- 금액은 우리 행(`topups.amount`)을 믿고, 토스 응답 `totalAmount`를 다시 확인한다. Idempotency-Key = 주문 id, 행 잠금으로 중복 충전을 막는다.
- 카드 거절 같은 최종 오류만 FAILED로 둔다. 잘못된 paymentKey, 429 등은 PENDING으로 남겨 다시 확인할 수 있다.
- 개발 환경(`APP_ENV=development`)에 결제 키가 없으면 모의 결제. 모의 행은 개발 밖에서 절대 크레딧을 만들지 않는다.

## 3. 데이터
- 0018_credits: `credit_balances`(잔액 ≥ 0 CHECK), `credit_ledger`(모든 증감, 수정 불가), `topups`. 모두 RLS. `subscriptions`와 `tenants.plan` 삭제, `payments`는 기록 보존용으로 남김.
- 차감은 AI 호출 **전에** 한 번의 조건부 UPDATE(`balance >= cost`)로 한다. 부족하면 BILLING.CREDITS_REQUIRED(402).

## 4. 남은 것
- AI 호출 실패 시 자동 환불(ledger 'refund' 사유는 있음), 운영자 지급 화면, 토스 웹훅(결제창을 닫은 뒤 확인이 빠진 결제 복구), 잔액을 ledger에 DB 수준으로 묶기(트리거).
- 환불 약관 문구(Legal.tsx)는 초안이다. 공개 전 법률 검토가 필요하다.
