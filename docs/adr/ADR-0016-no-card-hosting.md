# ADR-0016 카드 없는 무료 호스팅: Cloudflare Pages + Render Free + Neon Free + Render Key Value + R2 — 상태: **채택 (2026-12-29, 사용자 승인)**

사용자 결정(2026-12-28): 신용카드를 등록하지 않는다. 그래서 GCP e2-micro(결제 계정이 필요하다)를 버린다. 콘솔은 Cloudflare Pages에, API는 Render 무료 웹 서비스에, DB는 Neon 무료에, 파일은 R2(앱 `cdp-product-001`, 백업 `cdp-product-002`)에 둔다. 캐시는 이 ADR에서 정한다.
대체: ADR-0015의 호스팅 부분(§0 전제, §1 컴퓨트 배치, §2 DB 결정 D1, §1의 캐시 결정 D2, §4의 KEK 전달 경로, §5 관측·백업 배치, §8.2 GCP 지출 차단 스위치)과 그 P3·P5. ADR-0015의 §3(Google OIDC 직접, BFF 세션), §4의 봉투 암호화와 회전, §8.1의 Postgres 원장과 차단 구조는 **그대로 유지**한다. ADR-0007의 RLS 모델도 유지한다(§5에서 Neon에 맞게 조정).
사용자 규칙: 운영은 어떤 무료 플랜도 넘지 않는다. 계정 생성, 배포, 운영 DB 작업은 이 ADR과 별개로 실행 전에 사용자 승인이 필요하다(AGENTS.md 규칙 3).
아래 인용은 2026-12-28에 공식 페이지에서 확인했다. "확인 필요"는 공식 페이지에 없는 값이고, P0에서 실측하거나 가입 화면에서 확인한다.

## 0. 공식 한도 (인용)
| 공급자 | 한도 | 넘으면 (카드 없음) | 출처 |
|---|---|---|---|
| Render 웹 서비스 | "free: 0.1 CPU / 512 MB RAM". "750 Free instance hours" per calendar month. 15분 동안 들어오는 트래픽이 없으면 잠들고, 깨어나는 데 약 1분. 잠든 동안은 시간을 쓰지 않는다. "Render might restart a Free web service at any time." 영구 디스크, 셸, 원오프 잡, 스케일링 없음 | 시간 소진: "suspends all of your Free web services until the start of the next month" | https://render.com/docs/free |
| Render 송신(Hobby 워크스페이스) | "5 GB included per month". 브라우저 응답과 서비스가 밖으로 보내는 요청이 모두 들어간다. "Private network traffic between Render services in the same region"은 제외 | "Render spins down your workspace's services until the start of the next month" | https://render.com/pricing, https://render.com/docs/outbound-bandwidth |
| Render 빌드 | "500 mins per month" | "disables all new builds for your workspace for the remainder of the month" | https://render.com/pricing, https://render.com/docs/free |
| Render 메일 포트 | "Free web services can't send outbound network traffic on ports 25, 465, or 587." | — | https://render.com/docs/free |
| Render 백그라운드 워커·크론 | 워커 문서에 무료 인스턴스가 없다. 크론은 "minimum monthly charge of $1 per cron job service" | — | https://render.com/docs/background-workers, https://render.com/docs/cronjobs |
| Render 비밀 파일 | 실행 시 `/etc/secrets/<filename>`. 전체 1MB 이하. Docker에서 읽기 권한 오류가 나면 앱 사용자를 그룹 1000에 넣으라고 안내한다(모드·소유자는 문서에 없음, 확인 필요) | — | https://render.com/docs/configure-environment-variables, https://render.com/docs/docker-secrets |
| Render Key Value 무료 | "25 MB RAM", "50 connections". "Data persistence is not available for free Key Value instances." 워크스페이스당 1개. 내부 URL은 같은 리전의 Render 서비스용. 정책은 생성할 때 고른다(`noeviction` 가능). Valkey 8 | 메모리가 차면 `noeviction`에서 쓰기 오류 | https://render.com/pricing, https://render.com/docs/key-value, https://render.com/docs/free |
| Render 리전 | Oregon, Ohio, Virginia, Frankfurt, Singapore. 생성 후 바꿀 수 없다 | — | https://render.com/docs/regions |
| Render 출구 IP | "Outbound IP ranges are shared across all services in the same region." | — | https://render.com/docs/outbound-ip-addresses |
| Neon Free | 저장 "1 GB/project", 컴퓨트 "100 CU-hours/project", 최대 2 CU, scale to zero "5 min inactivity; cannot disable", 시점 복구 "6 hours, up to 1 GB of changes", 송신 "5 GB per project", IP Allow는 Scale 플랜에만 있다. 리전은 생성 후 바꿀 수 없다(`aws-ap-southeast-1` 싱가포르 있음) | 컴퓨트: 다음 달까지 정지. 송신: "compute is suspended and HTTP requests return HTTP 402". 저장: 쓰기 실패(데이터는 남음). "Free plan overages are not billed" | https://neon.com/docs/introduction/plans, https://neon.com/docs/introduction/regions |
| Neon 풀러 | "pool_mode=transaction", `max_client_conn=10000`. 트랜잭션 모드에서 안 되는 것: `SET`/`RESET`, `LISTEN`/`NOTIFY`, SQL `PREPARE`, 세션 advisory lock. `SET LOCAL`은 권장 우회. 프로토콜 수준 prepared statement는 된다. "Always use a direct connection for pg_dump", 마이그레이션도 직접 연결. 0.25 CU의 `max_connections` 112 | — | https://neon.com/docs/connect/connection-pooling |
| Neon 롤 | SQL로 만든 롤은 `neon_superuser`의 멤버가 아니다(최소 권한에 맞다). `NOLOGIN` 지원. SQL로 만든 롤의 비밀번호는 엔트로피 60비트 이상. BYPASSRLS는 "only included in neon_superuser roles in projects created after" 2023-08-15. SQL로 BYPASSRLS 롤을 만들 수 있는지는 문서에 없다(확인 필요) | — | https://neon.com/docs/manage/roles |
| Neon 유휴 판정 | 열린 유휴 연결이 정지를 막는지 문서에 없다(확인 필요). 깨어나는 데 "a few hundred milliseconds" | — | https://neon.com/docs/introduction/scale-to-zero |
| Upstash Redis Free | 월 "500K" 명령(AUTH·HELLO·SELECT·PING·QUIT 제외), 256MB, 월 10GB 대역 | 무료 플랜에서 한도에 닿았을 때의 동작이 문서에 없다 | https://upstash.com/docs/redis/overall/pricing |
| Cloudflare Pages | 빌드 월 500회, 동시 1개, 20분. 사이트당 파일 2만 개, 파일 25MiB. "requests to static assets are free and unlimited" | — | https://developers.cloudflare.com/pages/platform/limits/, https://developers.cloudflare.com/pages/functions/pricing/ |
| Pages Functions(= Workers Free) | 하루 100,000 요청(UTC 자정 초기화), 요청당 CPU 10ms(I/O 대기는 CPU 시간이 아니다), 하위 요청 50개. `_routes.json`으로 Functions를 부를 경로만 지정한다(규칙 100개) | "Cloudflare returns Error 1027" | https://developers.cloudflare.com/workers/platform/limits/, https://developers.cloudflare.com/pages/functions/routing/ |
| R2 | 10 GB-month, Class A 월 100만, Class B 월 1,000만, 송신 무료. 넘으면 과금 | **과금**(계정에 결제 수단이 있을 때. 결제 수단 없이 R2를 켤 수 있는지는 문서에 없다, 확인 필요) | https://developers.cloudflare.com/r2/pricing/ |
| GitHub Actions | 공개 저장소에서 표준 러너는 무료. 스케줄은 기본 브랜치에서만 돌고 부하 때 늦을 수 있으며, 공개 저장소에서 60일 동안 활동이 없으면 자동으로 꺼진다 | — | https://docs.github.com/en/billing/concepts/product-billing/github-actions, https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows |
| UptimeRobot Free | 모니터 50개, 5분 간격, 상업용 사용 허용 | — | https://uptimerobot.com/pricing/ |
| Brevo | 처음에는 IP를 학습하다가 30일 동안 새 IP가 없으면 모르는 IP를 막는다. 허용 목록은 IPv4 CIDR을 받는다 | 막힌 호출은 실패하고 메일로 알린다 | https://help.brevo.com/hc/en-us/articles/5740111683858 |

