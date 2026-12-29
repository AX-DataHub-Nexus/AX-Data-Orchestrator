# 10. AI Provider 실제 지원 범위 조사 (멀티 AI 지시서 §16 · P0)

조사일: 2026-12-16 · 방법: 로컬 설치 상태 직접 확인 + 공식 문서 웹 조사
표기: ✅ 공식 지원 확인 · ⚠️ 제한·조건부 · ❌ 미지원 또는 확인 불가 · 🔍 이 PC에서 직접 확인함

## 1. 이 PC의 실제 설치·연동 상태 🔍

| 도구 | 설치 | 인증 상태 | 비고 |
|---|---|---|---|
| Claude Code | VS Code 확장으로 실행 중(`claude` CLI는 PATH에 없음) | 구독 로그인 추정(확인 안 함) | 이 세션 자체 |
| Codex CLI | ✅ `codex-cli 0.174.0` | **ChatGPT 로그인**(`codex login status`) | `exec --json --output-schema --worktree --sandbox`, `review`, `mcp`, `app-server` 제공 |
| Gemini CLI | ❌ 미설치 | — | |
| Antigravity (앱 / `agy` CLI) | ❌ 미설치 | — | |
| Grok, Perplexity | CLI 없음(API 전용) | — | |
| API 키 환경변수 (ANTHROPIC/OPENAI/GEMINI/XAI/PERPLEXITY) | 없음 | — | 서버 연동을 하려면 사용자가 발급해야 함 |

→ **현재 실제로 연결 가능한 것은 Codex(구독 인증, 로컬 대화형·개인 용도)뿐**이다. 나머지는 "미연동"으로 표시해야 한다.

## 2. Provider별 지원 범위

