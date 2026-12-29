# 접근성 감사: 콘솔과 공개 사이트 (WCAG 2.2 AA)

- 날짜: 2026-12-29
- 대상: `apps/control-center/src`, `apps/control-center/index.html`
- 방법: 소스 정적 분석. 브라우저, 스크린 리더(NVDA·VoiceOver·TalkBack), axe 실행은 하지 않았다. 대비값은 토큰 hex로 손계산했다. "확인 필요"는 실행해 봐야 확정된다.
- 감사 중에도 다른 작업자가 소스를 바꾸고 있었으므로 줄 번호는 읽은 시점 기준이다.
- 경로는 `apps/control-center/src/` 기준.
- 심각도: **심각**(기능을 못 씀) / **높음**(A·AA 위반, 주요 흐름) / **중간**(AA 위반, 우회 가능) / **낮음**(개선 권장)

## 0. 이미 잘 된 것

- `lang="ko"`, 네이티브 `<dialog>.showModal()`(포커스 가둠·Esc·복원), 탭 패턴의 화살표/Home/End, `Select`의 화살표/Home/End/글자 이동.
- 다크 테마는 없다(라이트만). 따라서 다크 대비 검사는 해당 없음.
- `prefers-reduced-motion`: 스플래시, `DataNetwork`, `WorldMap`, reveal, 전역 animation/transition 차단이 있다.
- 2.5.8 대상 크기: 버튼·아이콘 버튼은 24px 이상이거나 간격 예외를 만족한다(예외는 React Flow 핸들, 아래 F-PL3).
- 3.3.7 중복 입력, 3.3.8 접근 가능한 인증: 위반을 찾지 못했다.

### 색 대비 (`index.css`)

| 조합 | 비율 | 판정 |
|---|---|---|
| sub / white, grey-50, grey-100 | 5.17 / 4.95 / 4.70 | 통과 |
| body / white | 7.1 | 통과 |
| white / primary | 4.74 | 통과 |
| primary-text / white, primary-weak | 5.74 / 5.13 | 통과 |
| ok, warn, err / 각 weak 배경 | 5.1 / 4.7 / 5.2 | 통과 |
| primary / primary-weak | 4.24 | 아이콘(3:1)만 가능. 본문 글자에 쓰지 말 것 |
| 입력 테두리 grey-200 / white | 1.23 | **미달** (3:1, F-UI2) |
| 포커스 링 primary/15 ~ /40 | 1.2 ~ 1.75 | **미달** (F-SEL1) |
| white/85 / CTA 그라데이션 중앙 | 약 3.9 | **미달** (F-SH4) |
| 차트 2·3번 색 / white | 2.88 / 2.53 | **미달** (F-CH2) |

---

## 1. 공용 (먼저 고치면 여러 화면이 같이 해결된다)

### `lib/ui.tsx`

**F-UI1 · 높음 · 1.3.1, 3.3.1, 3.3.2 · L85-93 `Field`**
`<label>`이 힌트·오류까지 감싸 입력 이름이 "이름 + 긴 설명"으로 읽히고, 오류가 설명으로 연결되지 않는다. `Select`를 감싼 곳(`AddDialog.tsx:112-115, 140-143, 195-200`)은 옵션 `li` 클릭이 label을 거쳐 버튼을 다시 눌러 목록이 다시 열릴 수 있다(확인 필요).
```tsx
export function Field({ label, hint, error, children }:
  { label: string; hint?: string; error?: string; children: ReactElement<Record<string, unknown>> }) {
  const id = useId()
  const describedBy = [hint && `${id}-hint`, error && `${id}-err`].filter(Boolean).join(' ') || undefined
  return (
    <div className="grid gap-2">
      <label htmlFor={id} className="text-[15px] font-semibold text-body">{label}</label>
      {cloneElement(children, { id, 'aria-describedby': describedBy, 'aria-invalid': error ? true : undefined })}
      {hint && <span id={`${id}-hint`} className="text-[13px] leading-relaxed text-sub">{hint}</span>}
      {error && <span id={`${id}-err`} className="text-[13px] text-err">{error}</span>}
    </div>
  )
}
```
모든 사용처의 자식은 하나여야 한다. `NewHttpDataset.tsx`는 `{err(...)}`를 `error` prop으로 옮긴다(F-DS1).

