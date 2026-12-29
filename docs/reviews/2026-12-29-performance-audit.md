# 성능 감사 (2026-12-29)

대상: `apps/control-center`, `apps/api-server`. 운영 목표: Render 무료 512MB(API+worker 한 프로세스), Neon 무료 Postgres, Cloudflare Pages.
읽기 전용 감사다. 코드는 고치지 않았다. 감사 중에 다른 작업이 코드를 편집하고 있었으므로 줄 번호는 어긋날 수 있다.

표기: **[실측]** 이번에 잰 값. **[P0]** ADR-0015 "P0 측정 결과"의 값. **[정적]** 코드를 읽고 센 값. **[추정]** 계산·추론. **확인 필요** 외부 서비스의 한도·동작(이번에 확인하지 않음).

## 0. 선행 확인 (성능 항목보다 먼저 결정할 것)

- "API+worker 한 프로세스"를 구현한 코드는 아직 없고 ADR-0016 파일도 없다(문서 목차에만 있음). 아래 메모리 수치는 두 역할을 합친 **추정**이다.
- 한 프로세스로 합치면 AGENTS.md의 "`udcp_system`은 API 프로세스에 두지 않는다"와 `pyproject.toml`의 import-linter 계약(`udcp.main` → `udcp.provisioning` 금지)에 어긋난다. BYPASSRLS 자격 증명이 인터넷에 노출된 프로세스에 올라간다. 사용자 결정과 ADR, 보안 검토가 필요하다.
- 컨테이너 하나에 프로세스 둘을 띄우면 규칙은 지키지만 import만으로 약 190MiB가 두 번 든다[실측]. 1번 지연 import가 선행 조건이 된다.

## 1. 측정값

### 1.1 콘솔 빌드 [실측] (`npm run build`, vite 8.4.4, 113 모듈)

| 청크 | raw | gzip -9 | 언제 받나 | 주요 내용(sourcemap 분해, raw) |
|---|---:|---:|---|---|
| `three.module` | 543.8 kB | 132.3 kB | 홈에서 동적 import | three 375 KB. 500 kB 경고의 원인 |
| `Console` | 427.0 kB | 128.7 kB | `/app` | @xyflow react 78 + system 43 + d3 약 45 KB, AddDialog 18, Pipelines 18, Assistant 12 |
| `index` | 265.5 kB | 88.7 kB | 모든 화면 | react-dom 202, `lib/brands.ts` 24 |
| `Landing` | 137.2 kB | 43.5 kB | 공개 사이트 | cobe 16, Shell 13, Home 12, Faq 12, Docs 12, visuals 9, Legal 8 KB |
| `tabs` | 6.4 kB | 3.0 kB | 공용 | |
| `index.css` | 121.1 kB | 28.4 kB | 모든 화면 | Pretendard `@font-face` 92개가 gzip 약 13.7 kB(절반) |
| `Console.css` | 15.4 kB | 2.6 kB | `/app` | React Flow CSS |

- woff2 92개, 합계 3.1MB, `dist` 전체 4.7MB. 글꼴은 unicode-range로 필요한 조각만 받는다. 한글 화면 하나가 받는 양은 0.5~1MB로 추정한다(브라우저 실측 안 함).
- first load(gzip, 글꼴 제외): 콘솔 약 253 kB, 홈(데스크톱) 약 296 kB.

### 1.2 API import [실측] (개발 PC, Python 3.13.18, 부하 평균 7~10이라 시간은 부풀려져 있을 수 있음)

| 항목 | RSS 증가 | 시간 |
|---|---:|---:|
| `import udcp.main` 전체 | 총 190~197 MiB | 8.6~10.2 s |
| `anthropic` | +50 MiB | 5.3~7.4 s |
| fastapi | +29 MiB | 0.7 s |
| `udcp.tracing`(OTel SDK·exporter) | +14 MiB | 0.7~1.0 s |
| `oracledb` | +15 MiB | 0.1 s |
| sqlalchemy / psycopg | +13 / +9 MiB | 0.3 / 0.2 s |
| `paramiko` | +8 MiB | 0.35 s |
| redis | +8 MiB | 1.1 s |

(`udcp.worker`를 더 import해도 +0.1 MiB.)