**결론: 카드가 없으면 R2만 과금될 수 있다.** 나머지는 한도에 닿으면 멈추거나(Render·Neon), 오류를 내거나(Pages Functions의 1027, Key Value의 쓰기 오류), 빌드를 막는다. 무료 한도를 넘는 일이 "청구"가 아니라 "장애"가 된다. 그래서 `freetier.py`의 차단은 R2에서는 과금을 막고, 나머지에서는 장애를 막는다.

## 1. 배치와 출처 (결정 1)
```
브라우저 ──https──> ax-cdp-product.pages.dev  (Cloudflare Pages)
                      ├─ /*       정적 콘솔 (무료·무제한, Functions 호출 없음)
                      └─ /api/*   Pages Function 프록시 ──https──> ax-cdp-product.onrender.com (Render Free, Singapore)
                                                                     ├─ 내부망: Render Key Value (Singapore, noeviction)
                                                                     ├─ TLS:   Neon (aws-ap-southeast-1, 풀러)
                                                                     ├─ TLS:   R2 cdp-product-001 (앱 토큰)
                                                                     └─ TLS:   Brevo HTTPS API, Google OIDC, AI 공급자
GitHub Actions (매일) ──> Neon 직접 연결 pg_dump ──> R2 cdp-product-002 (백업 전용 토큰, bucket lock)
UptimeRobot (5분) ──> ax-cdp-product.onrender.com/api/v1/livez
```
- **같은 출처를 유지한다: Pages Function이 `/api/*`를 Render로 넘긴다.** 쿠키(`__Host-udcp_sid`, SameSite=Lax), CSRF(`X-CSRF` + `Sec-Fetch-Site: same-origin`), CSP `connect-src 'self'`가 바뀌지 않는다. cross-origin으로 가면 CORS credentials, `Sec-Fetch-Site` 규칙, 쿠키 범위를 다시 설계해야 해서 채택하지 않는다.
- **대역 비교.** 콘솔 빌드(`dist`)는 4.7MB이고 압축하면 약 1.3MB다(확인 필요).
  - Render에서 콘솔을 서빙하면 처음 방문할 때마다 약 1.3MB가 Render 송신 5GB에서 빠진다. 콘솔만으로 월 약 3,900번 첫 방문이면 끝난다.
  - Pages는 정적 요청이 무료·무제한이다. Render 송신은 API 응답만 쓴다. **Pages + 프록시를 채택한다.**
- **Functions 예산.** `_routes.json`은 `{"include": ["/api/*"]}`로 둔다. 정적 요청은 Functions를 부르지 않는다. 하루 10만 요청이면 콘솔 API 호출 약 10만 건이다.
  - 넘으면 1027 오류가 나고 UTC 자정까지 API가 멈춘다. 과금은 없다.
  - 아래 §7에서 폴링을 줄여, 작업 중인 탭 하나가 시간당 720요청을 쓰게 한다.
- **Function 동작** (`apps/control-center/functions/api/[[path]].ts`, 약 30줄):
  - 대상은 `RENDER_ORIGIN`이다. 요청 헤더를 그대로 넘기되, 들어온 `X-Origin-Auth`·`X-Client-IP`는 버린다.
  - `X-Origin-Auth: <ORIGIN_SECRET>`와 `X-Client-IP: <CF-Connecting-IP>`를 붙인다.
  - `redirect: "manual"`로 Google 로그인의 302와 `Set-Cookie`를 그대로 돌려준다.
  - 본문이 2MB를 넘으면 413이다(Caddy `request_body` 대체).
  - `/api/v1/docs*`, `/api/v1/openapi.json`은 404다.
  - 응답 본문은 스트림으로 넘긴다(CPU 10ms 안. 긴 CSV 스트림이 CPU 한도를 넘는지는 P0에서 확인).
- **원본 문 잠금(API, `main.py` 미들웨어).** 운영에서 `UDCP_ORIGIN_SECRET`가 있으면, `X-Origin-Auth`가 상수시간 비교로 일치하지 않는 요청은 404다. 예외는 `/api/v1/livez`뿐이다.
  - 일치하면 `scope["client"]`를 `X-Client-IP`로 바꾼다. 로그인 rate limit, `freetier` IP 한도, 감사가 진짜 클라이언트 IP를 쓴다.
  - 그래서 Dockerfile의 `--proxy-headers`는 Render에서 쓰지 않는다. Render 프록시 뒤에서 `X-Forwarded-For`를 믿으면 위조할 수 있기 때문이다.
  - 이 잠금이 없으면 누구나 onrender.com으로 바로 들어와 Functions 예산 밖에서 Render 송신을 쓰고 IP를 속일 수 있다.
- **Pages 미리보기 배포는 끈다.** 미리보기는 `<hash>.ax-cdp-product.pages.dev`라 다른 출처이고 쿠키도 다르다. 그래도 `ORIGIN_SECRET`는 Production 환경 변수에만 둔다. 미리보기가 켜져도 API가 404를 준다.
- **보안 헤더**: Caddyfile의 헤더 묶음(CSP 전체, HSTS, nosniff, `X-Frame-Options`, Permissions-Policy)을 `apps/control-center/public/_headers`로 옮긴다. `/assets/*`는 `Cache-Control: public, max-age=31536000, immutable`이다.