| Provider | ① API | ② 공식 CLI | ③ MCP | ④ 사용자 인증 필요 | ⑤ 별도 유료 사용량 | ⑥ 자동화 제한 |
|---|---|---|---|---|---|---|
| **Anthropic Claude** | ✅ Messages API, Claude Agent SDK | ✅ Claude Code (`claude -p` headless) | ✅ 클라이언트·서버 모두 | API 키(Console) 또는 구독 로그인 | API는 종량제 | ⚠️ **제품이나 서버에서 쓰려면 API 키 인증**이 공식 경로다. 구독 로그인을 제3자 제품에 제공하거나 대리하는 것은 금지되어 있다. SDK와 `claude -p`의 구독 한도 정책은 2026년에 여러 번 바뀌었다 ([Legal & compliance](https://code.claude.com/docs/en/legal-and-compliance), [Help center](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan)) |
| **OpenAI GPT** | ✅ Responses API (도구 호출, 구조화 출력) | — | ✅ Responses API의 remote MCP 도구 | API 키 | 종량제 | ChatGPT 웹 구독은 API 사용권이 **아니다** |
| **OpenAI Codex** | (모델은 API로 호출) | ✅ `codex exec` (JSON 이벤트, `--output-schema`, `--sandbox`, `--worktree`) 🔍 | ✅ 클라이언트(`codex mcp add`) 🔍 | 자동화는 **API 키(`CODEX_API_KEY`) 권장**. ChatGPT 로그인은 신뢰된 러너의 엔터프라이즈 용도 등에 한정 ([Non-interactive mode](https://developers.openai.com/codex/noninteractive)) | API 키는 종량제, ChatGPT 로그인은 플랜 한도 | ⚠️ 저장소 코드를 실행하는 작업 전체에 키를 환경변수로 노출하지 말 것(문서 경고) |
| **Google Gemini** | ✅ Gemini API (AI Studio 키) / Vertex AI | ✅ Gemini CLI (`-p`, `--output-format json/stream-json`) ([Headless](https://geminicli.com/docs/cli/headless/)) | ✅ 클라이언트(`settings.json mcpServers`) | API 키 또는 Google 로그인 | 종량제 | ⚠️ 무료와 Google One 사용자는 Gemini CLI가 Antigravity CLI로 대체될 예정(공지 기준) |
| **Google Antigravity** | ❌ 공개 작업 제출 API는 확인되지 않음 | ✅ `agy` CLI: `agy -p` headless, `text/json/stream-json` 출력 ([CLI 문서](https://antigravity.google/docs/cli/commands/agents/)) · ✅ `agy acp`(Agent Client Protocol) | ✅ 클라이언트(stdio + Streamable HTTP, `mcp_config.json`) ([MCP 문서](https://antigravity.google/docs/mcp/)) | Google 로그인 또는 Gemini API 키(`modelProvider=gemini` 설정 필요). ADC 지원 | API 키 사용분은 구독 쿼터와 별도 | ⚠️ **headless에서 API 키 인증이 실패한다는 커뮤니티 이슈가 다수**([#78](https://github.com/google-antigravity/antigravity-cli/issues/78), [#223](https://github.com/google-antigravity/antigravity-cli/issues/223)). AI Pro 구독은 headless OAuth를 지원하지 않는다. headless에는 승인 프롬프트가 없으므로 권한 설정이 필수다 → **고정 버전에서 실제 검증 전까지 "조건부"** |
| **xAI Grok** | ✅ `https://api.x.ai/v1/responses` (OpenAI Responses와 유사), 서버 측 도구(web_search, x_search, code_execution) ([xAI 문서](https://docs.x.ai/developers/rest-api-reference/inference/responses.md)) | ❌ 공식 CLI 확인 안 됨 | ⚠️ remote MCP 도구 지원 여부는 확인하지 못함 | API 키 | 종량제 | 모델 ID가 자주 바뀐다 → 하드코딩 금지, 모델 목록 API로 동기화 |
| **Perplexity** | ✅ Sonar API (Chat Completions 호환, 인용 포함), Search API, Agent API, Embeddings ([Quickstart](https://docs.perplexity.ai/docs/getting-started/quickstart)) | ❌ | ⚠️ 공식 MCP 서버 여부는 확인하지 못함 | API 키 | 토큰 + 요청당 검색 요금 | Perplexity Pro 웹 구독과 API 크레딧은 별개 |
| **Custom** | OpenAI 호환 또는 자체 규격 | — | MCP | 설정에 따름 | — | Adapter 계약을 준수해야 함 |

## 3. 결론: 연동 방식 결정

| 역할(지시서) | 연동 경로 | 상태 |
|---|---|---|
| A01 Claude Chief Orchestrator | **UDCP 서버 안에서 Anthropic API(API 키)로 Planner·Integrator 모델 호출**. 사용자의 Claude Code는 `mcp-udcp`를 통해 작업을 제출하고 조회하는 **클라이언트** | 키 발급 필요 |
| A02 Antigravity | **Execution Environment Adapter**: 워커 호스트에서 `agy -p --output-format stream-json`을 격리된 git worktree에서 실행한다. 또는 Antigravity가 `mcp-udcp`에 접속해 작업을 가져가는(pull) 방식 | 설치와 headless 인증 검증 필요 |
| A03 Gemini | Gemini API (Adapter) | 키 필요 |
| A04 GPT / Codex | GPT는 Responses API, Codex는 `codex exec --json --output-schema --sandbox workspace-write` (자동화는 API 키) | Codex는 설치됨, 자동화용 키 필요 |
| A05 Grok | xAI Responses API | 키 필요 |
| A06 Perplexity | Sonar API(인용 필수 필드) | 키 필요 |

**하지 않는 것**: 웹 구독 세션 쿠키나 브라우저 자동화로 ChatGPT, Claude, Perplexity 웹을 조작하지 않는다(약관 위반, 불안정). 구독 로그인을 UDCP 서버에서 다중 사용자 용도로 공유하지 않는다.

## 4. 구현 상태 (2026-12-23)
- 에이전트(`udcp/assistant.py`)는 Claude(Messages API)와 OpenAI 호환 Chat Completions(OpenAI, Gemini, Grok, 직접 지정 서버)로 같은 도구 루프를 돈다. 사용자는 에이전트 화면에서 모델을 고른다(`GET /assistant/models`, 키가 있는 Provider의 실제 모델 목록).
- Perplexity는 Router 엔드포인트(`https://api.perplexity.ai/router/v1`)가 OpenAI 호환 도구 호출과 모델 목록을 제공해 같은 어댑터로 붙였다(2026-12-23 공식 문서 확인, 키 없음 SKIPPED).
- 실제 호출(2026-12-23): Gemini `gemini-3.5-flash-lite` 전체 도구로 tool_calls 성공. OpenAI 키는 모델 목록 200, 대화는 `billing_not_active`(429). `gemini-2.5-flash`는 신규 사용자에게 404.
- 검증: Claude 경로와 OpenAI 호환 경로 모두 로컬 가짜 서버로 MOCK 테스트. 실제 호출은 키와 크레딧이 있는 Provider만 확인(현재 없음).
- 무료 티어 주의: Gemini 무료 티어는 입력이 Google의 서비스 개선에 쓰일 수 있다. 고객 데이터를 보내는 운영에는 유료 티어 키를 쓴다.
- BYOK(2026-12-23): 워크스페이스 관리자가 Claude·OpenAI·Gemini·Grok·Perplexity 키를 넣는다(`/assistant/keys`, 넣을 때 실제 확인, vault 봉인, 끝 4자리만 표시). 서버 env 키는 개발 환경에서만 쓴다. 외부 AI 대화는 편집자 이상(보기 전용은 내부 무료 모델만).
- 내부 무료 모델: `custom:nexus-agent`(Ollama, ADR-0012 §7). 평가(`make ai-eval`): nexus-agent 10/12(83%, 중간값 12초), gemini-3.5-flash-lite 12/12(1.2초). 성장 루프는 ADR-0013.
- 운영 무료 모델 `free:auto`(2026-12-29, `udcp/freechain.py`): 운영자 무료 등급 키로 Groq → Cerebras → OpenRouter → Mistral → Google → Cohere → NVIDIA(OpenAI 호환, 도구·스트리밍)를 차례로 시도. 429·쿼터·키 오류는 그 공급자를 Retry-After(기본 60초) 동안 쉬게 하고, 5xx·시간 초과·연결 오류는 바로 다음으로. BYOK 아님.
