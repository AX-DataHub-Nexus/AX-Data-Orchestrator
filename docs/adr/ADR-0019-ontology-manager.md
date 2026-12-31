# ADR-0019 온톨로지 관리자: 데이터셋 위에 얹는 객체·관계·규칙·동작 — 상태: **채택 (2026-12-29, 사용자 승인: 권고안대로)**

사용자 목표(2026-12-29): 다섯 모듈 중 둘째. 데이터에서 개체·관계·규칙을 뽑아 온톨로지를 만들고, 약 90%를 자동으로 만든 뒤 현장 엔지니어가 다듬는다. 다섯 모듈의 전체 범위와 순서는 [13-five-modules](../architecture/13-five-modules.md)에 있다.
구현: 추출·승인·게시·조회의 백엔드(M2a)가 `feat/ontology-core`에 있다(2026-12-30, 병합·배포 전). 동작·변경 요청·수정값과 화면은 없다. 설계와 다르게 만든 점은 §15에 있다.

## 1. 배경: 지금 코드에서 확인한 것
| 사실 | 근거 | 이 설계에 주는 뜻 |
|---|---|---|
| 데이터셋 행은 Postgres에 없다. R2의 `data/{tenant}/{dataset}/{version}.jsonl.gz`에 있고, Postgres에는 버전의 열 정보·프로필·제안만 있다 | `datasets._store` | "테넌트별 스키마의 표를 조인"하는 설계는 지금 불가능하다 |
| 테넌트별 스키마(`t_<slug>_*`)는 아직 만들지 않는다. 사용자가 쓴 SQL을 실행하는 기능이 생길 때 만든다 | ADR-0007 보완 | 온톨로지는 그 조건에 해당하지 않는다(우리 코드가 만든 질의만 실행) |
| 조건 조회(`where`)는 버전 전체를 한 줄씩 파싱한다 | `datasets._read` | 키 하나를 찾는 데도 전체를 훑는다. 에이전트의 반복 조회에 맞지 않는다 |
| 행 수 상한은 경로마다 다르다. 저장 상한은 데이터셋당 10만 행이지만 DB 수집은 1만 행, 파일은 40만 셀(20열이면 2만 행), 파이프라인은 소스당 5천 행에서 멈춘다. 운영에서는 한 번에 읽는 원본이 10MB까지다 | `profile.MAX_ROWS`, `datasets.DB_ROWS`, `filerows.MAX_CELLS`, `pipelines.SOURCE_ROWS`, `datasets.MAX_RAW` | 큰 표는 대부분 10만 행 전에 잘린다. 잘린 데이터로 만든 객체와 관계는 불완전하다 |
| 잘림 여부(`truncated`)는 작업 결과에만 남고 데이터셋 버전에는 없다 | `datasets._store` | 버전만 봐서는 완전한 데이터인지 알 수 없다 |
| 최근 버전 10개만 남긴다(ADR-0007에는 20으로 적혀 있으나 코드는 10). 워크스페이스당 데이터셋 30개 | `KEEP_VERSIONS`, `MAX_DATASETS` | 읽고 있는 버전이 지워지지 않게 해야 한다 |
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
| 관계 종류 | 양쪽 객체 종류, 양쪽 열, 카디널리티(1:1, N:1) | N:M은 첫 버전에서 뺀다. 연결 표를 객체 종류로 만들고 N:1 관계 두 개로 표현한다 |
| 파생 속성 | 같은 객체 안의 사칙연산, 문자열 잇기, 날짜 부분, 조건값 | 자유 수식과 코드는 받지 않는다. 관계를 따라가는 집계는 첫 버전에서 뺀다 |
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
| 2. 관계 | 규칙 | 카탈로그의 외래 키. 없으면 형식과 이름으로 후보를 줄인 뒤, 한 열의 값이 상대 키에 얼마나 들어 있는지(포함률)와 카디널리티를 저장된 전체 행으로 잰다. 어느 한쪽이라도 잘린 버전이면 결과를 `미검증`으로 표시한다 |
| 3. 규칙 | 규칙 | 빈 값 0% → 필수, 고유값이 적은 문자열 → 허용값, 숫자 범위 → 범위. 관찰일 뿐 업무 규칙이 아니므로 모두 `info`로 시작한다 |
| 4. 의미 | AI | 한국어 이름과 설명, 객체가 아닌 표(코드표, 이력) 가려내기, 관계 이름, 파생 속성, 업무 규칙, 상태 전이, 동작 후보 |
| 5. 검사 | 규칙 | AI 출력을 스키마로 검증하고 실제 열·형식·값과 대조한다. 맞지 않으면 버리고 버린 수를 보여 준다 |
| 6. 승인 | 사람 | **객체 종류 하나가 승인 단위다.** 키, 속성, 파생 속성, 관찰된 규칙을 한 화면에서 고치고 한 번에 승인한다. 관계, AI가 낸 업무 규칙, 동작은 각각 따로 승인한다. 근거(외래 키, 포함률, 고유값 수, 미검증 여부, AI 추정)를 함께 보여 준다 |

