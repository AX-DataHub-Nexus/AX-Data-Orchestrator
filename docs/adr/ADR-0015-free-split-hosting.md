# ADR-0015 무료 분산 호스팅: e2-micro + 관리형 무료 서비스, Keycloak·OpenBao 제거 — 상태: **제안 (2026-12-28)**

> 2026-12-29: ADR-0016이 이 ADR의 호스팅 부분을 대체했다(superseded by ADR-0016). GCP 파일(`infrastructure/gcp/`, `compose.prod.yaml`, Caddy, WAL-G)은 삭제했다. 아래는 기록으로 남긴다.

사용자 결정(2026-12-28): 운영을 기한 없이 $0로 돌린다. 컴퓨트는 Google Cloud e2-micro(Always Free, us-west1·us-central1·us-east1만), DB는 Neon 무료, 캐시는 Upstash 무료, 객체는 Cloudflare R2(10GB 무료), 콘솔은 정적 호스팅. Keycloak(0.5~1GB)과 OpenBao는 올릴 수 없으므로 대체한다.
대체·개정: ADR-0012 §3(배포)·§5(알림)·§6(운영 KMS), ADR-0010의 Keycloak 부분(로그인 중개·계정 콘솔·step-up 수단), deploy.md §0~§7. ADR-0007의 롤 모델과 RLS는 그대로 지킨다.
배포, 외부 계정 생성, 운영 DB 작업은 이 ADR과 별개로 실행 전에 사용자 승인이 필요하다(AGENTS.md 규칙 3).
"확인 필요"는 가입 시점에 공식 가격·한도 페이지에서 다시 확인할 값이다. 무료 한도는 자주 바뀐다.

## 0. 비관적 전제 (전체 설계를 지배하는 사실)
- **e2-micro**: 메모리 1GB, vCPU 2개(공유, 지속 성능은 약 0.25 vCPU, 확인 필요), 표준 영구 디스크 30GB(느림: IOPS가 낮다), **북미 → 외부 송신 월 1GB**(중국·호주 제외, 확인 필요).
  - VM 밖으로 나가는 모든 바이트(브라우저 응답, Neon 쿼리 결과, Upstash 명령, R2 쓰기, 지표 push, 백업)가 이 1GB에 들어간다. 들어오는 트래픽은 무료다.
- **청구 상한이 없다**: 무료 체험이 끝난 뒤 e2-micro를 계속 쓰려면 결제 계정을 유료로 올려야 한다(확인 필요). 무료 한도를 넘는 송신·디스크·IP 요금은 카드로 청구된다. 예산 알림은 알리기만 하고 지출을 막지 않는다.
- **외부 IPv4**: 사용 중인 IPv4 주소 요금이 무료 한도에 포함되는지 확인 필요. 포함되지 않으면 월 약 $3이다.
- 한 대 구성이라 VM이 멈추면 전체가 멈춘다(ADR-0012 §3의 한계가 그대로 남는다). 지연: 한국에서 us-west1(오리건)까지 RTT 약 120~150ms(확인 필요). 세 무료 리전 중 한국에 가장 가깝다.

## 1. 컴퓨트 배치 (e2-micro 1대, us-west1)
- **같은 출처(same origin) 유지**: Caddy 하나가 빌드한 콘솔(`/`)을 서빙하고 `/api/*`를 API로 넘긴다. 지금의 `web` 이미지와 Caddyfile을 그대로 쓴다.
  - 쿠키(`__Host-udcp_sid`), CSRF 검사(`Sec-Fetch-Site: same-origin`), CSP가 바뀌지 않는다.
  - 콘솔을 별도 정적 호스트(app.<도메인>)에 두면 cross-origin이 된다. 그러면 CORS(credentials), `Sec-Fetch-Site` 규칙, 쿠키 범위를 다시 설계해야 해서 **채택하지 않는다**.
  - `auth.<도메인>` 블록은 지운다(Keycloak 없음).
- **송신 1GB 절약**: 해시 이름 자산은 이미 `immutable`로 내려 브라우저가 다시 받지 않는다.
  - Cloudflare 프록시(주황 구름)는 **기본으로 켜지 않는다**. TLS가 Cloudflare에서 끝나 세션 쿠키와 콘솔에 입력한 연결 비밀이 엣지에서 평문이 되고, 국외 이전 항목도 하나 늘기 때문이다.
  - 송신 예산 알림(§5)이 울리면 사용자 결정으로 켠다. 켤 때는 Caddy `trusted_proxies`에 Cloudflare 대역을 넣는다. 로그인 rate limit이 클라이언트 IP를 쓰기 때문이다(session.py `LOGIN_RATE`).
- **프로세스와 메모리 예산** (측정 전 추정. Phase 0에서 `docker stats`로 확정):

| 프로세스 | 한도 | 설정 |
|---|---|---|
| OS + dockerd + containerd + journald | 약 200MiB | Debian 12 minimal, 관측 스택 없음 |
| Caddy(web) | 48m | 지금 이미지 |
| postgres (§2 권고안) | 160m | `shared_buffers=32MB`, `max_connections=25`, `work_mem=2MB`, `maintenance_work_mem=32MB`, `effective_cache_size=256MB` |
| valkey (로컬) | 40m | `maxmemory 24mb`, `maxmemory-policy volatile-ttl`, `save 300 1` |
| api | 256m | `WEB_CONCURRENCY=1`, DB 풀 5+2 |
| worker | 320m | `UDCP_WORKER_SLOTS=1`, 데이터셋 파일 상한 32MB(storage.get이 파일을 통째로 올린다) |
| **합계** | **약 1,024MiB** | 여유 없음 → zram 512MB + 스왑 파일 1GB |