**F-UI2 · 중간 · 1.4.11 · L81-83 `input`**
입력 테두리가 1.23:1이다. `index.css`의 `@theme`에 `--color-field: #848e9a;`(white 3.3:1, grey-50 3.2:1)를 추가하고 `input`, `lib/select.tsx:96`, `StepConfig.tsx:12,41,53,124`, `Faq.tsx:125`, `Assistant.tsx:207`의 입력 테두리를 `border-field`로 바꾼다. 같은 파일의 `focus:outline-none`은 `focus:outline-hidden`으로 바꾼다(고대비 모드에서 포커스 유지).

**F-UI3 · 낮음 · 4.1.3 · L130-134 `CopyButton`**
"복사됨"이 안 읽힌다. 버튼 옆에 항상 마운트된 `<span role="status" className="sr-only">{copied ? '복사했어요' : ''}</span>`를 둔다.

### `lib/select.tsx`

**F-SEL1 · 높음 · 2.4.7, 1.4.11 · L95**
닫힌 콤보박스의 포커스 표시가 1.2:1 링뿐이다. `focus:outline-none focus-visible:ring-4 focus-visible:ring-primary/15`를 삭제하면 `index.css:44`의 전역 2px outline(4.74:1)이 적용된다.
같은 수정이 필요한 곳: `pages/TableView.tsx:163`, `components/data/ValueCell.tsx:19`, `pages/Assistant.tsx:154, 212`(`focus-visible:outline-none`과 옅은 ring 제거).

**F-SEL2 · 낮음 · 4.1.2 · L93, L117**
옵션이 0개일 때 `aria-activedescendant`가 없는 id를 가리킨다. `open && options.length ? ... : undefined`.

**F-SEL3 · 높음 · 4.1.2 · L15-18**
`role="combobox"`는 내용에서 이름을 가져오지 않는다. `label`이 없으면 이름 없는 콤보박스다. 타입에서 `label: string`을 필수로 바꿔 누락을 컴파일 오류로 잡는다(사용처는 F-PL4).

### `lib/dialog.tsx`

**F-DLG1 · 높음 · 2.4.11 · L5, L32**
`sticky bottom-0` 바닥글이 Tab으로 이동한 필드를 완전히 가릴 수 있다. L32 스크롤 컨테이너에 `scroll-pb-28`을 추가한다.

**F-DLG2 · 낮음 · 2.4.3 · 공통**
삭제·내보내기처럼 여는 버튼이 사라지면 포커스가 `body`로 간다. 완료 후 목록 제목(`tabIndex={-1}`)에 `focus()`.

### `index.css`

**F-CSS1 · 높음 · 1.3.1 (동작 버그) · L116**
`.marquee-track [aria-hidden] { display: none }`이 자손 전체에 걸린다. 모션 줄이기 설정에서 복제 목록뿐 아니라 모든 `BrandMark`와 `Icon`(둘 다 `aria-hidden`)이 사라진다.
```css
.marquee-track > ul[aria-hidden] { display: none; }
```

**F-CSS2 · 낮음 · 2.4.11 · L37**
공개 사이트의 64px 고정 헤더가 역방향 Tab 대상을 가릴 수 있다. `html { scroll-padding-top: 72px; }`.

### `App.tsx`, `lib/nav.ts`, `pages/Console.tsx`

**F-NAV1 · 높음 · 2.4.2 · `Console.tsx:128-171`**
콘솔이 `document.title`을 설정하지 않아 직전 공개 페이지 제목("로그인 · Nexus" 등)이 남는다.
```tsx
const pageName = [...MENU.flatMap((g) => g.items), ...ACCOUNT].find((n) => n.to === here)?.label
  ?? (here === '/app/api-docs' ? 'API 문서' : '콘솔')
useEffect(() => { document.title = `${pageName}${membership ? ` · ${membership.name}` : ''} — Nexus` }, [pageName, membership?.name])
```

