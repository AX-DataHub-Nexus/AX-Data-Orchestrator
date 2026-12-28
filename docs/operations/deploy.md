# 운영 배포 (Google Cloud e2-micro 1대 + Cloudflare R2) — ADR-0015 (ADR-0012 §3~§6 개정)

이 문서대로 실제 서버에 배포하는 일은 사용자 승인 후에만 한다(AGENTS.md 규칙 3). **이 절차는 실제 VM에서 아직 한 번도 돌려 보지 않았다(UNTESTED).** 서버 명령은 저장소 루트(`/opt/udcp`)에서 실행한다.

## 0. 구성 (`infrastructure/docker/compose.prod.yaml`, 단독 파일)

| 무엇 | 어디 | 바깥에서 보이나 |
|---|---|---|
| Caddy + 빌드한 콘솔 | `web`, `infrastructure/caddy/Caddyfile` | 80/443만 공개. 같은 출처: `/`는 콘솔, `/api/*`는 API. TLS는 Let's Encrypt 자동, CSP 전체(검토 M2) |
| API, 워커 | `api`, `worker` | 아니요. 둘 다 non-root(10001), 읽기 전용 FS, `cap_drop: ALL` |
| Postgres 17(+WAL-G), Valkey | `postgres`, `valkey` | 아니요. Valkey는 외부 경로가 없는 `backend` 네트워크에만 있다 |
| 지표 에이전트 | `otel-agent`(공식 core collector) | 아니요. `udcp_*` 지표만 Grafana Cloud로 보내고 추적·로그는 버린다 |
| freellmapi(선택) | `--profile freellmapi` | 아니요. 기본은 꺼짐(§9) |
| 파일 | R2 `cdp-product-001`(앱 토큰) | 백업은 R2 `cdp-product-002`(백업 토큰, 버킷 잠금) |

없는 것: Keycloak(Google 로그인을 API가 직접 처리, ADR-0015 §3), OpenBao(KEK는 Secret Manager → 호스트 tmpfs, §4), 로컬 S3, 관측 스택(Grafana Cloud, §6). 로그는 VM의 journald(300M 상한)에만 있다: `journalctl CONTAINER_NAME=udcp-api-1 -n 200`.
한계: 서버가 한 대라 멈추면 전체가 멈춘다. DB RPO는 WAL 1시간(`archive_timeout=3600`), 덤프는 24시간.

## 0a. 메모리 예산 (ADR-0015 "P0 측정 결과" 기준, 로컬 cgroup 모의값이고 실제 e2-micro 값이 아니다)
| 서비스 | 한도 | 근거(P0 최대) |
|---|---|---|
| api | 384m | 6만 행 XLSX가 256m에서 OOM. `WEB_CONCURRENCY=1` |
| worker | 320m | 데이터셋 상한 20MiB에서 315. `UDCP_WORKER_SLOTS=1` |
| postgres | 160m | 118. `shared_buffers=32MB`, `max_connections=40`(db.py 풀이 환경 값이 되면 25) |
| web / otel-agent / valkey | 48m / 48m / 16m | 43 / 23(로컬 실측) / 5. Valkey는 `maxmemory 8mb`, `noeviction`, AOF |
| **합계** | **976MiB** | + OS 약 200(추정). zram 512M + 스왑 파일 1G가 필요하다(`bootstrap.sh`) |
| freellmapi(선택) | 128m | 로컬 쉴 때 약 81. 켜면 1,104MiB라 스왑에 더 기댄다 |

## 0b. 사용자가 직접 할 일 (계정·결제·법적 정보: 에이전트가 대신하지 않는다)
| 무엇 | 메모 |
|---|---|
| GCP 프로젝트 `ax-cdp-product`(생성됨), 결제 연결(D4 승인 후), gcloud 로그인 | §1 명령. 계정에 패스키 또는 하드웨어 키, Secret Manager 데이터 접근 감사 로그 켜기(콘솔 IAM → 감사 로그) |
| Cloudflare R2: 버킷 2개, API 토큰 2개, 버킷 잠금, 계정 MFA | §1c |
| KEK 키링과 `BACKUP_KEY`의 **오프라인 사본**(GCP·Cloudflare 밖) | 검토 C2. 없으면 개시하지 않는다 |
| Google OAuth 클라이언트(웹), 리디렉션 URI `https://<도메인>/api/v1/auth/callback` | `GOOGLE_CLIENT_ID/SECRET`(P2가 코드 반영) |
| Grafana Cloud 무료 스택, UptimeRobot | §6d, §10 |
| 메일 릴레이(Brevo 무료, 일 300통), SPF·DKIM | `SMTP_*` |
| Gemini API 키(운영은 유료 등급, §9) | |
| 운영자 이름(`lib/operator.ts`), 국외 이전 문구 확인(D5) | 처리방침 4항 |

