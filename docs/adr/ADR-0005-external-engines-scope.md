# ADR-0005 외부 엔진 범위 — 상태: 제안

| 엔진 | 역할 (중복 금지) | 도입 | 비고 |
|---|---|---|---|
| Airflow 3 | 배치 DAG, 의존성, 스케줄 | Phase 6 | Apache-2.0. LocalExecutor로 시작 |
| Debezium + Kafka(KRaft) | CDC 전용 | Phase 6 | Apache-2.0. 공식 `apache/kafka` 이미지 |
| NiFi | SFTP, FTP, NAS 파일 라우팅 전용 | 선택 | Apache-2.0. JVM 2–4GB |
| ~~Airbyte~~ | ~~롱테일 SaaS 커넥터~~ | **제외 (ADR-0009)** | **ELv2**. Docker Compose를 지원하지 않음(abctl/kind/Helm만 지원). 외부 서비스로 제공 시 법무 검토 필요 |

- **상태 SoT**: 엔진 상태는 관측값일 뿐이고, 기준은 UDCP DB다(01 문서, 07 문서의 대사 루프).
- **스케줄러**: UDCP 자체 스케줄러는 cron 트리거만 담당한다. 의존성이 있는 배치는 Airflow에 위임한다.

## 갱신 (2026-12-16, 사용자 결정) — ADR-0009로 대체됨: Airbyte 제외
- **Airbyte 채택.** `abctl local install --port 18000`(kind 클러스터, UDCP compose와 별도)으로 설치한다. 텔레메트리는 `DO_NOT_TRACK=1`로 끈다.
- 역할: DB와 API 동기화의 기본 엔진. 내장 Connector는 연결 테스트, 미리보기, 소량 수집, MCP처럼 Airbyte가 다루지 않는 영역에 쓴다.
- 멀티 테넌트 매핑과 라이선스 위험은 ADR-0007을 따른다.

## 갱신 (2026-12-29, 사용자 요청): 웹 페이지 읽기에 Firecrawl(호스팅)을 보조로 쓴다
역할: **내장 읽기(`webtable.py`)가 내용을 얻지 못한 공개 페이지만** 대신 읽는다(`firecrawl.py`). 키가 없거나 실패하거나 한도에 닿으면 내장 결과를 그대로 쓴다. 예약 수집(데이터셋)에는 쓰지 않는다.

| 항목 | 문서에 적힌 값 (2026-12-29 확인) | 우리 설정 |
|---|---|---|
| 무료 크레딧 | 월 1,000, 카드 불필요, 이월 없음, "resets at the start of each monthly cycle" (docs.firecrawl.dev/billing) | UTC 달마다 450(`UDCP_FREE_FIRECRAWL_CREDITS`, 코드 상한 500). 청구 월 하나가 UTC 달 두 개에 걸치므로 절반 이하로 둔다. 사람 몫은 1/20, 워크스페이스 몫은 1/5(2026-12-30 보안 검토). Postgres에 먼저 적고 부르며, 적지 못하면 부르지 않는다 |
| 소진 시 | 카드가 없으면 HTTP 402. 카드·자동 충전·Smart Upgrade를 켜면 청구될 수 있다 | 카드를 등록하지 않는다 |
| 비용 | 페이지 1, JSON 형식 +4, PDF는 쪽당 1, LinkedIn·Instagram·TikTok·X는 제공자 단가 | 기본 `markdown`(1). 표가 없는 목록에서 열을 지정할 때만 `json`(합계 5). `parsers: []`, 위 사이트는 보내지 않음 |
| 속도 | `/scrape` 분당 10회, 동시 브라우저 2 (docs.firecrawl.dev/rate-limits) | 전체 분당 5회, 워크스페이스마다 분당 2회 |
| robots.txt·캐시 | `webBotAuth: true`면 FirecrawlAgent로 신원을 밝히고 robots.txt를 지키며 캐시를 쓰거나 남기지 않고 우회 프록시를 쓰지 않는다 (docs.firecrawl.dev/features/scrape) | 켠다. 그 전에 우리 robots.txt 검사와 주소 정책을 먼저 통과해야 한다 |

- **왜 모든 페이지에 쓰지 않나**: 월 450이면 서비스 전체에서 하루 약 15쪽이다. 내장 읽기는 비용이 없고 정적 페이지에서 충분하다.
- **밖으로 나가는 것**: 페이지 주소와 뽑을 열 이름. 사용자가 적었거나 검색에 나온 주소만 열리고(기존 규칙), 자격 증명이나 토큰처럼 보이는 주소, http, 사설·메타데이터 주소, egress 허용 목록 주소는 보내지 않는다. 돌아온 내용은 다른 페이지와 똑같이 `<external_data>`로 감싼 믿지 않는 자료다. JSON 행은 AI가 뽑은 값이라 `records_note`를 붙인다.
- **처리방침**: 받는 곳 Firecrawl(미국), 내용은 위 항목. 붙여 넣을 행은 docs/operations/deploy.md 9항. 키를 넣기 전에 고친다.
- **열린 위험**: ① 약관 5.d.1은 "Use the Services for any commercial purposes except as expressly authorized by Firecrawl"을 금지한다. 상용 서비스에 쓰기 전 허락을 확인해야 한다. ② 무료 요금제에는 DPA가 없다(docs.firecrawl.dev/billing). 처리방침에는 정기 삭제 일정이 없다고 적혀 있고, 보관하지 않는 ZDR은 Enterprise 기능이다(docs.firecrawl.dev/security). 활동 기록에는 요청이 남을 수 있다. ③ 실제 호출은 키가 없어 SKIPPED다.