## 2. 워커: API 프로세스 안의 스레드 (결정 2)
- Render에는 무료 백그라운드 워커가 없다. 크론은 최소 $1다. 그래서 `UDCP_INPROCESS_WORKER=1`이면 FastAPI lifespan이 워커를 데몬 스레드로 띄운다.
  - `worker.start_inprocess(stop: threading.Event)`를 둔다. 지금의 `main()`에서 신호 처리와 `basicConfig`만 빼고 같은 sweeper와 slot 루프를 쓴다. lifespan이 끝날 때 `stop.set()`을 부르고 현재 작업을 기다린다.
  - Render의 종료 유예 안에 못 끝난 작업은 lease(60초)가 끝난 뒤 다음 기동의 `reap`이 RETRYING으로 돌린다.
  - `UDCP_WORKER_SLOTS=1`, `WEB_CONCURRENCY=1`이다. 프로세스는 하나다.
  - `python -m udcp.worker`는 로컬 개발을 위해 그대로 둔다(GCP 선택지는 2026-12-29 삭제).
- **Neon을 재우는 대기 방식** (Neon 컴퓨트 월 100 CU-시간 때문에 필수):
  - 지금 slot은 1초마다 `claim`하고 sweeper는 30초마다 DB를 친다. 그러면 Neon이 5분 유휴에 한 번도 닿지 않는다. 0.25 CU × 730h = 182.5 CU-시간 > 100이라 월중에 DB가 멈춘다.
  - 바꾼다: 앱 엔진의 commit 이벤트가 `worker.wake`(threading.Event)를 켠다(`sqlalchemy.event.listen(engine, "commit", …)`, 한 줄). 작업을 넣는 트랜잭션이 commit되면 워커가 곧바로 깬다. 그 시점에는 DB가 이미 깨어 있다.
  - 쉴 때 대기 시간 = `clamp(다음 할 일까지, 5초, UDCP_SWEEP_EVERY)`. 다음 할 일은 쿼리 한 번으로 구한다: `least(min(jobs.next_attempt_at) where RETRYING, min(datasets.next_sync_at) of ACTIVE tenants, min(jobs.deadline_at) where RUNNING)`.
  - 운영 `UDCP_SWEEP_EVERY=3600`(기본 30은 유지)이다. 정리 작업(만료·보존·purge·notify·reconcile)은 한 시간에 한 번이다.
  - 예약 수집과 재시도는 제시간에 돈다. 쉬는 날에는 DB가 하루 약 24회 × 5분 = 약 2시간 깨어 있다. 0.25 CU면 월 약 15 CU-시간이고, 남는 약 85 CU-시간(0.25 CU로 약 340시간)이 사용자 몫이다.
- **AGENTS.md 예외(사용자 승인 2026-12-29, AGENTS.md 반영).** AGENTS.md는 "`udcp_system`은 API 프로세스에 두지 않는다"고 한다. 이 결정은 그 규칙을 운영에서만 깬다.
  - 근거: 프로세스를 둘로 나누면 512MB 안에서 Python 인터프리터를 하나 더 올려야 한다(P0 기준 약 +100MiB).
  - 근거: 같은 컨테이너, 같은 uid라 `/proc/<pid>/environ`으로 서로의 비밀을 읽을 수 있어 격리도 거의 없다.
  - 잃는 것: API RCE가 생기면 BYPASSRLS 자격 증명도 넘어간다. 다만 RLS 기준값 `app.tenant_id`는 `set_config`로 누구나 바꿀 수 있는 값이다. 그래서 API RCE는 지금도 모든 테넌트 행을 읽을 수 있고, KEK도 이미 API 메모리에 있다. RLS가 막는 것은 쿼리 실수이지 RCE가 아니다. 늘어나는 위험은 `udcp_system`에만 있는 권한(테넌트 생성·purge 등)이다.
  - 지키는 것: `system_engine()`은 워커 코드에서만 처음 만든다. API 라우터 모듈이 `provisioning.system_engine`을 import하지 않는다는 테스트를 둔다.
  - AGENTS.md에 "운영(ADR-0016)에서만 예외" 한 줄을 넣었다(2026-12-29).
  - 구현(2026-12-29): `UDCP_INPROCESS_WORKER`는 기본 꺼짐이다. 운영(Render)에서는 `=1`로 둔다(2026-12-29 사용자 승인). main.py는 워커를 `importlib`로 이름만 불러서 import 계약(main → provisioning 금지)이 라우터를 계속 지킨다.

## 3. 잠들기 방지와 예약 작업 (결정 3)
- 750시간이면 31일 달(744시간)에도 **상시 켜 둔 무료 서비스 하나**가 들어간다. 워크스페이스 단위라 **무료 웹 서비스를 둘 이상 깨워 두면 안 된다**(스테이징 금지). 넘으면 모든 무료 서비스가 다음 달까지 정지된다.
- UptimeRobot 무료 HTTP 모니터를 `https://ax-cdp-product.onrender.com/api/v1/livez`에 5분 간격으로 건다. (2026-12-31 변경: UptimeRobot 대신 Cloudflare Worker cron `infrastructure/uptime`이 5분마다 확인하고, 두 번 실패하면 GitHub `uptime` 워크플로를 실행해 메일로 알린다. 아직 배포 전이다.) Render의 15분 기준보다 짧다.
  - 새 `/api/v1/livez`는 `{"status":"UP"}`만 돌려준다. DB와 KV를 건드리지 않는다. 그래야 Neon이 잔다.
  - 지금 `/api/v1/health`는 DB를 조회하므로 UptimeRobot에 쓰지 않는다.
  - 송신은 5분마다 약 1KB, 월 약 9MB다.
- Render 헬스 체크 경로도 `/api/v1/livez`다.
- 예약 작업은 프로세스가 살아 있는 동안 §2의 대기 방식으로 돈다. Render가 재시작하거나 배포하거나 정지하면(한도 소진, 핑 실패로 잠듦) 그동안의 예약은 **잃지 않고 늦어진다**. 기동 직후 sweep이 `next_sync_at <= now()`인 것과 lease가 끝난 작업을 처리한다.
- 공개 상태 페이지(`Status.tsx`)는 30초마다 `/status`를 부르고 `/status`는 DB를 조회한다(15초 캐시). 누군가 열어 두면 Neon이 잠들지 못한다. 폴링을 120초로, 서버 캐시를 60초로 바꾼다.