- API와 워커를 한 프로세스로 합치면 약 100MiB를 아끼지만 **하지 않는다**. 워커는 `udcp_system` 자격 증명을 갖고, AGENTS.md가 그 자격 증명을 API 프로세스에 두지 못하게 한다.
- 결과적으로 스왑을 쓰고, 페이지 캐시가 거의 없어 DB 읽기가 느린 디스크로 간다. p95 지연과 큰 파일 수집이 가장 먼저 나빠진다. Phase 0 측정에서 상주 메모리가 900MiB를 넘으면 §2 대안(Neon)으로 돌아가 다시 판단한다.
- **Valkey는 VM 안에 둔다(Upstash 미채택).** 사용량 추정(ratelimit.py·session.py·worker.py 기준):
  - 쿠키 요청 1건: `_kv()`의 PING + GET = 2명령. 갱신이나 잠금이 있으면 +2.
  - API 토큰 요청 1건: INCR + EXPIRE = 2명령(파이프라인도 명령 수로 센다, 확인 필요).
  - 로그인 1회: 3~5명령.
  - 워커가 쉬고 있을 때: `alive` SET 30초마다 = 월 86,400. `metrics.worker`의 백업 표시 GET 2개를 30초마다 = 월 172,800. `notify._first` 잠금들. 합계 **월 약 26만**.
  - Upstash 무료는 월 50만 명령(확인 필요)이라 쉬는 상태에서 이미 절반을 쓴다. 활성 사용자 1명이 하루 500요청이면 월 3만~4.5만이 더해진다.
  - 한도를 넘으면 세션이 fail closed라(ADR-0010 개정) **전원 로그인 불가**가 된다. 매 요청에 왕복 2회(TLS)와 송신도 더해진다.
  - 로컬 Valkey는 40MiB로 끝난다. 재시작하면 최근 5분 안의 로그인이 사라질 수 있다(다시 로그인). ADR-0006대로 rate limit 유실은 허용한다.

## 2. 데이터베이스
### Neon 무료 검토 결과: **운영 DB로 채택하지 않음**
| 항목 | 사실(확인 필요) | 우리 코드와의 충돌 |
|---|---|---|
| 컴퓨트 | 프로젝트당 월 100 CU-시간, 유휴 5분 뒤 자동 정지(무료에서는 끌 수 없음), 다시 깨울 때 수백 ms | 워커가 1초마다 claim을 polling하고(`IDLE=1.0`) 30초마다 sweep한다 → 정지하지 않는다. 0.25 CU × 730h = 182.5 CU-시간 > 100 → **월중 DB 정지 = 서비스 전체 정지**. UptimeRobot의 5분 간격 `/health`(DB 조회)도 정지를 막는다 |
| 저장 | 프로젝트당 1GB(2026-12-29 정정: 처음에는 0.5GB로 적었다) | 감사 로그·원장·대화가 쌓이면 닿을 수 있다(처음 추정 "1년 안"은 0.5GB 기준이었다). 닿으면 쓰기가 실패한다 |
| PITR | 복원 창 약 6시간 | ADR-0012 §4의 7일보다 짧다 |
| 풀러 | PgBouncer transaction 모드 | `set_config(...,true)`(SET LOCAL)와 `pg_advisory_xact_lock`은 그대로 된다. psycopg의 서버 측 prepare는 `prepare_threshold=None`으로 꺼야 할 수 있다 |
| 롤 모델 | 콘솔에서 만든 롤은 `neon_superuser`의 멤버다. `CREATE ROLE`은 가능하다 | **`udcp_system BYPASSRLS`가 막힐 수 있다**: PG16+에서 BYPASSRLS 롤을 만들려면 만드는 롤 자신이 BYPASSRLS 속성을 가져야 하고, 속성은 멤버십으로 상속되지 않는다. 우회는 RLS 표마다 `create policy … to udcp_system using (true) with check (true)` 마이그레이션. owner/migrator/app/reader, FORCE RLS, SECURITY DEFINER 함수, `ALTER ROLE … SET`, pgcrypto·pg_stat_statements는 될 것으로 본다(확인 필요) |
| 송신 | DB 결과가 인터넷으로 오간다 | GCP 송신 1GB에 들어간다 |
| 위치 | 서울 리전 없음 | us-west-2(오리건)로 VM과 맞추면 미국 보관 |

### 권고: **VM 안의 Postgres 17** (지금 롤 모델 그대로, roles.psql에서 keycloak 줄만 제거)
- 롤·RLS·BYPASSRLS가 바뀌지 않는다. DB 송신이 0이다. 대가는 160MiB 메모리와 느린 디스크다.
- `db.py`의 풀 크기(지금 10+10 고정)를 환경 값으로 바꾼다. 연결 예산: API 7 + 워커 앱 3 + system 2 + 마이그레이션·백업 3 ≤ 25.
- 백업(ADR-0012 §4 그대로, 대상만 R2)
  - 매일 `pg_dump` 암호화 → R2 백업 버킷.
  - WAL-G는 **`archive_timeout=3600`**. 300이면 거의 빈 16MB 세그먼트가 하루 288개 나가 송신 1GB를 넘는다. 압축 후 크기는 측정 필요.
  - 그래서 RPO는 1시간이다(지금 설계 5분 → 1시간으로 후퇴).
- Neon은 Phase 0 측정에서 메모리가 맞지 않을 때만 대안으로 둔다. 그때는 다음을 같이 해야 한다: 워커 polling을 Valkey 신호로 깨우는 방식으로 바꾸기, sweep 간격 늘리기, `/health`에서 DB 분리, BYPASSRLS 우회 정책 마이그레이션.

### 국외 이전
- 운영 데이터 전부(이메일, 멤버십, 감사, 암호문, 데이터셋)가 **미국**(GCP us-west1, R2)에 놓인다.
- 처리방침 '처리 위탁과 국외 이전' 표를 바꾼다(deploy.md §9, `Legal.tsx`): Oracle 서울 행을 지우고, Google LLC(서버·DB·키 관리, 미국)와 Cloudflare(R2 객체·백업, 미국 등)를 넣는다. Neon·Upstash·Grafana Labs를 쓰면 그 행도 넣는다.
- 고객 방화벽에 넣을 출구 IP도 미국 IP가 된다. 공공·금융 고객이 이를 거부할 수 있다.

## 3. 신원: Keycloak 대체
| | (a) API가 Google OIDC 직접 + 자체 서버 세션 | Firebase Auth | Auth0 Free | Supabase Auth | Clerk |
|---|---|---|---|---|---|
| 비용 상한 | 0, 한도 없음 | 무료 MAU 5만(확인 필요). OIDC·MFA는 Identity Platform 업그레이드(결제 계정) | MAU 2.5만(확인 필요) | MAU 5만, **비활성 1주 뒤 프로젝트 일시 정지**(확인 필요) → 로그인 장애 | MAU 1만(확인 필요) |
| 종속 | 없음(sub를 `google:<sub>`로 보관) | uid·토큰 형식 | 테넌트·Rules | GoTrue | 높음 |
| Kakao | OIDC로 가능. 이메일 검증 클레임은 확인 필요 | 내장 없음(커스텀 토큰) | 커스텀 소셜 연결 | 내장 | 확인 필요 |
| MFA | Google 2단계 위임(ADR-0010 1차와 같음). step-up은 앱 WebAuthn(별도) | SMS 유료 | 무료 범위 제한(확인 필요) | TOTP | 유료 추가 기능(확인 필요) |
| 앱으로 옮길 정책 | 도메인·이메일 허용 목록(`tenants.signup_allowed`), 초대(members), 역할(memberships)은 **이미 앱에 있다**. 새로 만들 것: 세션 유휴 30분·최대 10시간, 기기 목록·끊기, 계정 삭제 | 같다 + IdP 설정 | 같다 | 같다 | 같다 |