### 1.3 요청 하나의 왕복 [정적] (세션 쿠키로 `GET /datasets`, 3초 폴링)

| 단계 | 위치 | 왕복 |
|---|---|---:|
| Valkey `PING`, `GET`, `HEXISTS` | `session.py:136`, `_load` | 3 |
| Postgres `memberships_of`: pre_ping, BEGIN, SELECT, COMMIT | `auth.py:73`, `db.py:11` | 4 |
| Postgres `tenant_session`: pre_ping, BEGIN, set_config, 질의, COMMIT | `db.py:15` | 5 |
| 합계 | | **12** |
| 추가: 무료 한도 guard on | `freetier.py` `fresh_level`, `record` | 5초마다 각 4 |
| 추가: 폴링이 아닌 요청, 분당 1회 세션 연장 | `session._write` | Valkey 3 |

`/data` 폴링 한 번은 요청 2개이므로 약 24왕복이다. 같은 리전(1~3ms)이면 문제없고, 리전이 다르면(150ms 이상) 요청당 1.5초를 넘는다[추정].

## 2. 순위 (상위 10)

| 순위 | 항목 | 영향 | 노력 | 위험 | 묶음 |
|---:|---|---|---|---|---|
| 1 | worker 폴링 때문에 Neon이 잠들지 못함 | 월 중순에 DB 정지 가능 | 0.5~1일 | 중 | A |
| 2 | 512MB에서 XLSX·수집·LRU가 겹치면 OOM | 서비스 재시작 | 0.5~1일 | 낮음~중 | A, B |
| 3 | 공개 사이트가 `/auth/session` 응답까지 스플래시 | cold start 때 1분 이상 빈 화면 | 1시간 | 낮음 | E |
| 4 | `anthropic` 등 무거운 eager import | 기동 시간, 약 50~85 MiB | 0.5일 | 낮음 | D |
| 5 | rows·export가 페이지마다 전체를 쪼개고 여러 번 파싱 | CPU·순간 메모리 | 2~3시간 | 낮음 | B |
| 6 | 16MB 넘는 버전은 캐시 안 됨 | 페이지마다 R2 다운로드+gunzip | 0.5일 | 중 | B |
| 7 | 콘솔 청크 분할, brands를 index에서 제거 | 첫 로드 약 75 kB gzip 감소[추정] | 0.5일 | 낮음 | E |
| 8 | DB 연결 설정, 요청당 왕복, 리전 | 지연 | 0.5일 | 중 | C |
| 9 | 모바일에서도 three를 받고, 홈이 GPU를 계속 씀 | 모바일 132 kB gzip, 배터리 | 1시간 | 낮음 | G |
| 10 | 활동 기록 화면이 매번 전체 해시 체인 검증, 채팅이 키 입력마다 전체 마크다운 재파싱 | 데이터가 쌓일수록 느려짐 | 1~2시간 | 낮음 | B/F |

## 3. 발견 사항 (파일 소유 묶음별, 병렬 구현용)

묶음끼리 파일이 겹치지 않는다. 예외: 6번(B)과 2번(B)은 같은 파일이므로 한 사람이 맡는다.

### 묶음 A: `udcp/worker.py`, `udcp/main.py`, 배포 환경 값