## 1. GCP: VM·서비스 계정·방화벽 (운영자 PC에서. 에이전트는 실행하지 않는다)
```bash
P=ax-cdp-product; R=us-west1; Z=us-west1-b
gcloud config set project $P
gcloud billing projects link $P --billing-account=<결제 계정 ID>     # 사용자 승인(D4) 후
gcloud services enable compute.googleapis.com secretmanager.googleapis.com iap.googleapis.com
# 전용 서비스 계정: 프로젝트 역할 없음, udcp-kek·udcp-session-secret 두 비밀만 읽는다(검토 C1). 기본 Compute 계정은 쓰지 않는다
gcloud iam service-accounts create udcp-vm --display-name="UDCP VM (two secrets, read only)"
SA=udcp-vm@$P.iam.gserviceaccount.com
gcloud secrets create udcp-kek --replication-policy=user-managed --locations=$R
gcloud secrets versions add udcp-kek --data-file=-    # 키링(kid:base64,…)을 붙여 넣고 Ctrl-D. 파일·셸 기록에 남기지 않는다
gcloud secrets add-iam-policy-binding udcp-kek --member=serviceAccount:$SA --role=roles/secretmanager.secretAccessor
# 세션 봉인 비밀(48바이트 난수, api에만 마운트). 값은 화면·파일·셸 기록에 남지 않는다
gcloud secrets create udcp-session-secret --replication-policy=user-managed --locations=$R
head -c 48 /dev/urandom | base64 | gcloud secrets versions add udcp-session-secret --data-file=-
gcloud secrets add-iam-policy-binding udcp-session-secret --member=serviceAccount:$SA --role=roles/secretmanager.secretAccessor
# 고정 IP: sslip.io 도메인과 고객 방화벽용 출구 IP가 이 주소다(사용 중 IPv4 요금이 무료에 드는지 확인 필요)
gcloud compute addresses create udcp-ip --region=$R
gcloud compute instances create udcp --zone=$Z --machine-type=e2-micro \
  --image-family=debian-12 --image-project=debian-cloud --boot-disk-size=30GB --boot-disk-type=pd-standard \
  --address=udcp-ip --tags=udcp --service-account=$SA --scopes=cloud-platform \
  --metadata=enable-oslogin=TRUE,block-project-ssh-keys=TRUE --shielded-secure-boot
# 방화벽: 80/443만 공개, SSH는 IAP 대역만(검토 H7)
gcloud compute firewall-rules delete default-allow-ssh default-allow-rdp --quiet
gcloud compute firewall-rules create udcp-web --allow=tcp:80,tcp:443,udp:443 --target-tags=udcp
gcloud compute firewall-rules create udcp-ssh-iap --allow=tcp:22 --source-ranges=35.235.240.0/20 --target-tags=udcp
gcloud compute addresses describe udcp-ip --region=$R --format='value(address)'   # → 도메인에 넣을 IP
gcloud compute ssh udcp --zone=$Z --tunnel-through-iap
```
- `--scopes=cloud-platform`은 Secret Manager가 요구한다(확인 필요). 권한 제한은 IAM(비밀 하나)으로만 된다. 컨테이너는 메타데이터 서버에 닿지 못한다(§1b의 raw PREROUTING 규칙).
- OS Login 2단계 인증: 조직이 있으면 `enable-oslogin-2fa=TRUE`도 넣는다(개인 계정은 Google 계정 2단계 인증으로 대신).
- 지출 차단 스위치(예산 → VM 정지·방화벽 차단)는 `infrastructure/gcp/billing-killswitch/README.md`. 고정 IP는 VM이 멈춰도 요금이 남을 수 있다(확인 필요).

## 1b. VM 준비 (VM 안에서, 처음 한 번)
```sh
sudo git clone <저장소> /opt/udcp && cd /opt/udcp
sudo install -d -m 0700 /etc/udcp && echo 'GCP_PROJECT=ax-cdp-product' | sudo tee /etc/udcp/secrets.env >/dev/null
sudo infrastructure/gcp/vm/bootstrap.sh
```
`bootstrap.sh`가 하는 일: Docker Engine(docker.com 저장소)과 compose 플러그인, journald 로그 드라이버와 300M 상한, zram 512M + 스왑 1G, 코어 덤프 끔, unattended-upgrades(04:00 KST 자동 재부팅), SSH 비밀번호 로그인 끔, `udcp-metadata-block`(Docker보다 먼저 raw PREROUTING에서 169.254.169.254 차단, DNS 53만 허용, 실패하면 Docker가 뜨지 않음), `udcp-secrets`(부팅 때 KEK를 `/run/udcp/kek`, 세션 비밀을 `/run/udcp/session_secret`에 0400·uid 10001로), `udcp-app`(그 뒤에 compose up), `udcp-nic.timer`(송신 계수, §6c). 끝에 "컨테이너에서 메타데이터 요청 실패, DNS 성공"을 검사한다(`infrastructure/gcp/vm/check-metadata.sh`). 앱을 띄운 뒤에는 `sudo make verify-prod`(실행 중인 `udcp-api-1` 안에서 같은 검사, 다른 컨테이너는 `CONTAINER=`)를 한다. **재부팅 뒤와 `systemctl restart docker` 뒤에도 한 번 더 한다**(검토 C1.3). GCE가 아닌 곳에서는 SKIPPED가 찍힌다(`make verify`에도 들어 있다).
- `docker` 그룹은 root와 같다. 운영 계정을 넣지 말고 `sudo docker`로 쓴다.
- 이미지 갱신: 한 달에 한 번 `git pull` 후 §8(고정 digest를 올리는 커밋으로).

