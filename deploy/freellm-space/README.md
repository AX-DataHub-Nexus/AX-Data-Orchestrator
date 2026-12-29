# FreeLLMAPI 라우터: Hugging Face Docker Space

에이전트 기본 채팅 모델(`freellmapi:auto`)이 거치는 무료 모델 라우터다. [FreeLLMAPI](https://github.com/tashfeenahmed/freellmapi)(MIT) 공식 이미지 `ghcr.io/tashfeenahmed/freellmapi:v0.16.90`(digest 고정)을 그대로 쓴다.

- 호스트: Hugging Face Space, 무료 CPU basic(카드 불필요). Render 750시간은 API 몫이라 여기서는 돌리지 않는다.
- 디스크가 휘발성이다. 재시작하면 SQLite DB(통합 키 `freellmapi-...`, 사용량)가 사라진다. 그래서:
  - 공급자 키와 대시보드 계정은 `FREEAPI_CONFIG_JSON`으로 부팅 때마다 다시 넣는다.
  - DB는 라우터가 `ENCRYPTION_KEY`로 암호화(AES-256-GCM)해 30분마다 우리 API(`PUT /api/v1/system/freellm/backup`)에 올리고, DB가 없으면 부팅 때 `GET`으로 되살린다. API는 그 덩어리를 열지 못한 채 R2 `system/freellm/db.backup`에 둔다(`apps/api-server/udcp/freellm.py`).
- 단일 사용자용이다. Space는 공개(API가 HF 인증 없이 부른다)이고 통합 키와 대시보드 로그인만이 보호 장치다(사용자 수락).

## 파일
- `Dockerfile`: 공식 이미지 + 데이터 폴더 소유권(Space는 uid 1000으로 실행) + `PORT=7860`, 백업 주기 30분.
- `SPACE_README.md`: Space에 `README.md`로 올라가는 설정(`sdk: docker`, `app_port: 7860`).
- `scripts/freellm/space_deploy.sh`: Space 생성, 시크릿 설정, 파일 업로드. **아직 실행해 보지 않았다(UNTESTED).**

## Space 시크릿(스크립트가 넣는다)
| 이름 | 값 |
|---|---|
| `ENCRYPTION_KEY` | 64자 hex. 처음 한 번 만들어 `~/.udcp/freellm_space.env`에 보관. 바꾸면 백업과 저장된 키를 못 연다 |
| `FREEAPI_CONFIG_JSON` | `{"admin":{"email","password"},"keys":[{"platform","key","label":"env"}...]}` |
| `FREEAPI_DB_BACKUP_URL` | `https://<API 호스트>/api/v1/system/freellm/backup` |
| `FREEAPI_DB_BACKUP_TOKEN` | API의 `UDCP_FREELLM_BACKUP_TOKEN`과 같은 값(32자 이상) |
`PORT`(7860)와 `FREEAPI_DB_BACKUP_INTERVAL_MS`(1800000)는 비밀이 아니라 Dockerfile에 있다.

## 공급자 키: `~/.udcp/freellm_providers.env`
한 줄에 `platform=key`. 아래 id만 받는다(라우터 v0.16.90 `server/src/providers` 기준). 없는 공급자는 줄을 빼면 된다.

| platform | 공급자 | 키 발급 | 형식 메모 |
|---|---|---|---|
| `groq` | Groq | https://console.groq.com/keys | `gsk_...` |
| `google` | Google AI Studio(Gemini) | https://aistudio.google.com/apikey | `AIza...` |
| `cerebras` | Cerebras | https://cloud.cerebras.ai (API Keys) | `csk-...` |
| `openrouter` | OpenRouter | https://openrouter.ai/settings/keys | `sk-or-...`, `:free` 모델만 무료 |
| `mistral` | Mistral(Experiment 무료 플랜) | https://console.mistral.ai/api-keys | 전화번호 인증 필요 |
| `cohere` | Cohere(Trial 키) | https://dashboard.cohere.com/api-keys | 상업 사용 제한 있음 |
| `nvidia` | NVIDIA NIM | https://build.nvidia.com (Get API Key) | `nvapi-...` |
| `cloudflare` | Cloudflare Workers AI | https://dash.cloudflare.com/profile/api-tokens | `계정ID:토큰` 형식 |
| `huggingface` | HF Inference Router | https://huggingface.co/settings/tokens | 무료 크레딧 소량 |

무료 등급은 공급자가 입력·출력을 학습에 쓸 수 있다. 처리방침(`apps/control-center/src/pages/site/Legal.tsx` 4항)에 적힌 공급자와 이 표가 다르면 처리방침부터 고친다.

## 순서(리드가 할 일)
1. HF 계정(카드 없음)에서 write 토큰 발급: https://huggingface.co/settings/tokens
2. 위 표의 키를 발급해 `~/.udcp/freellm_providers.env`(0600)에 적는다.
3. 실행:
   ```
   HF_TOKEN=... HF_SPACE=<owner>/freellm FREELLM_ADMIN_EMAIL=<이메일> \
   FREELLM_BACKUP_URL=https://<API 호스트>/api/v1/system/freellm/backup scripts/freellm/space_deploy.sh
   ```
   첫 실행이 `~/.udcp/freellm_space.env`(0600)를 만든다. 값은 화면에 나오지 않는다.
4. Render API 환경변수(사용자 승인 후): `UDCP_FREELLM_BACKUP_TOKEN` = 위 파일의 `FREELLM_BACKUP_TOKEN`.
5. Space 빌드가 끝나면 `https://<owner>-freellm.hf.space`에 `freellm_space.env`의 관리자 비밀번호로 로그인해 통합 키를 복사한다.
6. Render API 환경변수: `UDCP_AI_FREELLMAPI_URL=https://<owner>-freellm.hf.space/v1`, `FREELLMAPI_API_KEY=<통합 키>`. `UDCP_AI_FREE_MODEL`은 비워 둔다(라우터가 있으면 기본이 `freellmapi:auto`).
7. 확인: Space 로그에 `[db-backup] uploaded ...`가 찍히고, Space를 재시작(Settings → Restart)한 뒤 `restored ... bytes`가 찍히며 통합 키가 그대로인지 본다.

## 알아 둘 것
- API가 응답하지 않으면(5xx, 30초 넘는 콜드 스타트) 라우터 부팅이 실패한다(라우터는 404·204만 "백업 없음"으로 본다). API는 업타임 핑으로 깨어 있다는 전제다. 토큰이 틀리면 401로 부팅이 멈춘다: 조용히 빈 DB로 뜨는 것보다 낫다.
- 백업은 2 MiB까지(API 요청 본문 한도). 넘으면 업로드가 413으로 실패하고 직전 백업이 남는다. 통합 키는 직전 백업에도 있으므로 사용량 기록만 늦어진다.
- 무료 Space는 48시간 요청이 없으면 잠든다. 깨어날 때 1분 안팎 걸리고 그동안 채팅이 실패할 수 있다. 업타임 모니터로 `https://<owner>-freellm.hf.space/api/ping`을 주기적으로 부르면 깨어 있다(HF 정책상 허용 여부는 확인하지 않았다).
- 이미지 갱신: `Dockerfile`의 태그와 digest를 바꾸고 스크립트를 다시 돌린다. 시크릿은 같은 값으로 다시 써진다.
