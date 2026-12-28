# ADR-0015 보안 검토 (읽기 전용, 파일 변경 없음)

대상: `/home/a11966/AX-Data-Orchestrator/docs/adr/ADR-0015-free-split-hosting.md`

판정: **현재 초안 그대로는 승인 불가**입니다. CRITICAL 2건을 ADR에서 먼저 고쳐야 합니다. 아직 배포 전이라 지금 운영에서 노출된 비밀은 없습니다. GCP와 R2의 동작은 제 지식 기준이며 `[확인 필요]`로 표시한 것은 공식 문서로 다시 봐야 합니다.

## CRITICAL

**C1. 모든 컨테이너가 VM의 서비스 계정 토큰을 가져갈 수 있습니다** (ADR §4)
- GCE에서는 Docker 브리지 컨테이너도 기본으로 `169.254.169.254`에 닿습니다. 인터넷에 노출된 Caddy, postgres, valkey 중 하나만 뚫려도 토큰을 받아 `udcp-kek`를 읽습니다.
- VM에 기본 Compute 서비스 계정을 그대로 두면 프로젝트 Editor 권한까지 넘어갈 수 있습니다.
- ADR의 "`cloud-platform` 대신 필요한 것만"은 성립하지 않습니다. Secret Manager는 `cloud-platform` 범위를 요구합니다 `[확인 필요]`. 제한은 IAM으로만 됩니다.
- 앱 SSRF 경로는 `egress.py`가 link-local을 막고 있어 지금은 안전합니다. 문제는 컨테이너가 침해된 경우입니다.

필수 변경:
1. 전용 서비스 계정을 만들고, `udcp-kek`(와 필요한 비밀) 리소스 단위 `secretAccessor`만 줍니다. 프로젝트 수준 역할은 주지 않습니다.
2. **API가 메타데이터를 직접 부르지 않게** 합니다. 호스트의 systemd oneshot이 비밀을 받아 tmpfs(`/run/udcp/kek`, 0400, uid 10001)에 쓰고 api와 worker에만 읽기 전용으로 마운트합니다. 사이드카보다 메모리가 안 듭니다. `vault.keyring()` 운영 분기는 이 파일만 읽고, `UDCP_VAULT_KEYS_PRODUCTION` 환경 값이 보이면 시작을 거부합니다.
3. `DOCKER-USER` 체인에서 **모든 컨테이너**의 `-d 169.254.169.254 -p tcp ! --dport 53`을 REJECT합니다. 전부 DROP하면 GCE DNS(같은 주소)가 깨집니다. 재부팅과 Docker 재시작 뒤에도 유지되는지 검사합니다.
4. `make verify` 운영판에 "컨테이너에서 토큰 요청 실패" 검사를 넣습니다.
5. 평문 KEK가 api·worker 메모리에 있다는 위험은 남습니다. api 침해 = 전 테넌트 비밀 복호화(DB 접근 범위 내)라고 ADR에 명시합니다. 코어 덤프를 끄고(`ulimit core=0`), 스왑은 zram 우선으로 하며, 디스크 스왑에 KEK가 내려갈 수 있다는 점도 적습니다.

**C2. 결제 차단 장치와 키 보관 방식이 겹치면 DB와 모든 백업을 영구히 잃을 수 있습니다** (§4, §7)
- GCP에서 결제를 해제하면 리소스가 삭제되어 복구하지 못할 수 있다고 공식 문서가 경고합니다 `[확인 필요]`. 단일 VM의 디스크에 DB가 있습니다.
- KEK와 `BACKUP_KEY`를 Secret Manager에만 두면, 프로젝트 정지나 계정 상실 때 R2 백업이 남아 있어도 열 수 없습니다.
- 예산 알림은 지연되므로 결제 차단은 "절대 초과 금지"를 보장하지도 못합니다.

