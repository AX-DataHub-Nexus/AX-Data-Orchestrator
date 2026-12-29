# 디자인 · UX 감사 (2026-12-29)

- 대상: `apps/control-center` (공개 사이트 + 콘솔). 읽기 전용 감사이고, 소스는 고치지 않았어요.
- 방법: 코드 정독, `DESIGN.md`(Nexus, "The Quiet Control Room") · `PRODUCT.md` 기준 대조, impeccable critique 기준과 ui-ux-pro-max 데이터 대시보드 지침.
- **화면 확인: SKIPPED.** `http://127.0.0.1:5173`에 개발 서버가 떠 있지 않아(접속 결과 000) 1440/390 스크린샷은 찍지 못했어요. 아래 내용은 모두 코드에서 읽은 것이고, 렌더링으로 검증한 것은 없어요. 구현한 뒤 `impeccable shot`이나 Playwright로 1440/390 화면을 확인해야 해요.
- 다크 모드: 없음. `index.css`는 라이트 테마만 있고 `theme-color #ffffff`예요. 브랜드가 "흰 컨트롤 룸"이라 다크 모드가 없는 것 자체는 결함으로 보지 않았어요. 다만 `color-scheme: light`가 선언되지 않아 OS가 다크 모드면 폼 컨트롤과 스크롤바가 어둡게 그려질 수 있어요(E-8).

심각도: **P0** 출시를 막음 · **P1** 중요 · **P2** 다듬기. 작업량: **S** 1시간 안 · **M** 반나절 · **L** 하루 이상.

> 콘솔 라우팅(`Console.tsx`, `lib/nav.ts`)은 지금 다른 에이전트가 고치고 있어요. B 그룹은 그 작업이 끝난 뒤에 진행하거나 같은 담당자에게 넘겨 주세요.

---

## A. 공용 토큰 · 컴포넌트 — `src/index.css`, `src/lib/ui.tsx`, `src/lib/dialog.tsx`, `src/lib/tabs.tsx`, `DESIGN.md`