- SQL로 읽은 데이터셋은 결과 열이 어느 표에서 왔는지 기록하지 않는다. 그래서 외래 키는 후보를 고르는 데만 쓰고, 확정은 포함률로 한다.
- **AI로 나가는 것**: 열 이름, 형식, 통계와 가린 표본뿐이다. 기존 `assistant._for_ai`·`_mask`·`_untrusted`를 그대로 쓴다. 열 이름과 표본 안의 문장은 지시가 아니라 자료다(AGENTS.md 규칙 6).
- **AI 호출 수**: 무료 사용량은 워크스페이스당 월 30건이다(`billing.FREE_MESSAGES`). 데이터셋마다 부르면 데이터셋 30개인 워크스페이스는 한 번에 다 쓴다. 그래서 묶어서 보내고 전체 정리를 한 번 더해 **최대 4건**으로 막는다. 묶음은 데이터셋 수가 아니라 **직렬화한 크기**로 나눈다. `_untrusted`는 6만 자에서 말없이 자르므로 묶음 하나를 5만 자 이하로 만들고, 데이터셋 하나가 넘으면 통계부터 뺀다. 네 건 안에 못 넣은 데이터셋은 규칙 기반 초안만 만들고 그렇다고 표시한다. AI가 실패해도 1~3단계 결과는 남긴다.

### 90%를 재는 법
90%는 목표이고 아직 측정값이 없다. 승인은 객체 종류 단위로 하지만, 측정은 제안(`proposed`)과 승인본(`final`)을 비교해 요소 하나하나를 센다.
- **자동 생성률** = 고치지 않고 승인된 요소 ÷ 게시본의 전체 요소(사람이 고치거나 새로 넣은 것 포함).
- **정확도** = 고치지 않고 승인된 요소 ÷ 사람이 판단한 제안 요소 전체(거절 포함). 이것 없이 생성률만 보면 틀린 제안을 많이 내도 드러나지 않는다.
- **종류별로 따로 낸다.** 속성은 열을 옮기기만 해도 맞아서 전체 평균을 끌어올린다. 90% 판정은 객체·키·관계·규칙·동작 **각각**에 하고, 속성은 따로 표시한다.
- **정답 세트**: 사람이 먼저 만든 온톨로지 5개(업종이 다른 것, 추출 규칙을 고칠 때 보지 않는 것 2개 포함)와 비교해 정밀도·재현율을 낸다. `make ai-eval`과 같은 방식의 스크립트로 돌린다.
- 사용자가 확인 없이 승인하면 위 두 값이 부풀려진다. 그래서 90%를 대외에 말할 때의 근거는 정답 세트 결과로만 한다.

## 5. 객체를 푸는 방식
**선택: 데이터셋 버전 → 로컬 SQLite 색인(표준 라이브러리 `sqlite3`)**

**바인딩: 어떤 데이터셋 버전을 읽을지**
1. 검사 작업은 확인한 결과를 `{객체 종류 id: 데이터셋 버전 id}`로 `ontology_versions.validation`에 적는다.
2. 게시 트랜잭션은 이 기록으로 `ontology_bindings`를 덮어쓰고, 없어진 객체 종류의 행을 지운다. 기록된 버전이 그새 지워졌으면 게시를 거절하고 다시 검사하게 한다. 더 새로운 버전이 있으면 `ontology.bind` 작업을 넣는다.
3. 적재로 새 데이터셋 버전이 생기면 `ontology.bind`가 열 존재, 형식, 키 유일성을 확인한다. 통과하고 **게시본이 확인에 쓴 온톨로지 버전 그대로일 때만** 바인딩을 옮긴다. 그 사이 새로 게시됐으면 결과를 버리고 새 정의로 다시 확인한다. 실패하면 이전 버전을 계속 읽고 사유를 표시한다.