필수 변경:
- 킬 스위치의 1단계는 결제 해제가 아니라 **앱 차단, 외부 트래픽 차단(방화벽), VM 정지**로 합니다. 정지해도 디스크나 IP 요금은 남을 수 있습니다. 결제 해제는 수동 최후 수단으로만 두고, 직전 백업 확인을 조건으로 합니다.
- 자동 차단용 서비스 계정은 VM 계정과 분리합니다. VM에서 결제 권한을 가지면 안 됩니다.
- KEK 키링과 `BACKUP_KEY`의 **오프라인 사본**(GCP와 Cloudflare 밖, 암호 관리자 또는 오프라인 매체)을 필수로 합니다. GCP 없이 새 머신에서 복원하는 리허설을 개시 전에 한 번 합니다.

## HIGH

**H1. 앱 쪽 "무료 한도 절대 차단"이 ADR에 없고, 지금 설계 방향으로는 한 명이 전체를 멈출 수 있습니다**
- §7은 "(별도 절)"을 가리키지만 그 절이 없습니다. §5 표는 여전히 "과금"이라고 적어 사용자 결정과 모순됩니다.
- 가입이 기본 `open`이고 1인당 워크스페이스 10개(`MAX_OWNED_TENANTS`), 워크스페이스당 저장 1024MB(`datasets.py:46`)입니다. 계정 1개로 R2 10GB를 다 채워 8GB 전역 차단을 일으킵니다.
- `FREE_DAILY_CAP` 2000 / `FREE_PER_USER` 60이라 Google 계정 34개면 하루 AI 무료분이 끝납니다.
- 송신 1GB는 로그인한 사용자가 20MB 데이터셋을 50번 받으면 소진됩니다. 콘솔 `Data.tsx`의 3초 폴링, API 토큰 분당 120회도 큽니다. 익명 트래픽도 송신을 씁니다.
- `ratelimit.take`는 Valkey 장애 때 프로세스 로컬로 떨어지므로 **fail-open**입니다. Valkey 카운터는 재시작이나 퇴출로 0이 됩니다.

필수 변경:
- 절을 작성합니다. 월 누적치의 원본은 **Postgres**에 두고, 차단용 함수는 `take`와 따로 만들어 저장소 오류 때 거부합니다.
- 몫은 **사람(sub) 기준**으로 먼저 걸고 그다음 워크스페이스, 전역 순으로 검사합니다. 워크스페이스를 늘려도 몫이 늘지 않아야 합니다.
- 시작값 제안(측정 후 조정):

| 자원 | 1인당 | 워크스페이스당 | 전역 차단 |
|---|---|---|---|
| R2 저장 | 500MB | 250MB | 8GB |
| 송신/월 | 50MB | 50MB | 700MB에서 다운로드·토큰 API 차단, 850MB에서 로그인·상태만 허용 |
| R2 쓰기 작업 | 전역의 10% | 전역의 5% | 한도의 80% |
| AI 무료/일 | 20 | 20 | 2000 |

- 송신 전역값은 앱 응답 합계가 아니라 **호스트 NIC의 tx 바이트**를 월 누적해 판정합니다. WAL, 지표, 백업, TLS가 빠지면 안 됩니다. 백업용 여유분은 따로 예약합니다.
- 무료 운영 기간의 가입은 `UDCP_SIGNUP=invite`를 기본으로 권합니다.
- 초대 메일(Brevo 일 300통)도 1인 40통이라 8계정이면 소진됩니다. 1인 몫을 낮춥니다.

**H2. Keycloak을 없애면 Valkey 쓰기 권한이 곧 임의 사용자 로그인이 됩니다** (ADR에 없음)
- `session.py`의 봉인 키는 sid에서만 유도됩니다. 공격자가 sid를 직접 골라 블롭을 만들 수 있습니다.
- 지금은 블롭 안의 Keycloak JWT를 매번 검증해 막히지만, 새 값 `{sub, email}`에는 서명이 없습니다.
- 필수: 키 유도를 `HKDF(sid, salt=서버 비밀)`로 바꾸고, 서버 비밀은 KEK와 같은 경로로 **api에만** 제공합니다.