#### A1 (순위 1). 유휴 폴링이 Neon 무료 컴퓨트를 계속 깨운다
- 위치: `udcp/worker.py:34`(`IDLE=1.0`, `SWEEP_EVERY=30`), `:391`(`stopping.wait(IDLE)`), `:358`(`sweep`, 주기마다 트랜잭션 약 15개), `udcp/main.py:152`(`/health`의 `select 1`), `:176`(`/status`의 DB 확인).
- 영향[추정]: 빈 큐에도 초당 1회 claim이 나가 Neon의 autosuspend(5분, 확인 필요)가 걸리지 않는다. 0.25 CU × 730시간 = 182 CU-시간. 무료 한도가 월 100 CU-시간이면(확인 필요) 16~17일째에 멈춘다. Render 무료는 15분 무접속이면 잠들며(확인 필요), 그러면 예약 수집도 함께 멈춘다. 깨워 두려고 핑을 걸면 위 계산이 그대로 적용된다.
- 수정:
  1. 한 프로세스라면 API가 job을 넣은 뒤 `threading.Event`를 set하고 worker는 `event.wait(timeout)`으로 기다린다. 다음 RETRYING·예약 시각도 timeout에 반영한다.
  2. 유휴 때 sweep 간격을 늘린다. 직전 요청이 있었을 때만 30초, 아니면 1시간. 깨울 때마다 최소 5분이 과금되므로 1시간 간격이면 하루 약 0.5 CU-시간(월 약 15)[추정].
  3. `ALIVE` TTL(`worker.py:354`, `3 * SWEEP_EVERY`)을 같이 늘린다. 안 그러면 상태 페이지가 worker DOWN으로 나온다.
  4. Render 헬스 체크는 DB를 읽지 않는 경로를 쓴다. guard가 켜져 있으면 `/api/v1/health` 접두사(ESSENTIAL) 아래에 새 liveness 경로를 둔다. 다른 경로는 `fresh_level`이 DB를 읽는다.
  5. `metrics.py`의 300초 push에 든 `freetier.usage()`(DB 질의)도 유휴 때 건너뛴다.
- 노력: 0.5~1일. 위험: 중(예약 실행, lease 회수, 메일 relay가 늦어질 수 있음. 테스트 필요). 두 프로세스로 가면 1번 대신 유휴 backoff를 쓰고, 첫 수집이 늦어지는 것을 감수해야 한다.

#### A2 (순위 2, 환경 값). 512MB 예산
- [P0] api 유휴 165~213, XLSX 6만 행에서 최대 490. worker 유휴 100~214, 19.4MiB 수집에서 315.
- 합친 프로세스[추정]: 기본 약 200 + JSONL LRU 64 + 수집(15~20MiB 원본) 110~210 + XLSX 5만 행 약 +250. 겹치면 512를 넘는다. Python은 힙을 OS에 거의 돌려주지 않는다[P0].
- 수정(코드 변경 없이): `UDCP_XLSX_MAX_ROWS=10000`, `UDCP_WORKER_SLOTS=1`, `UDCP_AI_STREAMS=4`(`assistant.py:1076`, 스트림마다 스레드 2개), `MALLOC_ARENA_MAX=2`, 웹 프로세스 1개.
- 코드: `datasets.py:353` `CACHE_BYTES`를 환경 값으로 두고 16MB, `datasets.py:41` `MAX_RAW`를 10MB로 낮추는 안은 제품 상한 변경이므로 결정이 필요하다. B2와 함께 적용.
- 배포 후 큰 수집과 XLSX를 동시에 실행해 RSS를 잰다.
- 노력: 1시간(환경 값). 위험: 낮음(XLSX 상한이 줄어듦. 화면은 이미 CSV 대안을 안내).

### 묶음 B: `udcp/datasets.py`, `udcp/xlsx.py`, `udcp/audit.py`

#### B1 (순위 5). 페이지·내보내기의 반복 파싱
- 위치: `datasets.py:394`(`_jsonl(...).splitlines()[offset:]`: 20행을 주려고 전체를 줄 목록으로 만듦), `:390`(`where`는 일치하는 모든 행을 dict로 보관), `:591`~`:594`(CSV가 열 이름을 모으려고 전체를 한 번 파싱하고 다시 파싱), `:806`(`_merge`).
- 영향: 6만 행이면 요청마다 수십 MB의 임시 할당[추정]. [P0] `/rows` 첫 페이지 p95가 0.1 vCPU에서 1.2초.
- 수정: `itertools.islice(io.BytesIO(data), offset, None)`로 줄을 흘려 읽는다. `where`는 세면서 해당 페이지만 보관한다. CSV 열은 `v.fields`의 이름을 쓰고, 200개(`profile.MAX_FIELDS`)에 닿을 때만 지금처럼 훑는다.
- 노력: 2~3시간. 위험: 낮음(`v.fields`의 열 순서가 기존 first-seen 순서와 같은지 테스트).

