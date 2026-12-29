# ADR-0019 온톨로지 관리자: 데이터셋 위에 얹는 객체·관계·규칙·동작 — 상태: **제안 (2026-12-29, 사용자 미승인)**

사용자 목표(2026-12-29): 다섯 모듈 중 둘째. 데이터에서 개체·관계·규칙을 뽑아 온톨로지를 만들고, 약 90%를 자동으로 만든 뒤 현장 엔지니어가 다듬는다. 다섯 모듈의 전체 범위와 순서는 [13-five-modules](../architecture/13-five-modules.md)에 있다.
이 문서는 설계다. 코드, 마이그레이션, 상태 정의는 아직 없다. 채택되면 `definitions.json`, 04, 05, ERD를 이 문서에 맞춰 고친다.

## 1. 배경: 지금 코드에서 확인한 것
| 사실 | 근거 | 이 설계에 주는 뜻 |
|---|---|---|
| 데이터셋 행은 Postgres에 없다. R2의 `data/{tenant}/{dataset}/{version}.jsonl.gz`에 있고, Postgres에는 버전의 열 정보·프로필·제안만 있다 | `datasets._store` | "테넌트별 스키마의 표를 조인"하는 설계는 지금 불가능하다 |
| 테넌트별 스키마(`t_<slug>_*`)는 아직 만들지 않는다. 사용자가 쓴 SQL을 실행하는 기능이 생길 때 만든다 | ADR-0007 보완 | 온톨로지는 그 조건에 해당하지 않는다(우리 코드가 만든 질의만 실행) |
| 조건 조회(`where`)는 버전 전체를 한 줄씩 파싱한다 | `datasets._read` | 키 하나를 찾는 데도 전체를 훑는다. 에이전트의 반복 조회에 맞지 않는다 |
| 데이터셋당 최대 10만 행, 최근 버전 10개(ADR-0007에는 20으로 적혀 있으나 코드는 10), 워크스페이스당 30개 | `profile.MAX_ROWS`, `KEEP_VERSIONS`, `MAX_DATASETS` | 규모의 상한이 정해져 있다 |
| 프로필에는 열 형식, 빈 값 비율, 고유값 수(1만에서 멈춤), 날짜 여부, 개인정보 추정, 표본 3개가 있다 | `profile.analyze` | 키 후보는 나오지만 1만 행이 넘으면 유일성은 전체를 읽어야 확정된다 |
| 외래 키와 기본 키는 연결 카탈로그에 있다(PostgreSQL·MySQL 계열) | `browse._postgres`, `browse._mysql` | 관계 후보의 가장 강한 근거다 |
| `change_request` 상태 머신은 정의만 있고 표와 코드가 없다. 04 §2.6은 이것을 데이터 변경의 유일한 기준으로 정했다 | `definitions.json`, `state_machine.TABLES` | 동작(action)은 새 머신을 만들지 않고 이것을 처음 구현한다 |

## 2. 결정
1. **정의와 데이터를 나눈다.** 정의는 `platform` 스키마의 버전 있는 JSONB 문서(RLS FORCE)다. 행은 Postgres로 복사하지 않고 데이터셋 버전에서 읽는다.
2. **객체는 로컬 SQLite 색인으로 푼다.** 데이터셋 버전을 처음 조회할 때 API 프로세스의 임시 디스크에 객체 종류별 색인 파일을 만든다. 버리고 다시 만들 수 있는 캐시다(§5).
3. **객체 종류 하나는 데이터셋 하나에 대응한다.** 여러 데이터셋을 합쳐야 하면 파이프라인 결과를 데이터셋으로 저장해 쓴다(0028, 이미 있음). 온톨로지 안에 두 번째 조인 엔진을 두지 않는다.
4. **자동 생성은 규칙이 먼저, AI가 다음, 사람이 마지막이다.** AI는 제안만 한다. 게시는 사람만 한다.
5. **동작은 `change_request`로만 실행한다.** 1차 버전은 우리 쪽 수정값(`object_edits`)만 바꾸고 원본 시스템에는 쓰지 않는다.
6. **워크스페이스마다 온톨로지는 하나다.** 여러 개가 필요하다는 요구가 실제로 나오면 그때 나눈다.