**권고: (a).** 관리형 IdP를 써도 BFF 세션 코드(session.py)는 그대로 필요하다. 코드는 줄지 않고 외부 의존과 한도만 늘어난다.
- 로그인: `/auth/login` → Google(PKCE, state, nonce, 사전 쿠키). 지금 흐름에서 엔드포인트만 discovery로 바꾼다.
- 콜백에서 id_token을 검증한다: RS256 고정, `iss ∈ {https://accounts.google.com, accounts.google.com}`, `aud = GOOGLE_CLIENT_ID`, exp·iat·nonce, `email_verified is True`. Workspace 도메인 제한이 필요하면 `hd`도 본다.
- **Google 토큰은 저장하지 않는다.** refresh token이 없으므로 회전·폐기할 것도 없다.
- 세션: 지금의 Valkey 봉인 세션을 그대로 쓴다. 값은 `{sub: "google:<sub>", email, created, last_seen, ua, ip}`.
  - 유휴 30분은 요청할 때마다 TTL을 늘리는 방식(60초에 한 번 쓰기)으로, 최대 10시간은 기존 `MAX_AGE`로 지킨다.
  - 사용자 색인 `bff:user:<h(sub)>`으로 기기 목록과 끊기(tenants.py `/me/devices`, `/me/sessions/{sid}`)를 앱이 직접 한다.
  - 로그아웃과 끊기는 키를 지우는 순간 끝난다. ADR-0010의 '5분 창'과 backchannel logout은 없어진다.
- 사람의 Bearer(OIDC access token) 경로는 **없앤다**. Bearer는 워크스페이스 API 토큰(`nx_`)만 받는다. 요청마다 멤버십을 DB에서 확인하는 규칙(즉시 회수)은 그대로다.
- 계정 삭제: 우리 쪽 몫(멤버십·대화 삭제)만 한다. Google 계정은 사용자 것이다. `directory.py`(Keycloak 삭제 계정 정리)는 필요 없어진다.
- Kakao는 다음 단계로 둔다: 공급자 표에 한 줄 추가. 이메일 동의가 비즈 앱 조건인지, id_token에 검증된 이메일이 오는지 확인한 뒤에 켠다.
- **이메일로 계정을 자동 연결하지 않는다.** `google:X`와 `kakao:Y`는 다른 사람이다. 초대 수락만 이메일로 묶는다(지금처럼 검증된 이메일).
- 기존 sub(Keycloak UUID): 운영은 아직 배포 전이라 옮길 데이터가 없다(확인 필요). 개발 DB는 `make test-clean`과 재생성으로 정리한다.

### 테스트와 E2E (운영을 약하게 만들지 않는 방법)
- 운영 공급자는 **코드 상수**다(`google`, 나중에 `kakao`). 환경 값으로 넣을 수 있는 것은 client id·secret뿐이다.
- 개발용 발급자 `UDCP_OIDC_DEV_ISSUER`는 `APP_ENV=development`에서만 읽는다. 다른 환경에서 이 값이 보이면 **시작을 거부**한다(`vault.check_environment`와 같은 방식). 이를 검사하는 테스트를 둔다.
- 단위·API 테스트: `tests/kc.py`를 `tests/idp.py`로 바꾸되 인터페이스(`User`, `token()`, `delete()`)는 유지한다.
  - `token()`은 콜백과 **같은 함수**(`session.start(identity)`)로 세션을 프로세스 안에서 만들어 sid를 돌려준다.
  - 테스트는 `Authorization: Bearer` 대신 `Cookie: udcp_sid=…`와 `X-CSRF: 1`을 보낸다. 24개 파일, 기계적 치환이다.
- 코드 흐름 테스트(test_session): pytest 안에서 표준 라이브러리 HTTP 서버로 띄운 **로컬 OIDC 발급자**(RSA 키는 테스트마다 생성, discovery·JWKS·authorize·token)를 쓴다.
  - 결과는 "로컬 발급자 PASS"로 적는다. Google 실연결은 운영자가 수동으로 한 번 확인하고, 그 전까지는 SKIPPED다(규칙 1).
- 개발 로그인(`dev-login`): 지금처럼 development + loopback에서만 동작한다. Keycloak password grant 대신 `session.start({"sub": "dev:local"})`.
- E2E: `tests/e2e_session.py`가 이미 `session._start`로 세션을 만든다. 같은 방식으로 바꾼다.
- **로컬 개발도 같은 코드 경로**다. Keycloak 컨테이너, `make keycloak-sync`, realm·테마 파일을 지운다. 로컬에서 Google 로그인을 쓰려면 리디렉션 URI `http://localhost:5173/api/v1/auth/callback`을 등록한다.

## 4. 비밀: OpenBao 대체
- **봉투 암호화는 그대로다**: 비밀 버전마다 DEK, KEK로 wrap, AAD는 `tenant:connection:env:version`(vault.py). 바뀌는 것은 운영 KEK를 얻는 곳뿐이다.
- **운영 KEK = GCP Secret Manager의 비밀 1개**(`udcp-kek`). 값의 형식은 지금 키링과 같다(`kid:base64,kid:base64`, 첫 키가 현재 키).
  - API·워커가 시작할 때 VM 메타데이터 서버의 서비스 계정 토큰으로 `versions/latest:access`를 한 번 부르고, 키링을 메모리에만 둔다. 디스크, `.env`, compose, 로그에 남지 않는다.
  - 새 의존성은 없다(httpx).
  - 서비스 계정은 이 비밀 하나에 `secretAccessor`만 갖는다. VM 범위(scope)는 `cloud-platform` 대신 필요한 것만 준다.
  - 무료 한도: 활성 비밀 버전 6개, 접근 월 1만 회(확인 필요). 프로세스가 시작할 때만 부르므로 월 수십 회다.