#### B2 (순위 2, 코드). XLSX를 흘려 쓰기
- 위치: `datasets.py:588`(전 행 dict), `xlsx.py:42`(행 문자열 목록 → 시트 문자열 → UTF-8 bytes → zip. 같은 데이터가 4벌).
- 수정: `z.open("xl/worksheets/sheet1.xml", "w")`에 행 단위로 쓰고, `export`는 생성기를 넘긴다. 열 이름은 B1 방식.
- 효과[추정]: XLSX의 추가 메모리가 수백 MB에서 JSONL 크기 + 압축 결과 정도로 줄어든다.
- 노력: 2시간. 위험: 낮음(`xlsx.build` 호출자는 `table_file`뿐인지 확인하고 파이프라인 내보내기도 시험).

#### B3 (순위 6). 큰 버전은 매번 R2에서 다시 받음
- 위치: `datasets.py:367`(`len(data) <= CACHE_BYTES // 4`, 즉 16MB 초과는 캐시 안 함). `CACHE_BYTES`를 16MB로 낮추면(A2) 상한이 4MB가 된다.
- 영향: 그런 버전은 페이지 한 장마다 GET + gunzip. R2 Class B 소모와 0.1 CPU에서의 지연[추정].
- 수정: 풀지 않은 결과를 `/tmp`에 `sha256(key)` 이름으로 캐시한다(키는 write-once라 무효화 없음, 총량 LRU). Render 무료의 디스크는 임시라 캐시로만 쓴다(tmpfs인지 확인 필요. tmpfs면 메모리를 쓰므로 효과 없음). 테넌트 접근 검사는 `_version`에 그대로 둔다.
- 노력: 0.5일. 위험: 중(삭제한 데이터셋의 파일이 디스크에 남음. `_drop_objects`에서 같이 지운다).

#### B4 (순위 10). 활동 기록의 전체 체인 검증
- 위치: `audit.py:32`(`verify: bool = True`), `:38`(`audit.first_broken_seq()`는 보관 중인 모든 이벤트를 다시 해시, 보관 730일). 호출: `pages/Audit.tsx:12`(기본값 true). Overview는 `verify=false`를 이미 쓴다.
- 수정: 화면은 `verify=false`로 목록을 먼저 띄우고 검증은 버튼 또는 후속 요청으로 한다.
- 노력: 1시간. 위험: 낮음(검증 배지가 늦게 뜸).

### 묶음 C: `udcp/db.py`, `udcp/provisioning.py`, `udcp/session.py`

#### C1 (순위 8). 풀, 왕복, 리전
- `db.py:11`: `pool_size=10, max_overflow=10` 고정. 한 프로세스면 `system_engine`(`provisioning.py:17`, 5+10)까지 최대 35개다. Neon 0.25 CU의 직접 연결 한도(약 100, 확인 필요) 안이지만 0.1 CPU에는 과하다. 환경 값으로 바꾸고 3+5, 2+3 정도를 쓴다. `pool_recycle=240`을 더한다.
- `pool_pre_ping`은 유지한다. Neon이 suspend하면 연결이 끊기므로 빼면 첫 요청이 실패한다.
- Neon pooler(`-pooler`) 주소를 쓰면 psycopg의 자동 prepared statement가 transaction pooling에서 동작하는지 확인한다(확인 필요). 문제가 있으면 `prepare_threshold=None`.
- `session.py:139`: 요청마다 `c.ping()`. 뺀다. `main.py`의 `redis.RedisError` 처리기가 이미 `AUTH.PROVIDER_UNAVAILABLE`로 fail closed한다. 왕복 1회 감소. 노력 30분, 위험 낮음(`_kv` 실패 테스트 확인).
- Render, Neon, Valkey를 같은 리전에 둔다(Singapore 가능 여부 확인 필요). 코드보다 효과가 크다.
- Valkey 제공처가 명령 수 과금(예: Upstash 무료, 한도 확인 필요)이면 폴링 1회당 3명령, worker의 `ALIVE` 30초마다 1명령을 예산에 넣는다.

#### C2. 인덱스
- 자주 쓰는 질의(claim, 데이터셋 최신 버전·최근 job, outbox, 예약 동기화, 보존 삭제, 토큰 조회, 감사 seq)는 인덱스가 있다. **추가할 만한 누락 인덱스는 찾지 못했다.** `dataset_versions`의 테넌트 용량 합계는 전체 스캔이지만 행 수 상한(워크스페이스당 300)이 작아 지금은 무시한다. `EXPLAIN`으로 확인하지는 않았다.
- N+1: 목록 API(`/datasets`, `/connections`, `/members`)에는 없다. `LATERAL` 두 개는 인덱스를 탄다. `tenants.leave_all`과 worker `_each`의 행별 트랜잭션은 드문 경로라 둔다.

