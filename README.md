# UDCP

데이터 소스를 연결하고 가져와 가공하는 멀티 테넌트 플랫폼입니다. API는 FastAPI(`apps/api-server`), 콘솔은 React(`apps/control-center`)입니다.

## 처음 실행

필요한 도구: Docker, [uv](https://docs.astral.sh/uv/), Node.js 22 이상.

```sh
make env        # 로컬 .env와 S3 자격 증명 생성 (한 번만, 커밋 금지)
make up         # postgres, valkey, s3 (관측까지: make up-obs)
make fixtures   # 연결 테스트용 소스 DB (MySQL, ClickHouse, MongoDB, SQL Server, Elasticsearch, Oracle)
make migrate    # DB 마이그레이션
make keycloak-sync
make verify     # 실제 접속·권한 점검, 모두 PASS여야 함
make test       # 실제 Postgres 대상 API 테스트, 끝나면 테스트 데이터 정리
```

개발 중에는 세 개를 함께 띄웁니다: `make api`, `make worker`, `make ui`.

## 자주 쓰는 명령

| 명령 | 하는 일 |
|---|---|
| `make ci` | CI가 하는 검사 전부 (ruff, import 경계, 마이그레이션, verify, test, 콘솔 빌드) |
| `make e2e` | 콘솔 E2E (Playwright), `make api`·`make worker`·`npm run dev`가 떠 있어야 함 |
| `make types` | OpenAPI에서 `packages/types/api.ts` 생성 |
| `make down` | 스택 중지 (`down -v`는 데이터 볼륨을 지우므로 쓰지 않음) |

전체 목록은 `Makefile`의 `##` 주석에 있습니다.

## 문서

- 에이전트·기여 규칙: `AGENTS.md`
- 설계: `docs/architecture/`, 결정 기록: `docs/adr/`
- 보안: `docs/security/security-architecture.md`
- 운영·배포: `docs/operations/`
- 진행 기록: `docs/context/progress.md`