**색인 만들기**
1. `ontology.bind`가 확인하면서 색인도 만든다. 운영은 워커가 API와 같은 프로세스라 그 파일을 바로 쓴다. 재시작 뒤이거나 워커가 따로 도는 로컬 환경에서 파일이 없으면 첫 조회가 만든다.
2. `datasets._open`은 압축을 푼 전체를 메모리에 올리고 JSONL 캐시에도 넣으므로 쓰지 않는다. 압축된 객체를 받아 `gzip.GzipFile`로 한 줄씩 읽는다(예전 버전은 압축이 없다).
3. `datasets.HEAVY`를 잡고 만들어 수집·XLSX와 메모리 정점이 겹치지 않게 한다. 이 세마포어는 다시 들어갈 수 없으므로 적재 작업 안에서 색인을 만들지 않는다. 잡은 뒤 파일이 이미 생겼는지 다시 확인한다.
4. 임시 파일에 만든 뒤 `os.replace`로 바꿔, 덜 만들어진 파일을 읽지 않게 한다. 파일 이름에는 테넌트, 데이터셋 버전, 정의 버전이 들어간다. 데이터셋이나 워크스페이스를 지울 때 해당 파일도 지운다.
5. 표와 열 이름은 `c0`, `c1`처럼 우리가 정하고 값은 항상 매개변수로 넘긴다. 사용자나 AI가 쓴 문자열은 SQL 문장에 들어가지 않는다. 키와 관계 열에 색인을 건다.

**조회**
1. RLS 아래에서 게시본과 바인딩을 읽은 뒤에만 파일을 연다.
2. 파생 속성과 규칙은 정의에서 만든 SQL 식으로 조회할 때 계산한다.
3. 관계 따라가기는 한쪽 파일에서 값을 찾고 상대 파일에서 색인으로 조회한다. 두 파일을 함께 봐야 하는 "관계 대상 존재" 규칙만 `ATTACH`를 쓴다.
4. 수정값은 색인 파일 안에 적어 둔 `last_seq` 이후의 `object_edits`만 읽어 덮는다. 파일마다 잠금을 두고, 덮기와 `last_seq` 갱신을 SQLite 트랜잭션 하나로 한다. 동작 적용은 워크스페이스 단위 advisory lock(트랜잭션 범위)으로 줄을 세워 `seq` 순서와 커밋 순서를 맞춘다. 수정값을 지울 때는 행을 없애지 않고 빈 값과 새 `seq`를 남긴다.

**무료 플랜 비용 비교**

| 방식 | 저장 | 조회 | 판단 |
|---|---|---|---|
| Neon에 테넌트별 표로 적재 | 10만 행 하나가 JSONL로 약 22MB(아래 측정)다. 표와 색인으로도 비슷하거나 더 크다고 보면 20~40개에서 프로젝트 1GB가 찬다. 적재와 조회가 CU-시간을 쓴다 | 빠름 | 버림. 전 고객이 1GB를 나눠 쓴다 |
| JSONL을 매번 훑기(지금의 `_read`) | 추가 없음 | 조회마다 전체 파싱 | 버림. 몇 번만 조회해도 색인보다 비싸다 |
| 색인 파일을 만들어 R2에 보관 | 워크스페이스 250MB 몫을 더 쓰고, 올릴 때마다 Render 송신 5GB에서 빠진다 | 빠름 | 보류. 다시 만드는 시간이 문제가 되면 쓴다 |
| **로컬 SQLite 색인** | 영구 저장 추가 없음. 임시 디스크만 | 처음 한 번 만들고 이후 빠름 | **선택** |

- 개발 PC 측정(2026-12-29, 합성 10만 행 6열, JSONL 22MB. 운영의 한 번 수집 한도 10MB보다 큰 자료다): 전체 훑기 CPU 0.23초, 색인 만들기 CPU 0.43초(파일 18MB), 색인 조회 0.1ms 미만. Render의 0.1 CPU에서는 단순 환산으로 훑기 2.3초, 만들기 4.3초 이상이다. 아래 M0 측정이 이 환산을 대신한다.
- **M0 측정(2026-12-30, 로컬 컨테이너 0.1 CPU·512MB, 합성 자료, 크기마다 3회. Render 실서버가 아니다)**: 색인 만들기에 걸린 시간이다. 호스트 부하에 크게 좌우된다.

| 행×열 | 첫 측정(부하 6~11) | 다시 잰 값(부하 8~29) |
|---|---|---|
| 1만×6 | 1.5~2.0초 | 3.0~5.2초 |
| 2만×20 | 4.6~6.2초 | 9.4~18.2초 |
| 5만×6 | 6.9~10.1초 | 11.9~22.5초 |
| 5만×8 (한도의 모서리) | — | 9.4~9.9초(부하 4~6) |
| 6만 6천×6 | — | 16.4~31.0초 |
| 10만×6 | 16.5~20.4초 | 25.2~43.9초 |
| 10만×20 | 29.3~33.4초 | 41.0~70.7초 |

  키 조회와 관계 조회의 p95는 모든 크기에서 1ms 미만이다. 처음에는 40만 칸(행×열)만 제한했는데, 다시 재니 40만 칸 안쪽인 6만 6천×6열이 31초까지 걸렸다. 그래서 더 작은 쪽인 **색인 하나 5만 행, 그리고 40만 칸**으로 제한한다. 넘으면 `VAL.ONTOLOGY_DATA_TOO_BIG`이다. 이 한도 안에서도 호스트가 붐비면 20초를 조금 넘을 수 있다(최대 22.5초). 저장 상한 10만 행보다 작으므로 5만~10만 행 데이터셋은 객체로 읽을 수 없다. R2 보관 방식은 이 한도가 실제로 문제가 될 때 다시 본다.