| # | 심각도 | 위치 | 문제 | 수정 | 작업량 |
|---|---|---|---|---|---|
| A-1 | P1 | `index.css` `--radius-card: 14px` ↔ `DESIGN.md` card 24px · panel 20px | 카드 반경이 문서(24px)와 코드(14px)에서 달라요. 사이트 figure, 콘솔 카드, 파이프라인 패널이 모두 14px를 쓰는데 다이얼로그는 28px라서, "크기가 클수록 반경도 크게" 규칙에서 단계가 빠져요(카드 14 → 다이얼로그 28). | 한쪽으로 정해요. 콘솔 밀도에는 14–16px이 맞으니 `DESIGN.md` card를 16px로 고치고, `--radius-panel: 20px`(파이프라인 3패널, 사이트 figure)을 추가해요. 문서와 코드가 같은 값을 갖게 해요. | S |
| A-2 | P1 | `lib/ui.tsx` `KINDS.weak` `hover:bg-[#dcebfd]`, `KINDS.danger` `hover:bg-[#ffe0e0]` | Named Token 규칙 위반(raw hex). | `--color-primary-weak-hover: #dcebfd`, `--color-err-weak-hover: #ffe0e0`를 `@theme`에 넣고 클래스명으로 바꿔요. | S |
| A-3 | P1 | `lib/ui.tsx` `btn('weak')` 사용처 전반(Pipelines 툴바 4개, ApiDocs, Overview, Assistant) | `weak`(파란 바탕 + 파란 글씨)가 보조 버튼으로 많이 쓰여서 "파란색은 주 동작과 움직이는 데이터에만" 규칙이 흐려져요. 한 툴바에 파란 계열 버튼이 5개(weak 4 + primary 1) 보여서 주 동작이 눈에 띄지 않아요. | 원칙을 정해요. `weak`는 화면당 한 개, 주 동작 바로 다음 단계에만 써요. 나머지 보조 동작은 `grey`로 바꿔요. A-3을 먼저 정하고 C-1에 적용해요. | S |
| A-4 | P1 | `lib/ui.tsx` `input` = `h-14 text-[17px] rounded-2xl` 한 종류 | 입력창이 56px 한 크기라서, 작은 버튼(36px) 옆에 두면 높이가 어긋나요. 예: `ApiDocs` "실행해 보기"의 limit/offset 56px 입력 옆에 `btn('primary','sm')` 36px. | 버튼과 짝이 되게 `inputSm`(h-9, 14px, rounded-[10px])과 `inputMd`(h-12, 16px, rounded-[14px])를 추가하고, 툴바와 인라인 폼에서는 `inputSm`을 써요. 파이프라인 `field.replace('h-10','h-9')` 같은 즉석 치환도 이것으로 바꿔요. | S |
| A-5 | P1 | `lib/ui.tsx` `Field` | 필드 단위 오류 표시가 없어요. 검증은 브라우저 기본 말풍선(`required`, `pattern`)에 맡기는데, 이 말풍선은 브라우저 언어로 나오고 문구가 "~해요" 톤과 맞지 않아요(CreateWorkspace slug, Members 이메일). | `Field`에 `error?: string` prop을 추가하고 `aria-invalid`/`aria-describedby`를 연결해요. 표시는 `text-[13px] text-err` 한 줄이에요. 폼에는 `noValidate`를 주고 `onInvalid`/`onBlur`에서 한국어 문구를 넣어요. 예: "주소에 쓸 이름은 영문 소문자로 시작해 주세요". | M |
| A-6 | P1 | `lib/ui.tsx` 확인 대화상자 없음 → 파괴적 동작에 `window.confirm` 6곳 (Pipelines ×4, ApiTokens, DatasetDetail, Members 소유자 변경) | 같은 콘솔 안에서 삭제 확인이 브랜드 `Dialog`로 뜨기도 하고 브라우저 기본 창으로 뜨기도 해요. 기본 창은 스타일을 바꿀 수 없고 모바일에서 어색해요. | `useConfirm()` 훅을 만들어요(`Dialog` + `dialogFooter`를 쓰고, `tone: 'danger'`이면 확인 버튼이 `btn('danger','lg')`). 6곳을 모두 이 훅으로 바꿔요. | M |
| A-7 | P2 | `lib/ui.tsx` `CopyButton` | "복사됨"이 계속 남아 있고, 복사 실패를 처리하지 않아요(`void writeText`). | 1.6초 뒤에 "복사"로 돌아가게 하고, 실패하면 "복사하지 못했어요"를 보여 줘요. | S |
| A-8 | P2 | `lib/ui.tsx` `Chip` h-6(24px) ↔ `DESIGN.md` chip 28px | 문서와 크기가 달라요. | 콘솔 밀도에는 24px이 맞으니 `DESIGN.md`를 24px로 고쳐요. | S |
| A-9 | P2 | `lib/tabs.tsx` segment `on: 'shadow-sm'` | 칩·버튼에 그림자를 쓰지 않는 Flat Field 규칙과 충돌해요(탭이 선택됐다는 표시로 그림자를 써요). | `ring-1 ring-grey-200`로 바꾸거나, 탭은 예외라고 `DESIGN.md`에 적어요. | S |
| A-10 | P2 | `index.css` `.cta-panel`, `site/Login.tsx` aside `bg-[linear-gradient(155deg,#4a8af5…)]` | "그라디언트 채움 금지" 규칙 위반, 그리고 같은 그라디언트를 두 곳에서 따로 적었어요. | 단색 `bg-primary` 위에 점 패턴(`::before`)만 남겨요. 그라디언트를 유지하려면 `DESIGN.md`에 예외로 적고 `.brand-panel` 클래스 하나로 합쳐요. | S |

## B. 콘솔 셸 · IA · 온보딩 — `src/pages/Console.tsx`, `Tutorial.tsx`, `Overview.tsx`, `CreateWorkspace.tsx`, `AcceptInvite.tsx`