## 1c. Cloudflare R2 (대시보드)
1. 버킷 `cdp-product-001`(앱), `cdp-product-002`(백업). 위치 힌트는 고르지 않거나 가능한 곳(확인 필요).
2. API 토큰 2개(검토 H6): **앱** = Object Read & Write, `cdp-product-001`만 → `S3_ACCESS_KEY/S3_SECRET_KEY`. **백업** = Object Read & Write, `cdp-product-002`만 → `BACKUP_S3_ACCESS_KEY/BACKUP_S3_SECRET_KEY`. 앱 토큰으로 백업 버킷이 거부되는지 한 번 확인한다.
3. `cdp-product-002`에 버킷 잠금 규칙(보존 7~14일, 덤프 `KEEP`·WAL-G 삭제 주기보다 짧게).
4. 엔드포인트 `https://<계정 ID>.r2.cloudflarestorage.com` → `R2_ENDPOINT`, `BACKUP_S3_ENDPOINT`. 계정 MFA를 켠다.

## 2. 설정 (서버의 `.env`, 600 권한, 커밋하지 않음, 값은 문서·채팅에 쓰지 않는다)
`make env`로 만든 뒤 운영 값으로 바꾼다. compose가 빈 필수 값을 거부한다(`${…:?}`).
- `APP_ENV=production`(호스트의 `make backup`이 읽는다), `UDCP_FREE_TIER_GUARD=on`. `UDCP_VAULT_KEYS_*`는 두지 않는다(있으면 시작 거부).
- 도메인: `UDCP_PUBLIC_HOST=ax-cdp-product.<고정 IP>.sslip.io`(§1에서 IP가 생긴 뒤 채운다), `ACME_EMAIL`.
- DB·캐시: `PG_DATABASE`, `PG_ADMIN_USER`, `PG_ADMIN_PASSWORD`, `PG_APP_PASSWORD`, `PG_READER_PASSWORD`, `PG_MIGRATOR_PASSWORD`, `PG_SYSTEM_PASSWORD`, `VALKEY_PASSWORD`
- R2: `R2_ENDPOINT`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`(앱), `BACKUP_S3_ENDPOINT`, `BACKUP_S3_BUCKET=cdp-product-002`, `BACKUP_S3_ACCESS_KEY`, `BACKUP_S3_SECRET_KEY`, `BACKUP_S3_REGION=auto`, `WALG_S3_PREFIX=s3://cdp-product-002/walg`, `BACKUP_KEY`
- 로그인(P2): `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`. 지표: `GRAFANA_OTLP_ENDPOINT`, `GRAFANA_OTLP_AUTH`(§6d)
- 그 밖: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM`, `GEMINI_API_KEY`, `UDCP_SIGNUP_ALLOW`, `EGRESS_IPS=<고정 IP>`, 선택 `TOSS_*`, `FREELLMAPI_ENCRYPTION_KEY`
- KEK는 `.env`에 없다. Secret Manager `udcp-kek` → `/run/udcp/kek`(§1b). 확인: `sudo test -s /run/udcp/kek && echo ok`(내용을 출력하지 않는다).

## 3. 처음 띄우기
```sh
C="sudo docker compose -f infrastructure/docker/compose.prod.yaml --env-file .env"
$C config -q && $C build                                  # e2-micro에서 빌드가 느리면 다른 곳에서 빌드해 옮긴다
$C up -d --wait postgres valkey
set -a; . ./.env; set +a                                  # 마이그레이션 비밀번호는 이 한 번만 컨테이너에 넘긴다
$C run --rm --no-deps -e PG_MIGRATOR_PASSWORD worker alembic upgrade head   # 운영 DB 변경: 실행 전에 사용자 승인
$C up -d
curl -fsS https://$UDCP_PUBLIC_HOST/api/v1/health
```
- 주의(P0 발견): 빈 DB에서 마이그레이션 0025가 `tenant context missing`으로 실패한다. 개시 전에 코드에서 고친다.
- 주의: `roles.psql`의 keycloak 줄은 P2가 지운다. 그 전에는 빈 볼륨의 첫 기동(initdb)이 `KEYCLOAK_DB_PASSWORD` 없음으로 실패한다.

## 4. KEK (Secret Manager → tmpfs, ADR-0015 §4, 검토 C1)
- 부팅 때 호스트의 `udcp-secrets.service`(`infrastructure/gcp/secrets/fetch-kek.sh`)가 `udcp-kek` 최신 버전을 받아 `/run/udcp/kek`(tmpfs, 0400, uid 10001)에 쓴다. compose가 이 파일만 api·worker에 읽기 전용으로 넣는다(`UDCP_KEK_FILE`). 파일이 없으면 compose가 시작을 거부한다.
- 컨테이너는 메타데이터 서버에 닿지 못한다(`udcp-metadata-block.service`). 평문 KEK는 api·worker 메모리에 있다: api 침해 = DB 접근 범위 안의 모든 비밀 복호화. 코어 덤프는 끄지만 디스크 스왑에는 내려갈 수 있다.
- 같은 서비스가 세션 봉인 비밀 `udcp-session-secret`을 `/run/udcp/session_secret`(api에만 마운트, `UDCP_SESSION_SECRET_FILE`)에 쓴다. 32바이트 미만이면 쓰지 않는다. 바꾸면 모든 로그인 세션이 끊긴다. 오프라인 사본은 필요 없다(새로 만들면 된다).
- 키링과 `BACKUP_KEY`의 오프라인 사본을 반드시 둔다(검토 C2).

## 5. 앱 업데이트 전 확인
- `$C ps`에서 모두 healthy, `journalctl -u udcp-secrets -u udcp-metadata-block -b`에 오류 없음.
- 메모리: `sudo docker stats --no-stream`, `swapon --show`. P0 추정과 크게 다르면 ADR-0015에 실측을 적는다.

## 6. 백업, 복구 리허설, 알림
crontab(root, `sudo crontab -e`: docker 그룹을 쓰지 않는다):
```
P="docker compose -f infrastructure/docker/compose.prod.yaml --env-file .env"
15 3 * * *  cd /opt/udcp && make backup        COMPOSE="$P" >> /var/log/udcp-backup.log 2>&1
40 4 1 * *  cd /opt/udcp && make restore-check COMPOSE="$P" >> /var/log/udcp-backup.log 2>&1
```
- 백업은 플랫폼 DB를 `pg_dump`로 받아 AES-256-GCM으로 암호화한 뒤 백업 버킷(`BACKUP_S3_*`, `cdp-product-002`, 백업 토큰) 한 곳에만 올린다. 14개를 남긴다. 앱 토큰(`S3_*`)은 앱 버킷을 읽는 데만 쓴다(검토 H6). `BACKUP_S3_ENDPOINT`는 https만 받는다(운영이 아닐 때만 `http://127.0.0.1` 리허설 허용).
- **데이터셋 파일**(앱 버킷 `S3_BUCKET_RAW`의 `raw/`, `data/`)은 백업 버킷에 `obj/<원래 키>.enc`로 올린다. 파일마다 `BACKUP_KEY`로 봉인하고, 키 이름이 AAD라 파일을 바꿔치기할 수 없다. 객체는 한 번 쓰면 바뀌지 않으므로 외부에 이미 있는 키는 건너뛴다(증분). 첫 실행은 전체를 올려 오래 걸릴 수 있다.
- 서버에서 지워진 파일(보존 기간 정리, 워크스페이스 삭제)은 외부 사본에서도 지운다. 삭제 요청이 백업에 남지 않게 하려는 것이다. 단, 한 번에 외부 사본의 10%(최소 10개)를 넘게 지워야 하면 아무것도 지우지 않고 백업 실패로 남긴다. 실수나 공격으로 원본이 비었을 때 백업까지 비우지 않기 위해서다. 의도한 대량 삭제였다면 확인한 뒤 외부 버킷에서 직접 지운다.
- `BACKUP_S3_ENDPOINT`가 없으면 `backup`·`restore-check` 전체가 SKIPPED이고, 운영(`APP_ENV=production`)에서는 실패다.
- 무료 한도: R2에 올리는 모든 요청(덤프, 데이터셋 파일, WAL-G 기본 백업 크기)을 이번 실행에서 이미 올린 양과 합쳐 저장 상한과 비교한다(첫 전체 복사가 상한을 넘지 않게, 보안 검토 H-2).
- 복구 리허설은 최신 백업을 빈 DB에 복원해 마이그레이션 버전과 표 목록을 운영 DB와 비교하고, 끝나면 그 DB를 지운다. 이어서 외부의 데이터셋 파일 하나를 무작위로 내려받아 봉인을 풀고, 운영 객체와 SHA-256이 같은지 본다(원본이 이미 지워졌으면 열리는지만 본다).
- 전체 복원(서버를 잃었을 때): 새 서버에서 §1~§5를 한 뒤 DB 덤프를 `pg_restore`하고(또는 §6b PITR), `obj/` 아래 파일을 내려받아 봉인을 푼 뒤 원래 키(`obj/`와 `.enc`를 뺀 이름)로 앱 버킷에 올린다. shortcut: 이 대량 복원 명령은 아직 스크립트가 없다(`backup.py`의 `unseal`을 쓰는 짧은 루프면 된다). 첫 실제 장애 전에 만든다.
- 알림은 Grafana Cloud에서 받는다(§6d).
- 백업 자격 증명: R2 백업 토큰은 `cdp-product-002`만 쓸 수 있고 버킷 잠금이 켜져 있다(§1c). api·worker에는 백업 토큰이 없다. 원본과 백업이 같은 Cloudflare 계정이라는 한계는 남는다(ADR-0015 §5, D6).
- 운영(`APP_ENV=production`)에서는 외부 저장소 미설정을 백업 실패로 처리한다(성공 표시를 남기지 않으니 '백업 26시간 초과' 알림이 온다).
- 복구 리허설은 복원한 DB에서 저장된 연결 키 하나를 실제로 열어 본다. KEK와 백업이 서로 맞는지 확인하는 단계다.