**H3. 직접 만드는 OIDC 검증 목록이 불완전합니다** (§3). 다음을 ADR에 고정합니다.
- 알고리즘 `RS256` 고정. 키는 코드 상수인 Google JWKS에서만 가져옵니다(토큰의 `jku`/`x5u` 무시). authorize, token, JWKS URL도 상수로 두거나, discovery를 쓰면 `issuer` 일치를 검사합니다.
- `require`: `iss, aud, sub, exp, iat, nonce`. `iss`는 두 변형만 허용합니다(PyJWT 2.15.1의 목록 지원을 테스트로 확인). `aud`는 단일 값 `== GOOGLE_CLIENT_ID`, `azp`가 있으면 같아야 합니다. leeway 30초, `iat`가 10분보다 오래되면 거부합니다.
- `email_verified is True`, nonce 상수시간 비교, state와 사전 쿠키 결속, `getdel` 1회 사용, PKCE S256(기존 코드 유지).
- JWKS는 `PyJWKClient` 캐시와 `kid` 회전, timeout을 설정하고, 가져오기에 실패하면 `AUTH.PROVIDER_UNAVAILABLE`로 거부합니다.
- 계정 식별자는 `google:<sub>`뿐입니다. 이메일 자동 연결을 하지 않는 현재 방침은 맞습니다.
- `hd`: 요청 파라미터가 아니라 **클레임**을 검사합니다. Gmail이나 Workspace가 아닌 주소는 `email_verified`여도 현재 소유를 보장하지 않습니다. `UDCP_SIGNUP_ALLOW`의 도메인 항목은 `hd`가 같을 때만 인정합니다.
- 복귀 경로는 `safe_next` 유지(`CONSOLE_URL`을 앞에 붙여 open redirect 없음). redirect_uri는 요청 Host에서 만들지 않습니다.
- 음성 테스트: 잘못된 iss/aud/nonce/alg/kid, 만료, `email_verified=false`, state 재사용, 다른 사전 쿠키.

**H4. 개발 경로와 Bearer 제거의 조건이 더 필요합니다**
- 운영 시작 거부 조건: `UDCP_OIDC_DEV_ISSUER` 존재, `DEV_LOGIN_PASSWORD` 존재, `GOOGLE_CLIENT_ID`/secret 없음(`compose.prod.yaml`은 지금 빈 값 허용), `CONSOLE_URL`이 https가 아님(`SECURE=False`가 되어 `__Host-`가 풀림), 서버 세션 비밀이나 KEK 없음.
- `auth.principal()`: `nx_`가 아닌 Bearer는 **401**로 처리합니다. 쿠키로 조용히 넘어가지 않습니다. `verify_access`, `_jwks`(API 토큰용), `Principal.token`, `/auth/backchannel-logout` 공개 라우트를 삭제합니다. 임의 JWT가 401인 테스트를 둡니다.
- `session.start(identity)`는 HTTP 라우트에서 검증된 콜백과 dev 라우터만 호출합니다.