### 묶음 D: `udcp/assistant.py`, `udcp/tracing.py`, `udcp/dbprobe.py`, `udcp/sshtunnel.py`, `udcp/oracleprobe.py`, `udcp/connections.py`

#### D1 (순위 4). 지연 import
- [P0] 0.5 vCPU에서 API 기동 18~23초. 0.1 CPU면 선형으로 90초 이상[추정]. Render cold start에 그대로 더해진다.
- `assistant.py:26` `import anthropic`: `_anthropic`(:537), `_anthropic_errors`(:708) 안으로 옮기고 타입 힌트는 `TYPE_CHECKING`. 약 50 MiB, 약 5초 감소[실측].
- `oracleprobe.py:11`(15 MiB), `dbprobe.py:17`·`sshtunnel.py:20` paramiko(8 MiB): 사용하는 함수 안에서 import.
- `tracing.py:15`~: exporter·SDK·instrumentation은 `UDCP_OTLP_URL`이 있을 때만 `setup` 안에서 import한다. `RedactingExporter`의 기반 클래스 때문에 클래스 정의도 함께 옮긴다. 약 14 MiB, 약 1초.
- 합계 효과 약 80 MiB[추정: 항목 합, 공유 의존성만큼 줄 수 있음].
- 노력: 0.5일. 위험: 낮음(첫 사용 요청이 그만큼 느려짐. 테스트의 monkeypatch 대상 확인).

#### D2. `/connection-presets` 반복 전송
- [실측] 66개, 36 kB(gzip 7 kB). API는 압축하지 않고, Data·Sources·Pipelines가 열 때마다 받는다(Pipelines는 탭 복귀 때도). 콘솔에서 모듈 수준 Promise 캐시(`lib/api.ts`)를 두거나 ETag를 쓴다. 노력 30분, 위험 낮음. 앞단 프록시의 압축 여부는 확인 필요.

### 묶음 E: `src/App.tsx`, `src/pages/Console.tsx`, `src/lib/icons.tsx`, `public/`

#### E1 (순위 3). 공개 사이트가 세션 확인에 막힘
- 위치: `App.tsx:41`, `:53`(`user === undefined`면 `/`도 스플래시만 반환), `lib/auth.ts:8`.
- 영향: 정적 파일은 Pages에서 즉시 오는데, API가 잠들어 있으면 홈이 cold start(1분 이상[추정]) 동안 스플래시다.
- 수정: `!inApp`이면 `signedIn=false`로 바로 렌더링하고 응답이 오면 갱신한다. `/app`은 `currentUser()`와 동시에 `import('./pages/Console')`를 시작한다(지금은 세션 → 청크 → `/me` → 화면 데이터의 직렬 4단계). `/app`의 긴 대기에는 "서버를 깨우는 중" 문구를 둔다.
- 노력: 1시간. 위험: 낮음(로그인한 사용자의 CTA 문구가 잠깐 바뀜).

#### E2 (순위 7). 청크 분할
- `pages/Console.tsx:9`, `:17`: Assistant와 Pipelines를 `lazy()`로. `KEEP` 화면은 처음 방문 때만 마운트하므로 구조와 맞는다. `App.tsx`의 `page()`(청크 누락 시 재로드)를 재사용하고 `Suspense`를 둔다. React Flow·d3·CSS가 빠진다. Console에서 약 210 kB raw, 약 65 kB gzip 감소[추정].
- `lib/icons.tsx:1`, `:78`: `BrandMark`를 별도 파일로 옮겨 `brands.ts`(24 KB)를 index에서 뺀다. 약 10 kB gzip[추정].
- 선택: `pages/Landing.tsx`의 Docs·Faq·Legal lazy(약 27 KB raw). 효과가 작아 뒤로.
- three 청크 경고는 G1 뒤에도 남는다. 의도한 지연 청크이므로 그대로 둔다. `chunkSizeWarningLimit`를 올리면 다른 청크의 증가까지 가린다.
- 노력: 0.5일. 위험: 낮음(e2e로 화면 전환 확인).