## 6b. PITR: WAL 아카이빙(WAL-G)
- **자체 운영 Postgres(compose)에만 해당한다.** Neon을 쓰면 Neon의 시점 복구를 쓴다: 무료 플랜은 최대 6시간, 프로젝트당 변경 이력 1GB까지(neon.com/docs/introduction/plans, 2026-12-28 확인). 6시간보다 오래된 시점은 매일 덤프(§6)로만 되돌릴 수 있다.
- 운영 Postgres는 공식 `postgres:17.12` 이미지에 WAL-G 바이너리(v3.0.10, GitHub 릴리스, sha256 고정, amd64·arm64)만 더한 이미지다(`infrastructure/docker/postgres.Dockerfile`). Postgres 설정·버전은 개발과 같다.
- `.env`에 `WALG_S3_PREFIX=s3://<BACKUP_S3_BUCKET>/walg`를 넣으면 켜진다. 저장소와 자격 증명은 `BACKUP_S3_*`를 그대로 쓰고, WAL과 기본 백업은 `BACKUP_KEY`로 암호화한다(libsodium). `BACKUP_KEY`가 없으면 WAL을 보내지 않고 실패한다(평문으로 내보내지 않는다).
- 비어 있으면 PITR은 꺼지고 `make backup`·`restore-check`가 `pitr: SKIPPED`를 찍는다. 이때 DB RPO는 덤프 기준 24시간이다.
- 동작: Postgres가 WAL 세그먼트를 다 쓰거나 1시간이 지나면(`archive_timeout=3600`, 송신 1GB 때문, ADR-0015 §2) `walg-archive`로 올린다 → **RPO 약 1시간**. `make backup`이 매일 기본 백업(`wal-g backup-push`)을 하나 만들고 7개를 남긴다(그보다 오래된 WAL도 같이 지워진다 → 7일 안의 시점으로 되돌릴 수 있다).
- 외부 저장소가 안 될 때는 Postgres가 WAL을 지우지 않고 계속 다시 보낸다. 데이터는 잃지 않지만 디스크가 차므로 '디스크 여유 10% 미만' 알림을 본다. 오래 끊긴다면 `WALG_S3_PREFIX`를 비우고 postgres를 재시작해 아카이빙을 멈출 수 있다(그동안 PITR 없음).
- 켜는 순서: `.env`에 값 → `$C build postgres && $C up -d postgres`(재시작 한 번) → `make backup COMPOSE="$C"`로 첫 기본 백업. 기본 백업이 생기기 전에는 PITR이 되지 않는다.
- **e2-micro 주의(미검증)**: `walg-pitr-check`는 postgres 컨테이너(160m) 안에 임시 Postgres를 하나 더 띄운다. 그래서 `shared_buffers=16MB`, `max_connections=5`, `hot_standby=off`, `autovacuum=off`로 아주 작게 띄운다. VM에서 실제로 돌려 본 적은 없다. 첫 `restore-check` 때 `docker stats`와 `journalctl -k | grep -i oom`을 본다. OOM이 나면 리허설을 다른 머신에서 한다.
- 복구 리허설(`make restore-check`)은 운영 DB에서 지금 시각을 잡고 WAL을 넘긴 뒤(`pg_switch_wal`), 최신 기본 백업과 WAL로 컨테이너 안에 임시 Postgres를 띄워 그 시각까지 복구하고 마이그레이션 버전을 읽은 뒤 지운다(`walg-pitr-check`). DB 크기만큼 디스크를 잠깐 더 쓴다.

