# 운영 배포

이 문서대로 실제 계정을 만들거나 배포하는 일은 사용자 승인 후에만 한다(AGENTS.md 규칙 3). 값(비밀번호·키·토큰)은 이 문서·채팅·커밋에 쓰지 않는다. 아래 이름만 쓴다.

## Render + Neon + Pages (ADR-0016, 활성)

**UNTESTED**: 실제 계정에서 아직 한 번도 돌리지 않았다. ADR-0016 P0 측정(메모리·BYPASSRLS·풀러) 전에는 값이 바뀔 수 있다.

구성: 콘솔 Cloudflare Pages `ax-cdp-product` (`/api/*`는 Pages Function이 Render로 넘긴다) → API Render 무료 웹 `ax-cdp-product`(Singapore, `render.yaml`) → Render Key Value `ax-cdp-product-kv`(무료, noeviction) · Neon(Singapore, 0.25 CU 고정) · R2 `cdp-product-001`(앱) / `cdp-product-002`(백업). 백업은 GitHub Actions(`.github/workflows/backup.yml`).

### R1. 계정 (사용자, 모두 MFA·패스키)
Render, Neon, Cloudflare, GitHub, Google Cloud(OAuth 클라이언트만), Brevo, UptimeRobot. 카드는 등록하지 않는다. Cloudflare에 결제 수단이 있는지 확인한다(ADR-0016 D4).

### R2. Neon
1. 프로젝트를 **AWS Singapore(aws-ap-southeast-1)**에 만든다. 컴퓨트 최소=최대 **0.25 CU**.
2. `neondb_owner`로 DB `udcp`를 만든다. 비밀번호는 운영자 암호 관리자에만 둔다.
3. 운영자 PC에서 **직접(non-pooled) 엔드포인트**로 롤 모델을 적용한다. 롤마다 다른 32자 이상 난수 비밀번호(`PG_APP_PASSWORD`, `PG_READER_PASSWORD`, `PG_MIGRATOR_PASSWORD`, `PG_SYSTEM_PASSWORD`, `PG_BACKUP_PASSWORD`)를 셸 환경으로만 넘긴다(인자·파일에 쓰지 않는다).
```bash
psql "postgresql://neondb_owner@<직접 호스트>/udcp?sslmode=require" -v ON_ERROR_STOP=1 -f infrastructure/postgres/init/roles.psql
```
   - "this role cannot grant BYPASSRLS"가 나오면 udcp_system·udcp_backup은 NOBYPASSRLS이고, 다음 단계의 마이그레이션 0035가 대신 `using (true)` 정책을 넣는다.
   - "cannot grant pg_read_all_data" 오류로 멈추면 그 권한을 줄 수 있는 롤로 `GRANT pg_read_all_data TO udcp_backup`을 한 번 실행하고 파일을 다시 돌린다(확인 필요). 백업이 스키마를 통째로 빠뜨리지 않게 일부러 멈춘다.
   - `udcp_backup`은 항상 만들어지고(NOLOGIN), `PG_BACKUP_PASSWORD`가 있을 때만 로그인할 수 있다. 이 파일을 다시 돌릴 때도 그 값을 넘긴다(빠뜨리면 NOLOGIN으로 돌아가 백업이 실패한다).
   - 파일 끝의 검사가 udcp_app·udcp_reader·udcp_migrator가 udcp_system·udcp_backup에 속하거나 superuser·BYPASSRLS이면 오류로 멈춘다.
   - 같은 서버의 다른 DB(`neondb` 등)에는 `REVOKE CONNECT ON DATABASE <db> FROM PUBLIC`을 따로 한다(roles.psql은 `udcp`만 다룬다).
4. 마이그레이션(직접 엔드포인트, `udcp_migrator`): `cd apps/api-server && APP_ENV=production DATABASE_URL_MIGRATOR='postgresql+psycopg://udcp_migrator:<비밀번호>@<직접 호스트>/udcp?sslmode=require' uv run alembic upgrade head`(`make migrate`는 로컬 `.env`를 읽으므로 쓰지 않는다). 빈 DB의 0025 문제(ADR-0016 §5)는 먼저 확인한다.
5. 풀러 연결 문자열 두 개를 만든다(`-pooler` 호스트, `postgresql+psycopg://`, `?sslmode=require&channel_binding=require`): `DATABASE_URL_APP`(udcp_app), `DATABASE_URL_SYSTEM`(udcp_system). 이 둘만 Render에 넣는다. 직접 엔드포인트는 Render에 두지 않는다.