## 4. 메모리 512MB (결정 4)
P0 측정(ADR-0015 "P0 측정 결과", 별도 컨테이너 기준): api는 쉴 때 anon 165MiB, 사용 후 200MiB였다. 6만 행 XLSX에서 256m로 OOM이 났다(1g로 풀면 최대 490). worker는 쉴 때 100MiB, 사용 후 207MiB였고, MAX_RAW 20MiB 수집에서 최대 315MiB였다. 15.2MiB 수집은 266MiB여서 대략 원본 1MiB당 약 12MiB가 늘어난다.

| 항목 | 값 | 근거 |
|---|---|---|
| 한 프로세스 쉴 때 | 약 185MiB(추정: api 165 + 워커 전용 모듈. 워커 컨테이너 100MiB의 대부분은 같은 import) | P0에서 재측정 |
| `datasets.MAX_RAW` | 20MiB → **10MiB**(`UDCP_MAX_RAW_MB`, 지금은 상수) | 수집 최대 약 +105MiB |
| XLSX 행 상한 | `UDCP_XLSX_MAX_ROWS` 50000 → **15000** | 6만 행 약 +325MiB → 1.5만 행 약 +80MiB |
| JSONL LRU | `CACHE_BYTES` 64MB → **16MB**(`UDCP_JSONL_CACHE_MB`) | |
| 무거운 작업 동시성 | 프로세스 전체 세마포어 1개: XLSX 내보내기(`_XLSX_SLOT`)와 수집(`datasets.ingest`)이 같이 쓴다. 바쁘면 XLSX는 지금처럼 `RATE.LIMITED`, 수집은 기다린다 | 두 정점이 겹치지 않는다 |
| `WEB_CONCURRENCY` / `UDCP_WORKER_SLOTS` | 1 / 1 | |
| `MALLOC_ARENA_MAX` | 2 | 스레드가 많은 glibc Python의 arena 단편화를 줄인다 |
| 재활용(max-requests) | **쓰지 않는다** | 0.1 CPU에서 import가 약 100초 걸린다(0.5 CPU에서 18~23초를 외삽). 프로세스가 하나라 재활용은 곧 장애다. OOM이 나면 Render가 재시작한다 |
| DB 풀 | 앱: `NullPool`(풀러가 연결을 재사용한다). system: `pool_size=1, max_overflow=1` | §5 유휴 연결 |

- 정점 추정: 185 + 105(수집 또는 XLSX 중 큰 것) + 16(LRU) + 요청 여유 40 + 사용 후 남는 힙 약 60 = **약 406MiB < 512**. P0에서 `--memory 512m --cpus 0.1`, `UDCP_INPROCESS_WORKER=1`로 수집과 XLSX를 동시에 요청해 확인한다. 여유가 100MiB보다 크면 MAX_RAW를 16MiB까지 올린다.
- 0.1 CPU에서 P0는 `/datasets/{id}` p95 576ms, 6만 행 중 첫 페이지 `/rows` p95 1.2초였다. CSV 내보내기는 분 단위다. `_csv_lines`는 이미 1000행씩 묶는다. MAX_RAW 10MiB면 행 수도 줄어든다.

## 5. Postgres: Neon (결정 5)
- **리전**: Render와 같은 Singapore(`aws-ap-southeast-1`). 둘 다 생성 후 바꿀 수 없다. 기존 프로젝트 `aged-violet-47251498`의 리전이 다르면 Singapore에 새 프로젝트를 만든다(무료 100개). 컴퓨트는 **최소=최대 0.25 CU로 고정**한다. 자동 확장이 CU-시간을 몰래 쓰지 않게 하기 위해서다.
- **연결 문자열**
  - 실행(api·워커): 풀러 엔드포인트(`-pooler`)를 쓴다. `DATABASE_URL_APP`, `DATABASE_URL_SYSTEM`에 `sslmode=require&channel_binding=require`를 붙인다.
  - 마이그레이션(`udcp_migrator`)·`roles.psql`(`neondb_owner`)·`pg_dump`(`udcp_backup`): 직접 엔드포인트. 운영자 PC 또는 GitHub Actions에서만 쓴다. Render에는 두지 않는다.
  - Neon 무료에는 IP Allow가 없어 엔드포인트가 인터넷에 열려 있다. 롤마다 다른 32자 이상 무작위 비밀번호를 쓴다(엔트로피 60비트 규칙도 만족). `neondb_owner` 비밀번호는 운영자 암호 관리자에만 둔다.
- **트랜잭션 풀링과 우리 코드**
  - `tenant_session`은 `set_config('app.tenant_id', :t, true)`(= SET LOCAL)를 쓰고, `state_machine`은 `set_config('udcp.transition', …, true)`를 쓴다. 둘 다 트랜잭션 범위라 그대로 된다.
  - 마이그레이션의 `set role udcp_owner`(env.py)는 세션 수준이라 **직접 연결에서만** 돈다. 지금도 마이그레이션은 별도 DSN이라 문제없다.
  - 코드에 `LISTEN`/`NOTIFY`, 세션 advisory lock, SQL `PREPARE`는 없다(grep 확인). `ALTER ROLE … SET statement_timeout` 같은 롤 기본값은 풀러의 서버 연결도 같은 롤로 로그인하므로 적용된다(P0 확인).
  - psycopg의 자동 prepare는 프로토콜 수준이라 Neon 풀러가 지원한다. 오류가 나면 `prepare_threshold=None`으로 끈다.
- **롤 모델(roles.psql)을 Neon에서**: `neondb_owner`(CREATEROLE, `neon_superuser` 멤버)로 직접 연결해서 돌린다. 
  - 그대로 되는 것: `udcp_owner NOLOGIN`, `udcp_migrator`·`udcp_app`·`udcp_reader` LOGIN, `GRANT udcp_owner TO udcp_migrator`, `ALTER ROLE … SET`, 스키마 생성·`REVOKE … FROM PUBLIC`, FORCE RLS(표 소유자는 udcp_owner), SECURITY DEFINER 함수(free_*), `pgcrypto`·`pg_stat_statements`. SQL로 만든 롤은 `neon_superuser`가 아니라서 지금의 최소 권한 모델과 맞는다. PG16+에서 만든 롤에 대한 ADMIN은 만든 사람에게 자동으로 가므로, 다시 돌릴 때 `ALTER ROLE … PASSWORD`도 된다(확인 필요).
  - **불확실한 것: `udcp_system BYPASSRLS`.** PG16+에서는 BYPASSRLS 롤을 만들려면 만드는 롤 자신이 그 속성을 가져야 하고, 속성은 멤버십으로 상속되지 않는다. P0에서 `CREATE ROLE zz_probe BYPASSRLS`를 시도한다.
    - 실패하면 대안을 쓴다. 마이그레이션 `00xx_system_policies`가 RLS 표마다 `create policy system_all on … to udcp_system, udcp_backup using (true) with check (true)`를 넣고, 두 롤을 `NOBYPASSRLS`로 둔다. 이 마이그레이션은 database-reviewer 검토 대상이다.
  - 새 롤 `udcp_backup`(LOGIN, BYPASSRLS 또는 위 정책, `pg_read_all_data` 멤버)을 둔다. `platform.free_charge`·`free_set_level` 실행 권한만 더한다. GitHub Actions의 `pg_dump`와 사용량 확인 전용이다.
  - `PG_DATABASE=udcp`(neondb_owner 소유로 만든다). keycloak 블록은 비밀번호가 비어 있어 건너뛴다.
  - **먼저 고칠 것**: 빈 DB에서 마이그레이션 0025가 `tenant context missing`으로 실패한다(ADR-0015 P0 발견). Neon 새 DB가 바로 이 경우다.
