# 운영 배포 (무료 VM 1대 + docker compose) — ADR-0012 §3~§6

이 문서대로 실제 서버에 배포하는 일은 사용자 승인 후에만 한다(AGENTS.md 규칙 3). 아래 명령은 모두 서버에서 저장소 루트를 기준으로 실행한다.

## 0. 구성

| 무엇 | 어디 | 바깥에서 보이나 |
|---|---|---|
| Caddy(공식 `caddy:2`) + 빌드한 콘솔 | `web` 서비스, `infrastructure/caddy/Caddyfile` | 80/443만 공개. TLS는 Let's Encrypt로 자동 발급·갱신 |
| API, 워커 | `api`, `worker` (`apps/api-server/Dockerfile`) | 아니요. Caddy가 `/api/*`만 넘긴다(API 문서 `/api/v1/docs`는 운영에서 끔) |
| Keycloak | `auth.<도메인>` | 로그인 화면만 공개. `/admin`은 404, 관리 콘솔은 SSH 터널로 |
| Postgres, Valkey, S3, Grafana | compose 네트워크 + 127.0.0.1 | 아니요. SSH 터널로만 |
| OpenBao(Transit, KEK) | `openbao` | 아니요. 포트를 열지 않는다 |

한계: 서버가 한 대라 서버가 멈추면 서비스 전체가 멈춘다. 백업 RPO는 24시간이다(ADR-0012 §4).

## 1. 서버 준비 (처음 한 번)
1. VM을 만든다(예: Oracle Cloud Always Free, Ampere A1 4 OCPU/24GB). 고정 공인 IP를 붙인다. 이 IP가 고객 방화벽에 넣을 출구 IP다(`.env`의 `EGRESS_IPS`).
2. 방화벽은 22(운영자 IP만), 80, 443만 연다.
3. DNS에 `<도메인>`과 `auth.<도메인>` A 레코드를 이 IP로 둔다.
4. Docker Engine과 compose 플러그인을 설치하고, 저장소를 받아 둔다.

## 2. 설정 (.env)
`make env`로 만든 뒤 운영 값으로 바꾼다. `.env`는 커밋하지 않고 서버 밖에 암호화한 사본을 둔다.
- `APP_ENV=production`은 compose가 넣는다. 운영에서는 `UDCP_VAULT_KEYS_*`를 두지 않는다(있으면 API가 시작을 거부한다).
- `UDCP_PUBLIC_HOST=<도메인>`, `ACME_EMAIL=<인증서 알림 받을 주소>`
- `UDCP_TRANSIT_TOKEN`, `UDCP_TRANSIT_KEY=udcp-kek`: 4단계에서 만든다.
- `KEYCLOAK_BFF_CLIENT_SECRET`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GEMINI_API_KEY`, `TOSS_CLIENT_KEY`, `TOSS_SECRET_KEY`
- 메일: `SMTP_HOST`, `SMTP_PORT`, `MAIL_FROM`(초대 메일), `GF_SMTP_HOST`, `GF_SMTP_USER`, `GF_SMTP_PASSWORD`, `GF_SMTP_FROM_ADDRESS`(알림 메일), `UDCP_ALERT_EMAIL`
- 백업: `BACKUP_KEY`(서버 밖에도 보관), 두 번째 저장소 `BACKUP_S3_ENDPOINT`, `BACKUP_S3_BUCKET`, `BACKUP_S3_ACCESS_KEY`, `BACKUP_S3_SECRET_KEY`

## 3. 처음 띄우기
```sh
C="docker compose -f infrastructure/docker/compose.yaml -f infrastructure/docker/compose.prod.yaml --env-file .env"
$C --profile core --profile observability up -d --wait        # DB, Valkey, S3, Keycloak, 관측
$C --profile prod up -d openbao                                  # KMS (봉인 상태로 뜬다)
```

## 4. OpenBao 초기화와 unseal (처음 한 번, 재시작마다 unseal)
```sh
$C exec openbao bao operator init -key-shares=3 -key-threshold=2   # unseal 키 3개와 루트 토큰이 나온다
$C exec openbao bao operator unseal    # 키 2개로 두 번
$C exec -it openbao sh     # 이 셸 안에서만 루트 토큰을 쓴다(명령줄·셸 기록에 남기지 않는다)
  bao login                 # 루트 토큰을 프롬프트에 입력
  bao secrets enable transit && bao write -f transit/keys/udcp-kek
  bao policy write udcp-transit - <<'P'
path "transit/encrypt/udcp-kek" { capabilities = ["update"] }
path "transit/decrypt/udcp-kek" { capabilities = ["update"] }
path "transit/rewrap/udcp-kek"  { capabilities = ["update"] }
P
  bao token create -policy=udcp-transit -period=768h -orphan   # 나온 token을 .env의 UDCP_TRANSIT_TOKEN에
  bao token revoke -self    # 루트 토큰은 초기화 뒤 폐기. 필요하면 unseal 키로 다시 만든다(generate-root)
  exit
