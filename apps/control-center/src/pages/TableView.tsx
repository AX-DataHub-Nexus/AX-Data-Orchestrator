import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, type Catalog, type CatalogItem, type Recommendation } from '../lib/api'
import { Dialog, dialogFooter } from '../lib/dialog'
import { Icon } from '../lib/icons'
import { btn, Chip, ErrorBox, type Tone } from '../lib/ui'

// Table view (docs/architecture/12 §browse): an ERD-style entity card with the table's columns and keys.
// Names come from the source (untrusted): rendered as text only.
function locate(cat: Catalog, full: string) {
  for (const g of cat.groups) {
    if (!full.startsWith(g.name + '.')) continue
    const it = g.items.find((i) => `${g.name}.${i.name}` === full)
    if (it) return { group: g.name, item: it }
  }
  return null
}

// Plain-language meaning of a column from its name and type (a guess, labelled as such in the UI).
const short = (t: string) => t.slice(t.lastIndexOf('.') + 1)
// An identifier as SQL text: Postgres "x", MySQL `x` (the server re-checks the statement either way)
const quote = (n: string, kind: string) => kind === 'mysql' ? `\`${n.replaceAll('`', '``')}\`` : `"${n.replaceAll('"', '""')}"`
const WORDS: [RegExp, string][] = [
  [/^(e_?mail)$|email/, '이메일 주소예요.'], [/phone|mobile|tel/, '전화번호예요.'],
  [/password|passwd|pw_hash/, '비밀번호를 알아볼 수 없게 바꿔 저장한 값이에요.'],
  [/token|secret|ciphertext|wrapped|_key$|^key$|hash/, '보안용 값이에요. 사람이 읽는 내용이 아니에요.'],
  [/^(state|status)$/, '지금 어떤 단계인지(예: 진행 중, 완료) 나타내요.'], [/role|permission|scope/, '어떤 권한을 가졌는지 나타내요.'],
  [/^(name|title|label|display_name|full_name)$/, '사람이 보는 이름이에요.'], [/slug/, '주소창에 쓰는 짧은 영문 이름이에요.'],
  [/amount|price|cost|total|fee|balance/, '금액이에요.'], [/currency/, '통화(원, 달러 등)예요.'],
  [/count|qty|quantity|_num$|rows|size/, '개수나 크기를 세는 숫자예요.'],
  [/version/, '몇 번째 버전인지 나타내요.'], [/^(type|kind|category|preset|plan)$/, '어떤 종류인지 나타내요.'],
  [/url|link|endpoint|host/, '웹 주소나 서버 주소예요.'], [/^ip|_ip$|ip_address/, '접속한 IP 주소예요.'],
  [/description|note|memo|comment|reason|message|detail/, '설명이나 메모 글이에요.'],
  [/config|settings|options|payload|meta|data$|json/, '여러 설정이나 내용을 묶어 담은 값이에요.'],
  [/(^|_)by$|actor|user_sub|owner|author/, '누가 했는지(사용자) 기록해요.'],
  [/error|failure/, '실패했을 때 그 이유를 담아요.'],
]
const WHEN: Record<string, string> = { created: '만들어진', updated: '마지막으로 바뀐', deleted: '지워진', expires: '만료되는', expired: '만료된',
  accepted: '수락된', revoked: '취소된', started: '시작된', finished: '끝난', completed: '끝난', sent: '보낸', paid: '결제된', canceled: '취소된',
  last_login: '마지막으로 로그인한', destroyed: '파기된', approved: '승인된', scheduled: '예정된', next_charge: '다음 결제 예정인' }
function plainType(t: string): string {
  const x = t.toLowerCase()
  if (x.includes('uuid')) return '고유 식별 번호'
  if (x.includes('timestamp')) return '날짜와 시각'
  if (x === 'date') return '날짜'
  if (x.startsWith('time')) return '시각'
  if (x.includes('bool')) return '예 / 아니요'
  if (/^(small|big)?int|integer|serial/.test(x)) return '정수'
  if (/numeric|decimal|real|double|float|money/.test(x)) return '숫자 (소수 포함)'
  if (x.includes('json')) return '여러 값을 묶은 JSON'
  if (x.includes('bytea')) return '이진 데이터'
  if (/char|text|citext/.test(x)) return '글자'
  if (x.endsWith('[]')) return '여러 값의 목록'
  if (/inet|cidr/.test(x)) return 'IP 주소'
  return x
}

function meaning(name: string, type: string, isPk: boolean, ref?: [string, string]): string {
  const n = name.toLowerCase()
  if (isPk && (n === 'id' || n.endsWith('_id') || n === 'key')) return '각 행을 하나씩 구분하는 고유 번호예요.'
  if (ref) return `${short(ref[0])} 표의 어떤 행과 이어지는지 알려 주는 번호예요.`
  const at = n.match(/^(.*?)_?(at|on|date|time)$/)
  if (at && /time|date/.test(type)) return WHEN[at[1]] ? `${WHEN[at[1]]} 날짜와 시각이에요.` : '날짜와 시각을 기록해요.'
  if (/^(is|has|can|should)_|enabled|active|_flag$/.test(n) || type === 'boolean') return '예/아니요로 상태를 표시해요.'
  for (const [re, text] of WORDS) if (re.test(n)) return text
  if (n.endsWith('_id')) return `${n.slice(0, -3)} 정보를 가리키는 번호예요.`
  if (/time|date/.test(type)) return '날짜와 시각을 기록해요.'
  return ''
}

// tenant is given only to editors: they may import a Postgres table or view as a dataset (one read-only query).
export function TableView({ cat, full, tenant, onNavigate, onClose }: { cat: Catalog; full: string | null; tenant?: string; onNavigate: (full: string) => void; onClose: () => void }) {
  const hit = full ? locate(cat, full) : null
  // remembered per table, so opening another table starts fresh without an effect
  const [impAt, setImpAt] = useState<{ full: string | null; state: 'busy' | 'done' | 'idle'; error: unknown }>({ full: null, state: 'idle', error: null })
  const imp = impAt.full === full ? impAt.state : 'idle'
  const impErr = impAt.full === full ? impAt.error : null
  const importable = !!tenant && ['postgres', 'mysql'].includes(cat.kind) && (hit?.item.type === 'table' || hit?.item.type === 'view')
  const doImport = async () => {
    if (!hit || !tenant) return
    setImpAt({ full, state: 'busy', error: null })
    try {
      await api('/datasets', { tenant, method: 'POST', body: JSON.stringify({
        connection_id: cat.connection_id, name: hit.item.name.slice(0, 100), sql: `select * from ${quote(hit.group, cat.kind)}.${quote(hit.item.name, cat.kind)}` }) })
      setImpAt({ full, state: 'done', error: null })
    } catch (e) { setImpAt({ full, state: 'idle', error: e }) }
  }
  const it: CatalogItem | undefined = hit?.item
  const pk = new Set(it?.pk ?? [])
  const fkTo = new Map<string, [string, string]>()  // column -> [referenced table, referenced column]
  for (const f of it?.fks ?? []) f.cols.forEach((c, i) => fkTo.set(c, [f.ref, f.ref_cols[i] ?? '']))
  const indexed = new Set((it?.indexes ?? []).map((ix) => ix[0]))
  const parents = [...new Set((it?.fks ?? []).map((f) => short(f.ref)))]
  const children = [...new Set((it?.refs_in ?? []).map((r) => short(r.from)))]
  const cols = [...(it?.columns ?? [])].sort((x, y) => Number(pk.has(y.name)) - Number(pk.has(x.name)))  // keys first, like an ERD
  const [picked, setPicked] = useState<string | null>(null)
  const sel = cols.find((c) => c.name === picked) ?? cols[0]

  return (
    <Dialog open={!!full} onClose={onClose} title={full ?? ''} size="lg">
      {it && (
        <div key={full} className="rise grid grid-cols-[minmax(0,1fr)] gap-6">
          <section className="flex flex-wrap items-start gap-3 rounded-xl border border-grey-200 bg-grey-50 p-4">
            <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-primary-weak text-primary"><Icon name="table" className="size-5" /></span>
            <div className="min-w-0 flex-1">
              <p className="flex flex-wrap items-center gap-2 text-[16px] font-bold">
                {it.purpose?.label ?? '기타'}
                {it.purpose?.traits.map((t) => <Chip key={t} tone={t === '개인정보 가능' ? 'warn' : 'grey'}>{t}</Chip>)}
              </p>
              <p className="mt-1 text-[14px] text-body">{it.purpose?.about}</p>
              <p className="mt-1 text-[12px] tabular-nums text-sub">이름과 열로 추정했어요{it.purpose?.why ? ` · 근거: ${it.purpose.why}` : ''}{it.rows != null ? ` · 약 ${it.rows.toLocaleString()}행` : ''}</p>
            </div>
          </section>

          {importable && (
            <section aria-label="데이터셋으로 가져오기" className="grid gap-2">
              <div className="flex flex-wrap items-center gap-3">
                <button type="button" className={btn('primary', 'sm')} disabled={imp !== 'idle'} onClick={() => void doImport()}>
                  {imp === 'busy' ? '가져오는 중…' : imp === 'done' ? '가져오기를 시작했어요' : '데이터셋으로 가져오기'}
                </button>
                <p className="text-[13px] text-sub" aria-live="polite">{imp === 'done' ? "'가져온 데이터' 탭에서 진행 상황을 볼 수 있어요." : '읽기만 해요. 앞에서부터 최대 1만 행을 가져와요.'}</p>
              </div>
              <ErrorBox error={impErr} />
            </section>
          )}

          {(parents.length > 0 || children.length > 0) && (
            <section aria-label="이어진 표" className="grid gap-1 rounded-2xl border border-grey-100 px-4 py-3 text-[14px] leading-relaxed text-body">
              {parents.length > 0 && <p>이 표의 각 행은 <b>{parents.join(', ')}</b>에 속해요. 그쪽 행이 있어야 여기 행을 만들 수 있어요.</p>}
              {children.length > 0 && <p><b>{children.slice(0, 6).join(', ')}</b>{children.length > 6 ? ` 외 ${children.length - 6}개` : ''} 표가 이 표의 행을 가리켜요. 여기 행을 지우면 그쪽에도 영향이 가요.</p>}
            </section>
          )}

          <section aria-label="표 구조" className="grid items-start gap-4 md:grid-cols-[minmax(0,1fr)_17rem]">
            <div className="overflow-hidden rounded-xl border border-grey-200 bg-white">
              <div className="flex items-center gap-2.5 bg-ink px-4 py-3 text-white">
                <Icon name="table" className="size-4 shrink-0 opacity-70" />
                <span className="min-w-0 flex-1 truncate text-[15px] font-bold">{it.name}</span>
                <span className="shrink-0 rounded-md bg-white/10 px-2 py-0.5 text-[12px] text-white/80">{hit!.group} · 열 {cols.length}</span>
              </div>
              {cols.length === 0
                ? <p className="px-4 py-6 text-center text-[14px] text-sub">열이 없거나 이 연결 계정으로는 구조를 볼 수 없어요.</p>
                : (
                  <ul className="max-h-[26rem] overflow-y-auto py-1" role="listbox" aria-label="열 목록">
                    {cols.map((c) => {
                      const ref = fkTo.get(c.name)
                      const key = pk.has(c.name)
                      const on = sel?.name === c.name
                      return (
                        <li key={c.name} role="option" aria-selected={on} tabIndex={0}
                          onMouseEnter={() => setPicked(c.name)} onFocus={() => setPicked(c.name)} onClick={() => setPicked(c.name)}
                          className={`relative mx-1 grid cursor-pointer grid-cols-[2.75rem_minmax(0,1fr)_auto] items-center gap-2 rounded-xl px-3 py-2 outline-none transition-colors ${on ? 'bg-primary-weak/60' : 'hover:bg-grey-50'} focus-visible:ring-2 focus-visible:ring-primary/40`}>
                          {on && <span className="absolute inset-y-2 left-0 w-1 rounded-full bg-primary" aria-hidden="true" />}
                          <span className="flex">
                            {key ? <Chip tone="blue">PK</Chip> : ref ? <Chip tone="ok">FK</Chip> : indexed.has(c.name) ? <Chip>IX</Chip> : null}
                          </span>
                          <span className={`truncate text-[14px] ${key ? 'font-bold' : 'font-medium'} text-ink`}>{c.name}</span>
                          <span className="truncate font-mono text-[12px] text-sub">{c.type}</span>
                        </li>
                      )
                    })}
                  </ul>
                )}
            </div>
            {sel && (
              <aside aria-live="polite" className="grid gap-3 rounded-2xl border border-grey-100 bg-grey-50 p-4 md:sticky md:top-0">
                <div>
                  <p className="text-[12px] font-semibold text-sub">열 설명</p>
                  <p className="mt-0.5 break-all text-[17px] font-bold text-ink">{sel.name}</p>
                  <p className="mt-1 flex flex-wrap gap-1.5">
                    {pk.has(sel.name) && <Chip tone="blue">기본키</Chip>}
                    {fkTo.has(sel.name) && <Chip tone="ok">연결 열</Chip>}
                    {indexed.has(sel.name) && !pk.has(sel.name) && <Chip>빠른 검색</Chip>}
                    {/^(e_?mail|phone|mobile|name|address|birth|ssn|rrn)|email|phone/i.test(sel.name) && <Chip tone="warn">개인정보 가능</Chip>}
                  </p>
                </div>
                <p className="text-[15px] leading-relaxed text-body">{meaning(sel.name, sel.type, pk.has(sel.name), fkTo.get(sel.name)) || '이름만으로는 용도를 짐작하기 어려운 열이에요.'}</p>
                <dl className="grid gap-2 rounded-xl bg-white p-3 text-[13px]">
                  <div className="flex justify-between gap-3"><dt className="text-sub">담는 값</dt><dd className="text-right font-medium text-ink">{plainType(sel.type)}</dd></div>
                  <div className="flex justify-between gap-3"><dt className="text-sub">원래 타입</dt><dd className="truncate text-right font-mono text-ink">{sel.type}</dd></div>
                  {pk.has(sel.name) && <div className="text-sub">같은 값이 두 번 들어갈 수 없어요.</div>}
                  {indexed.has(sel.name) && !pk.has(sel.name) && <div className="text-sub">이 열로 찾는 조회가 빨라요.</div>}
                </dl>
                {fkTo.get(sel.name) && (() => {
                  const [table, col] = fkTo.get(sel.name)!
                  return (
                    <div className="grid gap-1.5 rounded-xl bg-white p-3">
                      <p className="text-[13px] text-sub">이어진 표</p>
                      <button type="button" disabled={!locate(cat, table)} onClick={() => onNavigate(table)}
                        className="flex items-center gap-2 text-left text-[14px] font-semibold text-primary-text enabled:hover:underline disabled:text-ink">
                        <Icon name="table" className="size-4 shrink-0" /><span className="truncate">{short(table)}.{col}</span>
                      </button>
                      <p className="text-[12px] leading-relaxed text-sub">이 값은 {short(table)} 표에 실제로 있는 값만 들어갈 수 있어요.</p>
                    </div>
                  )
                })()}
              </aside>
            )}
          </section>
          {cols.length > 0 && <p className="-mt-3 text-[12px] text-sub">열에 마우스를 올리거나 누르면 오른쪽에 설명이 나와요 · PK 기본키 · FK 다른 표와 이어진 열 · IX 인덱스 · 설명은 이름과 타입으로 추정했어요</p>}
        </div>
      )}
    </Dialog>
  )
}

// ---- tuning: scan, pick, confirm, apply -------------------------------------------------------------------
const SEVERITY: Record<Recommendation['severity'], [string, Tone]> = { high: ['높음', 'err'], medium: ['보통', 'warn'], low: ['낮음', 'grey'] }
const SEVERITY_ORDER = { high: 0, medium: 1, low: 2 }
const GROUPS: [Recommendation['category'], string, string][] = [
  ['optimize', '최적화', '공간과 통계: 정리되지 않은 행, 오래된 통계, 쓰이지 않는 인덱스'],
  ['advance', '고도화', '구조: 기본키, 변경 시각 열, 큰 표 파티셔닝'],
  ['tuning', '튜닝', '조회 속도: 외래키 인덱스, 잦은 전체 스캔'],
  ['security', '보안', '권한과 개인정보: 공개 권한, 넓은 계정 권한, 암호화'],
]

// Printed through the browser ("PDF로 저장"): vector text with the page's own Korean font, no PDF library.
function DiagnosisReport({ name, recs }: { name: string; recs: Recommendation[] }) {
  const sev = (r: Recommendation) => SEVERITY[r.severity][0]
  const first = recs.filter((r) => r.severity === 'high').slice(0, 8)
  return createPortal(
    <article id="print-report" className="text-[11pt] leading-relaxed text-black">
      <h1 className="text-[20pt] font-bold">데이터 진단 리포트</h1>
      <p className="mt-1 text-[10pt] text-body">{name} · {new Date().toLocaleString('ko-KR')} · Nexus</p>
      <table className="mt-5 w-full border-collapse text-[10pt]">
        <thead><tr>{['관점', '높음', '보통', '낮음', '합계'].map((h) => <th key={h} className="border border-grey-300 px-2 py-1 text-left">{h}</th>)}</tr></thead>
        <tbody>{GROUPS.map(([cat, title]) => {
          const list = recs.filter((r) => r.category === cat)
          return <tr key={cat}><td className="border border-grey-300 px-2 py-1 font-semibold">{title}</td>
            {(['high', 'medium', 'low'] as const).map((s) => <td key={s} className="border border-grey-300 px-2 py-1">{list.filter((r) => r.severity === s).length}</td>)}
            <td className="border border-grey-300 px-2 py-1">{list.length}</td></tr>
        })}</tbody>
      </table>
      {first.length > 0 && (<>
        <h2 className="mt-6 text-[14pt] font-bold">먼저 할 일</h2>
        <ol className="mt-1 list-decimal pl-5">{first.map((r) => <li key={r.id}>{r.title} — {r.target}</li>)}</ol>
      </>)}
      {GROUPS.map(([cat, title, what]) => {
        const list = recs.filter((r) => r.category === cat)
        return (
          <section key={cat} className="mt-6">
            <h2 className="text-[14pt] font-bold">{title} <span className="text-[10pt] font-normal text-body">{what}</span></h2>
            {list.length === 0 ? <p className="mt-1">찾은 문제가 없어요.</p> : list.map((r) => (
              <div key={r.id} className="mt-3 break-inside-avoid border-l-2 border-grey-300 pl-3">
                <p className="font-semibold">{r.title} <span className="font-normal text-body">[{sev(r)}] {r.target}</span></p>
                <p>{r.detail}</p>
                {r.sql && <p className="mt-1 break-all font-mono text-[9pt]">개선 예시: {r.sql}</p>}
                {r.risk && <p className="text-[9pt] text-body">{r.risk}</p>}
              </div>
            ))}
          </section>
        )
      })}
      <p className="mt-8 text-[9pt] text-body">읽기 전용으로 살펴본 결과예요. 열 이름과 통계로 추정한 항목이 있으니 적용 전에 확인해 주세요.</p>
    </article>, document.body)
}

export function TuningDialog({ tenant, connId, name, open, onClose }: { tenant: string; connId: string; name: string; open: boolean; onClose: () => void }) {
  const [recs, setRecs] = useState<Recommendation[] | null>(null)
  const [cut, setCut] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const scan = async () => {
    setBusy(true); setError(null)
    try {
      const r = await api<{ recommendations: Recommendation[]; truncated: boolean }>(`/connections/${connId}/tuning/scan`, { tenant, method: 'POST' })
      setRecs(r.recommendations)
      setCut(r.truncated)
    }
    catch (e) { setError(e) } finally { setBusy(false) }
  }
  useEffect(() => { if (open) void scan() }, [open, connId])  // eslint-disable-line react-hooks/exhaustive-deps -- rescan on open only
  const print = () => {
    const title = document.title
    document.title = `데이터진단_${name}_${new Date().toISOString().slice(0, 10)}`  // the PDF's default file name
    window.addEventListener('afterprint', () => { document.title = title }, { once: true })
    window.print()
  }

  return (
    <Dialog open={open} onClose={onClose} title="데이터 진단" size="lg">
      <div className="grid grid-cols-[minmax(0,1fr)] gap-5">
        <ErrorBox error={error} />
        <p className="text-[14px] text-sub">이 연결을 읽기 전용으로 살펴보고 최적화·고도화·튜닝·보안 관점에서 고칠 점을 정리했어요. 원본 DB는 바꾸지 않아요.</p>
        {busy && !recs && <ul className="grid gap-2" aria-hidden="true">{[0, 1, 2].map((i) => <li key={i} className="h-20 animate-pulse rounded-2xl bg-grey-100" />)}</ul>}
        {recs && recs.length > 0 && (
          <ul className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {GROUPS.map(([cat, title]) => {
              const list = recs.filter((r) => r.category === cat)
              const high = list.filter((r) => r.severity === 'high').length
              return <li key={cat} className="rounded-xl border border-grey-200 bg-white px-4 py-3"><p className="text-[13px] text-sub">{title}</p>
                <p className="text-[20px] font-bold tabular-nums">{list.length}<span className="ml-1 text-[13px] font-medium text-sub">개</span></p>
                {high > 0 && <p className="text-[12px] font-semibold text-err">높음 {high}</p>}</li>
            })}
          </ul>
        )}
        {cut && <p className="rounded-2xl bg-warn-weak px-4 py-3 text-[14px] text-warn">찾은 항목이 많아 중요한 순서로 앞의 200개만 보여 드려요. 고친 뒤 다시 진단하면 나머지가 보여요.</p>}
        {recs && <DiagnosisReport name={name} recs={recs} />}
        {recs && recs.length === 0 && <p className="rounded-2xl bg-ok-weak px-4 py-4 text-[15px] text-ok">손볼 곳을 찾지 못했어요. 잘 관리되고 있어요.</p>}
        {recs && GROUPS.map(([cat, title, what]) => {
          const list = recs.filter((r) => r.category === cat)
          if (!list.length) return null
          const kinds = [...new Set(list.map((r) => r.title))].map((t) => list.filter((r) => r.title === t))
          return (
            <details key={cat} open className="group/cat rounded-xl border border-grey-200">
              <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-3.5 [&::-webkit-details-marker]:hidden">
                <span className="text-[16px] font-bold">{title}</span>
                <span className="text-[13px] text-sub">{list.length}개 · {what}</span>
                <Icon name="chevron" className="ml-auto size-4 shrink-0 text-grey-400 transition-transform group-open/cat:rotate-180" />
              </summary>
              <ul className="grid gap-1 border-t border-grey-100 p-2">
                {kinds.map((items) => {
                  const r0 = items[0]
                  const [sev, tone] = SEVERITY[items.reduce((a, r) => (SEVERITY_ORDER[r.severity] < SEVERITY_ORDER[a.severity] ? r : a)).severity]
                  return (
                    <li key={r0.title}>
                      <details className="group/kind rounded-xl open:bg-grey-50">
                        <summary className="flex cursor-pointer list-none items-center gap-2 rounded-xl px-3 py-2.5 hover:bg-grey-50 [&::-webkit-details-marker]:hidden">
                          <span className="text-[15px] font-semibold text-ink">{r0.title}</span><Chip tone={tone}>{sev}</Chip>
                          <span className="text-[13px] text-sub">{items.length}곳</span>
                          <Icon name="chevron" className="ml-auto size-4 shrink-0 text-grey-400 transition-transform group-open/kind:rotate-180" />
                        </summary>
                        <ul className="grid gap-2 px-3 pb-3">
                          {items.map((r) => (
                            <li key={r.id} className="rounded-xl bg-white px-3.5 py-3">
                              <p className="truncate text-[14px] font-semibold text-ink">{r.target}</p>
                              <p className="mt-0.5 text-[14px] text-body">{r.detail}</p>
                              {r.sql && <code className="mt-2 block whitespace-pre-wrap break-all rounded-lg bg-grey-50 px-3 py-2 text-[12px] text-grey-800">{r.sql}</code>}
                            </li>
                          ))}
                        </ul>
                      </details>
                    </li>
                  )
                })}
              </ul>
            </details>
          )
        })}
        <div className={dialogFooter}>
          <button type="button" className={btn('grey', 'lg')} onClick={() => void scan()} disabled={busy}>{busy ? '살펴보는 중…' : '다시 점검'}</button>
          <button type="button" className={btn('primary', 'lg')} onClick={print} disabled={!recs}><Icon name="download" className="size-4" />리포트 PDF</button>
        </div>
      </div>
    </Dialog>
  )
}