**F-NAV2 · 중간 · 2.4.3 · `lib/nav.ts:14-20`**
화면 이동 후 포커스가 사라진 링크나 `body`에 남고 안내가 없다. `moved && !replace`일 때:
```ts
requestAnimationFrame(() => document.getElementById('main')?.focus({ preventScroll: true }))
```
`Console.tsx:225`와 `Shell.tsx:37`의 `<main>`에 `id="main" tabIndex={-1}`.

**F-NAV3 · 중간 · 2.4.1 · `Console.tsx:173-175`, `pages/site/Shell.tsx:35-36`**
건너뛰기 링크가 없다.
```tsx
<a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded-lg focus:bg-white focus:px-4 focus:py-2">본문으로 건너뛰기</a>
```

**F-APP1 · 낮음 · 1.3.1 · `App.tsx:22`** 로딩 문구가 landmark 밖이다. `<main>`으로 감싼다.

---

## 2. 데이터 가공 (파이프라인)

### `pages/Pipelines.tsx`

**F-PL1 · 심각 · 2.1.1 · L317-331**
React Flow에서 노드 선택·이동·삭제는 키보드로 되지만 **연결을 만들거나 바꿀 방법이 없다.** `add()`의 자동 체인만으로는 join의 두 입력, union, 재연결을 할 수 없다.
블록 설정 패널(L346-349)에 기존 `Select`와 `onConnect`를 쓰는 "입력 연결"을 추가한다.
```tsx
{KINDS[sel.data.type].inputs > 0 && (sel.data.type === 'join' ? ['left', 'right'] : [null]).map((h) => (
  <Select key={h ?? 'in'} size="sm" disabled={!canEdit}
    label={h === 'left' ? '왼쪽 입력' : h === 'right' ? '오른쪽 입력' : '입력 블록'}
    value={edges.find((e) => e.target === sel.id && (e.targetHandle ?? null) === h)?.source ?? ''}
    options={nodes.filter((n) => n.id !== sel.id && n.data.type !== 'output').map((n) => ({ value: n.id, label: nodeName(n) }))}
    onChange={(source) => onConnect({ source, target: sel.id, sourceHandle: null, targetHandle: h })} />
))}
```
`nodeName`은 `KINDS[type].label`에 순번을 붙여 같은 종류를 구분한다. union은 "입력 추가" Select와 입력별 "빼기" 버튼이 필요하다. 순환 연결은 기존 그래프 검증 결과를 그대로 보여 준다.

**F-PL2 · 높음 · 2.1.1 · L342-349**
블록 삭제가 Delete/Backspace뿐이라 터치·스위치 사용자가 지울 수 없다. 패널에 "블록 삭제" 버튼을 추가해 노드와 연결된 edge를 지우고 `setSaved(false)`.

**F-PL3 · 중간 · 2.5.8 · L324, `index.css`**
핸들이 기본 6px이고 클릭으로도 연결되는 조작 대상이다.
```css
.react-flow__handle { width: 12px; height: 12px; }
.react-flow__handle::after { content: ""; position: absolute; inset: -6px; border-radius: 999px; }
```

**F-PL4 · 높음 · 4.1.2 · L242**
저장된 파이프라인 `Select`에 이름이 없다. `label="저장된 파이프라인"`. `StepConfig.tsx:47`(`"조건"`), `:58`(`"합치는 방식"`), `:63`(`"계산 방법"`), `:68`(`"정렬 순서"`), `:92`(`"표"`)도 같다.