## 3. 핵심 모델
정의 문서 하나에 아래 요소가 들어간다. 모든 요소는 바뀌지 않는 `id`(uuid)와 `api_name`(영문, 게시 후 변경 불가), 바꿀 수 있는 한국어 `label`·`description`을 가진다.

| 요소 | 내용 | 제약 |
|---|---|---|
| 객체 종류 | `dataset_id`, `key`(열 1~3개), `title_property` | 키는 빈 값이 없고 유일해야 한다 |
| 속성 | `source_column`, `type`(string, integer, number, boolean, date, datetime, enum, json), `unit`, `pii`, `editable` | 형식이 맞지 않는 값은 null로 숨기지 않고 개수를 세어 보여 준다 |
| 상태 속성 | enum에 `transitions`(from → to 목록)를 더한 것 | 업무 상태다. 플랫폼 상태 머신과 섞지 않는다. 값은 동작으로만 바뀐다 |
| 관계 종류 | 양쪽 객체 종류, 양쪽 열, 카디널리티(1:1, 1:N, N:M) | N:M은 연결 표 역할의 데이터셋을 지정한다 |
| 파생 속성 | 사칙연산, 문자열 잇기, 날짜 부분, 조건값, 관계 1단계 집계(count, sum, avg, min, max) | 자유 수식과 코드는 받지 않는다 |
| 규칙 | 필수, 범위, 허용값, 두 속성 비교, 관계 대상 존재. 심각도 info/warn/block | 비교 연산자는 파이프라인 필터와 같다(`pipelines._match`) |
| 동작 | 대상 객체 종류, 입력값, 선행 조건(규칙), 효과(`editable` 속성 값 설정 또는 상태 전이), `run_role`, `approval`(none/required) | 객체 하나씩. 객체 생성·삭제는 1차 버전에서 뺀다 |

```jsonc
// 정의 문서의 일부(예)
{"object_types": [{"id": "…", "api_name": "order", "label": "주문", "dataset_id": "…", "key": ["order_id"],
   "properties": [{"api_name": "status", "type": "enum", "source_column": "status", "editable": true,
                   "transitions": {"접수": ["승인", "반려"]}}]}],
 "link_types": [{"api_name": "order_customer", "from": "order", "to": "customer",
                 "on": [["customer_id", "customer_id"]], "cardinality": "N:1"}],
 "actions": [{"api_name": "approve_order", "on": "order", "effect": {"set": {"status": "승인"}},
              "run_role": "editor", "approval": "required"}]}
```

## 4. 자동 추출
`ontology.extract` 작업(워커)이 초안을 만든다. 결과는 항목별 제안(`ontology_proposal_items`)이고 각 항목에 근거를 붙인다.

| 단계 | 누가 | 무엇을 |
|---|---|---|
| 1. 구조 | 규칙(AI 없음) | 데이터셋 → 객체 종류 후보, 열 → 속성과 형식, 날짜·개인정보 표시. 키 후보는 전체 행으로 유일성을 확인한다 |
| 2. 관계 | 규칙 | 카탈로그의 외래 키. 없으면 형식과 이름으로 후보를 줄인 뒤, 한 열의 값이 상대 키에 얼마나 들어 있는지(포함률)와 카디널리티를 전체 행으로 잰다 |
| 3. 규칙 | 규칙 | 빈 값 0% → 필수, 고유값이 적은 문자열 → 허용값, 숫자 범위 → 범위. 관찰일 뿐 업무 규칙이 아니므로 모두 `info`로 시작한다 |
| 4. 의미 | AI | 한국어 이름과 설명, 객체가 아닌 표(코드표, 이력) 가려내기, 관계 이름, 파생 속성, 업무 규칙, 상태 전이, 동작 후보 |
| 5. 검사 | 규칙 | AI 출력을 스키마로 검증하고 실제 열·형식·값과 대조한다. 맞지 않으면 버리고 버린 수를 보여 준다 |
| 6. 승인 | 사람 | 항목별 승인, 수정 후 승인, 거절. 근거(외래 키, 포함률, 고유값 수, AI 추정)를 함께 보여 준다. AI가 낸 규칙과 동작은 일괄 승인할 수 없다 |