**H5. 세션 수명 주기**
- ADR의 `volatile-ttl`은 메모리가 차면 로그인 대기 키, rate limit과 무료 카운터, 유휴 세션부터 버립니다. 지금 운영 compose의 `noeviction` + `appendonly`를 **유지**합니다. `/auth/login` 폭주로 24MB가 차지 않도록 로그인 대기 상태는 전체 개수 상한을 두거나 봉인 쿠키로 옮깁니다. OOM 오류는 500이 아니라 fail-closed 코드로 처리합니다.
- 유휴 30분 갱신은 `EXPIRE`/`SET XX`로만 합니다. 일반 `SET`이면 동시 로그아웃 뒤 세션이 **되살아납니다**. TTL은 `min(1800, created+36000-now)`이고 10시간 상한은 값의 `created`로도 검사합니다.
- 사용자 색인 `bff:user:<h(sub)>`: 클라이언트에는 `sha256(sid)`만 보입니다. 끊기는 **호출자 본인 색인에 있을 때만**(`SISMEMBER`) 삭제합니다(IDOR 방지). 죽은 항목 정리, 1인 세션 수 상한, 계정 삭제 때 전부 삭제를 넣습니다.
- 운영자용 "사용자 차단 + 전 세션 종료" 명령이 필요합니다. Keycloak의 계정 비활성화를 대신할 것이 없습니다.
- 쿠키(`__Host-`, HttpOnly, Secure, SameSite=Lax)와 CSRF(`X-CSRF` + `Sec-Fetch-Site`)는 그대로 적절합니다.
- 화면이 열려 폴링하면 유휴 타이머가 계속 연장됩니다. 폴링은 `last_seen`을 갱신하지 않도록 정합니다.

**H6. 백업 폭발 반경**
- `scripts/backup.py`의 `local` 대상은 `S3_*`(앱 버킷 토큰)를 씁니다. S3를 R2로 바꾸기만 하면 **api·worker가 가진 토큰으로 백업 버킷을 쓰고 지우게 됩니다**. P3에서 `local` 대상을 없애고, `restore-check`가 `targets()[0]`을 쓰는 부분도 고칩니다.
- R2 토큰은 버킷 단위로 나눕니다. 쓰기 토큰은 삭제도 가능하므로 **bucket lock**이 필수입니다. R2는 S3 객체 버전 관리를 지원하지 않는 것으로 압니다 `[확인 필요]`.
- 잠금 기간은 `KEEP`/WAL-G 삭제 주기보다 짧게 둡니다(예: 7~14일). 그렇지 않으면 기존 삭제가 실패합니다. 테넌트 삭제의 오프사이트 전파도 그만큼 늦어지므로 처리방침에 적습니다.
- postgres 컨테이너는 WAL-G용으로 백업 토큰과 `BACKUP_KEY`를 갖습니다. "`BACKUP_KEY`를 Secret Manager로"는 호스트 cron과 postgres 전달 방법(C1의 tmpfs)까지 정해야 합니다.
- Cloudflare 계정 MFA를 필수로 합니다. D6의 두 번째 오프사이트(B2)는 켜는 것을 권합니다.
- 옛 KEK 보존: "14일/7일"이 아니라 **가장 오래 남는 사본** 기준입니다. B2에 주 1회 덤프를 `KEEP=14`로 두면 14주입니다. 백업이 멈추면 개수 기준 보존은 더 길어집니다. 규칙은 "남은 백업이 모두 rekey 완료 시점 이후일 때 옛 kid 파기"입니다. 비활성 버전이 무료 6개에 포함되는지 `[확인 필요]`.

**H7. SSH와 호스트** (ADR에 없음)
- 기본 방화벽의 `default-allow-ssh`/`rdp`(0.0.0.0/0)를 삭제합니다. SSH는 IAP TCP 전달(`35.235.240.0/20`)만 허용하고, OS Login + 2단계 인증을 켜며, 프로젝트 전역 SSH 키는 차단합니다.
- `unattended-upgrades`(보안 패치, 새벽 자동 재부팅)를 켜고 이미지 digest 갱신 주기를 정합니다.
- GCP 프로젝트 소유 계정에 하드웨어 키 또는 패스키를 씁니다. Secret Manager 데이터 접근 감사 로그는 기본으로 꺼져 있으니 명시적으로 켭니다.

## MEDIUM