**F-PL5 · 중간 · 4.1.2, 3.1.2 · L324-330**
연결선 낭독이 "Edge from ai_x7k2q to …"이고 컨트롤 이름이 영어다.
```tsx
edges={edges.map((e) => ({ ...e, ariaLabel: `${nameOf(e.source)}에서 ${nameOf(e.target)}(으)로 연결` }))}
ariaLabelConfig={{
  'controls.ariaLabel': '보기 조절', 'controls.zoomIn.ariaLabel': '확대', 'controls.zoomOut.ariaLabel': '축소',
  'controls.fitView.ariaLabel': '전체 보기',
  'node.a11yDescription.default': 'Enter로 블록을 고르고, 화살표로 옮기고, Delete로 지워요. 연결은 블록 설정에서 바꿔요.',
  'edge.a11yDescription.default': 'Enter로 연결을 고르고 Delete로 지워요.',
}}
```
노드에도 `ariaLabel`(종류, 요약, 상태)을 준다. `ariaLiveMessage` 계열 영어 문구도 덮어쓴다(키 이름은 설치된 12.x 타입으로 확인).

**F-PL6 · 중간 · 4.1.3 · L259-260, L355-365**
실행 완료·실패가 안내되지 않는다. 항상 마운트:
```tsx
<p role="status" className="sr-only">{busy ? '실행 중이에요' : result ? (result.result ? `실행 완료, 전체 ${result.result.total}행` : '실행 실패, 블록 설정을 확인하세요') : ''}</p>
```
`recipe` 문단(L264)도 컨테이너를 항상 렌더한다.

**F-PL7 · 중간 · 1.4.1, 3.3.1 · L363, `StepNode.tsx:37`**
오류 전문이 `title`에만 있고 안내가 "빨간 글씨"라는 색에 의존한다. 선택한 블록 패널에 `sel.data.status.message`를 `ErrorBox` 모양으로 표시하고 문구를 "'오류'가 표시된 블록"으로 바꾼다. 노드 오류 앞에 "오류:"를 붙인다.

**F-PL8 · 중간 · 2.1.1, 1.3.1 · L376-377**
가로·세로 스크롤 표에 키보드 초점과 이름이 없다. 컨테이너에 `tabIndex={0} role="region" aria-label="미리보기 표"`, `<caption className="sr-only">실행 결과 미리보기</caption>`.

**F-PL9 · 낮음 · 4.1.2 · L302** `▸ ▾` 문자에 `aria-hidden="true"`.

---

## 3. 에이전트

### `pages/Assistant.tsx`
- **F-AS1 · 중간 · 1.3.1, 2.4.6 · L139**: 대화가 시작되면 `h1`이 사라진다. 항상 `<h1 className="sr-only">에이전트</h1>`를 두고 빈 화면 제목은 `h2`.
- **F-AS2 · 중간 · 1.4.10 · L120**: 고정 높이라 400% 확대에서 대화 영역이 0이 될 수 있다. `h-[calc(100dvh-109px)]`를 `min-h-[28rem] h-[calc(100dvh-109px)]`로 바꾼다(확인 필요).
- **F-AS3 · 낮음 · 2.3.3 · L44**: `behavior: 'smooth'`는 CSS 모션 차단을 무시한다. `matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'`.
- **F-AS4 · 낮음 · 4.1.3 · L132**: 지난 대화를 열어도 "답이 도착했어요"가 읽힌다. 전송이 끝났을 때만 문구를 설정한다.
- **F-AS5 · 낮음 · 1.3.1 · L167-199**: 사용자 메시지에 화자 표시가 없다. `<span className="sr-only">나: </span>`.

### `components/assistant/*`
- **F-AC1 · 중간 · 3.3.2, 1.3.1 · `SqlCard.tsx:29,36-37`**: 입력할 문구가 placeholder에만 있다. 라벨을 `확인하려면 "{word}" 입력`으로 하고, 위험 경고 문단에 id를 주어 `aria-describedby`로 연결.
- **F-AC2 · 낮음 · 4.1.3 · `RunStatus.tsx:32`**: `role="status"`가 버튼까지 감싼다. 상태 문장(L33-35)만 감싼다. `SqlCard.tsx:31-33` 실행 결과에도 status를 준다.
- **F-AC3 · 낮음 · 2.4.6 · `SourcesCard.tsx:41-48`**: "연결", "기존 연결 사용"이 반복된다. `aria-label={`연결: ${s.name}`}`처럼 보이는 글자로 시작하게 한다.