- SQL로 읽은 데이터셋은 결과 열이 어느 표에서 왔는지 기록하지 않는다. 그래서 외래 키는 후보를 고르는 데만 쓰고, 확정은 포함률로 한다.
- **AI로 나가는 것**: 열 이름, 형식, 통계와 가린 표본뿐이다. 기존 `assistant._for_ai`·`_mask`·`_untrusted`를 그대로 쓴다. 열 이름과 표본 안의 문장은 지시가 아니라 자료다(AGENTS.md 규칙 6).
- **AI 호출 수**: 무료 사용량은 워크스페이스당 월 30건이다(`billing.FREE_MESSAGES`). 데이터셋마다 부르면 데이터셋 30개인 워크스페이스는 한 번에 다 쓴다. 10개씩 묶고 전체 정리를 한 번 더해 **최대 4건**으로 막는다. AI가 실패하면 1~3단계 결과만으로 초안을 남긴다.

### 90%를 재는 법
90%는 목표이고 아직 측정값이 없다. 다음으로 잰다.
- **자동 생성률** = 고치지 않고 승인된 항목 ÷ 게시본의 전체 항목(사람이 고치거나 새로 넣은 것 포함).
- **정확도** = 고치지 않고 승인된 항목 ÷ 사람이 판단한 제안 전체(거절 포함). 이것 없이 생성률만 보면 틀린 제안을 많이 내도 드러나지 않는다.
- **종류별로 따로 낸다.** 속성은 열을 옮기기만 해도 맞아서 전체 평균을 끌어올린다. 90% 판정은 객체·키·관계·규칙·동작 **각각**에 하고, 속성은 따로 표시한다.
- **정답 세트**: 사람이 먼저 만든 온톨로지 5개(업종이 다른 것, 추출 규칙을 고칠 때 보지 않는 것 2개 포함)와 비교해 정밀도·재현율을 낸다. `make ai-eval`과 같은 방식의 스크립트로 돌린다.
- **확인 없이 누른 승인**을 걸러내려고 게시 후 14일 안에 고친 항목은 자동 생성에서 뺀다.

## 5. 객체를 푸는 방식
**선택: 데이터셋 버전 → 로컬 SQLite 색인(표준 라이브러리 `sqlite3`)**

1. 새 데이터셋 버전이 생기면 `ontology.bind` 작업이 열 존재, 형식, 키 유일성을 확인하고 통과할 때만 `ontology_bindings.dataset_version_id`를 앞으로 옮긴다. 실패하면 이전 버전을 계속 읽고 사유를 표시한다.
2. 조회가 오면 RLS 아래에서 게시된 정의와 바인딩을 읽는다. 색인 파일이 없으면 JSONL을 한 줄씩 읽어 만든다. 파일 이름에 테넌트, 데이터셋 버전, 정의 버전이 들어가므로 내용이 바뀌면 다른 파일이다.
3. 키와 관계 열에 색인을 만든다. 표와 열 이름은 `c0`, `c1`처럼 우리가 정하고 값은 항상 매개변수로 넘긴다. 사용자나 AI가 쓴 문자열은 SQL 문장에 들어가지 않는다.
4. 파생 속성과 규칙은 정의에서 SQL 식으로 바꿔 조회할 때 계산한다. 수정값이 바뀌어도 낡은 결과가 남지 않는다.
5. `object_edits`에서 마지막으로 반영한 `seq` 이후만 읽어 색인에 덮는다. 동작 적용은 워크스페이스 단위 advisory lock(트랜잭션 범위)으로 줄을 세워 `seq` 순서와 커밋 순서를 맞춘다. 수정값을 지울 때도 행을 없애지 않고 빈 값과 새 `seq`를 남겨 색인이 알 수 있게 한다.

**무료 플랜 비용 비교**