| # | 심각도 | 위치 | 문제 | 수정 | 작업량 |
|---|---|---|---|---|---|
| B-1 | **P0** | `Console.tsx` `MENU` (`/app/api-docs`가 `PATHS`에만 있음) | 제품의 마지막 단계인 "OpenAPI로 내보내기"가 메뉴에 없어요. 데이터셋 상세, 파이프라인 레시피, 에이전트 실행 카드를 거쳐야만 들어갈 수 있고, `?dataset=` 없이 열면 빈 화면이에요. 연결 → 가공 → 공개 흐름이 메뉴에서 보이지 않아요. | 메뉴 "데이터" 그룹에 4번째로 `{ to: '/app/api-docs', icon: 'code', label: 'API', hint: '데이터셋을 API로 내보내기' }`를 넣어요. `ApiDocs`는 `?dataset`이 없으면 "API로 공개된 데이터셋" 목록(데이터셋 + 버전 + 토큰 수)을 보여 주게 해요(C-6). | M |
| B-2 | P1 | `Console.tsx` `ACCOUNT` `{ label: '설정', hint: '크레딧과 사용 내역' }` → `/app/billing` | "설정"이라는 이름 아래에 실제로는 크레딧, AI 가격, 충전, 사용 내역, **API 토큰**이 있어요. API 토큰을 찾으려는 사용자가 "설정 > 크레딧" 페이지에 들어가야 해요. | 이름을 "사용량 · 결제"로 바꿔요. API 토큰은 B-1의 "API" 화면(또는 별도 `/app/tokens`)으로 옮기고, `ApiDocs`의 "API 토큰 만들기" 링크도 거기로 바꿔요. | M |
| B-3 | P1 | `Overview.tsx` `steps` | 시작하기 체크리스트가 "데이터셋 만들기"에서 끝나서, 가공과 API 공개 단계가 없어요. 두 번째 사용자를 초대하는 단계가 2번에 있어서 혼자 쓰는 사용자는 체크리스트를 끝낼 수 없어요. | 순서: 워크스페이스 → 데이터 연결 → 데이터셋 → 가공(파이프라인 1개 저장) → API로 공개(API 토큰 1개 이상). "팀원 초대"는 선택 항목으로 아래에 따로 둬요. 모두 끝나면 카드를 접어요. | M |
| B-4 | P1 | `Console.tsx` + `Tutorial.tsx` | 처음 들어오면 튜토리얼 모달이 화면을 막고 바로 아래 Overview 체크리스트와 같은 내용을 반복해요. "1분 데모"를 누르기 전에 4단계 모달을 넘겨야 해요. | 모달은 자동으로 열지 않아요. Overview 상단에 "Nexus 둘러보기" 링크로 두고, 처음 방문할 때는 체크리스트와 1분 데모 카드를 첫 화면으로 보여 줘요. 모달을 유지하려면 마지막 단계의 주 버튼을 "1분 데모 만들기"로 바꿔요. | S |
| B-5 | P1 | `Overview.tsx` stats | (1) 오류가 나면 `data`가 null이라 숫자 자리 skeleton이 계속 돌아요. (2) 관리자가 아니면 "대기 중인 초대"가 영원히 "—"로 남아 로딩처럼 보여요. (3) "연결된 서비스 1/3"이 무슨 뜻인지 바로 읽히지 않아요. | (1) `error && !data`이면 skeleton 대신 "—"을 보여요. (2) 관리자가 아니면 이 타일을 "데이터셋 N개"로 바꿔요. (3) "연결 3개 · 정상 1개"처럼 풀어 쓰고, 실패한 연결이 있으면 `Chip tone="err"`로 개수를 표시해요. | S |
| B-6 | P1 | `CreateWorkspace.tsx` | slug를 사용자가 새로 지어야 해요(영문 규칙 설명, 나중에 바꿀 수 없음). 첫 사용자가 막히는 지점이에요. 이 값은 콘솔 주소(`/app/w/<slug>`)가 되는데, 결과 주소를 미리 보여 주지 않아요. | 이름에서 slug 초안을 자동으로 만들어요(로마자로 바꾸고, 안 되면 `ws_` + 난수 4자리). 입력창 아래에 `nexus…/app/w/gana_data` 미리보기를 붙이고, 중복이면 바로 알려 줘요. A-5의 필드 오류를 써요. | M |
| B-7 | P2 | `Console.tsx` 모바일 헤더 | 390px에서 가로 스크롤 nav에 9개 항목이 들어가고, 현재 항목이 화면 밖에 있어도 그쪽으로 스크롤하지 않아요. 워크스페이스가 1개면 전환기가 보이지 않아 내 역할을 알 수 없어요. | 활성 항목에 `scrollIntoView({ inline: 'center', block: 'nearest' })`를 걸어요. 장기적으로는 하단 탭 5개(홈·연결·데이터셋·가공·에이전트)와 "더 보기" 시트로 나눠요. | M |
| B-8 | P2 | `Console.tsx` `ROLE_KO.viewer = '뷰어'` ↔ `site/Home.tsx` FAQ "보기 전용" | 역할 이름이 화면마다 달라요. | "뷰어"로 맞춰요(또는 둘 다 "보기 전용"). `labels.ts`에 하나만 두고 사이트에서도 가져다 써요. | S |
| B-9 | P2 | `Console.tsx` 사이드바 그룹 제목 `text-[12px] tracking-wide` | 한글에 `tracking-wide`를 주면 글자 사이가 벌어져 보여요. | `tracking-normal`로 바꿔요. | S |

## C. 데이터 흐름 화면 — `Sources.tsx`, `components/sources/*`, `Data.tsx`, `components/data/*`, `Pipelines.tsx`, `components/pipelines/*`, `ApiDocs.tsx`, `Chart.tsx`, `TableView.tsx`

