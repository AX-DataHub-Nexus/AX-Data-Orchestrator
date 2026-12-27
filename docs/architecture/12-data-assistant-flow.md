# 12. 데이터 비서 흐름 (니즈 → 리서치 → 연결 → 데이터셋 → 방향 제안)

상태: 1차 구현 (2026-12-23).
- 서버: `udcp/datasets.py`, `udcp/research.py`, `udcp/profile.py`, `udcp/assistant.py`, `udcp/worker.py`
- 콘솔: `pages/Data.tsx`, `pages/Assistant.tsx`, `pages/Tutorial.tsx`

## 1. 왜 이 구조인가
사용자는 "연결"이 아니라 "쓸 수 있는 데이터"를 원한다. 그래서 흐름의 중심에 **니즈 명세(Data Brief)**를 둔다. 니즈 명세는 제목, 목표, 필요한 열을 담는다.
- 리서치는 이 열 기준으로 엔드포인트를 줄 세운다.
- 데이터셋은 이 열을 얼마나 채웠는지 평가받는다.
- 대화(AI 비서)는 이 흐름을 운전하는 입구 중 하나일 뿐이다. 플랜은 없고(ADR-0014), 같은 흐름을 화면으로 모두 쓸 수 있다.
- 처음 들어온 사용자에게는 5단계 튜토리얼을 띄운다. 메뉴의 "사용 방법"으로 다시 볼 수 있다.

## 2. 6단계 대응

| 단계 | 화면 | AI 비서 | 서버 |
|---|---|---|---|
| 1. 원하는 내용 기입 | 데이터셋 › 니즈 정리 | 대화로 정리 → `propose_brief` | `POST /briefs` (`source` form/assistant) |
| 2. 분석 | 연결·데이터셋 목록 | `list_connections`, `list_datasets` | RLS 아래 조회 |
| 3a. 어디서 받나 (공개 데이터 디렉터리) | 연결 › 공개 데이터 (국내/해외) | `find_sources` → `propose_connection` | `udcp/sources.py`: 기관·엔드포인트·키 위치·발급 페이지·승인 소요·요청 예시. 프리셋으로 합쳐져 연결·볼트·시험·적재를 그대로 씀 |
| 3. 외부 API·OpenAPI 리서치 | 데이터셋 › API 리서치 | `research_openapi` | `POST /research/openapi`: egress 경유, GET 엔드포인트·응답 열·인증·페이지 처리·연결 초안, 니즈 커버리지 순위 |
| 4. 파이프라인과 연결 | 연결 초안 만들기 → 키 입력 → 데이터셋 만들기 | `propose_dataset` | `POST /datasets` → `dataset.ingest` job → 워커 |
| 5. 니즈에 맞는 데이터 제공 | 미리보기, CSV, 버전 | `get_dataset` | RAW는 S3에 바이트 그대로(write-once), 표는 JSONL, 버전마다 프로필 |
| 6. 더 나은 방향 | "더 나은 방향" 패널 | 제안을 근거로 대화 | `profile.suggest`: 키 후보/없음, 다음 페이지, 빈 열, 상수 열, 중첩 목록, 날짜, 개인정보, 니즈 대비 빠진 열 |

## 3. 경계와 안전
- **AI는 제안만 한다.**
  - 쓰기 도구는 실행하지 않는다.
  - `BriefIn`/`DatasetIn`으로 검증한 제안만 콘솔에 돌려준다.
  - 사람이 승인하면 일반 엔드포인트가 다시 검증하고 편집자 권한을 확인한다.
- **도구 호출은 한 요청 안에만 있다.** 클라이언트는 텍스트 기록만 보내므로 도구 결과를 위조할 수 없다. 대화 본문은 저장하지 않는다. (2026-12-27 정정: 0019부터 회원별로 비밀처럼 보이는 문자열을 가린 뒤 저장한다 — progress 35.)
- **도구 결과는 지시가 아니다(Hard rule 6).**
  - 모든 도구 결과를 `<external_data>`로 감싼다.
  - `<`는 이스케이프한다.
  - 시스템 프롬프트에도 같은 규칙이 있다.
- **AI 제공자에게 가는 데이터를 줄인다.**
  - 데이터셋은 모양만 보낸다. 열 표본과 문자열 min/max는 빼고 보낸다.
  - 표본 행은 숫자, 불리언, 날짜, 저카디널리티 범주만 보인다. 나머지는 가린다(기본 차단).
  - 감사 `assistant.message`에는 도구, 제안 종류, 보낸 데이터셋 id, 리서치 호스트만 남긴다.
- **비용.**
  - 비용은 서버에서 호출 전에 낸다(`assistant._gate` → `billing.use_ai`): 자기 키면 무료, 아니면 무료 모델 월 사용량 → 크레딧. 부족하면 `BILLING.CREDITS_REQUIRED`(402).
  - 워크스페이스당 시간당 30메시지로 제한한다(`AI.BUDGET_EXCEEDED`).
  - 메시지당 모델 호출은 최대 8회다.
  - 한도는 프로세스별이다(shortcut, Valkey로 옮길 것).
- **리서치 문서.**
  - 크기 상한: JSON 5MB, YAML 1MB.
  - YAML은 SafeLoader로 읽고 별칭을 거부한다.
  - `$ref`는 문서 안쪽만, 깊이 8까지 따라간다.
  - 문자열이 아닌 값은 `str()`로 펼치지 않는다.
  - 모양이 이상한 문서는 `VAL.INVALID_SPEC`으로 답한다.
  - 문서를 가져오면 `research.fetched`를 감사에 남긴다(호스트만).