- **유휴 연결과 정지**: 열린 유휴 연결이 Neon 정지를 막는지 문서에 없다. 그래서 앱 엔진은 `NullPool`로 둔다. 트랜잭션마다 풀러에 새로 연결하며, 같은 리전 TLS라 요청당 수십 ms가 더 든다(추정). P0에서 유휴 연결이 정지를 막지 않는다고 나오면 작은 풀(2+1)로 되돌린다.
- **백업**
  - 1차: Neon 시점 복구 6시간(1GB 변경 이내). 몇 시간 안의 실수를 되돌린다.
  - 2차: **GitHub Actions 스케줄**(매일 18:00 UTC = 03:00 KST)이 `scripts/backup.py backup`을 실행한다. PGDG `postgresql-client-17`의 `pg_dump`로 Neon 직접 연결에서 덤프하고, 봉인해서 R2 `cdp-product-002`에 올리며 `KEEP=14`를 지킨다. 데이터셋 파일의 증분 복사(001 → 002)도 같은 작업에서 한다. RPO는 24시간이다(ADR-0015의 1시간보다 후퇴, 6시간 안은 PITR).
  - **워커 안 스케줄러를 쓰지 않는 이유**: API 프로세스가 백업 버킷 쓰기 토큰과 백업 키를 갖게 되어 보안 검토 H6(앱 토큰으로 백업을 지울 수 있음)이 되살아난다. API 이미지에 `pg_dump`도 넣어야 한다.
  - **GitHub Actions 비밀과 "비밀은 Vault 설계로" 규칙**
    - Vault 설계(봉투 암호화)는 테넌트 연결 비밀용이다. 플랫폼 부트스트랩 비밀은 원래부터 `.env`/Secret Manager에 있었다. GitHub Environment 비밀은 그 자리를 대신한다. 그래도 노출 면이 늘어나므로 다음으로 줄인다.
    - (a) Environment `backup`은 배포 브랜치를 `main`만으로 제한한다. 포크 PR에는 비밀이 가지 않는다.
    - (b) `.github/workflows/`에 CODEOWNERS를 두고, main 브랜치 보호와 리뷰를 필수로 한다. 액션은 SHA로 고정한다.
    - (c) **백업 봉인을 공개키 방식으로 바꾼다**(X25519 + HKDF + AES-256-GCM, 이미 의존하는 `cryptography`). GitHub에는 공개키만 둔다. 비밀키는 오프라인 사본에만 두고, `restore-check`는 운영자 PC에서 월 1회 돈다. 그러면 GitHub 비밀이 새도 과거 백업을 열 수 없다.
    - (d) DSN은 `udcp_backup` 읽기 전용이다. R2 토큰은 002 쓰기 전용과 001 읽기 전용, 두 개다. 002에는 bucket lock(7~14일)을 건다.
  - 같은 작업이 `python -m udcp.admin usage`를 실행한다. 어느 카운터든 80% 이상이면 작업을 실패시키고, GitHub가 저장소 소유자에게 메일을 보낸다. 그라파나 경보를 대신하는 무료 알림이다.
  - 공개 저장소의 스케줄은 60일 동안 활동이 없으면 꺼진다. 상태 페이지 점검표에 "Actions 스케줄 켜짐"을 넣는다.

## 6. 비밀 (결정 6)
| 비밀 | 위치 | 읽는 곳 |
|---|---|---|
| KEK 키링(`kid:base64,…`) | Render **비밀 파일** `udcp_kek` | `UDCP_KEK_FILE=/etc/secrets/udcp_kek` |
| 세션 서버 비밀 | Render 비밀 파일 `udcp_session_secret` | `UDCP_SESSION_SECRET_FILE=/etc/secrets/udcp_session_secret` |
| `DATABASE_URL_APP`, `DATABASE_URL_SYSTEM`(풀러) | Render 환경 변수 | config.db_url |
| `GOOGLE_CLIENT_ID`/`SECRET`, `S3_*`(001 Object R/W), `BREVO_API_KEY`, `UDCP_ORIGIN_SECRET`, AI 플랫폼 키 | Render 환경 변수 | |
| `ORIGIN_SECRET`, `RENDER_ORIGIN` | Pages **Production** 환경 변수(암호화) | Function |
| `BACKUP_DSN`, `BACKUP_S3_*`(002 쓰기), 001 읽기 토큰, `BACKUP_PUBKEY` | GitHub Environment `backup` | backup.yml |
| `neondb_owner`·`udcp_migrator` 비밀번호, 백업 비밀키, KEK 사본 | 운영자 암호 관리자 + 오프라인 매체 | 사람 |

- **Render 비밀 파일은 지금의 `vault.read_secret_file` 검사를 통과하지 못할 가능성이 높다.** 현재 검사는 0400처럼 그룹·기타 비트가 없어야 하고 소유자가 이 프로세스의 uid여야 한다. Render 문서는 권한 오류가 나면 앱 사용자를 그룹 1000에 넣으라고 안내한다. 그룹 읽기 비트가 있고 소유자가 다르다는 뜻이다(확인 필요).
- **가장 작은 안전한 조정**:
  - `APP_ENV=production`이고 `UDCP_SECRET_SOURCE=render`일 때만, 경로가 `/etc/secrets/` 아래인 파일에 한해 다음을 허용한다. 일반 파일이고, O_NOFOLLOW로 열리며, `mode & 0o027 == 0`(기타 비트 없음, 그룹 쓰기 없음)이면 소유자 검사를 건너뛴다.
  - 그 밖의 경우는 지금 검사 그대로다.
  - Dockerfile에서 `udcp`를 GID 1000 그룹에 넣는다.
  - Render가 심볼릭 링크로 파일을 둔다면 `realpath`가 `/etc/secrets/` 안일 때만 따라간다(P0 확인).
  - **환경 변수로 받는 KEK는 계속 거부한다**(`UDCP_VAULT_KEYS_PRODUCTION`이 있으면 시작 거부). 환경 변수는 `/proc/self/environ`, 자식 프로세스, 오류 보고로 새기 쉽다.
  - 테스트: 그룹 읽기 0440 + 다른 소유자는 render 모드에서만 PASS, 0444는 거부, `/etc/secrets` 밖은 거부, 다른 환경에서는 지금처럼 거부.