- 메모리는 디스크 임시 폴더에서 200만×6열까지 최대 232MB로 버텼고, 임시 폴더가 tmpfs이면 200만×6열에서 OOM(종료 코드 137)이었다. 40만 칸 색인은 5~8MB라 어느 쪽이든 여유가 있다.
- SQLite는 프로세스 안의 라이브러리이고 별도 서버나 이미지가 없어 ADR-0005의 외부 엔진에 해당하지 않는다고 본다.
- Render 임시 디스크의 크기와 **임시 폴더가 메모리(tmpfs)인지**는 확인하지 못했다(SKIPPED: 실서비스 접근이 필요하다). 메모리라면 색인 128MB가 512MB 안에서 빠지므로 `UDCP_ONTOLOGY_DISK_MB`를 32 정도로 낮춰야 한다. 배포 전에 실제 서비스로 확인한다. 색인은 별도 상한(기본 128MB, 오래 안 쓴 것부터 삭제)을 둔다.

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
    jsonb definition "최대 512KB"
    int row_version
    text created_by
    text published_by
    jsonb validation "row_version, 객체 종류별 데이터셋 버전, 오류"
    timestamptz updated_at
  }
  ontology_proposal_items {
    uuid id PK
    uuid tenant_id
    uuid ontology_version_id FK
    text kind "object, link, rule, action"
    text origin "rule, ai, human"
    jsonb proposed
    jsonb final
    jsonb evidence
    text state
    int row_version
    timestamptz updated_at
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
    text kind "ontology.action, ontology.rollback"
    uuid rollback_of FK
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
    timestamptz updated_at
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
- 모두 `platform` 스키마, `tenant_id`, RLS ENABLE·FORCE, `udcp_app`은 DML만. 테넌트가 섞인 참조를 막으려고 FK는 `(id, tenant_id)` 복합으로 건다. 상태가 있는 세 표는 `created_at`, `updated_at`을 가진다(`transition()`이 `updated_at`을 쓴다). `state_machine.TABLES`에 세 표를 더한다.
- `PUBLISHED`는 워크스페이스당 하나다: 부분 UNIQUE 인덱스 `(tenant_id) where state = 'PUBLISHED'`.
- **ADR-0007과의 관계(D2로 결정)**: `object_edits`와 `change_requests`에는 업무 데이터 값이 들어간다. ADR-0007은 데이터 계층을 테넌트별 스키마에 두라고 하지만, 그 이유는 사용자가 쓴 SQL이 RLS를 우회할 수 있어서다. 여기는 우리 코드의 질의만 닿으므로 RLS FORCE 표에 둔다. `webhook_events`와 `conversation_messages`도 업무 값이 들어올 수 있는데 이미 `platform`에 있다.
- **ERD 초안을 대체한다**: 이 `change_requests`는 `docs/database/erd.md` 127~128행의 `change_requests`(`sql_text`, `target_connection_id`, `rollback_sql`)와 `approvals` 초안을 대신한다. 승인자는 한 명이므로 `approved_by`와 `state_transitions`로 충분하다. 채택되면 ERD를 고친다.
- **`dataset_versions` 변경**: `unique (id, tenant_id)`가 없어 복합 FK를 걸 수 없다. 이 제약과 `truncated boolean`(기존 행은 null = 모름)을 더한다. 내용이 같아 새 버전을 만들지 않을 때도 잘림 여부는 달라질 수 있다. 그래서 `udcp_app`에 `truncated` 열만 UPDATE 권한을 준다. append·upsert는 이전 버전이 잘렸으면 새 버전도 잘린 것으로 본다.
- **보존**: `change_requests`는 워크스페이스당 1만 행까지다. 끝난 요청은 180일 뒤 지우되 `object_edits`가 가리키는 것은 남긴다. 누가 언제 무엇을 했는지는 감사 로그와 `state_transitions`에 더 오래 남는다.
- **워크스페이스 삭제 순서**: `object_edits` → `change_requests` → `ontology_bindings` → `ontology_proposal_items` → `ontology_versions` → 기존 `dataset_versions` → `datasets`. FK 때문에 `PURGE_TABLES`에서 `dataset_versions` 앞에 넣는다.
- **토큰 스코프**: `apitokens.TokenIn.scopes`와 DB의 `api_tokens_scopes_check`(0033) 둘 다 허용 목록이다. `ontology`를 더하는 마이그레이션이 필요하다.

## 7. 상태 머신
`definitions.json`에 두 개를 더하고 하나는 기존 정의를 쓴다. 모두 `state_machine.transition`과 `guard_state` 트리거로만 바꾼다.

**`ontology_version`(새로)**

| from | to |
|---|---|
| DRAFT | READY [검사 작업 통과] · DISCARDED |
| READY | PUBLISHED [소유자·관리자] · DRAFT [다시 편집] · DISCARDED |
| PUBLISHED | RETIRED [새 버전 게시와 같은 트랜잭션] |
| RETIRED / DISCARDED | (종료) |

검사는 `ontology.validate` 작업이 한다. 검사 중이라는 상태는 두지 않는다. 작업이 죽으면 버전이 그 상태에 갇히기 때문이다. 진행 여부는 작업의 상태로 보여 주고, 버전은 통과할 때까지 DRAFT다. 실패하면 DRAFT에 남고 `validation`에 사유를 적는다. 검사를 시작할 때의 `row_version`과 다르면 결과를 버린다. 정의 수정은 DRAFT에서만 되고 `row_version`으로 동시 편집을 막는다.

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
- 실행은 한 트랜잭션이다: 선행 조건과 업무 상태 전이를 다시 검사하고, `object_edits`를 `row_version` 조건으로 쓰고, APPLIED로 옮긴다. 실패하면 모두 되돌려져 요청이 APPROVED로 남으므로, 두 번째 트랜잭션에서 APPROVED → EXECUTING → FAILED를 차례로 기록한다. 두 트랜잭션 사이에 프로세스가 죽으면 APPROVED로 남는다. sweep이 5분 넘은 APPROVED를 다시 실행하고, 상태와 `row_version` 조건 때문에 두 번 적용되지 않는다.
- **되돌리기도 요청이다.** `kind = ontology.rollback`, `rollback_of`로 원래 요청을 가리키는 새 행을 만들고 같은 승인 규칙을 거친다. 원래 동작이 `none`이면 실행 권한이 있는 사람이 바로 되돌리고, `required`이면 되돌리기를 요청하지 않은 사람이 승인한다. 적용할 때 한 트랜잭션에서 `before` 값을 쓰고 원래 요청을 APPLIED → ROLLING_BACK → ROLLED_BACK으로 옮긴다. 그 뒤에 다른 동작이 같은 객체를 바꿨으면 거절한다.
- **만료**: PENDING_APPROVAL이 72시간을 넘으면 `worker.sweep`의 새 작업이 EXPIRED로 옮긴다. 운영의 sweep은 한 시간 간격이라, 승인할 때도 72시간을 직접 확인한다.

## 8. 정의의 버전과 이전
- 게시본은 고치지 않는다. 게시본을 복사해 새 DRAFT를 만들고 게시한다. 이전 버전으로 돌아가는 것도 그 버전을 복사해 새로 게시하는 것이다.
- 조회는 항상 게시본 하나만 본다. 응답에 `ontology_version`과 `dataset_version_id`를 넣어 결과의 근거를 남긴다.
- **호환되는 변경**(추가, 이름표·설명 수정)은 바로 게시한다. **깨지는 변경**(삭제, 형식·키·관계 열 변경)은 앱이나 에이전트가 쓰고 있으면 `CONFLICT.IN_USE`로 거절하고 사용처를 보여 준다. 키를 바꿀 때는 남은 `object_edits`를 먼저 정리해야 한다.
- 어떤 데이터셋 버전을 읽을지는 게시본에 묶인다. 규칙은 §5의 바인딩에 있다.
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
| `POST /api/v1/ontology/actions/{action}` | 변경 요청 생성. `Idempotency-Key` 필수 |
| `GET /api/v1/ontology/requests`, `GET /api/v1/ontology/requests/{id}` | 변경 요청 목록과 상태. 토큰 스코프는 경로 앞부분으로 검사하므로(`auth.caller`) `ontology` 아래에 둬야 토큰이 자기 요청의 결과를 볼 수 있다 |
| `POST /api/v1/ontology/requests/{id}/approve` · `reject` · `rollback` | 사람만. API 토큰이면 `PERM.DENIED` |
| `GET /api/v1/ontology/openapi.json` | 게시본에서 만든 OpenAPI 3.1. `datasets.dataset_openapi`와 같은 방식 |

- 집계 경로는 첫 버전에 없다. 지표 부품이 필요해지는 앱 빌더(M4)에서 더한다.
- 잘린 버전에서 나온 응답에는 `truncated: true`를, 그런 버전이 낀 관계에는 `verified: false`를 넣는다.
- 정의에 없는 이름은 `VAL.INVALID_INPUT`이다. 자유 SQL과 여러 단계를 한 번에 따라가는 질의는 받지 않는다.
- 에이전트 도구는 같은 함수를 부르는 네 개다: 정의 보기, 객체 찾기, 연결 따라가기, 동작 제안. 도구 결과는 `_untrusted`로 감싸고 `_mask`를 거친다.
- 송신이 소프트 한도(3GB)에 닿으면 객체 조회도 멈춘다. 다만 `freetier.DOWNLOADS`에 넣지 않는다. 거기 넣으면 프로세스 전체에 두 개뿐인 무거운 요청 자리(`HEAVY_SLOTS`)도 차지해 화면 조회끼리 429를 낸다. 송신 검사만 받는 경로 목록을 따로 둔다. API 토큰 호출은 지금처럼 경로와 관계없이 자리를 쓴다.

## 11. 한도와 실패
**무료 플랜 한도(기본값, 실측 후 조정)**: 객체 종류 30, 관계 60, 정의 512KB(바이트), `object_edits` 워크스페이스당 1만 행(행당 500B로 잡아 약 5MB), `change_requests` 워크스페이스당 1만 행, 추출 하루 3회, 색인 디스크 128MB. Neon 저장은 프로젝트당 1GB다(ADR-0016 §0, 2026-12-29 [공식 페이지](https://neon.com/docs/introduction/plans) 재확인). 넘으면 `RATE.QUOTA_EXCEEDED`다.

| 실패 | 동작 | 코드(모두 기존) |
|---|---|---|
| 원본 열이 사라지거나 형식이 바뀜 | 바인딩을 옮기지 않고 이전 버전으로 응답, 화면에 경고 | `SCHEMA.MISMATCH` |
| 새 버전에 키 중복·빈 키 | 위와 같음 | `DATA.DUPLICATE`, `DATA.REQUIRED_MISSING` |
| 실패가 이어져 확인된 버전이 보존 10개 밖으로 밀림 | 보존 정리에서 바인딩된 버전은 지우지 않는다. `_store`의 용량 계산은 정리될 버전을 빼고 세므로, 지우지 않는 바인딩 버전은 다시 더해야 한다 | — |
| 프로세스 재시작으로 색인이 사라짐 | 다음 조회에서 다시 만든다. 첫 조회만 느리다 | — |
| 색인 만드는 중 다른 무거운 작업 | 잠깐 기다린 뒤 재시도 안내 | `RES.CPU_THROTTLED` |
| R2 장애 | 만들어 둔 색인이 있으면 계속 응답 | `STORAGE.UNAVAILABLE` |
| AI 실패·잘못된 출력 | 규칙 기반 초안만 저장, AI 단계만 다시 실행 | `AI.INVALID_OUTPUT` 등 |
| 같은 객체에 동시 동작 | 하나만 적용 | `CONFLICT.CONCURRENT_UPDATE` |
| 잘린 데이터셋(DB 1만 행, 파일 40만 셀, 파이프라인 소스당 5천 행, 원본 10MB, 저장 10만 행) | `dataset_versions.truncated`로 알고, 객체가 빠질 수 있음을 응답과 게시 화면에 표시. 한쪽이라도 잘린 관계는 `미검증` | — |

마지막 줄이 가장 위험하다. 주문 1만 건과 고객 1만 건만 읽은 상태에서는 관계의 포함률도 카디널리티도 믿을 수 없다. 그래서 한도 개선과 잘림 표시(로드맵 M1a)가 선행 조건이다.

## 12. 검토한 대안
- **그래프 DB나 RDF/OWL 저장소**: ADR-0005에 없는 외부 엔진이고 512MB에 함께 띄울 수 없다. 필요한 것은 1단계 관계 조회이지 추론이 아니다.
- **속성마다 한 행씩 두는 범용 표(EAV)를 Postgres에**: 10만 행 × 20열이 200만 행이 된다. 1GB를 여러 고객이 나눠 쓰는 조건에 맞지 않는다.
- **정의를 요소별 표로 나누기**: 버전 복사와 비교가 복잡해진다. 한 문서로 두면 버전 하나가 행 하나다. 파이프라인 `graph`도 JSONB 한 덩어리다.
- **AI가 처음부터 전부 만들기**: 키와 관계는 데이터로 증명할 수 있는데 추측으로 바꾸는 셈이다. 호출 수도 늘고 재현되지 않는다.
- **원본 DB에 바로 쓰기**: 되돌리기를 보장할 수 없다. 필요해지면 `change_request`의 다른 종류로 별도 ADR에서 다룬다.

## 13. 결과
- 좋은 점: 새 서버, 새 영구 저장 비용, 새 의존성이 없다. 앱과 에이전트가 같은 형식화된 API를 쓴다. 모든 쓰기에 요청자, 승인자, 이전 값이 남는다.
- 감수하는 점: 배포나 재시작 뒤 첫 조회가 느리다. API 프로세스가 둘 이상이면 프로세스마다 색인을 만든다. 객체 종류 하나는 5만 행·40만 칸까지이고(§5 M0 측정), 실제로는 수집 한도에서 먼저 잘릴 수 있다. 원본 시스템에는 아직 쓰지 못한다.
- 다시 볼 조건: 행 수 상한에 걸리는 고객, API 프로세스 2개 이상, Render 조건 실측에서 색인 만들기 20초 초과 중 하나.

## 14. 결정한 것 (2026-12-29, 모두 권고안대로)
- D1. 이 ADR을 채택한다.
- D2. 업무 값이 든 `object_edits`는 RLS 표에 둔다. 테넌트별 스키마는 지금 만들지 않는다.
- D3. 1차 버전은 원본 시스템에 쓰지 않는다.
- D4. 90% 판정은 종류별로 한다.
- D5. 멤버가 한 명인 워크스페이스에서는 `approval: required` 동작을 막는다.

## 15. 구현하면서 달라진 점 (M2a 백엔드, 2026-12-30)
| 설계 | 구현 | 이유 |
|---|---|---|
| 색인 파일 이름에 정의 버전 포함(§5) | 데이터셋 버전마다 파일 하나. 필요한 열 색인만 나중에 더한다 | 파일에는 원본 열이 그대로 들어가 정의가 바뀌어도 다시 만들 필요가 없다 |
| 관계의 `from`·`to`에 `api_name`(§3 예) | 객체 종류의 `id`. 키와 관계 열은 원본 열 이름 | 이름표를 바꿔도 참조가 깨지지 않는다 |
| "관계 대상 존재" 규칙(§3) | 규칙 종류에 없다. 검사가 관계마다 `rows`·`matched`를 세어 경고한다 | 관계가 이미 같은 사실을 담는다 |
| 상태 전이·`editable`·동작(§3) | 정의에 없다 | M2b 범위 |
| 관찰된 숫자 범위 → 범위 규칙(§4) | 음수가 없을 때 "0 이상"을 제안한다. 상한은 이름이 비율인 열(rate·ratio·percent)에만 1 또는 100으로 붙인다 | 관찰한 최소·최대는 다음 적재에서 바로 어긋난다 |
| 열 이름과 상관없이 규칙 제안(§4) | 범위는 이름이 수량·금액·비율일 때만 제안한다. 다른 객체를 가리키는 열과 이름 열에는 "정해진 값"을, 측정값과 역할 이름의 연결 열에는 "비어 있지 않음"을 제안하지 않는다(2026-12-31) | 규칙 정밀도 0.79 → 0.88(75/85), 재현율 0.94 → 0.95. 목표 0.90에는 못 미친다. 남은 오답 10개 중 9개가 "비어 있지 않음"이고, 데이터와 이름만으로는 가를 수 없다. 평가 자료에만 맞는 조건으로 0.90을 넘기는 길은 버렸다 |
| AI가 상태 전이·동작 후보까지(§4) | 이름·설명·단위, 객체가 아닌 표 표시, 관계 이름, 파생 속성, 업무 규칙만 받는다. 파생 속성과 규칙은 실제 행으로 계산해 맞지 않으면 버리고 센다 | M2b 범위 |
| AI 단계만 다시 실행(§11) | 추출 전체를 다시 실행한다. 사람이 정한 항목은 그대로 둔다 | 규칙 단계는 값싸고, 경로가 하나로 줄어든다 |
| 자동 생성률·정확도 지표(§4) | 계산하지 않는다. `proposed`와 `final`은 남기므로 나중에 셀 수 있다 | 아직 사용자의 승인 자료가 없다 |
| 데이터셋 삭제 거절 `CONFLICT.IN_USE`(§8) | `CONFLICT.USED_BY_ONTOLOGY` | 기존 문구는 진행 중인 적재를 말해 사용자가 할 일을 알 수 없다 |
| 깨지는 변경을 쓰는 곳이 있으면 거절(§8) | 게시한 `api_name` 변경만 거절 | 쓰는 앱과 에이전트가 아직 없다 |
| 오류 코드는 모두 기존(§11) | `VAL.ONTOLOGY_*` 6개, `CONFLICT` 3개, `DATA.TRUNCATED`를 더했다(05) | 비개발자에게 다음 할 일을 말하려면 문구가 따로 필요했다 |
| 한도(§11) | 새 초안 하루 10개, 검사 하루 60회를 더했다. 버린 초안, 대체된 제안, 끝난 버전의 제안은 1일 뒤 지우고 은퇴한 게시본은 최근 10개를 남긴다. 나머지 한도는 §16 | 모든 고객이 0.5GB를 나눠 쓴다 |

- 빈 문자열은 null로 읽는다. 파생 속성은 조회할 때 SQL로 계산하고 저장하지 않는다.
- API 토큰은 게시본 읽기만 된다. 추출·초안·버전 목록은 사람만 쓴다.
- `allowed` 규칙의 값은 데이터에서 온 분류 값이다. 그래서 정의, OpenAPI, 워크스페이스 내보내기에 실제 값이 들어간다.
- **측정(AI 없음, 직접 만든 정답 3개)**: 정밀도/재현율이 객체 1.00/1.00, 키 1.00/1.00, 관계 1.00/1.00, 규칙 0.79/0.94(허용값과 한계까지 같아야 하는 기준으로는 0.74/0.89)다. 규칙은 정밀도가 90%에 못 미친다. 관계 재현율은 쇼핑몰 정답을 보고 단어 하나(referrer)를 더하기 전에 0.95였다. 정답과 추출기를 같은 쪽이 만들었고 세트가 셋뿐이라 약한 근거다. 정답 5개라는 완료 조건은 채우지 못했다.
- 실제 AI 공급자 호출은 해 보지 않았다(SKIPPED: 키 없음). AI 단계는 가짜 응답으로만 테스트했다.

## 16. 보안·DB 검토 뒤 더한 한도 (2026-12-30)
| 한도 | 값 | 넘으면 | 언제 거절되나 |
|---|---|---|---|
| 정의 | 512KB(바이트). 객체 30개에 열 25개씩, 열마다 규칙 하나가 393KB | `VAL.ONTOLOGY_TOO_BIG` | 저장·승인 |
| 규칙 | 전체 1,000개, 객체당 400개, 객체당 허용값 5,000개 | 위와 같음 | 저장·승인 |
| 조회에 쓰는 열 묶음(키와 관계) | 객체당 20개 | 위와 같음 | 저장·승인 |
| 계산 속성 | 객체당 20개, 직접 넣는 글자 200자 | `VAL.ONTOLOGY_DERIVED_LIMIT` | 저장·승인 |
| 한 칸의 글자 | 10만 자 | `VAL.ONTOLOGY_CELL_TOO_BIG` | 추출(건너뜀)·검사 |
| 응답 한 쪽 | 4MB | `VAL.ONTOLOGY_PAGE_TOO_BIG` | 조회(실제 값의 길이는 저장할 때 알 수 없다) |
| 조회가 일으키는 색인 만들기 | 워크스페이스당 한 시간 40번 | `RATE.LIMITED` | 조회 |
| 추출·검사·바인딩 작업 시간 | 10분. 워커의 15분 기한보다 먼저 끝내고 다시 시도하지 않는다 | `VAL.ONTOLOGY_TOO_SLOW` | 작업 |
| 값만 보고 찾는 관계 후보 | 추출당 200번 | 나머지는 찾지 않음 | 추출 |

- 이름이 300자를 넘거나 200번째 뒤에 있는 열은 추출에서 빼고 제안의 근거(`evidence.skipped_columns`)에 적는다.
- **워크스페이스 하나의 최악 저장량**: 한도를 매일 끝까지 쓰면 버전이 약 41개(최근 30, 남기는 은퇴본 10, 게시본 1)다. 정의 약 21MB, 검사 결과 약 13MB, 제안 약 12MB를 더해 **약 46MB**(압축 전 계산값)다. 악의적인 워크스페이스 열 개 남짓이면 Neon 0.5GB가 찬다. 초안을 저장할 때마다 생기는 옛 행은 autovacuum 전까지 더해지며 이 값에 넣지 않았다.
- **알려진 한계: 지운 데이터셋의 값이 남는다.** `allowed` 규칙의 값은 데이터에서 온 분류 값이다. 데이터셋을 지워도 열린 초안, 제안, 은퇴한 게시본에 그 값이 남는다. 초안을 버리면 하루 뒤 지워지고, 은퇴한 게시본은 새 게시본 10개가 더 쌓여야 지워진다. 이름으로 알아본 개인정보 열에는 허용값을 만들지 않는다. 바로 지워야 하면 워크스페이스를 삭제한다.