- Cloud KMS: 비대칭 없는 소프트웨어 키는 키 버전당 월 약 $0.06에 작업 1만 회당 $0.03(확인 필요). $0이 아니어서 지금은 채택하지 않는다.
  - KEK가 프로세스를 떠나지 않는다는 성질(Transit과 같음)을 되찾는 **유료 승격 경로**로 남긴다. 그때는 `kek_id = "gcpkms:<키>"` 어댑터를 추가한다(AAD 지원).
- 개발·스테이징: `.env` 키링 그대로. `keyring()`의 운영 분기만 "env 금지, Secret Manager만 허용"으로 바꾼다.
- Transit 코드(`_transit*`, `transit_ok`)와 `test_real_openbao_*`는 지운다. 운영에 Transit으로 감싼 행이 없음을 먼저 확인한다(배포 전이므로 없음으로 본다).
- **회전**(rekey.py 흐름 유지):
  1. 새 버전 `k2:new,k1:old`를 추가한다.
  2. API·워커를 재시작한다.
  3. `python -m udcp.rekey`를 돌려 "0 could not be opened"를 확인한다.
  4. 새 버전 `k2:new`를 추가하고 재시작한다.
  5. 예전 버전은 **비활성화만 하고 백업 보존 기간(덤프 14일, WAL-G 7일)이 지날 때까지 파기하지 않는다**. 오래된 백업의 DEK가 예전 KEK로 감싸져 있어서, 파기하면 그 백업을 복원할 때 비밀을 열 수 없다.
  - 복구 리허설(`make restore-check`)이 저장된 키 하나를 실제로 여는 단계는 그대로 둔다.
- **OpenBao 대비 잃는 것과 보완**

| 잃는 것 | 보완 |
|---|---|
| KEK가 Transit 밖으로 나오지 않음. 지금은 프로세스 메모리에 평문 KEK가 있어 API·워커 RCE나 메모리 덤프가 있으면 DB·백업의 모든 비밀을 오프라인에서 열 수 있다 | 최소 권한 서비스 계정, 컨테이너 non-root·읽기 전용 FS, 침해가 의심되면 KEK 회전 + rekey, 유료 승격 시 Cloud KMS |
| unseal(재부팅 후 사람 개입) | 오히려 장점이다: OOM·재부팅 뒤 자동 복구. 대신 VM을 장악하면 KEK도 가진다 |
| Transit 호출 단위 감사 | Secret Manager 데이터 접근 감사 로그(가져오기 횟수만 보임, Logging 무료 한도 안), 앱 감사(`audit.record`)는 그대로. 시작 외 시점의 access 호출을 알림 규칙으로 |
| `udcp_transit_ok` 알림 | `udcp_kek_ok`(시작 시 키링 로드 성공, 현재 kid) |

- `BACKUP_KEY`도 Secret Manager로 옮긴다(활성 버전 6개 안). 나머지 비밀(DB 비밀번호, Google client secret, Toss, SMTP)은 `.env` 600 권한으로 둔다. 개수 한도 때문이다.

## 5. 관측, 백업, 무료 한도 소진
- **관측 스택(Prometheus·Loki·Tempo·Grafana·collector, 약 1.9GB)은 VM에 두지 않는다.**
  - 로그: Docker `journald` 드라이버 + `SystemMaxUse=300M`. SSH로 `journalctl`로 본다. 외부로 보내지 않는다(송신 1GB).
  - 지표: `metrics.py`가 OTLP로 Grafana Cloud 무료(지표 1만 시리즈, 14일 보존, 확인 필요)에 직접 보낸다. 바꿀 것 2개: 인증 헤더 `UDCP_OTLP_HEADERS`, push 간격 `PUSH_EVERY` 30초 → 300초. 30초면 2개 프로세스가 월 약 350MB를 쓴다. 300초면 약 35MB.
  - 알림 규칙(`rules.yaml`)은 Grafana Cloud로 옮긴다(Loki 기반 규칙 2개는 빠진다).
  - VM 자체가 죽는 경우: UptimeRobot 무료(5분 간격) `/api/v1/health`, 상태 페이지(deploy.md §10). 두 번째 모니터(auth.<도메인>)는 지운다.
  - 비용: GCP 예산 알림 $1·$3·$5(메일). Cloudflare R2 사용량 알림.
- **백업**
  - DB는 §2(매일 덤프 + 시간당 WAL, R2).
  - 객체는 앱 버킷과 **다른 R2 버킷·다른 API 토큰**, 버전 관리 또는 버킷 잠금(확인 필요).
  - 한계: 원본과 백업이 같은 공급자·같은 계정이다. 계정 하나를 잃으면 둘 다 잃는다. 두 번째 무료 저장소(예: Backblaze B2 10GB)는 송신 예산 때문에 주 1회 덤프만 보낸다(사용자 결정).
- **한도 소진 시 동작**

| 무엇 | 넘으면 | 대응 |
|---|---|---|
| GCP 송신 1GB | **과금**(멈추지 않음, GB당 약 $0.12, 확인 필요) | §8 앱 차단(700MB·850MB) + NIC 계수 + 지출 차단 스위치, 지표 300초 |
| e2-micro CPU | 기준 성능으로 느려짐 | 큐가 밀린다. 워커 슬롯 1 |
| 메모리 | 스왑 → OOM 재시작(그 컨테이너만) | `udcp_memory_available_ratio` 알림, 데이터셋 상한 32MB |
| 디스크 30GB | Postgres가 멈춤 | 디스크 10% 알림, journald 상한, WAL 아카이브가 실패하면 쌓이는 것 주의 |
| R2 10GB·작업 수 | **과금**(R2는 카드 등록이 필요, 확인 필요) | §8: 8GB(데이터셋+백업)에서 새 수집·백업 거부, 작업 수 월 80%에서 거부 |
| Grafana Cloud | 지표 버림 | 알림이 데이터 없음으로 울리게 설정 |
| Brevo 일 300통 | 초대 메일 실패 | 기존 오류 처리(mail.py) |