### R3. Cloudflare R2
- 버킷 `cdp-product-001`(앱), `cdp-product-002`(백업, bucket lock 7~14일).
- 토큰 셋: 앱(001 Object Read & Write) → Render `S3_*`. 백업 쓰기(002 Object Read & Write) → GitHub `BACKUP_S3_*`. 백업 원본 읽기(001 Object Read only) → GitHub `SRC_S3_*`.
- Cloudflare 사용량 알림을 켠다.

### R4. Render
1. 저장소를 연결하고 **Blueprint**로 `render.yaml`을 적용한다. 웹 `ax-cdp-product`와 Key Value `ax-cdp-product-kv`가 생긴다. 자동 배포는 끔(`autoDeployTrigger: off`).
2. Blueprint가 묻는 `sync: false` 값을 넣는다: `DATABASE_URL_APP`, `DATABASE_URL_SYSTEM`, `VALKEY_HOST`(KV 내부 URL `redis://red-xxxx:6379`의 `red-xxxx`), `UDCP_ORIGIN_SECRET`(32자 이상 난수), `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `S3_ENDPOINT`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `BREVO_API_KEY`, `MAIL_FROM`, `UDCP_SIGNUP_ALLOW`, `GEMINI_API_KEY`, 무료 AI 키 `GROQ_API_KEY`, `CEREBRAS_API_KEY`, `OPENROUTER_API_KEY`, `MISTRAL_API_KEY`, `COHERE_API_KEY`, `NVIDIA_API_KEY`(9항), 선택 `FIRECRAWL_API_KEY`(9항). 이미 만든 Blueprint에 새 `sync: false` 값은 Dashboard에서 직접 넣는다.
3. 고정 값은 `render.yaml`에 있다: `APP_ENV=production`, `UDCP_INPROCESS_WORKER=1`, `UDCP_WORKER_SLOTS=1`, `WEB_CONCURRENCY=1`, `UDCP_SWEEP_EVERY=3600`, `UDCP_DB_NULLPOOL=1`, `UDCP_MAX_RAW_MB=10`, `UDCP_XLSX_MAX_ROWS=15000`, `UDCP_JSONL_CACHE_MB=16`, `UDCP_SECRET_SOURCE=render`, `UDCP_KEK_FILE=/etc/secrets/udcp_kek`, `UDCP_SESSION_SECRET_FILE=/etc/secrets/udcp_session_secret`, `MAIL_TRANSPORT=brevo`, `UDCP_FREE_TIER_GUARD=on`, `UDCP_FREE_EGRESS_SOFT_MB=3000`, `UDCP_FREE_EGRESS_MB=3500`, `UDCP_FREE_EGRESS_RESERVE_MB=4000`, `CONSOLE_URL`, `S3_REGION=auto`, `S3_BUCKET_RAW=cdp-product-001`, `VALKEY_PORT=6379`. `UDCP_OTLP_URL`은 넣지 않는다(내보내기 끔).
4. **비밀 파일**(Environment → Secret Files, Blueprint로는 못 만든다):
   - `udcp_kek`: KEK 키링 `kid:base64,…`. 환경 변수로 넣지 않는다(시작 거부).
   - `udcp_session_secret`: 48바이트 난수 base64.
   - 이미지의 `udcp` 사용자는 그룹 1000에 있어 읽을 수 있다. 권한이 0440/다른 소유자인지는 P0에서 확인한다.
5. 수동 배포 후 `https://ax-cdp-product.onrender.com/api/v1/livez`가 `{"status":"UP"}`인지, 다른 경로는 `X-Origin-Auth` 없이 404인지 본다.
6. 무료 웹 서비스는 워크스페이스에 **하나만** 깨워 둔다(750시간). 스테이징 서비스를 만들지 않는다.

### R5. Cloudflare Pages
- 프로젝트 `ax-cdp-product`, 루트 `apps/control-center`, 빌드 `npm run build`, 출력 `dist`. 미리보기 배포는 끈다.
- **Production** 환경 변수(암호화): `RENDER_ORIGIN=https://ax-cdp-product.onrender.com`, `ORIGIN_SECRET`(= Render `UDCP_ORIGIN_SECRET`).
- 주소에 접미사가 붙으면 Render `CONSOLE_URL`과 Google 리디렉션 URI를 그 주소로 바꾼다.