특정 시점으로 실제 복구할 때(운영 DB 변경: 사용자 승인 필요. 먼저 스테이징 §8b에서 한 번 해 본다):
```sh
$C stop api worker && $C stop postgres               # 쓰기를 멈춘다
V=$(docker volume ls -q | grep '_pgdata$' | grep -v staging)          # 운영 데이터 볼륨 이름 확인(보통 udcp_pgdata)
docker run --rm -v $V:/d -v /srv/udcp-pgdata-copy:/out alpine tar -C /d -cf /out/before-pitr.tar .   # 지금 상태 보관
# 볼륨 비우기 → 기본 백업 받기 → recovery.signal (복구 컨테이너 한 번)
$C run --rm --no-deps --entrypoint sh postgres -c 'find "$PGDATA" -mindepth 1 -delete && wal-g backup-fetch "$PGDATA" LATEST \
  && touch "$PGDATA/recovery.signal" && chown -R postgres:postgres "$PGDATA" && chmod 700 "$PGDATA"'
# <시각> 예: 2026-12-28 13:05:00+09. 이 시각 뒤에 커밋된 거래가 WAL에 있어야 복구가 끝난다
$C run --rm --no-deps -d --name udcp-pitr postgres postgres -c "restore_command=wal-g wal-fetch %f %p" \
  -c "recovery_target_time=<시각>" -c recovery_target_action=promote -c archive_mode=off
docker logs -f udcp-pitr      # "database system is ready to accept connections"(read-only 아님)가 나오면 Ctrl-C
docker stop udcp-pitr && $C up -d postgres && $C up -d api worker
```
- 복구한 뒤 첫 `make backup`으로 새 기본 백업을 만든다(타임라인이 바뀌었다). 문제가 생기면 `before-pitr.tar`를 볼륨에 되돌린다.
- 리허설(`walg-pitr-check`)과 같은 단계를 쓰지만, 이 실제 복구 절차 자체는 자동 테스트가 없다.

## 6c. 무료 한도 차단 (ADR-0015 §8, 사용자 결정 2026-12-28)
운영은 어떤 무료 플랜도 넘지 않는다. 앱이 한도의 약 80%에서 미리 거절한다(`udcp/freetier.py`). 값은 모두 확인 필요(가입 시 공식 페이지).
- 켜기: compose.prod.yaml에 `UDCP_FREE_TIER_GUARD: "on"`이 있다. `make backup`은 호스트에서 `.env`를 읽으므로 운영 `.env`에도 `UDCP_FREE_TIER_GUARD=on`을 넣는다.
- 기본 차단값(`.env`로 조정):