## 6. 이전 단계 (단계마다 따로 배포·테스트 가능)
| 단계 | 내용 | 바뀌는 파일 | 규모 |
|---|---|---|---|
| P0 측정 | e2-micro 한도로 로컬 측정: `docker run --memory`·`--cpus 0.5`, 운영 이미지, 쉴 때와 xlsx 수집 중의 RSS·스왑, 하루 송신량(지표·WAL·덤프). §1·§2 게이트 판정 | 없음(측정 기록만 progress.md) | 0.5일 |
| P1 비밀 | Secret Manager 키링 로더, Transit 제거, `udcp_kek_ok` | `udcp/vault.py`, `udcp/rekey.py`(current_kek_id), `udcp/metrics.py`, `tests/test_vault.py`, `compose.prod.yaml`(openbao 삭제), `infrastructure/openbao/`, `scripts/backup.py`(bao tar 삭제), `rules.yaml`, deploy.md §4·§7 | 1일 |
| P2 신원 | Google OIDC 직접, 세션 유휴·기기 목록, 사람 Bearer 제거, Keycloak 삭제 | `udcp/session.py`, `auth.py`, `config.py`, `tenants.py`, `main.py`(dev 라우터), `worker.py`(directory 제거), `directory.py`·`tests/test_directory.py` 삭제, `tests/kc.py`→`idp.py`, Bearer를 쓰는 테스트 24개, `test_auth.py`, `test_session.py`, `e2e_session.py`, `control-center/e2e/session.ts`, 콘솔 `lib/auth.ts`·`pages/Security.tsx`·`site/Login.tsx`·`Shell.tsx`, `web.Dockerfile`(VITE_OIDC_AUTHORITY), `Caddyfile`, `compose.yaml`(keycloak), `roles.psql`(keycloak 롤·DB), `scripts/keycloak-sync.py`·`infrastructure/keycloak/` 삭제, `Makefile`, `bootstrap-env.sh`, `verify-env.sh`, `.env.example`, `ci.yml`, `scripts/backup.py`(Keycloak DB 덤프), ADR-0010 개정, security-architecture §1 | 3~4일 |
| P3 인프라 | compose.prod를 e2-micro용으로: 한도·PG 튜닝·valkey maxmemory·`WEB_CONCURRENCY=1`·S3→R2(`S3_REGION=auto`)·s3(SeaweedFS) 제외·관측 프로필 제외·journald. DB 풀을 환경 값으로. 데이터셋 상한 | `compose.prod.yaml`, `udcp/db.py`, `udcp/storage.py`/worker 상한, `scripts/backup.py`(R2 두 버킷), deploy.md §0·§1(GCP e2-micro 절, Oracle §1c는 기록으로) | 1.5~2일 |
| P4 관측 | OTLP 헤더·간격, Grafana Cloud 규칙, 예산 알림 절차 | `udcp/metrics.py`, `infrastructure/monitoring/…/rules.yaml`, deploy.md §6·§10 | 1일 |
| P5 개시 | 계정 생성, 배포, 복구 리허설, Google 실로그인 확인, 처리방침 국외 이전 | `Legal.tsx`, deploy.md §9, progress.md | 0.5일 + **사용자 승인** |

- P1과 P2는 순서를 바꿀 수 있다. P3은 P1·P2 뒤에 한다(OpenBao·Keycloak이 남아 있으면 1GB에 뜨지 않는다).
- 로컬 개발은 docker compose 그대로(postgres, valkey, s3, mailpit). Keycloak·OpenBao만 빠지고 운영과 같은 코드 경로를 쓴다. `make test`·`make e2e`·`make verify`는 단계마다 전부 PASS를 유지한다.

## 7. 위험과 남은 사용자 결정
**위험**
- 1GB에서 스왑에 기대는 운영(지연, OOM).
- 청구 상한 없음(유료 결제 계정).
- KEK가 메모리에 평문으로 있음.
- RPO가 5분 → 1시간으로 후퇴.
- 단일 VM, 단일 R2 계정.
- 미국 보관과 국외 이전.
- 직접 만든 OIDC 검증 코드의 결함.
- 무료 한도·약관이 바뀌는 위험(Neon은 2025년에 무료 한도를 바꿨다).

**결정 필요**
- D1. DB: **결정(2026-12-28): VM 자체 Postgres.** Neon 프로젝트(aged-violet-47251498)는 P0 측정이 맞지 않을 때의 대안으로만 둔다.
- D2. 캐시: **결정(2026-12-28): 로컬 Valkey.**
- 무료 한도 절대 초과 금지(사용자 결정 2026-12-28): 경보가 아니라 앱 쪽 차단과 GCP 결제 차단 장치로 막는다(별도 절).
- D3. Cloudflare 프록시: 끔으로 시작(권고), 송신 알림이 오면 켬.
- D4. GCP 결제 계정 유료 전환 동의와 예산 알림 금액.
- D5. 리전 us-west1(권고) 확정, 국외 이전 문구 승인.
- D6. 두 번째 오프사이트 백업(B2 주 1회)을 둘지.
- D7. Kakao 로그인 시점.
- D8. step-up 인증(앱 WebAuthn) 별도 ADR 시점.

## 보안 검토 반영 (2026-12-28)
- 검토 원문: docs/reviews/2026-12-28-adr-0015-security-review.md. 판정은 "초안 그대로 승인 불가"이며, CRITICAL 2건(C1·C2)과 HIGH 7건(H1~H7)을 각 단계(P1~P3)의 완료 조건으로 삼는다. 원문의 "개시 전 반드시 참이어야 하는 것" 목록이 P5의 진입 조건이다.
- 이 ADR의 일부 내용은 검토 결과로 바뀐다.
  - §4: KEK는 호스트의 systemd가 tmpfs 파일로 내려 주고, api·worker는 그 파일만 읽는다. 컨테이너가 메타데이터 서버에 닿지 못하게 막는다(C1). KEK와 BACKUP_KEY의 오프라인 사본을 반드시 둔다(C2).
  - §5: 결제 차단을 자동으로 하지 않는다. 자동 단계는 앱 차단, 방화벽, VM 정지까지다(C2). 사용량 원장은 Postgres에 두고, 개인 → 워크스페이스 → 전역 순으로 몫을 검사한다(H1).
  - §1: Valkey는 `noeviction`을 유지한다(H5). 세션 봉인 키에 서버 비밀을 섞는다(H2).

## 8. 무료 한도 절대 초과 금지(사용자 결정 2026-12-28)
사용자 결정: 운영은 어떤 무료 플랜도 넘지 않는다. R2와 GCP에는 지출 상한이 없으므로 **알림이 아니라 사전 거절(hard stop)**로 막는다.
보안 검토(docs/reviews/2026-12-28-adr-0015-security-review.md) H1·C2를 반영했다. 무료 한도 값은 모두 확인 필요(가입 시 공식 페이지).
> 2026-12-29: 송신 단계(3000/3500/4000MB, Render 5GB), 월 경계(UTC), 사람·워크스페이스 몫(200MB), NIC·지표·추적 기본값은 [ADR-0016 §7](ADR-0016-no-card-hosting.md)이 대체한다. 아래 GCP 수치는 GCP 선택지 기준이다.