### R6. Google OAuth · Brevo · UptimeRobot
- Google 승인된 리디렉션 URI: `https://ax-cdp-product.pages.dev/api/v1/auth/callback`.
- Brevo: 발신 주소(`MAIL_FROM`) 인증, API 키 → `BREVO_API_KEY`. 허용 IP에 Render Singapore 출구 대역(서비스 Connect → Outbound)을 넣는다.
- 가동 확인: `infrastructure/uptime`(Cloudflare Worker cron, 5분). 무료 한도 안이다(cron 1개, 하루 288회).
  1. GitHub → Settings → Developer settings → Fine-grained tokens에서 이 저장소만, Actions 읽기·쓰기 권한으로 토큰을 만든다. 만료일이 지나면 알림이 멈추므로 달력에 적어 둔다.
  2. `cd infrastructure/uptime && npx wrangler deploy && npx wrangler secret put GITHUB_TOKEN` (토큰은 묻는 창에만 붙여 넣는다).
  3. 확인: `PROBE_URL`을 없는 주소로 바꿔 한 번 배포해 GitHub `uptime` 실행이 생기는지 보고, 원래대로 다시 배포한다.
- DB 0043 이후 배포 순서: 백업이 끝난 뒤 migration, 그다음 API. 새 API는 0043 없이 온톨로지 화면이 실패한다. 되돌릴 때는 API만 되돌리고 0043은 둔다. 잠금 시간 초과나 교착이 나면 migration을 다시 실행한다.