```
- API·워커의 토큰은 이 Transit 키의 암호화·복호화·rewrap만 할 수 있다. 주기 토큰이라 한 달 안에 갱신해야 한다(`bao token renew`).
- unseal 키와 루트 토큰은 서버와 저장소에 두지 않는다. 운영자 두 명이 나눠 보관한다.
- 서버가 재시작되면 unseal 전까지 비밀을 쓰는 작업은 실패한다(fail closed). 알림은 API 오류율 규칙으로 온다.

## 5. 마이그레이션, Keycloak 정책, 앱
```sh
$C --profile prod build
set -a; . ./.env; set +a                                 # 마이그레이션 비밀번호는 이 한 번만 컨테이너에 넘긴다
$C --profile prod run --rm -e PG_MIGRATOR_PASSWORD worker alembic upgrade head   # 운영 DB 변경: 실행 전에 사용자 승인
make keycloak-sync                                       # CONSOLE_URL=https://<도메인> 기준으로 redirect URI를 맞춘다
$C --profile prod up -d                                  # api, worker, web
curl -fsS https://<도메인>/api/v1/health
```
- `make keycloak-sync`는 워커용 읽기 전용 클라이언트 `udcp-directory`도 만든다(KEYCLOAK_DIRECTORY_CLIENT_SECRET, `make env`가 생성). 권한은 realm-management/view-users와 kc-admin-api 범위뿐이고, 워커가 6시간마다 Keycloak에서 지워진 계정의 멤버십을 정리한다. 이 비밀은 worker에만 넣는다.
- 회사별 SSO(SAML·OIDC)는 셀프 서비스가 아니다. API는 Keycloak 관리자 권한을 갖지 않으므로(ADR-0010), 고객이 요청하면 운영자가 Keycloak에 identity provider를 추가한다.

## 6. 백업, 복구 리허설, 알림
crontab(서버의 운영 계정):
```
15 3 * * *  cd /srv/udcp && make backup         >> /var/log/udcp-backup.log 2>&1
40 4 1 * *  cd /srv/udcp && make restore-check  >> /var/log/udcp-backup.log 2>&1
```
- 백업은 Postgres(플랫폼 DB, Keycloak DB)를 `pg_dump`로 받아 AES-256-GCM으로 암호화한 뒤 같은 서버 S3와 외부 S3 두 곳에 올린다. 14개를 남긴다.
- 복구 리허설은 최신 백업을 빈 DB에 복원해 마이그레이션 버전과 표 목록을 운영 DB와 비교하고, 끝나면 그 DB를 지운다.
- Grafana 알림 규칙(`infrastructure/monitoring/grafana/provisioning/alerting/`): API 오류율, 워커 정지, 디스크·메모리, 백업 26시간 초과, 복구 리허설 35일 초과, 인증서 14일 내 만료. 받는 곳은 `UDCP_ALERT_EMAIL`.
- Grafana는 `ssh -L 3000:127.0.0.1:${GRAFANA_PORT} <서버>`로 연다.
- 알림 메일 릴레이: `GF_SMTP_HOST`, `GF_SMTP_USER`, `GF_SMTP_PASSWORD`, `GF_SMTP_STARTTLS_POLICY=MandatoryStartTLS`.
- 백업 자격 증명: 외부 S3는 버전 관리(또는 object lock)를 켜고, 백업 전용 키를 쓴다. 같은 서버 S3는 앱과 같은 키라서 앱이 털리면 지워질 수 있다. 그래서 외부 사본이 진짜 백업이다.
- OpenBao 데이터(`baodata`)도 같은 백업에 들어간다(`bao/…tar.enc`). 이 데이터는 unseal 키로 봉인돼 있어, 복구하려면 운영자가 가진 unseal 키가 꼭 있어야 한다.
- 복구 리허설은 복원한 DB에서 저장된 연결 키 하나를 실제로 열어 본다. KEK와 백업이 서로 맞는지 확인하는 단계다.

## 7. KEK 교체
1. OpenBao에서 `bao write -f transit/keys/udcp-kek/rotate`를 실행한다. 같은 이름 안에서 키 버전이 올라간다.
2. `$C --profile prod run --rm worker python -m udcp.rekey`를 실행한다. Transit 행은 매번 최신 버전으로 다시 감싼다.
3. "0 could not be opened"가 나오면 `bao write transit/keys/udcp-kek/config min_decryption_version=<새 버전>`으로 예전 버전을 쓰지 못하게 한다.
4. 키 이름 자체를 바꿀 때는 `UDCP_TRANSIT_KEY`를 바꾸고 API·워커를 재시작한 뒤 2단계를 실행한다.

## 8. 업데이트와 되돌리기
```sh
git pull && UDCP_VERSION=$(git rev-parse --short HEAD) $C --profile prod up -d --build
# 되돌리기: 이전 커밋으로 돌아가 같은 명령. 마이그레이션이 있었다면 백업에서 복원하는 것이 기본이다
```