### 8.1 무엇을 어디서 막나 (`udcp/freetier.py`, `UDCP_FREE_TIER_GUARD=on`은 compose.prod.yaml)
| 대상 | 무료 한도(확인 필요) | 기본 차단값 | 세는 곳 | 넘으면 |
|---|---|---|---|---|
| R2 Class A(PUT·POST·LIST) | 월 100만 | 전체 80만, 사람 8만(10%), 워크스페이스 4만(5%) | `storage._call`·`keys`, `backup.py s3()` | 호출 전 `RATE.FREE_TIER_REACHED`(503) |
| R2 Class B(GET·HEAD) | 월 1,000만 | 전체 800만 | 같음 | 같음 |
| R2 DELETE | 무료 | 세지 않음 | | |
| R2 저장 | 10GB-월 | 전체 8GB(데이터셋 전체 + 백업 버킷 실측), 사람 500MB, 워크스페이스 250MB(`UDCP_STORAGE_QUOTA_MB`) | `datasets._store`, `backup.py` 업로드 전 크기 검사 | 새 버전·백업 업로드 거절 |
| GCP 송신 | 월 1GB(북미 출발) | 700MB: 내려받기(`/export.`·`/rows`)와 API 토큰 호출 503. 850MB: health·로그인·로그아웃만. 900MB: 백업·로그인의 예비분 | API 응답(미들웨어), 밖으로 나가는 모든 httpx 요청(전송 전), 호스트 NIC tx_bytes(30초마다) | 위 단계별 503·거절 |
| GCP 송신(사람·워크스페이스) | — | 사람 월 50MB, 워크스페이스 월 50MB(API 응답) | 미들웨어(인증이 확인한 sub·워크스페이스만) | 그 사람·워크스페이스의 읽기 요청 503 |
| 지표 push | 송신에 포함 | 운영 300초 간격(약 35MB/월) | httpx 계수 | 송신 상한에서 push 중단 |
| 트레이스·로그 OTLP | 송신에 포함 | 쉬는 상태 약 115MB/월(P0 측정) | 계수되는 requests 세션(`freetier.metered_session`) | 송신 상한에서 묶음을 버림(재시도 없음) |
| 백업 | 송신·R2에 포함 | 위 상한 + 예비 900MB | `backup.py` | `SKIPPED (무료 한도 …)`, 종료 코드 2, last_ok 표시 없음 → 백업 경보 |

- **원장**: 월 카운터의 원천은 Postgres `platform.free_usage`(0032)다. 앱은 표에 직접 쓰지 못하고 SECURITY DEFINER 함수(`free_charge`, `free_nic`, `stored_bytes_of`)만 부른다. Valkey는 쓰지 않는다.
- **순서**: 사람 → 워크스페이스 → 전체. 워크스페이스의 사람은 만든 사람(`tenants.created_by`)이다. 워크스페이스를 더 만들어도 한 사람의 몫은 늘지 않는다. 운영 가입 기본값은 `UDCP_SIGNUP=invite`다.
- **fail closed**: 카운터 DB 오류면 미터 대상 쓰기(R2 호출, 외부 요청, 저장)를 거절한다(`ratelimit.take`처럼 허용으로 떨어지지 않는다). 이미 나간 응답 바이트는 프로세스 메모리에 모았다가 다음에 더한다.
- **월 경계**: R2는 UTC, GCP 송신은 UTC-8(태평양 시간 청구, 확인 필요; 서머타임 기간에는 한 시간 늦게 열려 옛 달이 더 엄격해질 뿐이다). 다음 달이 되면 자동으로 다시 열린다.
- **NIC 계수**: 호스트 타이머가 `/sys/class/net/<if>/statistics/tx_bytes`를 `/run/udcp-nic/tx_bytes`에 쓰고, 워커가 읽어 달별로 누적한다(재부팅 시 카운터 초기화 처리). 앱 밖의 WAL·TLS·SSH·OS·메일·Caddy 정적 파일도 여기에 잡힌다. 전체 송신은 max(앱 계수, NIC)로 판단한다.
- **기본 소모(사용자 0명)**: 지표 약 35MB + 트레이스·로그 약 115MB = **월 약 150MB**. 여기에 WAL·백업·OS가 더해진다. 그래서 사용자 응답에 쓸 수 있는 양은 700MB 단계까지 약 500MB 이하다. 더 필요하면 운영에서 로그 exporter를 끄거나 트레이스 표본을 줄인다(결정 필요).
- **보안 검토 2026-12-28(freetier) 반영**:
  - 토큰 요청(사람 sub 없음)이 만든 사람 몫을 넘으면 그 워크스페이스만 닫는다. 빈 주체로 표시해 다른 워크스페이스·익명 요청까지 막던 결함(C-1)을 고쳤다.
  - 내려받기·토큰 요청은 프로세스당 동시 2개까지만 받는다. 긴 응답은 256KB마다 계수해 다음 요청이 바로 본다(H-1).
  - 재시작 직후에도 전체 송신을 Postgres에서 읽고 5초 캐시한다. 읽지 못하면 필수 경로가 아닌 요청은 거절한다(M-5).
  - `/health`·`/auth/session`은 IP당 분당 60회, 연결 시험은 사람당 분당 10회(워크스페이스 한도와 별도)로 제한한다.
  - R2 Class B에 워크스페이스 몫(전체의 5%)을 두었다.
  - NIC 파일이 5분보다 오래되면 워커 오류로 드러난다.
- **운영 화면**: `python -m udcp.admin usage`(이번 달 사용량/상한/%), 워커 지표 `udcp_free_<카운터>_ratio`(Grafana 경보: 0.9).

### 8.2 GCP 지출 차단 스위치 (`infrastructure/gcp/billing-killswitch/`)
- 예산(최소 금액, 100%) → Pub/Sub → Cloud Run 함수. 비용이 0보다 크면 **방화벽 규칙 2개로 들어오고 나가는 트래픽을 모두 막고 VM을 정지**한다.
- **결제 사용 중지는 자동으로 하지 않는다**(C2). Google은 결제가 없는 프로젝트의 리소스를 지울 수 있다고 경고한다(확인 필요). 결제 중지는 최신 백업과 `restore-check` PASS를 확인한 뒤 사람이 하는 최후 수단이다.
- 함수는 전용 서비스 계정을 쓴다. 권한은 방화벽 규칙 만들기와 VM 정지뿐인 사용자 지정 역할이다. VM의 서비스 계정에는 결제 권한이 없다.
- 정지된 VM에도 비용이 남을 수 있다. 고정 외부 IP(월 약 $7, 확인 필요)를 쓰면 과금되므로 임시 IP를 쓴다. 디스크 30GB는 무료 한도 안이다(확인 필요).
- 예산 데이터는 수 시간에서 하루 늦다(확인 필요). 그래서 이 스위치는 "과금이 보이면 멈춤"이고, 그 사이의 소액은 청구될 수 있다. 1차 방어는 §8.1의 앱 차단이다.