| # | 심각도 | 위치 | 문제 | 수정 | 작업량 |
|---|---|---|---|---|---|
| C-1 | P1 | `Pipelines.tsx` 툴바 | 버튼 9–10개가 한 줄에 같은 무게로 있어요(삭제, 저장, 레시피, CSV, Excel, 데이터셋으로 저장, 실행). 저장은 grey, 실행은 primary, 내보내기 4개는 weak라서 순서와 무게가 맞지 않아요. 1024–1280px에서는 두 줄로 접혀요. | 왼쪽: 파이프라인 선택, 이름, 저장 상태. 오른쪽: `저장`(grey) · `실행`(primary). 나머지(레시피 링크, CSV, Excel, 데이터셋으로 저장, 삭제)는 "내보내기 ▾" 메뉴 하나와 "⋯" 메뉴(삭제) 하나로 묶어요. | M |
| C-2 | P1 | `Pipelines.tsx` | 저장된 목록(`items`)을 불러오는 동안 skeleton이 없고, 선택창이 "저장된 파이프라인 없음"으로 잘못 표시돼요. | `items === null`이면 placeholder를 "불러오는 중…"으로 두고 선택창을 disabled로 해요. | S |
| C-3 | P1 | `Pipelines.tsx`, `StepNode.tsx`, `StepConfig.tsx` | 11–12px 글자를 많이 써요(블록 목록, 단계 머리, "가져오기가 필요한 연결"). 운영 화면의 최소 가독 크기 13px보다 작아요. "AI Agent"만 영어예요. | 본문 최소 13px, 보조 라벨 12px까지로 정해요(11px 없앰). "AI Agent"는 "AI 가공"으로 바꿔요. `▸/▾` 텍스트 화살표는 `Icon chevron` 회전으로 바꿔요(다른 화면과 통일). | S |
| C-4 | P1 | `Pipelines.tsx` 390px | 캔버스가 420px 높이로 블록 목록 아래에 있고 설정 패널은 그 아래에 있어서, 블록을 누르면 설정이 화면 밖에서 열려요. React Flow 드래그 연결은 손가락으로 하기 어려워요. | `lg` 미만에서는 블록 설정을 하단 시트(`Dialog` 하단 정렬)로 열어요. 블록을 추가하면 앞 블록에 자동으로 이어지니 모바일에서는 "선택한 블록 뒤에 추가"만 안내해요. 손가락 연결을 지원하지 않는다는 점을 빈 상태 문구에 적어요. | M |
| C-5 | P1 | `Sources.tsx` 삭제 다이얼로그, `Members.tsx` 내보내기 다이얼로그 | 되돌릴 수 없는 동작의 확인 버튼이 `btn('primary')`(파란색)이에요. 삭제 요청 중 busy 상태가 없고, 실패해도 다이얼로그가 먼저 닫혀서 오류가 페이지 위에 떠요. | 확인 버튼을 `btn('danger','lg')`로 바꾸고, `busy` 동안 disabled에 "삭제하는 중…"을 보여 줘요. 실패하면 다이얼로그 안의 `ErrorBox`에 보여 주고 닫지 않아요. A-6 훅으로 통일할 수 있어요. | S |
| C-6 | P1 | `ApiDocs.tsx` | (1) 스펙 로딩이 실패해도 `!spec`이면 skeleton이 계속 남아서 오류와 로딩이 동시에 보여요. (2) 빈 상태 문구는 "'API로 쓰기'를 누르면"인데, 실제 버튼은 "API 문서 열기"예요. (3) `GET`에 `Chip tone="ok"`(초록)을 써요. 초록은 "실제 호출이 통과했을 때만" 쓰는 규칙이에요. (4) 파라미터 표는 390px에서 4열이 좁아 줄바꿈이 깨지는데 `overflow-x-auto`가 없어요. | (1) `!spec && !error`일 때만 skeleton을 보여요. (2) 빈 상태를 B-1의 목록으로 바꾸거나 문구를 실제 버튼 이름에 맞춰요. (3) `GET`은 `tone="grey"` + `font-mono`로 바꿔요. (4) 두 표를 `<div className="overflow-x-auto">`로 감싸고 `min-w-[420px]`를 줘요. | S |
| C-7 | P1 | `ApiDocs.tsx` 실행해 보기 | 결과가 20,000자에서 잘리는데, 잘렸다는 표시가 없어요. limit에 0이나 음수를 넣으면 조용히 바뀌어요. | 잘렸으면 "앞 20,000자만 보여요"를 붙여요. limit은 `type="number" min=1 max=500`으로 두고, 범위를 벗어나면 A-5 방식으로 오류를 표시해요. | S |
| C-8 | P2 | `Data.tsx` | 화면 이름은 "데이터셋"인데 탭은 "연결된 데이터 / 가져온 데이터"예요. 메뉴의 "데이터 연결"과 "연결된 데이터"가 비슷해서 헷갈려요. | 탭 이름을 "원본 둘러보기 / 내 데이터셋 N"으로 바꿔요. 데이터셋이 1개 이상이면 기본 탭을 "내 데이터셋"으로 해요. | S |
| C-9 | P2 | `Data.tsx` 데이터셋 행 | 행 하나에 칩 3개(확인 N, 상태, 화살표)와 출처 경로 `GET /country/KR;US;JP/indicator/…`가 그대로 나와요. 긴 경로가 `truncate` 없이 줄바꿈돼요. | 보조 줄에 `truncate`를 넣고, 경로는 `title`로만 보여 줘요. 상태가 "완료"면 칩을 숨기고 실패나 진행 중일 때만 보여 줘요(정상일 때는 조용하게). | S |
| C-10 | P2 | `Chart.tsx` `SERIES = ['#257de0', '#f47230', '#00b894']` | raw hex이고, 1번 색이 브랜드 primary(#2a6de6)와 거의 같지만 같지는 않아요. 3번 초록이 상태색 ok처럼 읽혀요. | `@theme`에 `--color-series-1..3`을 정의해요. 1 = primary, 2 = 주황 계열, 3 = 청록/보라 계열(ok 초록과 구분되게). dataviz 검증기로 대비를 확인해요. | S |
| C-11 | P2 | `Pipelines.tsx` `Preview`, `ValueCell.tsx` | 숫자 열을 판정하는 조건이 "모든 행이 number"라서, 문자열 숫자("1,234")는 왼쪽으로 정렬돼요. 중첩 JSON은 셀 안에서 펼쳐져 행 높이가 크게 바뀌어요. | 숫자 판정에 `num()`(Chart.tsx와 같은 함수)을 써요. 중첩 값은 셀 안에서 펼치지 말고 popover나 오른쪽 패널로 보여 줘요(행 높이 고정). | M |
| C-12 | P2 | `Sources.tsx` 목록 | 연결을 확인한 결과(`RESULT_TEXT`)가 펼친 행 안에만 있어요. 실패한 연결은 상태 칩 하나로만 보여요. | 실패한 행의 보조 줄에 실패 이유 한 줄(`text-err`)과 "다시 확인" 버튼을 바로 보여 줘요. | S |

## D. 관리 · 사용량 — `Members.tsx`, `Billing.tsx`, `components/ApiTokens.tsx`, `Audit.tsx`, `Security.tsx`

| # | 심각도 | 위치 | 문제 | 수정 | 작업량 |
|---|---|---|---|---|---|
| D-1 | P1 | `Billing.tsx`, `Pipelines.tsx` 배너, `site/Home.tsx` PRICE, `Login.tsx` | "토큰"이 세 가지 뜻으로 쓰여요: Nexus 에이전트 토큰(사용 단위), API 토큰(인증), "매달 30건"(사이트). 같은 사용량을 "무료 사용량", "에이전트 토큰", "건", "크레딧"으로 섞어 불러요. | 용어를 정해요. 사용 단위는 **"AI 사용 횟수"**(예: "이번 달 30회 중 12회 남음"), 돈은 **크레딧**, 인증은 **API 토큰**으로 써요. `labels.ts`에 문구 상수로 모아 사이트와 콘솔이 함께 써요. | M |
| D-2 | P1 | `Billing.tsx` 첫 화면 | 결제를 받지 않는 무료 베타인데 탭이 5개(크레딧, AI 가격, 충전 내역, 사용 내역, API 토큰)이고, 첫 카드가 "남은 크레딧 0"이에요. 사용자가 처음 보는 숫자가 0이에요. | 베타(`!paid`)에는 첫 카드를 "이번 달 AI 사용 N/30회"로 바꾸고, 크레딧 카드와 충전 내역 탭은 숨겨요. "베타 기간 동안 무료예요" 안내를 한 줄 넣어요. | S |
| D-3 | P1 | `Members.tsx` 초대 목록 | 대기 중인 초대 옆 버튼이 "취소" 한 단어이고 확인 없이 바로 실행돼요. 편집자나 뷰어는 초대 카드를 볼 수 없는데, 초대가 필요하면 어떻게 해야 하는지 안내가 없어요. | 버튼 이름을 "초대 취소"로 바꾸고, "다시 보내기"를 추가해요(같은 API를 다시 호출). 관리자가 아니면 "초대는 소유자나 관리자가 할 수 있어요"를 한 줄 보여 줘요. | S |
| D-4 | P2 | `Members.tsx` 소유자 승격 `window.confirm` | A-6과 같은 문제예요. 역할 Select가 바뀐 상태로 보이다가 취소하면 되돌아가요. | A-6 훅을 쓰고, 확인하기 전까지는 Select 값을 바꾸지 않아요. | S |
| D-5 | P2 | `Audit.tsx` | 200건만 불러오고 페이지 이동이 없어요. 보조 줄이 `truncate`라 긴 이메일이 잘려요. 날짜 그룹이 없어요. | "더 보기"(커서 기반) 버튼을 붙이고, 날짜별 소제목(오늘/어제/12월 26일)을 넣어요. 보조 줄은 `line-clamp-2`로 바꿔요. | M |
| D-6 | P2 | `Billing.tsx` 사용 내역 | `l.ref`(AI 모델 ID 등 내부 값)를 그대로 보여 줘요. 금액 열 정렬이 행마다 달라요(flex-wrap). | `ref`는 `AI_BRAND` 라벨로 바꿔요. 행을 `grid-cols-[1fr_auto]`로 두고 금액 열 너비를 고정해요. | S |

## E. 공개 사이트 · 스플래시 — `App.tsx`, `components/Splash.tsx`, `components/DataNetwork.tsx`, `pages/WorldMap.tsx`, `pages/site/Home.tsx`, `Shell.tsx`, `Login.tsx`, `visuals.tsx`, `index.html`

| # | 심각도 | 위치 | 문제 | 수정 | 작업량 |
|---|---|---|---|---|---|
| E-1 | P1 | `site/Home.tsx` hero: `DataNetwork`(Three.js) + `WorldMap`(cobe) 동시 사용 | 히어로 한 화면에서 WebGL 컨텍스트 2개가 동시에 계속 그려져요. 두 그림 모두 "여러 출처 → 허브"라는 같은 이야기를 해요. `DESIGN.md`의 "히어로 지도 옆에 두 번째 모션 금지" 규칙과 충돌해요. three 청크(gzip 약 150KB)와 cobe가 모두 첫 화면에서 받아져서 저사양 노트북에서는 GPU와 배터리를 많이 써요. Three.js 배경은 마스크로 가운데를 지워서 실제로 보이는 부분이 가장자리 점 몇 개뿐이에요. | 하나만 남겨요. 브랜드 규칙과 맞는 것은 **WorldMap(평면 지도) 하나**예요. DataNetwork를 꼭 쓰려면 히어로가 아닌 "어떻게 되는지"(#how) 섹션이나 `/services/connect` 히어로로 옮기고 WorldMap을 빼요. 남기는 쪽도 `requestIdleCallback` 뒤에 불러오고, `navigator.hardwareConcurrency <= 4`이거나 `saveData`이면 정적 SVG로 대신해요. | M |
| E-2 | P1 | `App.tsx` 스플래시를 공개 사이트에도 보여 줌 (세션 첫 방문) | 스플래시는 Landing 청크가 그려지고 `/me` 응답이 온 뒤에 사라지고, 사라지는 데 320ms가 더 걸려요. 처음 온 방문자(마케팅 유입)에게 히어로 LCP가 그만큼 늦게 보여요. API가 느리면 사이트 전체가 로고 화면에 막혀요(`user === undefined` 동안 `overlay`만 렌더). 공개 페이지는 `/me` 결과가 없어도 그릴 수 있어요. | 공개 사이트에서는 스플래시를 없애고, `/me`를 기다리지 않고 바로 렌더해요(헤더 CTA만 `signedIn`이 정해지면 바꿔요). 콘솔에서는 유지하되, 부팅이 300ms 안에 끝나면 스플래시를 아예 띄우지 않아요(지연 표시). | M |
| E-3 | P2 | `components/Splash.tsx` | 건너뛸 수 없지만, 실제 로딩에 묶여 있어서 인위적으로 늘린 시간은 없어요(좋아요). 다만 (1) `splash-glow`가 무한 반복하고, (2) 콘솔에서는 새로고침할 때마다 나오고, (3) `role="status"` 안에 라벨이 두 개(`aria-label="Nexus"`, sr-only "잠시만…")예요. 동작 줄이기 설정에서는 페이드만 남겨서 잘 처리했어요. | (1) glow는 1회만 재생해요. (2) E-2의 300ms 지연 표시를 적용해요. (3) 로고 `span`에 `aria-hidden`을 주고, 읽히는 것은 "Nexus를 여는 중이에요" 하나만 남겨요. | S |
| E-4 | P1 | `site/Home.tsx` hero 카피 | 제목 "원하는 데이터를 말하면, 키 하나로 연결돼요"는 연결만 말해요. 제품의 핵심 결과물인 "가공해서 API로 내보내기"가 첫 화면에 없어요. 배지 "AI 데이터 오케스트레이션 플랫폼"은 비개발자 대상 사용자에게 어려운 말이에요. `index.html` `<title>`("모든 데이터를 하나의 플랫폼으로")과 `SiteShell` title이 서로 달라요. | 서브카피를 "연결하고, 표 하나로 정리하고, 팀의 API로 내보내요. 키는 암호화해 보관해요."처럼 세 단계로 바꿔요. 배지는 "무료 베타"로 바꿔 E-6과 합쳐요. 두 title을 하나로 맞춰요. | S |
| E-5 | P1 | `site/Home.tsx` 신뢰 신호 | 신뢰 섹션은 기술 설명(봉투 암호화, RLS, 해시 체인)뿐이에요. 실제로 확인한 숫자나 상태가 없어요. | 히어로 CTA 아래에 확인 가능한 사실 한 줄을 넣어요. 예: "연결 {TOTAL}가지 · 공개 데이터 {N}곳 · 카드 등록 없음"(Login aside 문구를 재사용). `/status` 링크를 푸터만이 아니라 신뢰 섹션에도 둬요. 검증하지 않은 고객 로고나 수치는 넣지 않아요(하드 룰 1). | S |
| E-6 | P1 | `site/Home.tsx` PRICE, `Login.tsx` signup points | "무료 베타"라는 사실이 가격 표의 4번째 줄에만 있어요. "구독 없이, 쓴 만큼만"이라는 제목은 유료 과금이 지금 있다는 인상을 줘요. | 가격 섹션 제목을 "베타 기간에는 무료예요"로 바꾸고, 정식 과금(크레딧)은 "베타가 끝나면" 아래 블록으로 내려요. 히어로 배지(E-4)와 Login의 signup 문구에도 "무료 베타"를 같은 표현으로 넣어요. | S |
| E-7 | P2 | `site/Home.tsx` 마키(연결 서비스 2줄) | 그 자체는 괜찮지만, E-1을 고치기 전에는 히어로 2개 + 마키 2줄 + 플로우 점 + hub ping으로 움직이는 요소가 너무 많아요. | E-1을 고친 뒤에 다시 판단해요. 마키 한 줄을 정적 그리드로 바꾸는 것을 검토해요. | S |
| E-8 | P2 | `index.css` base | `color-scheme` 선언이 없어서, OS 다크 모드에서 네이티브 컨트롤과 스크롤바가 어둡게 그려질 수 있어요. | `:root { color-scheme: light; }`를 넣어요. | S |
| E-9 | P2 | `site/visuals.tsx` (raw hex 23곳) | 마케팅 일러스트에 raw hex를 썼어요. 토큰이 바뀌면 함께 바뀌지 않아요. | `var(--color-*)`로 바꿔요. SVG 속성에는 `fill="var(--color-grey-200)"`처럼 써요. | S |
| E-10 | P2 | `site/Login.tsx` | 화면이 좁을 때(lg 미만) 왼쪽 파란 패널이 사라지면서 신뢰 문구("키는 암호화해서 보관해요")도 함께 사라져요. `busy`가 남은 채 Google로 이동했다가 뒤로 오면 버튼이 계속 비활성일 수 있어요(bfcache). | 모바일에서는 신뢰 문구 한 줄을 버튼 아래 `points`에 넣어요. `pageshow`(persisted) 이벤트에서 `setBusy(false)`를 해요. | S |

## F. 에이전트 — `pages/Assistant.tsx`, `components/assistant/*`

| # | 심각도 | 위치 | 문제 | 수정 | 작업량 |
|---|---|---|---|---|---|
| F-1 | P2 | `Assistant.tsx` 메시지 카드, 입력창 | `shadow-[0_1px_2px…]`, `shadow-[0_2px_8px…]`, 추천 카드 `hover:shadow-sm`을 써요. Flat Field 규칙과 충돌해요. | 그림자를 없애고 `border-grey-200`과 hover `border-grey-300`만 남겨요. | S |
| F-2 | P2 | `Assistant.tsx` 입력창 아래 안내 3줄 | 390px에서 안내가 두 줄로 접혀 입력창 주변이 복잡해요. | 모바일에서는 "제안은 승인한 뒤에만 실행돼요" 한 줄만 보여 주고, 키 경고는 사용자가 키처럼 보이는 문자열을 붙여 넣을 때만 보여 줘요. | S |
| F-3 | P2 | `Assistant.tsx` AI를 쓸 수 없을 때 | textarea placeholder에 긴 안내가 들어가서 모바일에서 잘려요. | 입력창 위에 `ErrorBox` 형태의 안내와 "AI 키 넣기"(관리자) 또는 "사용량 보기" 버튼을 두고, placeholder는 짧게 줄여요. | S |

---

## 상태 점검 요약 (빈 화면 · 로딩 · 오류)

| 화면 | 빈 화면 | 로딩 | 오류 | 비고 |
|---|---|---|---|---|
| Overview | 있음 | 있음 | 있음 | 오류가 나도 숫자 자리 skeleton이 계속 돌아요 (B-5) |
| Sources | 있음 | 있음 | 있음(재시도) | 삭제가 실패하면 다이얼로그 밖에 보여요 (C-5) |
| Data | 있음 | 있음 | 있음 | 좋아요 |
| Pipelines | 있음(캔버스) | **없음** (C-2) | 있음 | |
| ApiDocs | 있음(문구 틀림) | 있음 | 오류와 skeleton이 동시에 보여요 (C-6) | |
| Assistant | 있음 | 있음 | 있음 | 좋아요 |
| Members | 혼자일 때 안내 있음 | 있음 | 있음 | |
| Billing | 탭별로 있음 | 있음 | 있음 | 베타 첫 화면 (D-2) |
| Audit | 있음 | 있음 | 있음 | 페이지 이동 없음 (D-5) |
| Security | — | 있음 | 있음 | |
| CreateWorkspace / AcceptInvite | — | 버튼 상태 | 있음 | 필드 단위 오류 없음 (A-5) |

공통으로 잘한 점: `ErrorBox`(trace_id, 오프라인 감지, 재시도), `PageGuard`로 페이지가 망가져도 콘솔 전체가 멈추지 않음, `prefers-reduced-motion`을 전역과 컴포넌트에서 처리함, 숫자 `tabular-nums`, 포커스 링, 터치 히트 영역 확장(`pointer-coarse`), `word-break: keep-all`. 이런 기반은 바꾸지 않아요.

## 병렬 작업 분배 (파일 소유권 기준)

| 담당 | 파일 | 항목 |
|---|---|---|
| 1. 토큰 · 공용 | `index.css`, `lib/ui.tsx`, `lib/dialog.tsx`, `lib/tabs.tsx`, `DESIGN.md` | A-1 – A-10, E-8 (**먼저 진행**: A-4, A-5, A-6이 다른 그룹의 선행 작업이에요) |
| 2. 콘솔 셸 · 온보딩 | `Console.tsx`, `Tutorial.tsx`, `Overview.tsx`, `CreateWorkspace.tsx`, `lib/labels.ts` | B-1 – B-9 (라우팅 작업이 끝난 뒤) |
| 3. 데이터 흐름 | `Sources.tsx`, `Data.tsx`, `Pipelines.tsx`, `ApiDocs.tsx`, `Chart.tsx`, `components/{sources,data,pipelines}/*` | C-1 – C-12 (C-6은 B-1과 맞춰서) |
| 4. 관리 · 사용량 | `Members.tsx`, `Billing.tsx`, `Audit.tsx`, `components/ApiTokens.tsx` | D-1 – D-6 (D-1 용어는 `labels.ts`에서 2번 담당과 맞춰요) |
| 5. 공개 사이트 | `App.tsx`, `Splash.tsx`, `DataNetwork.tsx`, `WorldMap.tsx`, `pages/site/*`, `index.html` | E-1 – E-10 |
| 6. 에이전트 | `Assistant.tsx`, `components/assistant/*` | F-1 – F-3 |

## 효과가 큰 수정 10가지

1. **B-1 (P0)** 메뉴에 "API"를 넣고, 데이터셋을 고르지 않고 들어와도 목록이 보이게 해요. 연결 → 가공 → API 흐름이 메뉴에서 보여야 해요.
2. **E-1** 히어로의 WebGL 2개를 1개로 줄여요(WorldMap만 남김). 성능과 브랜드 규칙 위반을 함께 해결해요.
3. **E-2** 공개 사이트에서 스플래시와 `/me` 대기를 없애서 LCP를 앞당겨요. 콘솔 스플래시는 300ms 지연 표시로 바꿔요.
4. **D-1** "토큰 / 크레딧 / 무료 사용량 / 건" 용어를 정리해서 "AI 사용 횟수 · 크레딧 · API 토큰"으로 고정해요.
5. **B-3 + B-4** 시작하기 체크리스트를 가공과 API 공개까지 늘리고, 자동으로 뜨는 튜토리얼 모달을 없애요.
6. **A-6 + C-5** 파괴적 동작 확인을 브랜드 `Dialog` + danger 버튼으로 통일해요(`window.confirm` 6곳, primary 삭제 버튼 2곳).
7. **A-5 + B-6** 필드 단위 한국어 검증 메시지를 넣고, 워크스페이스 slug를 자동으로 만들어 첫 단계에서 막히지 않게 해요.
8. **C-1** 파이프라인 툴바를 "저장 · 실행 + 내보내기 메뉴"로 정리하고 파란 버튼 수를 줄여요(A-3).
9. **E-4 + E-6** 히어로 카피를 연결·정리·API 세 단계로 바꾸고, "무료 베타"를 첫 화면과 가격 섹션 제목에 넣어요.
10. **B-2 + D-2** "설정"을 "사용량 · 결제"로 바꾸고 API 토큰을 API 화면으로 옮겨요. 베타 기간에는 결제 화면을 사용 횟수 중심으로 단순하게 보여 줘요.