- KEK는 여전히 프로세스 메모리에 평문으로 있다(ADR-0015와 같음). Render 계정 탈취는 곧 전 테넌트 비밀의 복호화다. **Render·Neon·Cloudflare·GitHub·Google 계정 모두 MFA(패스키)가 필수**다.
- 보안 검토 C1(메타데이터 서버)은 해당이 없어진다. C2의 "결제 해제가 디스크를 지움"도 없어진다. 남는 것: Render·Neon 계정을 잃는 경우에 대비해 **KEK와 백업 비밀키의 오프라인 사본**은 계속 필수이고, 개시 전에 새 Neon 프로젝트로 복원 리허설을 한다.
- **킬 스위치를 대신하는 것(공급자별)**: §0 표의 "넘으면" 열이 곧 차단 장치다. Render(서비스 정지·빌드 중지), Neon(컴퓨트 정지·402·쓰기 실패, "overages are not billed"), Pages Functions(1027), Key Value(쓰기 오류)는 카드가 없으면 청구할 방법이 없다. **R2만 남는다.** Cloudflare 계정에 결제 수단이 있는지 사용자가 확인하고, `freetier`의 R2 차단(Class A/B 80%, 저장 8GB)은 그대로 둔다. `infrastructure/gcp/billing-killswitch/`는 쓰지 않는다.
- 이 채팅에 붙여 넣어진 키(Google OAuth client secret, Anthropic·OpenAI·Gemini, Toss 테스트 키)는 **운영에 넣기 전에 모두 재발급**한다.

## 7. 한도와 `freetier.py` (결정 7)
| 카운터 | 이전(GCP) | 새 한도 | 새 기본값 |
|---|---|---|---|
| `egress_bytes`(API 응답 + 밖으로 나가는 모든 httpx 요청) | GCP 1GB, UTC-8 월 | **Render 송신 5GB/월**(같은 리전 내부망 제외) | `UDCP_FREE_EGRESS_SOFT_MB` 700→**3000**(내려받기·토큰 중단), `UDCP_FREE_EGRESS_MB` 850→**3500**(필수 경로만), `UDCP_FREE_EGRESS_RESERVE_MB` 900→**4000**. 월 경계는 **UTC**(`_TZ`에서 egress 항목 제거, Render 청구 주기 시작일은 확인 필요). 사람·워크스페이스 몫 50MB→**200MB** |
| NIC 계수(`nic_tick`) | 호스트 tx_bytes | 없음(Render에 호스트가 없다) | 코드 삭제(2026-12-29). 앱이 못 보는 바이트(Neon으로 가는 쿼리, TLS, Render 프록시 헤더)는 5GB와 4GB 사이 약 1.1GB 여유로 덮는다. Render Metrics의 Outbound Bandwidth 그래프를 주 1회 대조한다 |
| `r2_class_a`/`r2_class_b`/저장 | R2 | 같음 | 그대로(80만/800만/8GB, 사람 500MB, 워크스페이스 250MB). 이제 **과금을 막는 유일한 장치**다 |
| Neon 컴퓨트 | — | 100 CU-시간 | 앱이 셀 수 없다. §2의 대기 방식과 0.25 CU 고정으로 쉴 때 약 15 CU-시간이다. 넘으면 정지(과금 없음). Neon 콘솔 사용량을 주 1회 본다 |
| Neon 송신 | — | 5GB | 데이터셋 본문은 R2에 있고 DB에는 메타데이터만 있어 작다(추정). 위와 같이 본다 |
| 캐시 명령 | Upstash 월 50만(고려) | **Render Key Value: 명령 한도 없음, 25MB, 연결 50** | 아래 결정 |
| Pages Functions | — | 하루 10만 요청 | 폴링 감소(아래). 넘으면 1027(장애, 과금 없음) |

- **캐시: Render Key Value(무료, Singapore, `noeviction`)를 채택한다.** Upstash는 쓰지 않는다. 지금 코드 기준 명령 수(PING은 Upstash에서 과금되지 않는다):
  - 쿠키 요청 1건: GET(세션) + HEXISTS(사용자 색인) = 2. 유휴 연장 SET XX는 1분에 1번.
  - 작업 중인 데이터셋 탭: 3초마다 요청 2개(`/connections`, `/datasets`) = 분당 80명령 = **시간당 4,800**.
  - 워커 `alive` SET 30초마다 = 월 86,400. 지표 백업 표시 GET 2개를 300초마다 = 월 17,280. 사용자가 없어도 **월 약 10만 = Upstash의 21%**.
  - 하루 2시간, 5초에 1요청 쓰는 사용자 1명 ≈ 하루 3,000 = 월 9만. 이런 사용자 4~5명이면 50만이다. Upstash 무료가 한도에서 어떻게 동작하는지는 문서에 없다. 세션이 fail closed라 최악의 경우 **전원 로그인 불가**가 된다.
  - Render KV는 같은 리전 내부망이라 Render 송신에도 들어가지 않고 왕복도 짧다.
  - 대가는 **영속성이 없다**는 것이다. KV가 재시작하면 모든 세션과 로그인 대기 상태가 사라진다(전원 다시 로그인). rate limit 카운터도 0이 된다. 무료 한도 원장은 Postgres라 영향이 없다(ADR-0006의 유실 허용 범위).
  - 25MB 계산: 세션 블롭 약 0.5KB × 1인 최대 20개. 로그인 대기는 10분당 최대 3,000개 × 약 0.3KB ≈ 0.9MB. 충분하다.
  - 내부 연결은 `redis://`(평문, Render 사설망)다. 세션 값은 서버 비밀로 봉인되어 있어 읽혀도 세션을 만들 수 없다(H2).
- **폴링 감소**(Functions·Render 송신·Neon 모두에 좋다): `Data.tsx`의 작업 중 폴링을 3초 → **5초**로 바꾸고, 폴링에서는 `/datasets`만 부른다(작업 중에 연결 목록은 바뀌지 않는다). 탭 하나가 시간당 720요청이다. `Status.tsx`는 120초(§3).
- 관측: 사용자 결정 항목 6에 따라 **운영에서 추적·로그 OTLP exporter를 끈다.** 처음에는 지표 push도 끈다(`UDCP_OTLP_URL` 비움).
  - 지금 `metrics.worker`는 300초마다 `freetier.usage()`로 DB를 읽어 Neon을 5분 유휴에 닿지 못하게 한다.
  - 다시 켤 때는 push가 DB를 직접 읽지 않고 sweep이 남긴 값만 보내게 고친다.
  - 대신하는 것: UptimeRobot(가용성), §5의 일일 사용량 작업(무료 한도), Render·Neon 콘솔.