| 변수 | 기본 | 뜻 |
|---|---|---|
| `UDCP_FREE_R2_CLASS_A` / `_CLASS_B` | 800000 / 8000000 | 월 R2 작업 수(사람 10%, 워크스페이스 5%는 A만) |
| `UDCP_FREE_R2_STORAGE_GB` | 8 | 데이터셋 전체 + R2 백업 버킷 |
| `UDCP_FREE_STORAGE_PERSON_MB` / `UDCP_STORAGE_QUOTA_MB` | 500 / 250 | 사람 / 워크스페이스 저장 |
| `UDCP_FREE_EGRESS_SOFT_MB` / `_MB` / `_RESERVE_MB` | 700 / 850 / 900 | 내려받기·토큰 중단 / health·로그인만 / 백업 예비 |

- 호스트 NIC 계수: `bootstrap.sh`가 `udcp-nic.timer`를 설치한다(인터페이스는 기본 경로의 장치, 보통 `ens4`). 확인: `cat /run/udcp-nic/tx_bytes`.
  워커는 30초마다 이 값을 읽어 달별로 누적한다. 파일이 없으면 워커 로그에 `nic_tick failed`가 반복되고 `udcp_sweep_errors`가 올라간다. 그대로 두지 않는다.
- 사용량 보기: `$C exec worker python -m udcp.admin usage`. 지표는 `udcp_free_<카운터>_ratio`이며, Grafana 경보는 0.9에 둔다.
- 한도에 닿으면 콘솔과 API는 "이번 달 무료 사용 한도에 도달해 잠시 멈췄어요. 다음 달 1일에 자동으로 다시 열립니다."(`RATE.FREE_TIER_REACHED`, 503)를 받는다. 다음 달이 되면(R2 UTC, 송신 UTC-8) 자동으로 다시 열린다. 수동 초기화 명령은 두지 않는다.
- 백업이 한도에 닿으면 `backup: SKIPPED (무료 한도 …)`, 종료 코드 2를 남기고 last_ok를 남기지 않는다. 그러면 백업 경보가 울린다.
- GCP 지출 차단 스위치: `infrastructure/gcp/billing-killswitch/README.md`. 비용이 0보다 크면 방화벽으로 막고 VM을 정지한다. 결제 사용 중지는 수동 최후 수단이다.

## 6d. 지표와 알림: Grafana Cloud 무료 (ADR-0015 §5, P4)
- 경로: api·worker → `otel-agent`(VM 안, 48m) → Grafana Cloud OTLP. `infrastructure/monitoring/otel-agent.yaml`이 `udcp_*` 지표만 내보내고 **추적·로그는 VM 안에서 버린다**(P0: 쉴 때만 월 약 115MB). 지표는 300초 간격이라 월 약 25~35MB(P0 추정). 무료 한도(지표 1만 시리즈, 14일 보존)는 확인 필요. 시리즈는 수십 개다.
- 설정: Grafana Cloud 스택 → OpenTelemetry(OTLP) 타일에서 엔드포인트와 instance ID 확인 → Access Policy 토큰(`metrics:write`만) 발급.
  `.env`: `GRAFANA_OTLP_ENDPOINT=<엔드포인트>`, `GRAFANA_OTLP_AUTH=<base64("instance ID:토큰")>`. 토큰은 `.env`에만 둔다.
- 알림 규칙: `infrastructure/monitoring/grafana/provisioning/alerting/rules.yaml`을 Grafana Cloud(Alerting → 가져오기)에 넣는다. `datasourceUid: prom`을 스택의 Prometheus 데이터 소스 UID(보통 `grafanacloud-prom`)로 바꾸고, Loki 기반 규칙 2개(작업·AI 예기치 않은 오류)는 뺀다(로그를 보내지 않는다). 모든 규칙의 "No data" 상태를 Alerting으로 둔다(VM이나 에이전트가 죽으면 지표가 끊긴다). 받는 곳은 `UDCP_ALERT_EMAIL`.
- 로그는 SSH로 본다: `journalctl CONTAINER_NAME=udcp-worker-1 --since -1h`. 로컬 개발의 관측 스택(`compose.yaml` observability 프로필, `otel-collector.yaml`)은 그대로다.
- 비용 알림: GCP 예산 $1(메일)과 지출 차단 스위치(`infrastructure/gcp/billing-killswitch/`), Cloudflare R2 사용량 알림.

## 7. KEK 교체 (ADR-0015 §4)
1. `gcloud secrets versions add udcp-kek --data-file=-`로 `k2:<새>,k1:<옛>`을 추가한다(운영자 PC).
2. VM에서 `sudo systemctl restart udcp-secrets && $C restart api worker`.
3. `$C run --rm worker python -m udcp.rekey` → "0 could not be opened" 확인.
4. `k2:<새>`만 든 버전을 추가하고 2를 반복한다. 오프라인 사본에는 새 키를 더하되 옛 kid는 남긴다(5와 같은 기한까지).
5. 옛 버전은 비활성화만 한다. 남은 백업이 모두 rekey 이후 것이 될 때까지 파기하지 않는다(검토 H6).

## 8. 업데이트와 되돌리기
```sh
git pull && export UDCP_VERSION=$(git rev-parse --short HEAD)
$C build
make backup COMPOSE="$C"                                 # 마이그레이션 전에 되돌릴 지점을 만든다
set -a; . ./.env; set +a
$C run --rm --no-deps -e PG_MIGRATOR_PASSWORD worker alembic upgrade head   # 새 마이그레이션이 없으면 그대로 끝난다
$C up -d
# 되돌리기: 이전 커밋으로 돌아가 같은 명령. 마이그레이션이 있었다면 백업에서 복원하는 것이 기본이다
```