| 방식 | 저장 | 조회 | 판단 |
|---|---|---|---|
| Neon에 테넌트별 표로 적재 | 10만 행 하나가 JSONL로 약 22MB(아래 측정)다. 표와 색인으로도 비슷하거나 더 크다고 보면 20~40개에서 프로젝트 1GB가 찬다. 적재와 조회가 CU-시간을 쓴다 | 빠름 | 버림. 전 고객이 1GB를 나눠 쓴다 |
| JSONL을 매번 훑기(지금의 `_read`) | 추가 없음 | 조회마다 전체 파싱 | 버림. 몇 번만 조회해도 색인보다 비싸다 |
| 색인 파일을 만들어 R2에 보관 | 워크스페이스 250MB 몫을 더 쓰고, 올릴 때마다 Render 송신 5GB에서 빠진다 | 빠름 | 보류. 다시 만드는 시간이 문제가 되면 쓴다 |
| **로컬 SQLite 색인** | 영구 저장 추가 없음. 임시 디스크만 | 처음 한 번 만들고 이후 빠름 | **선택** |

- 개발 PC 측정(2026-12-29, 합성 10만 행 6열, JSONL 22MB): 전체 훑기 CPU 0.23초, 색인 만들기 CPU 0.43초(파일 18MB), 색인 조회 0.1ms 미만. Render의 0.1 CPU에서는 단순 환산으로 훑기 2.3초, 만들기 4.3초 이상이다. **Render 조건 실측은 아직 없다.** 구현 전에 재고, 10만 행 만들기가 20초를 넘으면 R2 보관 방식으로 바꾼다.
- SQLite는 프로세스 안의 라이브러리이고 별도 서버나 이미지가 없어 ADR-0005의 외부 엔진에 해당하지 않는다고 본다.
- Render 임시 디스크의 크기는 공식 한도를 확인하지 못했다(확인 필요). 색인은 별도 상한(기본 128MB, 오래 안 쓴 것부터 삭제)을 둔다. 만들기는 수집·XLSX와 같은 `datasets.HEAVY` 세마포어를 써서 메모리 정점이 겹치지 않게 한다.

## 6. 메타데이터 표
```mermaid
erDiagram
  tenants ||--o{ ontology_versions : has
  ontology_versions ||--o{ ontology_proposal_items : "초안의 제안"
  tenants ||--o{ ontology_bindings : has
  datasets ||--o{ ontology_bindings : feeds
  dataset_versions |o--o{ ontology_bindings : "확인된 버전"
  ontology_versions ||--o{ change_requests : "실행 당시 정의"
  change_requests ||--o| object_edits : "마지막 적용"
  ontology_versions {
    uuid id PK
    uuid tenant_id
    int version_no
    text state
    jsonb definition "최대 1MB"
    int row_version
    text created_by
    text published_by
  }
  ontology_proposal_items {
    uuid id PK
    uuid tenant_id
    uuid ontology_version_id FK
    text kind "object, property, link, rule, action, derived"
    text origin "rule, ai, human"
    jsonb proposed
    jsonb final
    jsonb evidence
    text state
    int row_version
  }
  ontology_bindings {
    uuid tenant_id PK
    uuid object_type_id PK
    uuid dataset_id FK
    uuid dataset_version_id FK
    text last_error_code
    timestamptz checked_at
  }
  change_requests {
    uuid id PK
    uuid tenant_id
    text kind "ontology.action"
    uuid ontology_version_id FK
    uuid action_id
    text object_key
    jsonb input
    jsonb before
    jsonb after
    text origin "user, ai"
    text requested_by
    text approved_by
    text state
    int row_version
  }
  object_edits {
    uuid tenant_id PK
    uuid object_type_id PK
    text object_key PK
    jsonb values
    jsonb base "수정 당시 원본 값"
    bigint seq
    uuid change_request_id FK
    int row_version
  }
```
- 모두 `platform` 스키마, `tenant_id`, RLS ENABLE·FORCE, `udcp_app`은 DML만. 테넌트가 섞인 참조를 막으려고 FK는 `(id, tenant_id)` 복합으로 건다. `worker.PURGE_TABLES`에 다섯 표를 모두 넣는다.
- `PUBLISHED`는 워크스페이스당 하나다: 부분 UNIQUE 인덱스 `(tenant_id) where state = 'PUBLISHED'`.
- **ADR-0007과의 관계(결정 필요)**: `object_edits`와 `change_requests`에는 업무 데이터 값이 들어간다. ADR-0007은 데이터 계층을 테넌트별 스키마에 두라고 하지만, 그 이유는 사용자가 쓴 SQL이 RLS를 우회할 수 있어서다. 여기는 우리 코드의 질의만 닿으므로 RLS FORCE 표에 두자고 제안한다. `webhook_events`와 `conversation_messages`도 업무 값이 들어올 수 있는데 이미 `platform`에 있다.