### R7. 백업 (GitHub Actions → R2 002)
1. 운영자 PC에서 키 쌍을 만든다. 비밀키는 GitHub에 두지 않는다. 오프라인 사본 두 곳(암호 관리자 + 오프라인 매체).
```bash
cd apps/api-server && PYTHONPATH=. uv run python ../../scripts/backup.py keygen ~/udcp-backup.key   # 0600으로 만들고 BACKUP_PUBKEY=... 를 출력
```
2. GitHub → Settings → Environments → `backup`: 배포 브랜치 **main만**. 비밀: `BACKUP_DSN`(Neon **직접** 엔드포인트, `udcp_backup`, `postgresql://…?sslmode=require`), `BACKUP_PUBKEY`, `BACKUP_S3_ENDPOINT`, `BACKUP_S3_ACCESS_KEY`, `BACKUP_S3_SECRET_KEY`, `SRC_S3_ENDPOINT`, `SRC_S3_ACCESS_KEY`, `SRC_S3_SECRET_KEY`. main 브랜치 보호 + 리뷰 필수(`.github/CODEOWNERS`).
3. Actions → backup → Run workflow로 한 번 돌린다. 매일 18:00 UTC(03:00 KST)에 돈다. 실패(사용량 80% 이상 포함)하면 GitHub가 저장소 소유자에게 메일을 보낸다.
4. **위험**: 공개 저장소에서 60일 동안 활동이 없으면 스케줄이 꺼진다. 상태 점검표에 "Actions 스케줄 켜짐"을 넣고, 꺼졌으면 Actions → backup → Enable.
5. **복구·리허설(운영자 PC, 월 1회)**: 로컬 스택(`make up`)이 scratch DB를 맡는다. 비밀키는 파일 경로로만 넘긴다.
```bash
cd apps/api-server && BACKUP_PRIVKEY_FILE=~/udcp-backup.key PG_DUMP_DSN='<udcp_backup 직접 DSN>' \
  BACKUP_S3_ENDPOINT=... BACKUP_S3_BUCKET=cdp-product-002 BACKUP_S3_ACCESS_KEY=... BACKUP_S3_SECRET_KEY=... \
  PYTHONPATH=. uv run python ../../scripts/backup.py restore-check
```
   - 최신 덤프를 내려받아 비밀키로 열고(UDCPBK2), 로컬 scratch DB에 복원해 Neon 원본과 표·행 수를 비교한 뒤 지운다. 개시 전에는 새 Neon 프로젝트로 복원 리허설을 한 번 한다: **roles.psql을 먼저** 적용하고(롤이 없으면 GRANT·정책 복원이 실패한다) `pg_restore`한다.
   - `backup`과 `restore-check`는 이 롤이 RLS 표를 빈 표로 읽게 되면(BYPASSRLS도 SELECT 정책도 없음) 덤프하지 않고 FAILED로 멈춘다.
   - 예전 UDCPBK1 사본은 `BACKUP_KEY`로 열린다.
   - 6시간 안의 실수는 Neon 시점 복구(PITR)로 되돌린다.
   - **Neon 밖(로컬 PG17 등)으로 복원할 때**: 덤프에 Neon 전용 롤의 기본 권한 2줄(`DEFAULT ACL … DEFAULT PRIVILEGES FOR TABLES|SEQUENCES cloud_admin`, 받는 롤은 `neon_superuser`)이 들어 있다. `restore-check`가 `pg_restore -l` 목록에서 소유자가 `cloud_admin`인 기본 권한 항목만 빼고(`-L`) 복원하며, 뺀 개수를 출력한다. 표·데이터·우리 롤의 GRANT와 기본 권한은 그대로다. 로컬 서버가 덤프보다 낮아도 되도록 클라이언트는 항상 공식 `postgres:18` 이미지(`docker run`, 처음 한 번 내려받음)를 쓴다. Neon을 올리면 `backup.py`의 `RESTORE_IMAGE`와 `backup.yml`의 pg_dump 버전을 함께 올린다. 일회용 PG18 → PG17 컨테이너로 확인(2026-12-29), 실제 Neon 덤프로는 아직 돌리지 않았다.
   - **수동 리허설 절차(2026-12-29 검증, Neon 접속 없이 덤프 자체와 비교)**:
     1. 내려받기·열기: `~/.udcp/r2_backup`(ACCESS_KEY, SECRET_KEY)을 한 명령의 환경에만 싣고 `BACKUP_S3_ENDPOINT=https://<계정 ID>.r2.cloudflarestorage.com`, `BACKUP_S3_BUCKET=cdp-product-002`, `BACKUP_S3_REGION=auto`, `BACKUP_PRIVKEY_FILE=~/.udcp/backup_private.key`로 `backup.py`의 `targets()`·`keys(t, "pg/udcp/")`·`s3()`·`unseal()`을 불러 최신 객체를 평문 덤프 파일(0600, 임시 폴더)로 쓴다. 계정 ID는 `wrangler whoami`에 나온다.
     2. 빈 DB: `docker exec udcp-postgres-1 sh -c 'createdb -U "$POSTGRES_USER" udcp_restore_rehearsal'`
     3. 복원(컨테이너 안 루프백은 trust라 비밀번호가 필요 없다):
        ```bash
        docker run --rm --network container:udcp-postgres-1 -v "$DIR":/d:ro postgres:18 sh -c \
          'pg_restore -l /d/udcp.dump | grep -v "DEFAULT PRIVILEGES FOR .* cloud_admin" > /tmp/toc &&
           pg_restore -h 127.0.0.1 -U udcp_admin -d udcp_restore_rehearsal --exit-on-error -L /tmp/toc /d/udcp.dump'
        ```
     4. 비교: `pg_restore -a -f - /d/udcp.dump`의 COPY 블록 행 수(표별)와 복원 DB의 `count(*)`(pg_stat_user_tables 전체)를 맞춘다.
     5. 정리: `dropdb udcp_restore_rehearsal`, 평문 덤프 파일 삭제.
   - **결과(2026-12-29)**: `pg/udcp/20261229T015804Z.dump.enc`(봉인 166,985바이트, UDCPBK2 → 덤프 166,917바이트, pg_dump 18.7, 서버 18.7). pg_restore 18.7로 로컬 PostgreSQL 17.12에 복원 exit 0(Neon 기본 권한 2줄 제외). 표 31개 행 수 덤프와 모두 일치, 합계 30행(platform.tenants 1, memberships 1, consents 3, connections 1, datasets 1, jobs 1, audit.audit_events 4). alembic 0037, RLS 정책 44개, FORCE RLS 표 30개. 리허설 DB와 평문 덤프는 지웠다. Neon 원본과의 비교는 하지 않았다(운영 DB 접속 없음).

