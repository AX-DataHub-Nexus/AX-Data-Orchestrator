# 실제 계정이 있어야 하는 점검 (prodsim으로 못 하는 것)

따로 표시하지 않은 항목은 **SKIPPED (계정 필요)** 상태다. "다른 세션" 표시는 이 도구가 아니라 docs/context/progress.md에 기록된 운영 작업에서 확인된 것이다. prodsim(`make prodsim MODE=full`)은 이것들을 흉내 낼 뿐 증명하지 못한다.
각 항목을 실행하기 전에 사용자 승인이 필요하다(AGENTS.md 규칙 3: 운영 DB·배포·계정 작업). 결과는 docs/context/progress.md에 적는다.

| ID | 점검 | 실행할 명령 | 기대 결과 | 상태 |
|---|---|---|---|---|
| R1 | Render 비밀 파일의 실제 모드·소유자 | 배포한 서비스에 셸이 없으므로(무료) 일회성 디버그 배포의 시작 명령을 `sh -c 'stat -c "%a %u:%g" /etc/secrets/*; id; sleep 600'`으로 바꾸고 Logs를 본다. 끝나면 시작 명령을 Dockerfile 기본값으로 되돌린다 | `440 0:1000` 또는 그보다 엄격하고 `id`에 `groups=…1000`이 있다. **`444`면 앱이 기동을 거부한다**(vault.read_secret_file: "open to others"). `400 0:0`이면 읽지 못해 거부한다. 둘 다 prodsim에서 실측했다 | 간접 확인: 라이브 서비스가 기동했다(progress.md 2026-12-29 라이브). 앱이 0444·0400 root를 거부하므로 실제 모드는 0440 이하이고 그룹 1000이 읽을 수 있다. 정확한 값은 미확인 |
| R2 | Render 종료 유예(SIGTERM → SIGKILL 간격) | 작업이 돌 때 Dashboard → Manual Deploy. Logs에서 `Shutting down`과 다음 기동 사이 시각을 본다 | 30초 안에 `Finished server process`. 못 끝낸 작업은 다음 기동 뒤 lease(60초)가 지나면 RETRYING→COMPLETED | SKIPPED (계정 필요) |
| R3 | Render 무료 0.1 CPU 실제 기동 시간과 RSS | Deploy 후 Logs의 `Application startup complete` 시각 − 컨테이너 시작 시각. Metrics 탭의 Memory | 기동 < 헬스 체크 한도(Render 기본), Memory 정점 < 512MB | SKIPPED (계정 필요) |
| R4 | Render의 `/tmp` 종류(JSONL 디스크 LRU, `UDCP_JSONL_DISK_MB` 운영 기본 64) | R1과 같은 디버그 시작 명령에 `stat -f -c %T /tmp; df -m /tmp`를 더한다 | `tmpfs`가 **아니다**(overlay/ext4 등). tmpfs면 캐시 64MiB가 512MB 메모리를 쓰므로 `UDCP_JSONL_DISK_MB=0`으로 끈다(대체 경로). prodsim은 Docker 기본(overlay)에서만 쟀다 | SKIPPED (계정 필요) |
| N1 | Neon에서 `CREATE ROLE … BYPASSRLS` | `psql "$NEON_DIRECT_URL_neondb_owner" -c "create role zz_probe bypassrls; drop role zz_probe"` | 성공이면 roles.psql이 BYPASSRLS를 준다. 실패(42501)면 migration 0035의 `using(true)` 정책 경로(prodsim이 실측한 경로) | 확인됨(다른 세션, progress.md "Neon 적용"): Neon은 PG 18이고 BYPASSRLS가 허용됐다. prodsim은 PG 17, BYPASSRLS 없는 대체 경로를 쟀다 |
| N2 | roles.psql을 neondb_owner로 | `PG_APP_PASSWORD=… psql "$NEON_DIRECT_URL_neondb_owner/udcp" -v ON_ERROR_STOP=1 -f infrastructure/postgres/init/roles.psql` | exit 0. 경고가 나와도 계속된다 | 확인됨(다른 세션, 같은 항목) |
| N3 | `GRANT pg_read_all_data TO udcp_backup` | N2 출력에 `could not grant pg_read_all_data` 경고가 있는지 본다. 있으면 Neon 콘솔 SQL Editor(neondb_owner)에서 같은 GRANT를 시도 | 성공. 실패하면 `pg_dump --enable-row-security`가 테넌트 스키마에서 permission denied: 백업 롤 설계를 바꿔야 한다 | 확인됨(다른 세션): udcp_backup ∈ pg_read_all_data |
| N4 | 풀러(transaction mode) + psycopg 자동 prepare | 풀러 URL로 앱 기동 후 같은 요청을 6번 이상(psycopg prepare_threshold=5): `for i in $(seq 8); do curl -s -o /dev/null -w '%{http_code}\n' -H "X-Origin-Auth: …" https://ax-cdp-product.onrender.com/api/v1/health; done` | 모두 200, Render Logs에 `prepared statement "_pg3_…" does not exist`/`already exists` 없음. 있으면 `prepare_threshold=None` | SKIPPED (계정 필요). 로컬 PgBouncer는 공식 이미지가 없어 SKIPPED |
| N5 | 유휴 시 Neon 정지 | 트래픽 없이 15분 둔 뒤 Neon 콘솔 → Compute → 상태 | `Idle`(suspended). UptimeRobot의 livez 핑이 있어도 정지. 안 되면 system 엔진의 유휴 연결(pool_size=1)을 의심한다 | SKIPPED (계정 필요) |
| N6 | `ALTER ROLE … SET statement_timeout`이 풀러 경유에도 적용 | 풀러 URL(udcp_app)로 `psql -c "show statement_timeout"` | `15s` | SKIPPED (계정 필요) |
| P1 | Pages 실제 엣지 헤더 | `curl -sI https://ax-cdp-product.pages.dev/` 와 `curl -sI https://ax-cdp-product.pages.dev/api/v1/livez` | `/`: `_headers`의 6개 헤더. `/api/*`: HSTS·nosniff·DENY·CSP·`Cache-Control: no-store` | SKIPPED (계정 필요) |
| P2 | Pages 경로 우회 | `curl --path-as-is -s -o /dev/null -w '%{http_code}' https://ax-cdp-product.pages.dev//evil.com/api/v1/livez` 외 prodsim의 경로 목록 | 모두 404 또는 SPA(200, index.html), 어느 것도 다른 호스트로 가지 않음 | SKIPPED (계정 필요) |
| P3 | 긴 CSV 스트림이 Functions CPU 10ms 안인지 | 1.5만 행 데이터셋을 `curl -o /dev/null -w '%{http_code} %{size_download}\n' -H 'Cookie: …' https://…pages.dev/api/v1/datasets/<id>/export.csv` | 200, 크기가 직접 받은 것과 같음. Error 1102(CPU)가 나면 내보내기는 다른 경로가 필요 | SKIPPED (계정 필요) |
| P4 | 미리보기 배포가 꺼져 있고 미리보기 URL에서 API가 404 | Pages → Settings → Builds → Preview deployments. 미리보기 URL이 있으면 `curl -s -o /dev/null -w '%{http_code}' https://<hash>.ax-cdp-product.pages.dev/api/v1/datasets` | 꺼짐. 켜져 있어도 404(ORIGIN_SECRET이 Production에만 있다) | SKIPPED (계정 필요) |
| G1 | Google 실제 로그인 | 브라우저로 `https://ax-cdp-product.pages.dev/api/v1/auth/login?next=/app` | 302 → accounts.google.com, 돌아오면 `__Host-udcp_sid`(Secure, HttpOnly, SameSite=Lax), `/app` 진입 | 일부 확인(다른 세션): /auth/login → Google 302(PKCE). 실제 로그인 완료는 미확인 |
| B1 | Brevo 실제 발송 | 콘솔에서 멤버 초대 1건 | Brevo 로그에 delivered. Render 출구 IP가 Brevo 허용 목록에 있어야 한다(ADR-0016 Brevo 행) | SKIPPED (계정 필요) |
| B2 | GitHub Actions 백업 → R2 | Actions → backup → Run workflow (main) | 성공, R2 `cdp-product-002`에 `pg/udcp/<stamp>.dump.enc`. 운영자 PC에서 `BACKUP_PRIVKEY_FILE=… make restore-check` PASS | SKIPPED (계정 필요) |