## 7. 상태 머신
`definitions.json`에 두 개를 더하고 하나는 기존 정의를 쓴다. 모두 `state_machine.transition`과 `guard_state` 트리거로만 바꾼다.

**`ontology_version`(새로)**

| from | to |
|---|---|
| DRAFT | VALIDATING · DISCARDED |
| VALIDATING | READY [검사 통과] · DRAFT [실패, 사유 표시] |
| READY | PUBLISHED [소유자·관리자] · DRAFT [다시 편집] |
| PUBLISHED | RETIRED [새 버전 게시와 같은 트랜잭션] |
| RETIRED / DISCARDED | (종료) |

VALIDATING이 따로 있는 이유는 키 유일성과 관계 포함률을 전체 행으로 확인하는 작업(job)이기 때문이다. 정의 수정은 DRAFT에서만 되고 `row_version`으로 동시 편집을 막는다.

**`ontology_proposal_item`(새로)**

| from | to |
|---|---|
| PROPOSED | ACCEPTED · EDITED · REJECTED · SUPERSEDED [다시 추출] |
| ACCEPTED / EDITED / REJECTED | PROPOSED [초안에서 되돌리기] |
| SUPERSEDED | (종료) |

**`change_request`(기존 정의, 첫 구현)**: DRAFT → PENDING_APPROVAL → APPROVED → EXECUTING → APPLIED 또는 FAILED, 되돌리기는 ROLLING_BACK → ROLLED_BACK.
- `approval: none`: 사람이 직접 누른 동작은 정책이 승인자다(actor `system`, reason `policy.auto_approved`). 경로는 같고 이력도 남는다. 04 §2.6의 "요청자와 다른 승인자"에 이 예외를 더해야 한다.
- `approval: required`: 요청한 사람이 아닌 편집자 이상이 승인한다. 멤버가 한 명뿐이면 승인할 수 없으므로 게시 검사에서 경고한다.
- **AI가 낸 요청은 `none`이어도 사람이 승인한다.** `required`이면 그 에이전트를 실행한 사람도 요청자로 본다.
- 실행은 한 트랜잭션이다: 선행 조건과 업무 상태 전이를 다시 검사하고, `object_edits`를 `row_version` 조건으로 쓰고, APPLIED로 옮긴다. 실패하면 모두 되돌린 뒤 별도 트랜잭션에서 FAILED를 남긴다.
- 되돌리기는 `before` 값으로 하고 04 §2.6대로 승인을 받는다. 그 뒤에 다른 동작이 같은 객체를 바꿨으면 거절한다.

## 8. 정의의 버전과 이전
- 게시본은 고치지 않는다. 게시본을 복사해 새 DRAFT를 만들고 게시한다. 이전 버전으로 돌아가는 것도 그 버전을 복사해 새로 게시하는 것이다.
- 조회는 항상 게시본 하나만 본다. 응답에 `ontology_version`과 `dataset_version_id`를 넣어 결과의 근거를 남긴다.
- **호환되는 변경**(추가, 이름표·설명 수정)은 바로 게시한다. **깨지는 변경**(삭제, 형식·키·관계 열 변경)은 앱이나 에이전트가 쓰고 있으면 `CONFLICT.IN_USE`로 거절하고 사용처를 보여 준다. 키를 바꿀 때는 남은 `object_edits`를 먼저 정리해야 한다.
- 게시된 온톨로지가 쓰는 데이터셋의 삭제도 `CONFLICT.IN_USE`로 막는다. 지금의 데이터셋 삭제는 진행 중인 적재만 확인한다.
- 원본 값이 수정 당시(`base`)와 달라져도 수정값이 이긴다. 대신 "원본이 바뀜"을 표시하고 사람이 수정값을 지울 수 있게 한다.