### R7-6. 내부 오류 메일
`UDCP_PLATFORM_ADMINS`가 있으면 켜진다(`udcp/alerts.py`, 새 서비스 없음). API가 500으로 답하거나 작업이 내부 오류로 끝내 실패하면 운영자에게 메일을 보낸다: 같은 오류(코드 + 경로 템플릿 또는 작업 종류)는 첫 건을 바로, 그다음은 한 시간에 한 번 모아서. 전체 하루(UTC) 20통(`UDCP_ALERT_MAILS_PER_DAY`), 받는 사람이 여럿이면 Brevo 300통에는 통마다 사람 수 + 1로 센다. 운영은 스윕이 최대 1시간 간격이라 모음 메일이 그만큼 더 늦을 수 있다. **DB가 멈추면** 무료 한도 계량이 발송을 막아 메일은 DB가 돌아온 뒤에 온다. 502~504(외부 시스템·한도)는 대상이 아니다.

### R7-7. 차단된 사람의 삭제 요청
차단된 사람은 로그인할 수 없어 탈퇴(`DELETE /api/v1/me`)를 직접 못 한다. 요청은 고객 지원 메일로 받는다. 처리 기한과 보관할 수 있는 항목은 법률 검토로 확인한다(확인 필요).
1. 요청 메일이 그 계정의 Google 이메일에서 왔는지 본다. 다르면 그 주소로 답장해 본인인지 확인한다. 신분증 사본은 받지 않는다.
2. `/admin/members`에서 회원을 열어 혼자 소유한 워크스페이스가 있는지 본다. 있으면 본인이 먼저 삭제하거나 다른 소유자에게 넘겨야 탈퇴가 된다. 정지된 워크스페이스는 재개해야 본인이 삭제할 수 있다.
3. `/admin/blocks`에서 사유("삭제 요청 처리")를 적고 차단을 해제한 뒤, 본인에게 로그인해서 워크스페이스 삭제와 탈퇴를 하도록 안내한다. 그동안은 다른 기능도 쓸 수 있으므로 시간을 정해 두고 지켜본다.
4. 탈퇴를 확인하면(회원 상세에 워크스페이스가 없음) 필요한 경우 같은 회원을 다시 차단한다. 이때는 이메일 없이 계정 식별자로만 막힌다.
5. 이용 제한 기록과 약관 동의 기록은 처리방침 3항대로 남는다. 답장에 남는 항목과 백업 사본이 최대 14일 뒤 없어진다는 점을 적는다.

### R7-8. 운영자 본인이 잠겼을 때
화면과 대화에서는 운영자 계정(`UDCP_PLATFORM_ADMINS`)을 차단하지 않는다. 그래도 로그인이 안 되면 아래 순서로 본다.
1. `/admin`만 404면 차단이 아니다. Render의 `UDCP_PLATFORM_ADMINS`에 주소가 정확히 하나인지 보고(둘 이상이면 아무도 운영자가 아니다) 다시 로그인한다.
2. 로그인 화면에 이용 제한 안내가 나오면 Neon 콘솔의 SQL Editor(DB `udcp`)에서 해제한다. 운영 DB를 바꾸는 일이므로 운영자가 직접 한다. (로컬 Postgres에서만 확인, Neon에서는 미검증)
```sql
set role udcp_owner;
select id, user_sub, email, reason, created_at from platform.account_blocks_list() where lifted_at is null;
select platform.account_unblock(<위에서 찾은 id>, 'operator recovery');
reset role;
```
3. 그래도 거절되면(`PERM.DENIED`) 세션 저장소에 차단 키가 남은 것이다. 로컬이나 두 저장소에 닿는 환경에서는 `python -m udcp.admin unblock google:<계정 식별자>`가 DB와 세션 저장소를 함께 푼다(하나라도 실패하면 "unblocked"를 출력하지 않는다). 운영 Render Key Value는 사설망 전용이라 운영자 PC에서 이 명령이 닿지 않는다. 대신 이 저장소는 영구 저장이 없어서 다시 시작되면 키가 사라진다(모든 사람이 로그아웃된다).
4. Google 계정 자체를 잃었으면 Google 계정 복구가 먼저다. 다른 주소로 바꾸려면 Render의 `UDCP_PLATFORM_ADMINS`를 새 주소 하나로 바꾸고 다시 배포한다.

### R8. 점검(주 1회)
Render Metrics의 Outbound Bandwidth(5GB), Neon 사용량(CU-시간 100, 송신 5GB), Pages Functions 요청 수(하루 10만), Actions backup 실행 기록.