#### E3. Cloudflare Pages 캐시 헤더
- `public/_headers`가 없다. 지금의 `immutable` 설정은 `infrastructure/caddy/Caddyfile`에만 있어 Pages에는 적용되지 않는다. `/assets/*`에 `Cache-Control: public, max-age=31536000, immutable`을 넣는다(글꼴 조각 재검증 왕복 제거). 노력 10분, 위험 낮음.
- 참고: 콘솔은 상대 경로 `/api/v1`을 쓰므로 Pages에서는 API 프록시(Functions)가 필요하다. CSP `connect-src 'self'`와도 연결된다. ADR-0016에서 확인할 것.

### 묶음 F: `src/pages/Assistant.tsx`, `src/lib/rich.tsx`, `src/pages/Data.tsx`

#### F1 (순위 10). 채팅 재렌더
- 위치: `Assistant.tsx:25`(입력 `text` 상태가 페이지 전체에 있음), `:184`(`RichText`), `rich.tsx:79`(memo 없음, 렌더마다 `parseBlocks`와 이모지 정규식). `:44`는 delta마다 smooth `scrollIntoView`.
- 영향: 키 입력과 스트리밍 delta마다 모든 과거 답을 다시 파싱한다. 대화가 길수록 입력이 끊긴다[정적, 브라우저 프로파일 안 함].
- 수정: `export const RichText = memo(...)` 한 줄. 필요하면 스트리밍 중 스크롤을 `auto`로.
- 노력: 15분. 위험: 낮음.

#### F2. 폴링 겹침
- `Data.tsx:31`: `setInterval` 3초는 응답이 3초를 넘어도 다음 요청을 보낸다(cold start·0.1 CPU). `setTimeout` 연쇄로 바꾸고 job이 오래 QUEUED면 간격을 늘린다. 노력 30분, 위험 낮음.
- 다른 폴링(`RunStatus` 2초·최대 45회, `Status` 30초)은 문제없다. 단 `Status`는 열어 두면 DB와 저장소를 계속 깨운다(A1).

### 묶음 G: `src/components/DataNetwork.tsx`, `src/pages/WorldMap.tsx`, `src/pages/site/Home.tsx`

#### G1 (순위 9)
- `DataNetwork.tsx:15`, `:23`, `Home.tsx:20`: `hidden md:block`은 CSS라 모바일에서도 컴포넌트가 마운트되어 three를 받고 WebGL 컨텍스트를 만든다. `matchMedia('(min-width: 768px)')`와 `navigator.connection?.saveData`를 검사하고 `import('three')`는 idle 때 시작한다. 모바일 132 kB gzip 절약.
- `WorldMap.tsx:57`, `:63`: `mapSamples 36000`, DPR 2, 프레임마다 arcs·markers 배열을 새로 만든다. 데스크톱 홈은 WebGL 루프 두 개가 동시에 돈다. 모바일은 30fps, DPR 1.5, `mapSamples` 16000 정도로 낮춘다. GPU 부하는 재지 않았다.
- three를 canvas 2D로 바꾸면 의존성까지 없앨 수 있지만 3D 연출은 요청 사항이므로 유지를 전제로 했다.
- 노력: 1시간. 위험: 낮음.

## 4. 문제없다고 본 것
- React Flow: `nodeTypes`·옵션 상수화, `StepNode`·`Preview` memo, 핸들러 안정화가 되어 있다.
- 데이터셋 상세: 표는 20행씩, 차트(500행)는 `useMemo`.
- 백그라운드 탭은 폴링하지 않는다. `/status`는 15초 서버 캐시.
- CSV는 1,000행 묶음 스트리밍(P0 이후 반영됨. CSV 64초는 다시 재지 않았다).

## 5. 확인하지 않은 것
- 브라우저 성능(Lighthouse, React Profiler), 실제 Render·Neon·Pages, 부하 시험, DB `EXPLAIN`, 실제 왕복 지연. 서버는 띄우지 않았다.
- Render, Neon, Valkey 제공처의 한도 수치(모두 확인 필요).