## 8. 메일 (결정 8)
- Render 무료는 25·465·587 포트로 나가는 트래픽을 막는다. 그래서 Brevo SMTP는 쓸 수 없다. **Brevo HTTPS API**(`POST https://api.brevo.com/v3/smtp/email`, 헤더 `api-key`)로 바꾼다.
  - `mail._deliver`에 분기를 둔다. `BREVO_API_KEY`가 있으면 httpx로 보내고, 없으면 지금 SMTP(로컬 Mailpit)로 보낸다.
  - httpx라 `freetier`가 송신을 자동으로 센다(SMTP는 세지 못했다).
  - 초대 메일은 지금처럼 동기로 보낸다. Brevo 하루 300통 한도와 1인 몫은 그대로다.
- Brevo 허용 IP: Render Singapore의 출구 대역(서비스 화면 Connect → Outbound)을 넣는다. 이 대역은 같은 리전의 모든 Render 고객이 같이 쓴다. 그래서 IP 검사는 약한 보조 장치이고, 실제 통제는 API 키를 비밀로 지키는 것이다. 예전에 넣은 개인 IP(218.156.217.173)는 로컬에서 보낼 일이 없으면 지운다.

## 9. 도메인과 OAuth (결정 9)
- 콘솔: Pages 프로젝트 이름 `ax-cdp-product` → `https://ax-cdp-product.pages.dev`. 이름이 이미 쓰이고 있으면 Cloudflare가 접미사를 붙인다. 그때는 그 주소가 기준이다.
- API 원본: Render 서비스 이름 `ax-cdp-product` → `https://ax-cdp-product.onrender.com`. 접미사가 붙을 수 있다. Function의 `RENDER_ORIGIN`과 UptimeRobot만 이 주소를 쓴다.
- `CONSOLE_URL=https://ax-cdp-product.pages.dev`. https라 `SECURE=True`이고 `__Host-` 쿠키가 유지된다. `pages.dev`는 공개 접미사 목록에 있어 쿠키가 이 호스트에만 묶인다.
- Google OAuth 승인된 리디렉션 URI: **`https://ax-cdp-product.pages.dev/api/v1/auth/callback`**. 서버 쪽 흐름이라 JavaScript 출처는 필요 없다.
  - 앱 게시(테스트 사용자 100명 제한 해제)에는 승인된 도메인 확인이 필요할 수 있다. pages.dev 하위 도메인을 확인할 수 있는지는 확인 필요다. 안 되면 무료 베타 동안 "테스트" 상태로 운영하거나, 나중에 자체 도메인을 Pages에 연결한다.
- 국외 이전: 서버·DB·캐시는 **싱가포르**(Render, Neon/AWS)에, 객체·백업은 Cloudflare R2에, 정적 전송은 Cloudflare 전역에 놓인다. GitHub(미국)는 백업 작업을 실행하지만 평문을 보관하지 않는다(봉인된 덤프가 지나갈 뿐). `Legal.tsx`와 deploy.md §9의 위탁·국외 이전 표를 Render Inc.(미국 법인, 싱가포르 리전), Neon(미국 법인, AWS 싱가포르), Cloudflare(미국 등), Brevo(프랑스), GitHub(미국)로 바꾼다.

## 10. 이전 단계 (결정 10)
| 단계 | 내용 | 바뀌는 파일 | 진입 조건 |
|---|---|---|---|
| P0 측정 | 로컬에서 운영 이미지 1개를 `--memory 512m --cpus 0.1`, `UDCP_INPROCESS_WORKER=1`로 띄워 쉴 때, 수집 10MiB, XLSX 1.5만 행 동시 정점과 기동 시간을 잰다. Neon(기존 무료 프로젝트, 테스트 DB): `CREATE ROLE … BYPASSRLS`, 풀러로 `set_config(...,true)`·롤 기본값 적용, 유휴 연결이 정지를 막는지, 0025 수정 뒤 빈 DB `alembic upgrade head` | 측정 기록만(progress.md) | 없음 |
| P1 코드 | 아래 작업 A~F(병렬) | 아래 표 | P0 결과로 값 확정 |
| P2 계정 설정 | 사용자 작업(아래 목록). 롤·마이그레이션은 운영자 PC에서 Neon 직접 연결로 | — | 사용자 승인 |
| P3 개시 | Render 수동 배포, Pages 배포, Google 실로그인(그때까지 SKIPPED), 백업 작업 1회 + 새 Neon 프로젝트로 복원 리허설, `make verify` 운영판 | progress.md | 사용자 승인 |

**작업(병렬 에이전트, 파일 소유)**
| 묶음 | 소유 파일 | 내용 |
|---|---|---|
| A 런타임·메모리 | `udcp/worker.py`, `udcp/datasets.py`, `udcp/db.py`, `udcp/provisioning.py`, `tests/test_worker.py`(새로 또는 기존) | `start_inprocess(stop)`, `wake` 이벤트 + commit 리스너, 다음 할 일까지 대기, `UDCP_SWEEP_EVERY`, `UDCP_MAX_RAW_MB`(기본 20, 운영 10), `UDCP_JSONL_CACHE_MB`, 수집과 XLSX가 같이 쓰는 세마포어, 앱 엔진 `NullPool` 선택(`UDCP_DB_NULLPOOL=1`), system 풀 1+1. API 라우터가 `system_engine`을 import하지 않는다는 테스트 |
| B 진입·비밀 | `udcp/main.py`, `udcp/vault.py`, `tests/test_vault.py`, `tests/test_api.py`(livez·원본 잠금) | lifespan에서 `UDCP_INPROCESS_WORKER=1`이면 `worker.start_inprocess` 호출·종료 대기. `/api/v1/livez`. 원본 잠금 미들웨어(상수시간 비교, `X-Client-IP` → scope client, 운영에서 비밀이 없으면 시작 거부). `/status` 캐시 60초. `read_secret_file`의 `UDCP_SECRET_SOURCE=render` 분기와 음성 테스트. security-reviewer 검토 |
| C 메일 | `udcp/mail.py`, `udcp/config.py`, `tests/test_members.py`(초대 메일 부분) | Brevo HTTPS API 분기(`BREVO_API_KEY`), 타임아웃 10초, 실패는 기존 오류 처리 |
| D 무료 한도·지표 | `udcp/freetier.py`, `udcp/metrics.py`, `tests/test_freetier.py` | §7 기본값, egress 월 경계 UTC, 지표 push가 DB를 직접 읽지 않게(sweep 캐시 값), `UDCP_OTLP_URL`이 비면 추적·로그 exporter 없음 확인 |
| E 콘솔·Pages | `apps/control-center/functions/api/[[path]].ts`, `apps/control-center/public/_routes.json`, `public/_headers`, `src/pages/Data.tsx`, `src/pages/site/Status.tsx`, `src/pages/site/Legal.tsx` | §1 프록시, 헤더 이전, 폴링 5초·`/datasets`만, 상태 120초, 국외 이전 표. typescript-reviewer 검토 |
| F 인프라·운영 | `apps/api-server/Dockerfile`, `render.yaml`(새로, Blueprint: 무료 웹 + 무료 KV), `scripts/backup.py`, `scripts/test_backup_objects.py`, `.github/workflows/backup.yml`(새로), `.github/CODEOWNERS`, `infrastructure/postgres/init/roles.psql`, `database/migrations/versions/0025…`(빈 DB 수정), `database/migrations/versions/00xx_system_policies.py`(P0에서 BYPASSRLS가 막힐 때만), `docs/operations/deploy.md`, `.env.example`, `AGENTS.md`(예외 한 줄, 승인 뒤) | Dockerfile: GID 1000 그룹, `CMD`가 `$PORT`를 쓰고 `--proxy-headers` 없음, `MALLOC_ARENA_MAX=2`. backup.py: `PG_DUMP_DSN`이면 compose 대신 로컬 `pg_dump`, 공개키 봉인과 비밀키 복원, `udcp_backup` 롤. roles.psql: `udcp_backup`, Neon에서 돌리는 방법 주석. 비활성 표시(아래). database-reviewer 검토(roles·0025·정책) |