---

## 4. 데이터·연결

### `pages/TableView.tsx`
- **F-TV1 · 높음 · 2.1.1, 4.1.2 · L155-172**: `role="listbox"`인데 화살표 이동이 없고 모든 옵션이 Tab 정지점이다. 가장 작은 수정은 listbox 역할을 버리고 버튼 목록으로 바꾸는 것이다.
```tsx
<ul aria-label="열 목록">{cols.map((c) => <li key={c.name}>
  <button type="button" aria-pressed={on} onClick={() => setPicked(c.name)} onFocus={() => setPicked(c.name)} className="... w-full text-left">…</button>
</li>)}</ul>
```
- **F-TV2 · 낮음 · 4.1.3 · L177**: hover마다 `aria-live`가 읽는다. `aria-live` 제거, `aria-label="열 설명"`.

### `pages/Chart.tsx`
- **F-CH1 · 높음 · 4.1.2, 2.1.1 · L82, L108-112**: `role="img"` 안의 초점 요소는 스크린 리더에 노출되지 않고, 막대 수만큼 Tab 정지점이 생긴다. svg는 `role="group"`, rect는 `role="img"`. `tabIndex={i === (hover ?? 0) ? 0 : -1}`로 두고 좌우 화살표/Home/End로 `focus()`를 옮긴다. 초점 표시는 `focus-visible:stroke-primary focus-visible:stroke-2`(현재 옅은 fill은 거의 안 보인다).
- **F-CH2 · 중간 · 1.4.11, 1.4.1 · L8, L94-107, L139**: `SERIES = ['#257de0', '#d9580f', '#008f73']`(3.9:1 이상). 선 그래프는 `strokeDasharray={[undefined, '6 4', '2 3'][si]}`로 색 외 구분, 범례에도 같은 모양.
- **F-CH3 · 중간 · 1.3.1 · L129-134**: `<caption className="sr-only">{x}별 {measure}</caption>`, `th scope="col"`, 첫 칸은 `<th scope="row">`.
- **F-CH4 · 낮음 · 4.1.3 · L115**: tooltip의 `role="status"` 제거(rect의 이름과 중복 낭독).

### `components/data/*`
- **F-DS1 · 중간 · 3.3.1 · `NewHttpDataset.tsx:50-91`**: 오류를 F-UI1의 `error` prop으로 전달. 오류가 있는 `details`는 `open`으로. 제출 버튼이 이유 없이 비활성인 대신 `aria-describedby`로 이유를 연결.
- **F-DS2 · 중간 · 4.1.3 · `pages/Data.tsx:54-68`**: 3초 폴링으로 바뀌는 작업 상태가 안내되지 않는다. 항상 마운트한 `sr-only` status에 완료/실패 변화만 넣는다("{이름} 가져오기 완료").
- **F-DS3 · 중간 · 1.4.1, 1.1.1 · `CatalogBrowser.tsx:119`**: 연결 상태가 색 점뿐이다. `<span className="sr-only">{label}</span>`를 추가하고 점 모양이나 글자로도 구분(정상 외에는 Chip 권장).
- **F-DS4 · 낮음 · 4.1.3 · `CatalogBrowser.tsx:178-190`**: 검색·필터 결과 수를 status로 알린다.
- **F-DS5 · 낮음 · 2.4.6 · `DatasetDetail.tsx:40`, `:179`**: "취소"에 실행 시각을 포함한 `aria-label`. "모든 열 보기"는 `aria-pressed` 또는 밑줄(1.4.1).
- **F-DS6 · 낮음 · 2.1.1 · `DatasetDetail.tsx:100`, `:164`**: 스크롤 영역에 `tabIndex={0} role="region" aria-label`.