- **M1 컨테이너 강화**: §4가 보완책으로 적은 "non-root·읽기 전용 FS"는 compose에 없습니다(`read_only`, `cap_drop`, `no-new-privileges` 0건, API 이미지만 non-root). P3에 추가합니다. docker socket 마운트는 없습니다(유지). `docker` 그룹은 root와 같다고 문서에 적습니다.
- **M2 CSP**: Caddyfile은 `frame-ancestors 'none'`뿐인데 ADR은 "CSP가 바뀌지 않는다"고만 합니다. `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`와 `Permissions-Policy`를 넣고 화면에서 확인합니다. `auth.` 블록과 `KEYCLOAK_PORT`는 지웁니다.
- **M3 MFA/step-up**: step-up을 D8로 미루면 Google 계정 탈취가 키 교체와 워크스페이스 삭제로 바로 이어집니다. `security-architecture.md` §1의 "운영 MFA 필수"와도 맞지 않습니다. 임시로 위험 작업에 `prompt=login` 재인증을 요구하거나(MFA 증명은 아님), 위험 수용을 명시합니다.
- **M4 R2의 원본 데이터**: `storage.py`는 평문을 올립니다. 테넌트 RAW 데이터(개인정보 가능)가 공급자 측 암호화에만 의존합니다. 앱에서 객체를 봉인할지 결정합니다.
- **M5 감지**: Loki 알림 2개(작업·AI 예기치 않은 오류)가 사라지고 로그인 성공·실패 감사가 없습니다. 지표 카운터로 대체하고 로그인, 세션 끊기 이벤트를 기록합니다.
- **M6 문서 정합**: `security-architecture.md` §1(Keycloak, 15분 토큰)과 §3(운영 KEK는 KMS/Transit), ADR-0010의 access/refresh token 표를 P1·P2에서 같이 개정합니다.

## LOW

- `_NEXT.match`는 `$` 때문에 끝의 개행 하나를 통과시킵니다. `fullmatch`로 바꿉니다(같은 출처라 영향은 작음).
- 콜백의 `hmac.compare_digest(state, …)`는 비ASCII `state`에서 500이 됩니다. bytes로 비교합니다.
- `/auth/logout`에는 `X-CSRF` 검사가 없습니다. 같은 검사를 넣습니다.
- `/api/v1/status`의 R2 HEAD는 15초 캐시가 워커 프로세스별입니다. 작업 수에 포함해 셉니다.

## 개시 전 반드시 참이어야 하는 것

- [ ] 전용 서비스 계정(비밀 단위 권한만). 모든 컨테이너에서 메타데이터 토큰 요청이 실패함을 실제로 확인
- [ ] KEK와 `BACKUP_KEY`의 오프라인 사본이 있고, GCP 없이 복원 리허설 PASS
- [ ] 킬 스위치가 디스크를 지울 수 있는 동작(결제 해제)을 자동 실행하지 않음
- [ ] 한도 차단 절 작성, 1인·워크스페이스 몫 구현. 한 계정이 전역 차단을 못 만든다는 테스트와 저장소 장애 때 거부 테스트 PASS
- [ ] 세션 키에 서버 비밀 결합, `noeviction`, 로그아웃 경합 테스트 PASS
- [ ] OIDC 음성 테스트 PASS(로컬 발급자), Google 실로그인 확인(그 전까지 SKIPPED)
- [ ] 운영에서 개발 값이 있으면 시작 거부, `nx_` 외 Bearer는 401
- [ ] 백업 토큰 분리, `local` 백업 대상 제거, bucket lock, 앱 토큰으로 백업 삭제가 실패함을 확인
- [ ] 공개 포트는 80/443뿐, SSH는 IAP만, 자동 보안 업데이트 켜짐
- [ ] GCP·Cloudflare 계정 MFA, Secret Manager 접근 감사 로그 켜짐
- [ ] 처리방침의 국외 이전과 삭제 지연 문구 반영, 사용자 배포 승인

확인하지 않은 것: `.env`와 `.local`은 읽지 않았고, 테스트나 실제 GCP·R2 호출은 하지 않았습니다. MSSQL·Oracle·Mongo 드라이버의 리디렉션 SSRF는 이번 범위에서 검증하지 않았습니다.