### 8.3 막을 수 없는 것과 대응(추정)
| 무엇 | 왜 앱이 못 막나 | 추정량 | 대응 |
|---|---|---|---|
| 익명 요청으로 전체 송신 소진(M-3, **수용**) | 로그인 없이 부를 수 있는 경로의 응답·503·TLS도 송신이다 | 요청당 수백 B~수 KB | 수용: 한도에 닿으면 멈추고 과금하지 않는다(서비스가 멈추는 쪽을 택함). IP당 제한으로 비용을 높임 |
| 공격 트래픽(TLS 핸드셰이크 폭주) | Caddy가 연결마다 인증서 체인(약 3~5KB)을 보낸다. 503도 바이트다 | 요청 100만 건이면 수 GB | NIC 계수가 보지만 멈추지는 못한다. Cloudflare 프록시(D3)를 켜거나 지출 차단 스위치 |
| Caddy 정적 콘솔 파일 | API 밖에서 서빙 | 첫 방문 1회당 번들 크기(해시 파일은 immutable 캐시) | NIC 계수에 포함. 850MB 이후에도 Caddy는 서빙한다 → 스위치 |
| WAL-G 아카이브 | Postgres 안의 별도 프로그램. 멈추면 WAL이 디스크에 쌓여 DB가 멈춘다 | `archive_timeout=3600`이면 하루 24개 이하(compose.prod는 아직 300, P3에서 3600으로) | NIC 계수, 기본 백업은 DB 크기만큼 미리 계수 |
| TCP ACK·재전송 | 커널 | 받은 바이트의 약 1~2% | NIC 계수 |
| OS 업데이트, docker pull, SSH | 받는 쪽이 대부분(무료). 보내는 요청은 작다 | 월 수 MB | NIC 계수 |
| 메일(SMTP) | httpx가 아니다 | 1통 약 3KB, 하루 300통이면 월 약 27MB | NIC 계수 |
| 외부 요청의 사람·워크스페이스 몫 | 전송 계층에는 요청자 정보가 없다 | | 전체 상한만 적용 |
| Secret Manager 접근·버전 수 | 프로세스 시작 시에만 부른다 | 월 수십 회, 버전 6개 | 운영 절차(회전 때 예전 버전 비활성화) |
| 그 밖의 GCP 요금(고정 IP, 스냅샷, 다른 리전) | 앱 밖 | | 만들지 않는다. 스위치 |


## P0 측정 결과 (2026-12-28, 로컬 모의)
**실제 e2-micro가 아니다.** 개발 PC(x86_64, 16코어, NVMe, 호스트 스왑 8GB)에서 컨테이너마다 cgroup 한도를 걸어 흉내 냈다. 디스크 IOPS, 공유 vCPU의 버스트·스로틀, zram은 재현하지 않았다. 실제 VM에서 P3 뒤에 다시 잰다.

**방법**
- 운영 이미지 로컬 빌드(amd64): `apps/api-server/Dockerfile`(api·worker), `web.Dockerfile`(Caddy + 콘솔). Postgres는 공식 `postgres:17.12`(WAL-G 없음), Valkey `8.1.13`.
- 한도(`--memory`=`--memory-swap`, 스왑 없음, `--cpus 0.5`, 6개 모두 vCPU 2개에 고정): web 48m, postgres 160m(§1 튜닝 그대로), valkey 40m(`maxmemory 24mb`, `volatile-ttl`, `save 300 1`), api 256m(`WEB_CONCURRENCY=1`), worker 320m(`UDCP_WORKER_SLOTS=1`). 컨테이너 합계 824MiB이고, OS 몫 200MiB는 추정이다(재지 않음). sudo가 없어 묶음 전체 cgroup은 못 걸었다.
- 예산에서 뺀 것: Keycloak, OpenBao, 관측 스택. SeaweedFS는 R2 대역이라 예산 밖에서 한도 없이 돌렸다.
- 측정을 위해 우회한 운영 전용 검사: `APP_ENV=development`와 임시 `UDCP_VAULT_KEYS_DEVELOPMENT`(production은 Transit을 요구한다, `vault.keyring`). Caddy는 `:80` 평문 사본(ACME·`auth.` 블록 없음). 로그인은 쓰지 않았다(dev-login도 Keycloak이 필요하다). 워크스페이스와 editor API 토큰은 스크립트로 직접 넣었다(`provision_tenant`). 값은 전부 일회용 더미다.
- 메모리는 cgroup `memory.stat`(anon, file), `memory.current`, `memory.peak`, `memory.events`(oom_kill)를 쉴 때 10초 간격으로 2.5분, 부하 중에는 1~2초 간격으로 읽었다. 수집 원본은 로컬 http 서버에서 내려받았다(`UDCP_EGRESS_ALLOWLIST=files:8080`). JSON 15.2MiB(6만 행)와 19.4MiB(7.65만 행, MAX_RAW 20MiB 바로 아래)다.

**메모리 (MiB, anon = 프로세스 힙, current = anon + 페이지 캐시·공유메모리)**
| 컨테이너(한도) | 시작 직후 쉼 | 사용 후 쉼(남는 힙) | 최대 | 무엇에서 최대 |
|---|---|---|---|---|
| web (48) | anon 10 / current 37 | 11 / 39 | 43 | CSV 내려받기 중계 |
| postgres (160) | 8 / 108 | 16 / 116 | 118 | shared_buffers 32MB가 current에 들어 있다 |
| valkey (40) | 3 / 4 | 3 / 4 | 5 | — |
| api (256) | 165 / 179 | 200 / 213 | **256 → OOM kill** | 6만 행 XLSX 내보내기. 한도를 1g로 풀면 최대 490 |
| worker (320) | 100 / 107 | 207 / 214 | 266 / 315 | 15.2MiB / 19.4MiB 수집(15MiB는 한도를 1g로 풀고 잰 값) |
| **합계** | 약 435 | **약 586** | — | OS 200(추정)을 더하면 쉴 때 약 790 < 게이트 900 |

