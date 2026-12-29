# prodsim: 운영(Render Free + Neon + Cloudflare Pages)을 로컬에서 흉내 내고 재기

`make prodsim MODE=smoke|full|suite` (= `scripts/prodsim/run.sh <mode>`). 출력은 `${TMPDIR:-/tmp}/zz-prodsim-<mode>.log`에도 남는다.
`RESULT` 줄이 측정값이다. **모두 로컬 흉내(emulated)다.** 실제 계정이 있어야 하는 점검은 [REAL-CHECKS.md](REAL-CHECKS.md)에 있다.

| 모드 | 하는 일 | 시간 |
|---|---|---|
| `smoke` | 도구 점검. API 컨테이너를 0.5 CPU로 돌린다(`SMOKE_CPUS`로 바꾼다), 유휴 측정 1분 | 약 4분 |
| `full` | 같은 절차를 Render Free 한도 `--cpus=0.1 --memory=512m --memory-swap=512m`로, 유휴 측정 6분 | 약 25~40분 |
| `suite` | `make fixtures` → `make test` → `make test-clean` → 자체 API(8001)·Vite(5174)로 `make e2e`. 공용 개발 Postgres를 쓴다. 8000/5173의 개발 서버는 건드리지 않는다. 시작한 fixture 컨테이너만 멈춘다 | 약 10분 |

## smoke/full이 만드는 것 (전부 `zz-prodsim-*`, 끝나면 지운다)
- 이미지 `zz-prodsim-api`: `apps/api-server/Dockerfile` 그대로.
- 자체 Postgres 17(`postgres:17.12`, 127.0.0.1:25432, `pg_stat_statements`, `log_connections`). 개발 DB와 롤은 건드리지 않는다.
  - Neon 흉내: 슈퍼유저가 아닌 `neondb_owner`(LOGIN CREATEDB CREATEROLE, BYPASSRLS 없음)가 DB `zz_prodsim`을 만들고 `roles.psql`을 돌린다.
  - 마이그레이션은 `udcp_migrator`로 돈다. 비밀번호는 실행마다 무작위로 만들고 출력하지 않는다.
- Valkey(`valkey/valkey:8.1.13`, 25MB `noeviction`, 저장 없음): Render Key Value 무료 흉내.
- SeaweedFS S3(`chrislusf/seaweedfs:4.58`): 앱 버킷과 백업 버킷. R2가 아니다.
- 로컬 데이터 소스(127.0.0.1:28990): `/cap`은 1.5만 행, `/big`은 10MiB 바로 아래. 컨테이너에만 `UDCP_EGRESS_ALLOWLIST`를 준다(하네스 전용).
- Caddy(`caddy:2.11.9`, `tls internal`)가 https://localhost:28443 → 컨테이너. 그 앞에서 `npx wrangler@4 pages dev dist`(127.0.0.1:28788)가 Pages Function을 돈다.
  - Caddy 내부 CA 신뢰는 `SSL_CERT_FILE`로만 준다. Function 소스는 바꾸지 않는다.
- `.env`와 `.local/`을 읽지 않는다(suite만 Makefile이 하듯 `.env`를 source한다).

## 순서와 측정값
1. 비밀 파일 `0444 root`, `0400 root`, `0440 root:1000`으로 각각 부팅: 기동하는지, 아니면 설계대로 닫히는지(fail closed).
2. 측정 컨테이너: 콜드 부팅 시간, 유휴 RSS(`/proc/<pid>/status` VmRSS·VmHWM, cgroup `memory.current/peak`).
3. 원본 잠금(X-Origin-Auth 없으면 404, livez는 200), 3MB 본문(chunked·Content-Length) 413.
4. (a) 내보내기 동시 요청: 데이터셋 xlsx/csv와 파이프라인 xlsx/csv를 8개 한꺼번에(문 검사, `freetier.HEAVY_SLOTS=2`), 그리고 둘씩 짝지어 정점을 잰다.
   (b) 10MiB 수집. (b2) 업로드: 약 9.5MiB CSV(1.5MiB 조각), 같은 파일 zip, zip 폭탄.
   이어서 JSONL 디스크 캐시: `/tmp` 파일시스템 종류, 크기, cgroup anon/file/shmem.
   (c) 50개 클라이언트가 5초마다 `GET /datasets`(콘솔 Data 화면 주기). (d) 느린 본문 연결 150개를 거는 동안 livez와 인증 GET의 응답.
   OOMKilled와 `memory.events`를 본다.
5. 수집 중 `docker stop -t 30`(Render 유예 흉내): 종료 시간, 작업 상태, 재시작 뒤 작업 복구.
6. 유휴 N분: `udcp_*` 롤의 SQL 문 수, 새 연결 수, 열린 연결. livez를 1분마다 친다.
7. Pages 프록시: 경로 우회(`//evil.com`, 인코딩한 슬래시 등), 헤더 위조, 3MB, 로그인 302와 Set-Cookie, docs 404, 보안 헤더, SPA 대체, 없는 `/assets/x.js`.
8. 백업: `scripts/backup.py backup`(PG_DUMP_DSN = `udcp_backup`, BACKUP_PUBKEY 봉인, PGDG 17 `pg_dump`는 `bin/pg17`이 공식 이미지로 돌린다) → `restore-check` → 직접 복원한 뒤 표마다 행 수를 비교한다(RLS 표 포함).

PgBouncer: Docker 공식 이미지가 없어 SKIPPED다(AGENTS.md 규칙 7). Neon 풀러 확인은 REAL-CHECKS.md N4에 있다.