## 9. 권한
| 일 | 역할 |
|---|---|
| 객체 조회 | 모든 멤버 |
| 추출 실행, 초안 편집, 제안 승인 | owner, admin, editor |
| 게시 | owner, admin |
| 동작 실행 | 동작의 `run_role` 이상. viewer는 불가 |
| 동작 승인 | editor 이상. `required`이면 요청자 본인 제외 |

- 현장 엔지니어는 새 역할이 아니라 editor나 admin으로 초대한 멤버다.
- API 토큰에 `ontology` 스코프를 더한다. 이 스코프는 게시본에 연결된 데이터셋을 객체로 읽는 권한을 포함한다. 토큰은 동작을 **요청**할 수 있지만 승인할 수 없다. 자동 승인 규칙도 적용하지 않는다.
- **속성별 접근 제한은 1차 버전에 넣지 않는다.** 지금은 viewer도 `/datasets/{id}/rows`로 원본 행을 그대로 읽는다. 객체에서만 가리면 보호하는 것처럼 보일 뿐이다. 필요하면 데이터셋 행 API와 함께 설계한다. 그때까지 개인정보 속성은 표시만 하고, AI로 보낼 때만 가린다.

## 10. 에이전트와 앱이 쓰는 API
| 경로 | 내용 |
|---|---|
| `GET /api/v1/ontology` | 게시본 정의 |
| `GET /api/v1/ontology/objects/{type}` | `where`(속성, 연산자, 값), `sort`, `limit` ≤ 500, `cursor` |
| `GET /api/v1/ontology/objects/{type}/{key}` | 객체 하나, 규칙 위반 포함 |
| `GET /api/v1/ontology/objects/{type}/{key}/links/{link}` | 연결된 객체 |
| `POST /api/v1/ontology/objects/{type}/aggregate` | 그룹과 집계(파이프라인 aggregate와 같은 연산) |
| `POST /api/v1/ontology/actions/{action}` | 변경 요청 생성. `Idempotency-Key` 필수 |
| `POST /api/v1/change-requests/{id}/approve` · `reject` · `rollback` | 사람만 |
| `GET /api/v1/ontology/openapi.json` | 게시본에서 만든 OpenAPI 3.1. `datasets.dataset_openapi`와 같은 방식 |

- 정의에 없는 이름은 `VAL.INVALID_INPUT`이다. 자유 SQL과 여러 단계를 한 번에 따라가는 질의는 받지 않는다.
- 에이전트 도구는 같은 함수를 부르는 네 개다: 정의 보기, 객체 찾기, 연결 따라가기, 동작 제안. 도구 결과는 `_untrusted`로 감싸고 `_mask`를 거친다.
- 객체 목록 경로를 `freetier.DOWNLOADS`에 넣어 송신 한도에 가까울 때 함께 멈추게 한다.