- A와 B는 lifespan 한 줄에서만 만난다. B가 `worker.start_inprocess`를 부르고, A가 그 함수를 제공한다.
- **백업 롤의 남은 위험(2026-12-29 DB 검토 M2)**: `udcp_backup`은 `free_set_level` 대신 `free_set_backup_level`(백업 수준만 설정, 마이그레이션 0036)을 쓴다. `free_charge` 실행 권한은 남는다. 사용량을 늘리기만 하므로 한도 우회는 못 하지만, 백업 DSN이 새면 무료 한도를 일부러 채워 서비스를 멈추게 할 수는 있다(가용성 위험). DSN은 GitHub Environment `backup`(main 전용)에만 둔다.
- **쓰지 않게 되는 것(2026-12-29 사용자 결정으로 삭제함, git 이력에만 남는다)**: `infrastructure/docker/compose.prod.yaml`, `infrastructure/gcp/`(vm, secrets, billing-killswitch), `infrastructure/caddy/Caddyfile`, `web.Dockerfile`, `infrastructure/docker/postgres.Dockerfile`과 WAL-G `walg-pitr-check`(Neon PITR로 대체), `infrastructure/monitoring/otel-agent.yaml`, `compose.staging.yaml`, deploy.md의 GCP 절, `backup.py`의 WAL-G·`restore-latest`·worker 안 KEK 검사 경로, `freetier`의 NIC 경로(`nic_tick`, `UDCP_NIC_TX_FILE`). `vault`의 KEK 기본 경로는 `/etc/secrets/udcp_kek`로 바꿨고, 운영(`APP_ENV=production`)은 호스트와 관계없이 `UDCP_ORIGIN_SECRET`이 없으면 시작을 거부한다.
- 로컬 개발은 그대로 docker compose(postgres, valkey, s3, mailpit)를 쓴다. `make test`·`make e2e`·`make verify`는 단계마다 전부 PASS를 유지한다.

## 11. 위험
- 원본 잠금·본문 한도가 거절한 응답(onrender.com 직접 요청 등)은 `EgressMeter` 바깥이라 송신량에 잡히지 않는다(응답당 약 300B). 앱에서 완전히 막을 수 없으므로 Render 대시보드의 대역폭으로 감시한다(2026-12-29 보안 검토 L1).
- **R2 과금**: Cloudflare 계정에 결제 수단이 있으면, 앱 차단을 우회하는 R2 사용(콘솔에서 직접 업로드, 토큰 유출)이 청구된다. 토큰은 버킷 단위로 나누고 Cloudflare 사용량 알림을 켠다.
- **장애로 바뀐 한도**: Render 시간·송신, Neon CU-시간·송신, Functions 10만이 소진되면 **다음 달(또는 UTC 자정)까지 서비스가 멈춘다**. Neon 컴퓨트와 Render 송신은 앱이 정확히 세지 못한다(추정과 여유분, 주간 점검).
- 0.1 CPU: 기동 약 100초(외삽), 무거운 화면의 p95가 초 단위, 긴 CSV는 분 단위. Functions CPU 10ms가 긴 스트림에서 충분한지 확인이 필요하다.
- 512MB 단일 프로세스: 수집·내보내기 정점이 겹치거나 단편화가 쌓이면 OOM 재시작 → 진행 중인 작업이 재시도된다.
- Render KV 영속성 없음: 재시작 = 전원 로그아웃.
- AGENTS.md 예외: API 프로세스가 `udcp_system` 자격 증명을 갖는다(§2).
- Neon이 인터넷에 열려 있다(IP Allow 없음). 비밀번호만이 방어다.
- 백업 RPO 24시간(6시간 안은 PITR). GitHub Actions 스케줄의 지연과 60일 자동 꺼짐.
- Render·Neon·Cloudflare·GitHub 계정 하나가 탈취되거나 정지되면 그 부분이 전부 멈춘다. 원본과 백업이 같은 Cloudflare 계정에 있다.
- Render 무료는 "언제든 재시작할 수 있다". 무료 조건과 한도는 바뀐다. Render Hobby 송신은 이미 5GB로 적혀 있다. 가입할 때 §0 표를 다시 확인한다.
- Google OAuth 앱 게시를 pages.dev로 못 하면 테스트 사용자 100명 제한이 걸린다.
- 이 채팅에 노출된 키: 재발급하기 전에는 운영 불가.

## 12. 결정 필요
- D1. 이 ADR 채택, AGENTS.md의 `udcp_system` 운영 예외(§2) 승인.
- D2. 리전 Singapore(권고). 기존 Neon 프로젝트가 다른 리전이면 새 프로젝트.
- D3. 운영 추적·로그 exporter 끔(권고, §7). 지표 push는 처음에 끔.
- D4. Cloudflare 결제 수단 유무 확인. 있으면 Cloudflare 사용량 알림을 켜고, 결제 수단을 지울 수 있는지 본다(R2가 꺼질 수 있으니 확인 필요).
- D5. 백업 RPO 24시간 수용.
