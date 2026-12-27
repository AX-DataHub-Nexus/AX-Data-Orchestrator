# 역할별 비판 리뷰와 토론 결과 (2026-12-27)

리뷰어 5명(DB, UI·모션, 백엔드 클린코드, 아키텍처, 성능)이 읽기 전용으로 코드를 봤고, 기획자(architect)와 회의론자(code-reviewer)가 그 목록을 놓고 따로 판정했다. 아래는 두 판정을 맞춘 결과다. 리뷰어의 말은 입력이며, 코드로 확인한 것만 "확인"으로 적는다.

## 1. 기초 기획 점검 (먼저 결정)
| ID | 문제 | 결정 |
|---|---|---|
| F1 | 파이프라인이 jobs를 거치지 않고 API 요청 안에서 실행(pipelines.py run_graph) | 지금은 대화형 미리보기(최대 500행)로 둔다. 예약·저장 출력은 `pipeline.run` 작업 종류로 3단계 후반에. 01·12 문서에 적는다 |
| F2 | 적재의 버전 쓰기가 lease로 펜싱되지 않음(reaper·TIMEOUT 뒤 중복 버전 가능) | 버전 insert를 lease 조건으로 막고, 0행이면 S3 객체를 지우고 실패 |
| F3 | dataset_versions·S3가 예약 새로고침마다 무한히 쌓임 | 데이터셋당 최근 20개 유지 + 같은 내용(sha256)이면 새 버전 안 만듦 |
| F4 | ADR-0007의 테넌트 스키마(t_<slug>_mart)와 실제(S3 JSONL) 불일치 | ADR 보완: S3 JSONL이 RAW + 현재 STANDARD. 테넌트 스키마는 사용자 SQL(BI) 수요가 생길 때 |
| F5 | 오래된 문서(12의 대화 비저장·Claude 전용, AGENTS.md 상태, 01의 Idempotency-Key·SSE·open v1) | "미구현/N단계"로 표기. 문서에 맞춰 만들지 않는다 |

## 2. 판정과 조치
| 우선 | 항목 | 판정 | 조치 |
|---|---|---|---|
| P0 | egress 응답을 bytes `+=`로 모음(egress.py) — 20 MB에서 수 초~35초 | 확인(두 측 모두) | bytearray |
| P0 | 데이터셋 삭제 API 없음 → 데이터셋이 쓰는 연결·키를 영영 못 지움 | 확인(회의론자, 5명 모두 놓침) | DELETE /datasets/{id}: 버전·S3·데이터셋, 감사 기록 |
| P0 | HTTP 페이지 처리에서 MAX_ROWS로 잘려도 truncated=False | 확인(미커밋 diff) | truncated 전달 |
| P0 | 적재 펜싱(F2) | 확인 | lease 조건 insert |
| P0 | 최신 적재 작업 조회에 인덱스 없음(datasets 목록이 데이터셋마다 실행, 3초 폴링) | 확인 | 생성 열 jobs.dataset_id + 부분 인덱스 |
| P0 | /rows 미리보기가 JSONL 전체(최대 20 MB)를 파싱 | 확인(중간) | 필요한 줄까지만, total은 row_count |
| P0 | 버전 보존·중복 건너뛰기(F3) | 확인 | 위 결정대로 |
| P0 | run_graph가 TypeError/KeyError를 "입력 오류"로 삼킴 | 확인(작음) | 경고 로그(종류·노드) |
| P1 | 감사 목록 조회마다 체인 전체 재해시(개요의 limit=6 포함) | 확인 | 검증은 감사 화면에서만 |
| P1 | 예약 새로고침이 연속 실패·연결 비활성·키 만료에도 계속 큐잉 | 확인 | 3회 연속 실패 또는 비활성·만료 시 자동 중지 + 메일 |
| P1 | webhook_events FK가 테넌트를 안 봄 | 과장(코드가 막음) | 같은 마이그레이션에 복합 FK |
| P1 | audit_events(occurred_at) 인덱스 | 과장(데이터 작음) | 같은 마이그레이션에 |
| P1 | DB_ROWS 1만 vs MAX_ROWS 10만 | 확인 | 하나로 정하고 문서화 |
| P1 | F1·F4·F5 문서 | — | 문서 수정 |
| P2 | 긴 문자열 넘침(keep-all에 overflow-wrap 없음, 대화상자 제목) | 확인 | CSS 한 줄 + 제목 min-w-0 |
| P2 | Select가 대화상자 스크롤 안에서 아래로만 열림 | 확인(잘림이 아니라 스크롤 유발) | fixed 위치 + 위/아래 뒤집기 |
| P2 | 모바일에 워크스페이스 전환 없음 | 확인 | 모바일 헤더에 같은 Select |
| P2 | 마우스로 옵션 고르면 포커스가 body로 | 확인 | mousedown preventDefault |
| P2 | 탭 3벌 중복, 화살표 키·aria 없음, transition-all | 확인(a11y) | 공용 Tabs |
| P2 | 대화상자 등장 모션 없음, 연결 행 펼침 모션 없음 | 과장(외형) | CSS(@starting-style), .reveal |
| P2 | 라우트 지연 로딩 없음(단일 723 kB, gzip 231 kB) | 과장 | lazy 라우트 |
| P2 | 데이터 화면이 숨은 탭에서도 3초 폴링 | 미확인 | document.hidden이면 건너뜀 |
| 보류 | Escape가 대화상자를 닫음 | 틀림(select.tsx가 이미 막음) | 없음 |
| 보류 | outbound.py·ENGINES·connections/assistant/browse 분리, 대형 파일 분리 | 과잉(800줄 한도 안, 동작 이득 없음) | 다음 엔진 추가 때 |
| 보류 | 비밀 로딩 공통화 | 과장(만료 처리 의미가 서로 다름) | 복호화 단계만 나중에 |
| 보류 | FK 인덱스·대화 인덱스, 수집 메모리 사본, CSV 스트리밍, Redis·S3 풀 | 과잉(20 MB 상한, 작은 표) | 프로파일링 근거가 생기면 |
| 보류 | STAGING→STANDARD, 계보, 품질 규칙, 증분 적재, 실제 DLQ, pipeline.run | 각 L, 소비자 없음 | F1·F4대로 뒤로 |

## 3. 참고
- "motiscope" 스킬·플러그인은 이 환경에 없다. UI 리뷰는 emil-design-eng 기준.
- EXPLAIN·브라우저 실측·부하 시험은 하지 않았다. RLS 아래 `->>` 표현식 인덱스 미사용은 Postgres 지식 기반 판단이라 생성 열로 우회한다.

## 4. 조치 결과 (같은 날)
P0 전부와 P1의 감사 검증·예약 자동 중지·webhook FK·감사 인덱스·문서(F1·F4·F5), P2의 넘침·Select·모바일 전환·포커스·대화상자 모션·지연 로딩·폴링을 조치했다. 세부와 확인 결과는 docs/context/progress.md (42). 남은 P1: DB_ROWS(1만)와 MAX_ROWS(10만) 통일 — 지금은 DB는 5초 문장 제한 안에서 읽을 양, HTTP는 프로필 상한으로 의도적으로 다르게 둔다(문서화만). 남은 P2: 공용 Tabs, 연결 행 모션, 페이지 설정 입력 UI.