- api는 XLSX 1.5초 만에 OOM으로 죽었다(exit 137, `restart` 없이 띄웠다). 256m에 스왑 768m를 주면 끝까지 갔다. 16.3초가 걸렸고 스왑 251MiB를 썼다(NVMe 기준이라 PD 표준 디스크에서는 더 느리다). CSV는 행 단위로 흘려보내 최대 232에 그쳤다.
- worker는 MAX_RAW 20MiB에서 최대 315로 320 한도에 거의 닿는다. §1 표의 "데이터셋 상한 32MB"는 이 한도에 맞지 않는다(선형 외삽으로 약 440).
- Python은 쓴 힙을 OS에 돌려주지 않는다. 수집·내려받기를 한 번 하고 나면 api는 +35, worker는 +107이 그대로 남는다. api 증가분에는 JSONL LRU(최대 64MB, `datasets.CACHE_BYTES`)가 들어 있다.
- 한도 안에서 OOM kill은 api XLSX 1건뿐이었다(oom_kill 카운터 기준).

**CPU와 지연 (Caddy 경유, 순차 40회, 워밍업 3회 제외. 한도는 api·postgres·web·worker·valkey 각각)**
| 엔드포인트 | 0.5 vCPU p50/p95 | 0.25 vCPU p50/p95 | 0.1 vCPU p50/p95 (ms) |
|---|---|---|---|
| 정적 `/` | 4 / 6 | 4 / 5 | 4 / 5 |
| `/api/v1/health` (DB 조회) | 10 / 12 | 10 / 12 | 10 / 19 |
| `GET /datasets` | 18 / 21 | 18 / 25 | 80 / 175 |
| `GET /datasets/{id}` | 21 / 25 | 22 / 37 | 174 / 576 |
| `GET /datasets/{id}/rows` (6만 행 중 첫 페이지) | 82 / 91 | 197 / 366 | 884 / 1,185 |
| `GET /connections` | 17 / 32 | 18 / 76 | 77 / 179 |
- 네트워크 RTT(한국→us-west1 약 120~150ms)는 들어 있지 않다.
- api 기동 18~23초(0.5 vCPU, import 중심). 15.2MiB 수집 약 12초, XLSX 6만 행 12.4초(한도 1g).
- **CSV 6만 행 내보내기 64초**(api 직접), Caddy 경유 84초. 0.5 vCPU를 다 쓰는 CPU 병목이다(행마다 yield). 0.25 vCPU에서는 2분 이상으로 본다.

**송신 추정 (월 30일)**
| 항목 | 실측 | 월 추정 |
|---|---|---|
| 지표 push(api + worker) | 1회 본문 + 헤더 817~1,016B(평균 917B). 30초 간격이면 147초에 10회 | 300초 간격: 페이로드 약 16MB, 매번 새 TLS 연결 비용(추정 약 1KB)을 더하면 **약 25~35MB** |
| **추적·로그 OTLP(`tracing.py`)** | 같은 `UDCP_OTLP_URL`로 `/v1/traces`·`/v1/logs`가 함께 나간다. 쉴 때 약 45B/s, 요청 1건당 약 1~2KB(추정) | 쉴 때만 **약 115MB**. §5 예산에 빠져 있었다 |
| 일일 `pg_dump -Fc` | 빈 DB(마이그레이션 0031까지) 136KB, 시드 DB(워크스페이스 1, 연결 1, 데이터셋 2, 감사 수십 건) 141KB | 약 4.2MB(+ 봉인 오버헤드). 감사·원장·대화가 쌓이면 늘어난다 |
| WAL | 쉴 때 3분 동안 WAL 0바이트. 강제 전환된 16MB 세그먼트를 gzip -1로 압축하면 73KB(WAL-G 압축의 대용) | `archive_timeout=3600`이고 매시간 쓰기가 있으면 최대 약 52MB, 300이면 최대 약 630MB |
| 데이터셋 수집 → R2 | 원본 15.2MiB를 넣으면 R2에 17.8MB(RAW + JSONL.gz), 19.4MiB면 22.7MB | 수집 1회 ≈ 원본의 1.1배. 백업이 `obj/`로 다시 복사하면 약 2.2배. 1GB면 15MB 수집 약 28~56회 |

**판정: 스왑을 두면 들어간다(fits with swap), 조건이 붙는다.** 쉴 때 상주 메모리는 약 790MiB(OS 추정 포함)로 게이트 900 아래다. 그래서 §2 Neon으로 돌아가지 않는다. 다만 지금 한도로는 XLSX 내보내기가 api를 죽이고, worker는 상한에 닿는다.

**바꿀 한도와 값 (P3 입력)**
- api 256m → **384m + 스왑**(zram 권고). 또는 XLSX 행 상한(약 2만 행) 또는 openpyxl `write_only` 스트리밍. 둘 다 하지 않으면 큰 데이터셋 XLSX 요청 1건이 api를 OOM으로 재시작시킨다.
- worker 320m는 MAX_RAW 20MiB일 때만 맞다. §1의 "32MB 상한"을 **20MiB(지금 코드 값)**로 고친다. 32MB를 원하면 worker를 448m로 올린다.
- valkey 40m → 16m이면 충분하다(실측 5). web 48m 유지(최대 43, 대부분 파일 캐시). postgres 160m 유지(최대 118).
- `UDCP_OTLP_URL`을 Grafana Cloud로 보낼 때 추적·로그 exporter는 끄거나 샘플링한다. §5 송신 예산에 추적·로그를 넣는다.
- `datasets._csv_lines`는 수천 행씩 묶어 yield한다. 0.25 vCPU에서 CSV 내보내기가 분 단위다.
- **발견(측정과 별개):** 빈 DB에서 `alembic upgrade head`가 0025에서 `tenant context missing`으로 실패한다(`update platform.tenants … from memberships`가 FORCE RLS 아래에서 `current_tenant()`를 부른다). 측정은 0025 한 단계만 `PGOPTIONS="-c app.tenant_id=<0 UUID>"`로 우회했다. 새 운영 DB(P5)도 같은 문제를 겪으므로 P3 전에 고친다.
- 재지 못한 것: 실제 e2-micro의 CPU 크레딧·디스크 지연, zram 압축률, WAL-G 실제 압축, TLS 송신 바이트, OS·dockerd 실사용량.