### 8a. 마이그레이션 규칙: expand → contract
배포 중에는 이전 버전 API·워커와 새 스키마가 몇 분 같이 돈다. 되돌리기도 이전 코드가 새 스키마에서 돌아야 가능하다. 그래서:
1. **expand**(이번 배포): 열·표·인덱스를 **추가만** 한다. 새 열은 nullable이거나 기본값이 있다. 이름 바꾸기는 "새 열 추가 + 두 곳에 쓰기"로 한다. 큰 표 인덱스는 `CREATE INDEX CONCURRENTLY`.
2. 코드 배포: 새 코드는 옛 열과 새 열을 모두 견딘다. 필요한 백필은 워커 작업이나 별도 배치로 나눠서 한다(마이그레이션 안에서 큰 UPDATE 금지).
3. **contract**(다음 배포 이후, 되돌릴 일이 없다고 확인한 뒤): 옛 열·표를 지우고 NOT NULL을 건다.
- 한 마이그레이션에서 열 삭제·이름 변경·타입 변경을 하지 않는다. 리뷰에서 이 규칙을 어긴 마이그레이션은 막는다.
- 상태 열은 상태 머신으로만 바꾼다(AGENTS.md 규칙 4). 데이터 마이그레이션도 예외가 아니다.

### 8b. 스테이징 리허설 (같은 VM, 두 번째 compose 프로젝트)
**e2-micro(1GB)에서는 하지 않는다.** 운영 덤프를 개발 PC나 임시 머신으로 가져와 아래 절차를 돌린다(덤프는 `BACKUP_KEY`로 봉인돼 있다). 아래는 큰 VM 시절 절차다.
마이그레이션이 있는 배포 전에, 운영 백업을 복원한 별도 Postgres에서 새 마이그레이션을 먼저 돌려 본다. 운영 스택은 건드리지 않는다(다른 프로젝트 이름 → 다른 볼륨·네트워크, 다른 포트, Postgres만, 메모리 1GB).
```sh
S="docker compose -p udcp-staging -f infrastructure/docker/compose.yaml -f infrastructure/docker/compose.staging.yaml --env-file .env"
PG_PORT=15499 $S --profile core up -d --wait postgres
# 최신 운영 덤프를 새 DB udcp_rehearsal에 복원 (COMPOSE에 udcp-staging이 없으면 스크립트가 거부한다)
(cd apps/api-server && set -a && . ../../.env && set +a && COMPOSE="$S" PYTHONPATH=. uv run python ../../scripts/backup.py restore-latest udcp_rehearsal)
# 새 버전 이미지로 마이그레이션 (운영 DB가 아니라 스테이징 네트워크의 postgres)
set -a; . ./.env; set +a
docker run --rm --network udcp-staging_default -e APP_ENV=staging -e PG_HOST=postgres -e PG_PORT=5432 \
  -e PG_DATABASE=udcp_rehearsal -e PG_MIGRATOR_PASSWORD udcp-api:$UDCP_VERSION alembic upgrade head
# 걸린 시간을 적고, 잠금이 길었는지 본다. 되돌리기 리허설이 필요하면 alembic downgrade -1
PG_PORT=15499 $S down -v      # 스테이징 프로젝트의 볼륨만 지운다. -p udcp-staging을 꼭 확인한다
```
- 실패하면 운영 배포를 멈춘다. 성공 시간이 1분을 넘으면 운영에서는 점검 시간을 공지한다.
- 메모리: 스테이징은 Postgres 1GB 한도만 더한다. 운영 한도 합계(9.75GiB)에 더해지므로 VM 메모리를 확인하고, 사용량이 적은 시간에 하고, 끝나면 바로 내린다. 넉넉하지 않으면 관측 스택을 잠시 멈춘다(`$C --profile observability stop prometheus loki tempo grafana otel-collector`, 약 1.9GB).
- 앱 전체(로그인·콘솔)를 스테이징에서 띄우는 것은 이 VM 크기로는 하지 않는다.

## 9. AI 데이터 처리: 운영자 확인표 (P0-5)
- [ ] 운영 `.env`의 `GEMINI_API_KEY`는 **결제가 연결된 유료 등급 프로젝트** 키다. 무료 등급은 Google이 입력과 출력을 제품 개선에 쓰고 사람이 검토할 수 있다(Gemini API 추가 약관). 무료 등급 키는 운영에 넣지 않는다.
- [ ] `UDCP_AI_FREELLMAPI_URL`, `FREELLMAPI_API_KEY`는 운영에 두지 않는다. compose.prod는 기본이 빈 값이고 `freellmapi` 서비스도 프로필로 꺼져 있다(켜려면 `--profile freellmapi`, URL `http://freellmapi:3001/v1`, 포트 공개 없음, 128m). 이 라우터는 여러 무료 공급자로 요청을 돌리므로, 어느 나라 어느 회사로 가는지와 학습에 쓰이는지를 처리방침에 적을 수 없다.
- [ ] `UDCP_AI_FREE_MODEL`은 `gemini:`로 시작한다(기본값 `gemini:gemini-3.5-flash-lite`).
- [ ] 워크스페이스가 자기 AI 키를 등록하면 그 공급자와의 관계는 고객 책임이다. 처리방침에 그렇게 적혀 있는지 본다.
- [ ] 처리방침 '4. 처리 위탁과 국외 이전' 표가 아래와 맞는지 본다. 바꿀 때는 `apps/control-center/src/pages/site/Legal.tsx`의 표에 붙여 넣는다(프런트엔드 담당이 반영).