---

# 호스팅과 무관한 절차

GCP e2-micro 선택지(ADR-0015)는 ADR-0016으로 폐기했고 파일(`infrastructure/gcp/`, `compose.prod.yaml`, Caddy, WAL-G 이미지)도 2026-12-29에 지웠다. 필요하면 git 이력에서 본다.

## 7. KEK 교체
1. Render 비밀 파일 `udcp_kek`를 `k2:<새>,k1:<옛>`으로 바꾸고 수동 배포(재시작)한다. 오프라인 사본에도 새 키를 더한다.
2. Render Shell에서 `python -m udcp.rekey` → "0 could not be opened" 확인.
3. `k2:<새>`만 남기고 다시 배포한다. 오프라인 사본에는 옛 kid를 남긴다(4와 같은 기한까지).
4. 옛 kid는 남은 백업이 모두 rekey 이후 것이 될 때까지 파기하지 않는다(검토 H6).

## 8. 업데이트와 되돌리기
- 마이그레이션이 있는 배포 전: Actions → backup을 한 번 돌려 되돌릴 지점을 만들고, R2의 4번(마이그레이션)을 직접 엔드포인트로 먼저 돌린 뒤 Render 수동 배포를 한다.
- 0041(운영자 콘솔 v3)은 순서가 특히 중요하다. 코드가 먼저 나가면 차단해도 API 토큰이 살아 있고, 0039 미만이면 로그인이 실패한다. `select version_num from alembic_version`이 코드의 head와 같은지 보고 배포한다. 0041 적용 뒤 배포 전까지는 `/admin` 일부 화면만 실패하고 일반 사용자 기능은 그대로다. 새 코드를 둔 채 DB만 내리지 않는다.
- 0042(온톨로지)는 **누군가 온톨로지를 한 번이라도 게시한 뒤에는 앞으로만 간다**. 옛 코드는 `ontology_bindings`를 몰라서 데이터 새로고침(옛 버전 정리), 데이터셋 삭제, 워크스페이스 파기가 외래 키 오류로 실패한다. 게시한 곳이 있는지는 `select count(*) from platform.ontology_bindings`로 본다. 0이면 이전 배포로 되돌려도 된다. 0이 아닌데 꼭 되돌려야 하면 사용자 승인을 받고 `ontology_bindings` → `ontology_proposal_items` → `ontology_versions` 순서로 행을 먼저 지운다(고객이 만든 온톨로지가 사라진다).
- `alembic downgrade 0041`은 온톨로지 표 세 개와 그 안의 모든 데이터를 지운다. `ontology` 범위의 API 토큰이 남아 있으면 거절된다.
- 되돌리기: Render에서 이전 배포로 Rollback. 스키마가 바뀌었다면 아래 8a 규칙 덕분에 이전 코드가 새 스키마에서 돈다. 데이터 문제는 Neon 시점 복구(6시간 안) 또는 백업 복원이 기본이다.
- 복원은 새 Neon 프로젝트/DB에 **roles.psql을 먼저** 적용한 뒤 `pg_restore`한다(롤이 없으면 GRANT·정책 복원이 실패한다).

### 8a. 마이그레이션 규칙: expand → contract
배포 중에는 이전 버전 API·워커와 새 스키마가 몇 분 같이 돈다. 되돌리기도 이전 코드가 새 스키마에서 돌아야 가능하다. 그래서:
1. **expand**(이번 배포): 열·표·인덱스를 **추가만** 한다. 새 열은 nullable이거나 기본값이 있다. 이름 바꾸기는 "새 열 추가 + 두 곳에 쓰기"로 한다. 큰 표 인덱스는 `CREATE INDEX CONCURRENTLY`.
2. 코드 배포: 새 코드는 옛 열과 새 열을 모두 견딘다. 필요한 백필은 워커 작업이나 별도 배치로 나눠서 한다(마이그레이션 안에서 큰 UPDATE 금지).
3. **contract**(다음 배포 이후, 되돌릴 일이 없다고 확인한 뒤): 옛 열·표를 지우고 NOT NULL을 건다.
- 한 마이그레이션에서 열 삭제·이름 변경·타입 변경을 하지 않는다. 리뷰에서 이 규칙을 어긴 마이그레이션은 막는다.
- 상태 열은 상태 머신으로만 바꾼다(AGENTS.md 규칙 4). 데이터 마이그레이션도 예외가 아니다.