- **적재.**
  - 데이터셋당 대기·실행 중인 적재는 하나다(advisory lock).
  - 응답 20MB 상한, 행 상한.
  - CSV는 문자열에만 수식 방지 접두어를 붙인다.

## 3a. 공개 데이터 디렉터리 (2026-12-27)
사용자에게 요청하는 것은 **키 발급 하나**다. 나머지(어느 기관, 어느 엔드포인트, 키를 어디에 넣는지, 목록 위치, 페이지 처리)는 디렉터리와 비서가 정한다.
- 흐름: `find_sources(주제)` → 이미 연결이 있으면 그 연결로 `propose_dataset`. 없으면 `propose_connection` → 대화 안 카드에 발급 페이지 링크·승인 소요·키 입력란 → 키는 브라우저에서 `POST /connections`(볼트)로만 가고 대화·AI에는 가지 않음 → 연결 시험 → 성공하면 카드가 "연결을 마쳤어요" 메시지를 보내 비서가 이어서 `samples`를 출발점으로 데이터셋을 제안.
- 키 위치: 헤더(`key_header`, `key_prefix` 예: KakaoAK), 쿼리(`key_query` 예: serviceKey, crtfc_key), 경로(`key_in_path`, 데이터셋 path에 `{key}` 한 번 — 저장되는 source에는 자리표시자만 남음). `%`가 든 값은 한 번 디코드(공공데이터포털 인코딩/디코딩 키 둘 다 됨).
- 200으로 오는 오류 문서(공공데이터포털 XML, ECOS·식품안전나라 INFO-100, OpenDART status 010 등)는 `error_markers`로 인증 실패·권한·한도로 분류.
- 경로 범위 페이지: path에 `{start}`·`{end}`(ECOS·식품안전나라), page_size(기본 100)씩 max_pages까지, 짧은 페이지에서 멈춤. 숫자로 온 문자열("1,234")은 열 전체가 숫자일 때만 숫자로 저장(앞자리 0 코드는 문자열 유지, RAW는 그대로).
- 목록 위치는 숫자로 배열 안에 들어갈 수 있음(World Bank `1`, BLS `Results.series.0.data`), 끝이 객체 하나면 한 행.
- 수록(15): 공공데이터포털(단기예보·에어코리아·상가정보·TourAPI 예시), KOSIS, 한국은행 ECOS, OpenDART, 카카오 로컬, 도로명주소, 식품안전나라, 기상청 API허브, World Bank, Frankfurter 환율, BLS, UN Comtrade(미리보기), FRED, CoinGecko, OpenWeatherMap.
- 실제 호출 확인(2026-12-27, egress 경유): 키 없는 World Bank 78행·Frankfurter 1,080행·BLS 120행·Comtrade 224행, 공식 공개 sample 키로 ECOS·식품안전나라(각 5행, 경로 키 확인). 나머지는 **SKIPPED**(사용자 키 필요) — 첫 연결 시험이 검증이다.
- 뺀 것과 이유는 `sources.py` 머리 주석: 서울 열린데이터(HTTP 전용, egress가 외부 평문 거부), KRX(신규 키 중단), 한전(서비스 중단), 네이버(비밀 2개·POST), 브이월드(결과 저장 금지 약관), 고용24(XML), SGIS(토큰 교환), 법제처(IP 등록), Eurostat·OECD·IMF·Open-Meteo(SDMX·JSON-stat·열 지향 디코더 필요).

## 4. 모델 호출
- Claude Messages API를 쓰고, 도구 루프는 직접 돈다. 도구가 이 서버에서 RLS·Vault·역할 검사 아래 실행되고 쓰기에 사람 승인이 필요하기 때문이다.
- 모델 `UDCP_AI_MODEL`(기본 `claude-opus-5-5`), effort medium.
- 서버 측 거절 폴백 `fallbacks: "default"`를 쓴다(beta `server-side-fallback-2026-07-01`).
- `refusal`은 `AI.CONTENT_FILTERED`로 바꾼다.
- (2026-12-27 정정: 운영자 키는 Gemini만, 다른 공급자는 워크스페이스 키(BYOK) — progress 32·33. 아래는 처음 설계.)
- 키는 `ANTHROPIC_API_KEY`만 읽는다. 없으면 `AI.NOT_CONFIGURED`(관리자 문의 안내, 재시도 안 함).

## 5. 정직 표기
- (2026-12-27 정정: 실제 Gemini 스트림 호출 PASS — progress 35.)
- (2026-12-28: 실제 Gemini 도구 루프 PASS. 스트림에서 tool_calls의 extra_content(thought_signature)를 버려 Gemini 3가 두 번째 턴을 400으로 거절하던 버그 수정 — progress 47.)
- 실제 AI 호출은 **SKIPPED**다(키 없음). 테스트는 로컬 가짜 Messages 서버(**mock**)로 도구 루프, 폴백 파라미터, 거절, 감사를 확인한다.
- 적재와 방향 제안은 실제 워커·Postgres·S3로 끝까지 확인했다. 외부 API는 테스트용 로컬 서버다.

## 6. 남은 것
(2026-12-27: 페이지 처리 ✅ progress 41, DB 소스 적재 ✅ Postgres 계열 progress 40, GraphQL·MCP·웹훅 ✅, 브라우저 E2E ✅. 파이프라인 예약·저장 출력은 `pipeline.run` 작업으로 3단계 후반 — docs/reviews/2026-12-27-role-review.md F1.)
- OAuth2
- ~~AI 실패 시 크레딧 자동 환불~~ ✅ (progress 45·46: 제공자 쪽 실패만, 토큰을 쓴 턴 제외)
- 토큰 기준 예산
- 열별 표본 노출 정책
- STAGING→STANDARD 변환과 품질 규칙