붙여 넣을 행(받는 곳 / 내용 / 국가):
```
['Google LLC', '에이전트와 데이터 가공의 AI 처리(Gemini API 유료 등급: 대화 내용과, 개인정보로 보이는 값을 가린 조회 결과). 이용자가 요청할 때만 보내며, Google은 이 내용을 모델 학습에 쓰지 않습니다', '미국'],
['Google LLC', '서비스 서버와 데이터베이스 운영(Google Cloud Compute Engine, us-west1)', '미국'],
['Cloudflare, Inc.', '데이터셋 파일과 암호화한 백업 사본 보관(R2)', '미국 등 Cloudflare 데이터센터 소재국'],
['Sendinblue SAS(Brevo)', '가입 확인·초대·알림 메일 발송(이메일 주소, 메일 본문)', '프랑스'],
```
표 다음 문단:
```
국외 이전의 근거: 「개인정보 보호법」 제28조의8 제1항 제3호(서비스 제공 계약의 이행을 위한 처리위탁·보관으로서 처리방침에 공개). 이전 시기와 방법: 서비스 이용 시점에 암호화된 네트워크(TLS)로 전송합니다. 보유 기간: 위탁 계약이 끝나거나 회원이 탈퇴할 때까지이며, 백업 사본은 최대 14일 뒤 삭제됩니다. 에이전트와 AI 가공 기능을 쓰지 않으면 Gemini로는 내용이 전송되지 않습니다. 서버 보관과 백업은 서비스 제공에 꼭 필요하므로, 이를 거부하면 서비스를 이용할 수 없습니다.
```
- `Legal.tsx`에는 2026-12-28에 반영했다(국외 이전 세부 표 포함). Neon·Upstash는 쓰지 않는다(ADR-0015 D1·D2). Grafana Cloud에는 개인정보 없는 운영 지표만 간다. 확인 필요(사용자): R2 버킷 위치, Brevo 대신 다른 메일 릴레이를 쓰면 그 회사와 국가로 바꾼다. 법률 문구는 최종적으로 사람(법무 또는 개인정보 담당)이 확인한다.

## 10. 공개 상태 페이지 (UptimeRobot)
- UptimeRobot API 키는 운영자 PC나 비밀 관리 도구에만 둔다. 저장소, `.env`, 서버, 문서, AI 대화에 넣지 않는다. 아래는 웹 화면으로 하는 방법이라 키가 필요 없다.
1. Monitors → New: HTTP(s), URL `https://<도메인>/api/v1/health`, 간격 5분(무료, 월 약 8,600회: TLS 포함 월 수십 MB 송신으로 추정, NIC 계수에 잡힌다), 키워드 모니터를 쓰면 응답에 `ok`가 있는지 본다. 알림 연락처는 `UDCP_ALERT_EMAIL`과 같은 주소 + 운영자 휴대폰 앱.
2. 두 번째 모니터는 두지 않는다(Keycloak 없음).
3. Status pages → New: 이름 "Nexus 상태", 위 모니터. sslip.io 도메인에는 CNAME을 걸 수 없으므로 UptimeRobot 기본 주소(`stats.uptimerobot.com/…`)를 쓴다. 서버가 죽어도 살아 있다.
4. 콘솔·홈페이지의 상태 링크를 그 주소로 둔다(프런트엔드 담당).
- 장애 공지는 상태 페이지의 Announcements에 한국어로 쓴다: 무엇이 안 되는지, 언제부터, 다음 업데이트 시각. 원인 추정이나 내부 정보(IP, 키, 고객 이름)는 쓰지 않는다.

## 11. 기업 고객 증빙: 세금계산서·현금영수증 (수동)
지금은 자동 발행이 없다. 운영자가 토스페이먼츠 상점관리자와 홈택스로 처리한다.
- **카드 결제**: 카드 매출전표가 부가가치세법상 적격 증빙이다. 같은 거래에 세금계산서를 따로 발행하지 않는다(이중 발행). 고객이 요청하면 상점관리자 → 결제 내역에서 해당 건의 매출전표를 내려받아 보낸다.
- **계좌이체·가상계좌 결제**(켠 경우): 고객 요청이 있으면 상점관리자의 현금영수증 메뉴에서 **지출증빙용**(사업자등록번호)으로 발행한다. 개인은 소득공제용(휴대폰 번호).
- **세금계산서가 꼭 필요한 기업**(계좌이체 선결제, 계약서 기반 청구): 홈택스 전자세금계산서로 발행한다. 결제 주문번호(`orderId`)와 워크스페이스 ID를 비고에 적어 대사할 수 있게 한다. 발행 기한은 공급 시기가 속한 달의 다음 달 10일이다.
- 요청 받는 곳: 고객 지원 메일. 받는 정보는 사업자등록번호, 상호, 대표자, 담당자 이메일만. 사업자등록증 사본은 받으면 발행 후 지운다.
- 환불하면 같은 수단으로 취소한다: 카드 결제 취소(매출전표 자동 취소), 현금영수증 취소, 세금계산서는 수정세금계산서.
- 확인 필요(사용자·세무 담당): 상점관리자의 현금영수증 자동 발행 설정 여부, 통신판매업·간이/일반과세자 구분에 따른 발행 의무. 이 절은 운영 절차 메모이며 세무 자문이 아니다.