## 9. AI 데이터 처리: 운영자 확인표 (P0-5)
- [ ] 운영 `.env`의 `GEMINI_API_KEY`는 **결제가 연결된 유료 등급 프로젝트** 키다. 무료 등급은 Google이 입력과 출력을 제품 개선에 쓰고 사람이 검토할 수 있다(Gemini API 추가 약관). 무료 등급 키는 운영에 넣지 않는다.
- [ ] 기본 채팅 모델은 API가 무료 등급 공급자를 직접 부르는 `free:auto`다(사용자 결정 2026-12-29: 호스팅 라우터는 Hugging Face Docker Space 유료화로 폐기). Render에 `GROQ_API_KEY`, `CEREBRAS_API_KEY`, `OPENROUTER_API_KEY`, `MISTRAL_API_KEY`, `GEMINI_API_KEY`, `COHERE_API_KEY`, `NVIDIA_API_KEY` 중 하나라도 있으면 기본 모델이 `free:auto`이고, 이 순서로 시도해 429·5xx·시간 초과면 다음 공급자로 넘어간다(`apps/api-server/udcp/freechain.py`, 모델 id는 `UDCP_AI_FREE_<NAME>_MODEL`로 바꿈). 하나도 없으면 예전처럼 `gemini:gemini-3.5-flash-lite`.
- [ ] 에이전트와 데이터 가공의 내용은 키를 넣은 무료 등급 공급자(Groq, Cerebras, OpenRouter, NVIDIA, Google: 미국 / Mistral: 프랑스 / Cohere: 캐나다)로 간다. 공급자별 학습 이용·보관·이용 제한은 docs/legal/ai-providers.md(NVIDIA, Cohere 무료 키는 약관상 운영 이용 금지). 처리방침 4항(`Legal.tsx`)의 공급자 목록이 Render에 넣은 키와 같은지 본다. 공급자를 더하면 처리방침부터 고친다.
- [ ] `UDCP_AI_FREE_MODEL`은 비워 둔다. 넣으면 그 값이 `free:auto`보다 먼저다(옛 값 `freellmapi:auto`는 무시된다). 옛 `UDCP_AI_FREELLMAPI_URL`, `FREELLMAPI_API_KEY`, `UDCP_FREELLM_BACKUP_TOKEN`은 Render에서 지운다.
- [ ] `FIRECRAWL_API_KEY`(선택, firecrawl.dev/app/api-keys)를 넣으면 에이전트가 읽는 공개 페이지 주소가 Firecrawl(미국)로 간다(ADR-0005 갱신 2026-12-29). 넣기 전에 ① 처리방침 4항에 아래 Firecrawl 행을 먼저 넣고 ② 약관 5.d.1(허락 없는 상업적 이용 금지)이 우리 용도를 허용하는지 Firecrawl에 확인하고 ③ 카드·자동 충전·Smart Upgrade를 켜지 않고 ④ 키의 Set limit(per month)을 900 이하로 둔다.
- [ ] 워크스페이스가 자기 AI 키를 등록하면 그 공급자와의 관계는 고객 책임이다. 처리방침에 그렇게 적혀 있는지 본다.
- [ ] 처리방침 '4. 처리 위탁과 국외 이전' 표가 아래와 맞는지 본다. 바꿀 때는 `apps/control-center/src/pages/site/Legal.tsx`의 표에 붙여 넣는다(프런트엔드 담당이 반영).