### `pages/Sources.tsx`, `components/sources/*`
- **F-SR1 · 중간 · 2.4.3, 4.1.3 · `AddDialog.tsx:65-93`**: 서비스를 고르거나 "이전"을 누르면 초점 버튼이 사라져 초점을 잃고 단계 변경이 안 들린다. 이름 입력에 `autoFocus`(L95), 목록으로 돌아오면 직전에 고른 버튼에 `focus()`.
- **F-SR2 · 중간 · 3.3.3 · `AddDialog.tsx:111,128,152,155,178,182,207,208`**: `pattern` 오류가 "형식을 맞추세요"만 나온다. `title="예: db.example.com"`처럼 형식을 알려 준다.
- **F-SR3 · 중간 · 4.1.3 · `Sources.tsx:85-90`**: 연결 확인 결과 status가 내용과 함께 마운트된다. `<div role="status">{r && …}</div>`로 컨테이너를 항상 렌더. "확인하는 중"도 같은 영역에 넣는다.
- **F-SR4 · 중간 · 1.4.1 · `Sources.tsx:50`**: 본문 링크가 주변 글자와 1.1:1이고 밑줄이 hover에만 있다. `underline underline-offset-2`. 같은 수정: `CatalogBrowser.tsx:152`, `Docs.tsx:48`.

---

## 5. 멤버·설정·기타 콘솔

- **F-MB1 · 중간 · 4.1.3 · `Members.tsx:70`, `Billing.tsx:96`, `ApiDocs.tsx:88`**: 조건부 마운트 live region은 안 읽힐 수 있다. 빈 컨테이너를 항상 렌더한다.
- **F-MB2 · 낮음 · 2.4.6 · `Members.tsx:78,108`, `ApiTokens.tsx:55`, `Security.tsx:54`**: 반복 버튼에 `aria-label={`취소: ${i.email}`}` 등.
- **F-TB1 · 중간 · 1.3.1 · `ApiDocs.tsx:58-77`, `Billing.tsx:137-145`, `pages/site/Legal.tsx:16-18`**: `<caption className="sr-only">`, `th scope="col"`, 행 머리 칸은 `th scope="row"`.
- **F-TB2 · 중간 · 1.4.10 · `ApiDocs.tsx:58,70`**: 320px에서 넘칠 수 있다. `overflow-x-auto` 래퍼(확인 필요).
- **F-TB3 · 낮음 · 4.1.2 · `ApiDocs.tsx:44`** 로딩 실패 시에도 Skeleton이 남는다. `error ? null : <Skeleton/>`.
- **F-OV1 · 중간 · 1.3.1 · `Overview.tsx:81-84`**: 완료 여부가 색·취소선·숨긴 아이콘뿐이다. `{s.done && <span className="sr-only">완료: </span>}`.
- **F-TU1 · 중간 · 1.3.1, 4.1.3 · `Tutorial.tsx:22-25`**: `key={s.title}`가 `aria-live` 노드를 새로 만들어 단계가 안 읽힌다. live 속성을 바깥의 고정 `<div aria-live="polite">`로 옮긴다. `ol aria-label`은 `aria-hidden`으로(진행 문구 L26이 이미 있음). 1단계로 돌아가면 "이전"이 사라지므로 `disabled` 대신 유지하거나 "다음"에 초점.
- **F-CW1 · 낮음 · 1.3.5 · `CreateWorkspace.tsx:30`** `autoComplete="organization"`.

---

## 6. 공개 사이트

- **F-MO1 · 높음 · 2.2.2 (A) · `components/DataNetwork.tsx:112-124`, `pages/WorldMap.tsx:63-68`, `index.css:53,77,105`**: 5초 넘게 자동으로 움직이는 3D 배경·지도 펄스·marquee를 멈출 컨트롤이 없다. OS 설정만으로는 충족되지 않고 marquee의 hover 정지는 키보드·터치에서 못 쓴다.
  헤더나 히어로에 "애니메이션 멈춤" 토글(`aria-pressed`, `localStorage`)을 두고 `document.documentElement.dataset.motion = 'off'` 설정:
```css
[data-motion="off"] .marquee-track, [data-motion="off"] .hub-dot::after { animation-play-state: paused; }
[data-motion="off"] .flow-dot { display: none; }
```
  `DataNetwork`의 `run()`과 `WorldMap`의 `tick`은 같은 값을 `still` 조건에 포함하고 변경 이벤트를 듣는다.
- **F-VS1 · 중간 · 1.1.1 · `pages/site/visuals.tsx:69,134`**: `md` 미만에서는 SVG가 `display:none`이고 `MobileFlow`는 `aria-hidden`이라 내용이 없다. `aria-hidden` 제거, `aria-label="예시 흐름"`의 `role="group"` 부여.
- **F-VS2 · 낮음 · 1.1.1 · `visuals.tsx:10,44`, `Connect.tsx:59`, `Security.tsx:27`**: 예시 화면 전체가 숨겨진다. `Shell.tsx:195` figure에 `aria-label`로 한 줄 요약.
- **F-SH4 · 중간 · 1.4.3 · `Shell.tsx:267`**: `text-white/85` 17px가 약 3.9:1. `text-white`로 바꾸고 `index.css:139` 그라데이션 시작색 `#4a8af5`(흰 글자 3.4:1)를 `#2a6de6`로. `Login.tsx:36`도 `text-white`.
- **F-SH5 · 낮음 · 2.1.1 · `Shell.tsx:47-78`**: 모바일 메뉴에 Esc 닫기와 버튼 초점 복원 추가.
- **F-SH6 · 낮음 · 2.4.2 · `Login.tsx:24` / `Shell.tsx:22`** 제목 구분자를 `—`로 통일.
- **F-DOC1 · 낮음 · 2.1.1 · `Docs.tsx:10-12`** 가로 스크롤 코드 블록에 `tabIndex={0}`, `aria-label="명령 예시"`.

---

## 7. 병렬 작업 분담

| 묶음 | 파일 | 항목 | 순서 |
|---|---|---|---|
| A 공용 | `lib/ui.tsx`, `lib/select.tsx`, `lib/dialog.tsx`, `index.css` | F-UI, F-SEL, F-DLG, F-CSS, F-PL3 CSS | 먼저 |
| B 셸·라우팅 | `App.tsx`, `lib/nav.ts`, `Console.tsx`, `Tutorial.tsx` | F-NAV, F-APP, F-TU | 병렬 |
| C 파이프라인 | `Pipelines.tsx`, `StepNode.tsx`, `StepConfig.tsx` | F-PL | 병렬 |
| D 에이전트 | `Assistant.tsx`, `components/assistant/*` | F-AS, F-AC | 병렬 |
| E 데이터 | `Chart.tsx`, `TableView.tsx`, `Data.tsx`, `components/data/*`, `Sources.tsx`, `components/sources/*` | F-CH, F-TV, F-DS, F-SR | A 다음 |
| F 콘솔 기타 | `Members`, `Billing`, `ApiDocs`, `ApiTokens`, `Overview`, `Security`, `CreateWorkspace` | F-MB, F-TB, F-OV, F-CW | 병렬 |
| G 공개 사이트 | `pages/site/*`, `WorldMap.tsx`, `DataNetwork.tsx` | F-MO, F-VS, F-SH, F-DOC | 병렬 |

## 8. 수정 후 검증 (이번에 실행하지 않음)

1. 마우스 없이: 연결 추가 → 데이터셋 → 파이프라인 join 구성·실행 → 결과 확인.
2. VoiceOver 또는 NVDA: 화면 이동 제목, 콤보박스 이름, 실행·연결 확인 결과 낭독. 목표 예: "저장된 파이프라인, 콤보 상자, 접힘", "차트, 1월: 매출 합계 120만".
3. 400% 확대(320 CSS px), 모션 줄이기, Windows 고대비 모드.
4. Playwright에 axe 검사 추가를 검토한다(새 의존성이라 별도 승인).