## 11. 한도와 실패
**무료 플랜 한도(기본값, 실측 후 조정)**: 객체 종류 30, 관계 60, 정의 1MB, `object_edits` 워크스페이스당 1만 행(행당 500B로 잡아 약 5MB), 추출 하루 3회, 색인 디스크 128MB. Neon 저장은 프로젝트당 1GB다(ADR-0016 §0, 2026-12-29 [공식 페이지](https://neon.com/docs/introduction/plans) 재확인). 0.5GB로 줄어도 위 한도는 그대로 쓸 수 있다. 넘으면 `RATE.QUOTA_EXCEEDED`다.

| 실패 | 동작 | 코드(모두 기존) |
|---|---|---|
| 원본 열이 사라지거나 형식이 바뀜 | 바인딩을 옮기지 않고 이전 버전으로 응답, 화면에 경고 | `SCHEMA.MISMATCH` |
| 새 버전에 키 중복·빈 키 | 위와 같음 | `DATA.DUPLICATE`, `DATA.REQUIRED_MISSING` |
| 실패가 이어져 확인된 버전이 보존 10개 밖으로 밀림 | 보존 정리에서 바인딩된 버전은 지우지 않는다(`_store`의 정리 조건에 추가) | — |
| 프로세스 재시작으로 색인이 사라짐 | 다음 조회에서 다시 만든다. 첫 조회만 느리다 | — |
| 색인 만드는 중 다른 무거운 작업 | 잠깐 기다린 뒤 재시도 안내 | `RES.CPU_THROTTLED` |
| R2 장애 | 만들어 둔 색인이 있으면 계속 응답 | `STORAGE.UNAVAILABLE` |
| AI 실패·잘못된 출력 | 규칙 기반 초안만 저장, AI 단계만 다시 실행 | `AI.INVALID_OUTPUT` 등 |
| 같은 객체에 동시 동작 | 하나만 적용 | `CONFLICT.CONCURRENT_UPDATE` |
| 잘린 데이터셋(10만 행 초과, 파이프라인 5천 행) | 객체가 빠질 수 있음을 결과와 게시 화면에 표시 | — |

마지막 줄이 가장 위험하다. 파이프라인은 소스당 5,000행까지만 읽는다(`pipelines.SOURCE_ROWS`). 합친 데이터셋으로 객체를 만들면 관계가 조용히 빠질 수 있다. 그래서 모듈 1의 한도 개선이 선행 조건이다. 잘림 여부는 지금 작업 결과에만 남으므로 데이터셋 버전에도 기록해야 한다.

## 12. 검토한 대안
- **그래프 DB나 RDF/OWL 저장소**: ADR-0005에 없는 외부 엔진이고 512MB에 함께 띄울 수 없다. 필요한 것은 1단계 관계 조회이지 추론이 아니다.
- **속성마다 한 행씩 두는 범용 표(EAV)를 Postgres에**: 10만 행 × 20열이 200만 행이 된다. 1GB를 여러 고객이 나눠 쓰는 조건에 맞지 않는다.
- **정의를 요소별 표로 나누기**: 버전 복사와 비교가 복잡해진다. 한 문서로 두면 버전 하나가 행 하나다. 파이프라인 `graph`도 JSONB 한 덩어리다.
- **AI가 처음부터 전부 만들기**: 키와 관계는 데이터로 증명할 수 있는데 추측으로 바꾸는 셈이다. 호출 수도 늘고 재현되지 않는다.
- **원본 DB에 바로 쓰기**: 되돌리기를 보장할 수 없다. 필요해지면 `change_request`의 다른 종류로 별도 ADR에서 다룬다.

## 13. 결과
- 좋은 점: 새 서버, 새 영구 저장 비용, 새 의존성이 없다. 앱과 에이전트가 같은 형식화된 API를 쓴다. 모든 쓰기에 요청자, 승인자, 이전 값이 남는다.
- 감수하는 점: 배포나 재시작 뒤 첫 조회가 느리다. API 프로세스가 둘 이상이면 프로세스마다 색인을 만든다. 객체 종류당 10만 행이 상한이다. 원본 시스템에는 아직 쓰지 못한다.
- 다시 볼 조건: 10만 행 상한에 걸리는 고객, API 프로세스 2개 이상, Render 조건 실측에서 색인 만들기 20초 초과 중 하나.

## 14. 결정이 필요한 것
- D1. 이 ADR의 채택.
- D2. 업무 값이 든 `object_edits`를 RLS 표에 둘지(권고), 테넌트별 스키마를 지금 만들지.
- D3. 1차 버전에서 원본 시스템에 쓰지 않는 것(권고).
- D4. 90% 판정을 종류별로 할지(권고), 전체 평균으로 할지.
- D5. 멤버가 한 명인 워크스페이스에서 `approval: required` 동작을 막을지(권고), 본인 승인을 허용할지.