붙여 넣을 행(받는 곳 / 내용 / 국가):
```
['Google LLC', '에이전트와 데이터 가공의 AI 처리(Gemini API 유료 등급: 대화 내용과, 개인정보로 보이는 값을 가린 조회 결과). 이용자가 요청할 때만 보내며, Google은 이 내용을 모델 학습에 쓰지 않습니다', '미국'],
['Groq LLC, Cerebras Systems Inc., NVIDIA Corporation, OpenRouter, Inc., Google LLC, Mistral AI, Cohere Inc.', '에이전트와 데이터 가공의 AI 처리(무료 등급: 대화 내용과, 개인정보로 보이는 값을 가린 조회 결과). 서비스가 정해진 순서로 한 곳에 보내고, 그곳이 한도 초과나 장애면 다음 곳으로 보냅니다. Groq와 Cerebras는 약관에서 입력과 출력을 모델 학습에 쓰지 않는다고 밝힙니다. Google, NVIDIA, Mistral, Cohere는 서비스 개선이나 모델 학습에 쓸 수 있고, Google은 사람이 내용을 검토할 수 있습니다. OpenRouter는 다른 모델 제공사로 다시 보내며, 그 제공사가 저장하거나 학습에 쓸 수 있습니다', '미국, 프랑스(Mistral), 캐나다(Cohere). 공급자에 따라 그 밖의 나라에서도 처리할 수 있습니다'],
['Groq, Cerebras, NVIDIA, OpenRouter, Google, Mistral AI, Cohere', '에이전트와 데이터 가공의 AI 처리(무료 등급, 정해진 순서로 한 곳에 보내고 실패하면 다음 곳). 무료 등급은 입력과 출력을 학습에 쓸 수 있습니다', '미국, 프랑스(Mistral), 캐나다(Cohere)'],
['SideGuide Technologies Inc.(Firecrawl)', '에이전트가 공개 웹 페이지를 읽을 때 그 페이지의 주소와, 뽑을 열 이름(기본 읽기로 내용을 얻지 못했거나, 표가 없는 페이지에서 행을 뽑을 때만). 이용자의 계정 정보와 데이터셋은 보내지 않습니다', '미국'],
['Render Services, Inc.', '서비스 서버와 세션 캐시 운영(Render, 싱가포르 리전)', '싱가포르(미국 법인)'],
['Neon', '데이터베이스 운영(Neon, AWS 싱가포르 리전)', '싱가포르(미국 법인)'],
['Cloudflare, Inc.', '데이터셋 파일과 암호화한 백업 사본 보관(R2)', '미국 등 Cloudflare 데이터센터 소재국'],
['Sendinblue SAS(Brevo)', '가입 확인·초대·알림 메일 발송(이메일 주소, 메일 본문)', '프랑스'],
```
표 다음 문단:
```
국외 이전의 근거: 「개인정보 보호법」 제28조의8 제1항 제3호(서비스 제공 계약의 이행을 위한 처리위탁·보관으로서 처리방침에 공개). 이전 시기와 방법: 서비스 이용 시점에 암호화된 네트워크(TLS)로 전송합니다. 보유 기간: 위탁 계약이 끝나거나 회원이 탈퇴할 때까지이며, 백업 사본은 최대 14일 뒤 삭제됩니다. 에이전트와 AI 가공 기능을 쓰지 않으면 AI 공급자로는 내용이 전송되지 않습니다. 서버 보관과 백업은 서비스 제공에 꼭 필요하므로, 이를 거부하면 서비스를 이용할 수 없습니다.
```
- `Legal.tsx`가 원본이다(Render·Neon·Cloudflare·GitHub·Brevo, 국외 이전 세부 표 포함). 위 행은 요약이고, 다르면 `Legal.tsx`를 따른다. 운영 지표 내보내기는 꺼져 있다(`UDCP_OTLP_URL` 없음). 확인 필요(사용자): R2 버킷 위치, Brevo 대신 다른 메일 릴레이를 쓰면 그 회사와 국가로 바꾼다. 법률 문구는 최종적으로 사람(법무 또는 개인정보 담당)이 확인한다.

## 10. 공개 상태 페이지 (UptimeRobot)
- UptimeRobot API 키는 운영자 PC나 비밀 관리 도구에만 둔다. 저장소, `.env`, 서버, 문서, AI 대화에 넣지 않는다. 아래는 웹 화면으로 하는 방법이라 키가 필요 없다.
1. Monitors → New: HTTP(s), URL `https://ax-cdp-product.onrender.com/api/v1/livez`, 간격 5분(무료, 월 약 8,600회: TLS 포함 월 수십 MB 송신으로 추정), 키워드 모니터를 쓰면 응답에 `ok`가 있는지 본다. 알림 연락처는 `UDCP_ALERT_EMAIL`과 같은 주소 + 운영자 휴대폰 앱.
2. 두 번째 모니터는 두지 않는다.
3. Status pages → New: 이름 "Nexus 상태", 위 모니터. 자체 도메인이 없으므로 UptimeRobot 기본 주소(`stats.uptimerobot.com/…`)를 쓴다. 서버가 죽어도 살아 있다.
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
