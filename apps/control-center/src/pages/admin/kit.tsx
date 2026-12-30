import { Component, useCallback, useEffect, useRef, useState, type ComponentProps, type ReactNode } from 'react'
import { api, ApiError, errorCode } from '../../lib/api'
import { Dialog, dialogFooter } from '../../lib/dialog'
import { navigate } from '../../lib/nav'
import { toast } from '../../lib/toast'
import { btn, Card as BaseCard, Chip, CopyButton, Empty, ErrorBox, Field, inputMd, Skeleton } from '../../lib/ui'

// Shared pieces of the operator console pages (ADR-0017): list state in the address (deep links and the back button
// keep filters and page), a paged table with loading / empty / error states, and the reason dialog every action uses.
// capped: counting stopped at 10,000, the real total is higher
export type Paged<T> = { items: T[]; total: number; page: number; size: number; capped?: boolean }

export const bytes = (n: number) => n < 1024 ? `${n} B` : n < 1024 ** 2 ? `${(n / 1024).toFixed(0)} KB` : n < 1024 ** 3 ? `${(n / 1024 ** 2).toFixed(1)} MB` : n < 1024 ** 4 ? `${(n / 1024 ** 3).toFixed(2)} GB` : `${num(Math.round(n / 1024 ** 3) / 1024)} TB`
/** 2026-12-30 21:27, always KST: one width, so columns line up. A number is Unix seconds. */
export const when = (iso: string | number | null | undefined) => iso == null ? '—' : new Date(typeof iso === 'number' ? iso * 1000 : iso).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Seoul' })
/** The KST calendar day n days ago, as the date filters take it (the API reads them in KST too). */
export const kstDay = (ago = 0) => new Date(Date.now() - ago * 86_400_000).toLocaleDateString('sv-SE', { timeZone: 'Asia/Seoul' })
export const num = (n: number) => n.toLocaleString('ko-KR')
export const STATE_KO: Record<string, string> = { ACTIVE: '사용 중', SUSPENDED: '정지', DELETION_SCHEDULED: '삭제 예정' }
export const JOB_KO: Record<string, string> = {
  QUEUED: '대기', WAITING_APPROVAL: '승인 대기', INITIALIZING: '준비', RUNNING: '실행 중', RETRYING: '재시도 대기',
  COMPLETED: '완료', FAILED: '실패', TIMEOUT: '시간 초과', CANCELLED: '취소',
}
export const jobTone = (s: string) => s === 'FAILED' || s === 'TIMEOUT' ? 'err' : s === 'COMPLETED' ? 'ok' : s === 'CANCELLED' ? 'grey' : 'blue'

/** The query string as an object; set() replaces the address (no new history entry) and re-renders. */
export function useSearch(): [URLSearchParams, (patch: Record<string, string | null>) => void] {
  const [qs, setQs] = useState(() => window.location.search)
  useEffect(() => {
    const on = () => setQs(window.location.search)
    window.addEventListener('popstate', on)
    return () => window.removeEventListener('popstate', on)
  }, [])
  const params = new URLSearchParams(qs)
  const set = useCallback((patch: Record<string, string | null>) => {
    const p = new URLSearchParams(window.location.search)
    for (const [k, v] of Object.entries(patch)) { if (v) p.set(k, v); else p.delete(k) }
    if (!('page' in patch)) p.delete('page')  // a new filter starts at page 1
    const s = p.toString()
    navigate(window.location.pathname + (s ? `?${s}` : ''), true)
  }, [])
  return [params, set]
}

/** GET path once per change of path. reload() keeps what is shown until the answer arrives; another path never shows
 * the last one's data (a member's facts under someone else's name, rows under a filter they do not match). */
export type Got<T> = { data: T | null; error: unknown; busy: boolean; at: number | null; reload: () => void }  // at: when data was read (Unix s)
export function useGet<T>(path: string): Got<T> {
  const [got, setGot] = useState<{ path: string; data: T | null; error: unknown; at: number | null } | null>(null)
  const [busy, setBusy] = useState(true)
  const [n, setN] = useState(0)
  useEffect(() => {
    let live = true
    setBusy(true)
    api<T>(path).then((data) => { if (live) setGot({ path, data, error: null, at: Date.now() / 1000 }) },
      (error) => { if (live) setGot((g) => ({ path, data: g?.path === path ? g.data : null, error, at: g?.path === path ? g.at : null })) })
      .finally(() => { if (live) setBusy(false) })
    return () => { live = false }
  }, [path, n])
  const mine = got?.path === path ? got : null
  return { data: mine?.data ?? null, error: mine?.error ?? null, busy, at: mine?.at ?? null, reload: () => setN((x) => x + 1) }
}

/** Placeholder while a GET runs. Says so when it takes long: the free host sleeps, and waking it takes up to a minute. */
export function Loading({ className = 'h-28', count = 3 }: { className?: string; count?: number }) {
  const [slow, setSlow] = useState(false)
  useEffect(() => { const t = setTimeout(() => setSlow(true), 6000); return () => clearTimeout(t) }, [])
  return (
    <div role="status" aria-label="불러오는 중이에요">
      <Skeleton className={className} count={count} />
      {slow && <p className="mt-3 text-[14px] text-sub">응답이 늦어지고 있어요. 서버가 막 깨어나는 중이면 1분쯤 걸릴 수 있어요.</p>}
    </div>
  )
}

/** A GET's failure. Refused address: 다시 시도 cannot help, so offer the page without its filters. missing: a detail
 * page's list, for a target that is gone. With older data still on the page, says when that was read. */
function Failed({ get, missing }: { get: Got<unknown>; missing?: string }) {
  if (!get.error) return null
  const code = errorCode(get.error), refused = code === 'VAL.INVALID_INPUT'
  if (missing && !get.data && (refused || code === 'VAL.NOT_FOUND')) {
    return <Empty icon="search" title="찾을 수 없어요" body="지워졌거나 주소가 잘못됐어요." action={<button className={btn('grey')} onClick={() => navigate(missing)}>목록으로</button>} />
  }
  return (
    <div className="grid gap-2">
      <ErrorBox error={get.error} onRetry={refused ? undefined : get.reload}
        action={refused && <button className={btn('grey', 'sm')} onClick={() => navigate(window.location.pathname, true)}>필터 지우기</button>} />
      {!!get.data && <p className="text-[13px] text-sub">새로 읽지 못해서 {when(get.at)}에 읽은 내용을 보여 주고 있어요.</p>}
    </div>
  )
}

/** The page body of one GET: placeholder, error with retry, then the content (still shown while it reloads). */
export function Load<T>({ get, missing, children }: { get: Got<T>; missing?: string; children: (data: T) => ReactNode }) {
  return (
    <>
      <Failed get={get} missing={missing} />
      {get.data ? <div aria-busy={get.busy} className="grid grid-cols-[minmax(0,1fr)] gap-4">{children(get.data)}</div> : !get.error && <Loading />}
    </>
  )
}

/** Read again, and when the page was read: nothing here refreshes by itself. */
export function Refresh({ get }: { get: Got<unknown> }) {
  return (
    <span className="flex items-center gap-2.5 max-md:flex-col-reverse max-md:items-end max-md:gap-1">
      {get.at && <span className="whitespace-nowrap text-[12px] tabular-nums text-sub"><span className="max-md:hidden">{when(get.at).slice(0, 10)} </span>{when(get.at).slice(11)} KST</span>}
      <button type="button" className={btn('grey', 'sm')} aria-disabled={get.busy} onClick={() => { if (!get.busy) get.reload() }}>{get.busy ? '읽는 중…' : '새로 고침'}</button>
    </span>
  )
}

/** A page that crashes while drawing (an answer of another API version during a release) must not blank the console. */
export class Boundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  componentDidCatch(error: unknown) { console.error('admin page crashed', error) }
  render() {
    return this.state.failed
      ? <Empty icon="x" title="화면을 그리지 못했어요" body="배포 직후라면 화면과 서버의 버전이 잠시 다를 수 있어요. 페이지를 새로 열어 주세요." action={<button className={btn()} onClick={() => window.location.reload()}>새로 열기</button>} />
      : this.props.children
  }
}

/** Page heading. title: a detail page's own name. h1: a list page's, which the phone's top bar already shows.
 * Neither: a page under tabs, whose h1 the shell draws. */
export function Title({ title, h1, sub, action }: { title?: string; h1?: string; sub?: ReactNode; action?: ReactNode }) {
  return (
    <div className={`flex items-start justify-between gap-x-4 gap-y-3 md:items-end ${title ? 'flex-wrap' : ''}`}>
      <div className="min-w-0">
        {(title || h1) && <h1 className={`text-[20px] font-bold leading-tight tracking-tight text-ink md:text-[26px] ${title ? 'break-all' : 'max-md:sr-only'}`}>{title ?? h1}</h1>}
        {sub && <div className="max-w-[64ch] text-[13px] leading-relaxed text-sub md:mt-1.5 md:text-[14px]">{sub}</div>}
      </div>
      {action && <div className="flex shrink-0 flex-wrap items-start gap-2 md:items-center">{action}</div>}
    </div>
  )
}

export function qs(p: Record<string, string | number | boolean | null | undefined>) {
  const s = new URLSearchParams(Object.entries(p).filter(([, v]) => v !== null && v !== undefined && v !== '').map(([k, v]) => [k, String(v)])).toString()
  return s ? `?${s}` : ''
}

// right: numbers, lined up on a desktop. wide: takes the full width of a phone's row.
export type Col<T> = { label: string; sort?: string; render: (r: T) => ReactNode; className?: string; right?: boolean; wide?: boolean }

/** The house card with less air on a phone; unbroken long values wrap. */
export const Card = ({ className = '', ...p }: ComponentProps<typeof BaseCard>) => <BaseCard className={`[overflow-wrap:anywhere] max-md:p-4 max-md:[&>header]:mb-2 ${className}`} {...p} />

export const nowrap = 'md:whitespace-nowrap max-md:break-all'
/** A column of free text or ids: wraps anywhere, but never down to one letter a line. */
export const long = '[overflow-wrap:anywhere] md:min-w-[200px]'
const cell = 'max-md:min-w-0 max-md:text-[13px] max-md:before:mr-1.5 max-md:before:text-[12px] max-md:before:text-sub max-md:before:content-[attr(data-label)] max-md:empty:hidden md:px-4 md:py-2 text-[14px] tabular-nums'

/** A paged, sortable table. Sorting and paging live in the address (sort, desc, page); sort is the API's default column.
 * On a phone each row is a small block with labelled values, so nothing hides off to the side; roles are spelled out
 * because display:flex would drop the table's own. */
export function Table<T>({ cols, get, rowKey, empty, search, set, sort: byDefault, minWidth = 720 }: {
  cols: Col<T>[]; get: Got<Paged<T>>; rowKey: (r: T) => string; empty: ReactNode; sort?: string
  search: URLSearchParams; set: (p: Record<string, string | null>) => void; minWidth?: number
}) {
  const { data, error, busy } = get
  // While another page or order loads, the last answer's head and foot stay (focus stays on the pressed button), never its rows.
  const [last, setLast] = useState(data)
  if (data && data !== last) setLast(data)
  const sort = search.get('sort') ?? byDefault, desc = search.get('desc') !== 'false'
  if (error && !data) return <Failed get={get} />
  if (data?.items.length === 0) {
    return <><Failed get={get} />{data.page > 1
      ? <Empty title="이 페이지에는 항목이 없어요" action={<button className={btn('grey')} onClick={() => set({ page: null })}>첫 페이지로</button>} />
      : empty}</>
  }
  const foot = data ?? last
  return (
    <>
      <Failed get={get} />
      <Card className="p-0! md:p-0!">
        <div className="relative md:overflow-x-auto" aria-busy={busy}>
          <table role="table" className="w-full [overflow-wrap:normal] max-md:block md:min-w-(--w)" style={{ '--w': `${minWidth}px` } as object}>
            <thead role="rowgroup" className={cols.some((c) => c.sort) ? 'max-md:block' : 'max-md:hidden'}>
              <tr role="row" className="border-b border-grey-200 max-md:flex max-md:flex-wrap max-md:gap-x-4 max-md:px-3">
                {cols.map((c) => (
                  <th key={c.label} role="columnheader" scope="col" aria-sort={c.sort && sort === c.sort ? (desc ? 'descending' : 'ascending') : undefined}
                    className={`whitespace-nowrap text-left text-[13px] font-semibold text-sub md:px-4 md:py-2.5 ${c.right ? 'md:text-right' : ''} ${c.sort ? '' : 'max-md:hidden'}`}>
                    {c.sort ? (
                      <button type="button" className="inline-flex items-center gap-1 rounded hover:text-ink max-md:h-11" onClick={() => set({ sort: c.sort!, desc: sort === c.sort && desc ? 'false' : 'true' })}>
                        {c.label}<span aria-hidden="true">{sort === c.sort ? (desc ? '↓' : '↑') : '↕'}</span>
                      </button>
                    ) : c.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody role="rowgroup" className="divide-y divide-grey-100 max-md:block">
              {data ? data.items.map((r) => (
                <tr key={rowKey(r)} role="row" className="hover:bg-grey-50 max-md:flex max-md:flex-wrap max-md:items-center max-md:gap-x-4 max-md:gap-y-1 max-md:px-3 max-md:py-2.5">
                  {cols.map((c, i) => <td key={c.label} role="cell" data-label={c.label} className={`${cell} ${i === 0 ? 'max-md:w-full max-md:text-[14px]! max-md:before:hidden' : c.wide ? 'max-md:w-full' : 'max-md:max-w-full'} ${c.right ? 'md:text-right' : ''} ${c.className ?? ''}`}>{c.render(r)}</td>)}
                </tr>
              )) : <tr role="row" className="max-md:block"><td role="cell" colSpan={cols.length} className="p-3 max-md:block"><Loading className="h-9" count={6} /></td></tr>}
            </tbody>
          </table>
        </div>
        {foot && foot.items.length > 0 && <Pages of={foot} busy={!data} go={(page) => set({ page: String(page) })} />}
      </Card>
    </>
  )
}

function Pages({ of: d, busy, go }: { of: Paged<unknown>; busy: boolean; go: (page: number) => void }) {
  const pages = Math.max(d.page, Math.ceil(d.total / d.size)), more = d.capped ? '+' : ''
  const first = (d.page - 1) * d.size + 1
  const last = d.capped ? d.items.length < d.size : d.page >= pages
  const step = (text: string, page: number, end: boolean) => (
    <button type="button" aria-disabled={end || busy} className={`${btn('grey', 'sm')} aria-disabled:opacity-40`} onClick={() => { if (!end && !busy) go(page) }}>{text}</button>
  )
  return (
    <nav aria-label="페이지" className="flex flex-wrap items-center justify-between gap-2 border-t border-grey-200 px-3 py-2.5 text-[13px] tabular-nums text-sub md:px-4">
      <span>총 {num(d.total)}{more}개{busy ? '' : ` · ${num(first)}–${num(first + d.items.length - 1)}`}</span>
      {(d.page > 1 || !last) && <span className="flex items-center gap-2">
        {step('이전', d.page - 1, d.page <= 1)}
        <span aria-current="page">{num(d.page)} / {num(pages)}{more}</span>
        {step('다음', d.page + 1, last)}
      </span>}
    </nav>
  )
}

export function NoRows({ filtered, onClear }: { filtered: boolean; onClear: () => void }) {
  return filtered
    ? <Empty icon="search" title="조건에 맞는 항목이 없어요" body="검색어나 필터를 바꿔 보세요." action={<button className={btn('grey')} onClick={onClear}>필터 지우기</button>} />
    : <Empty title="아직 없어요" />
}

/** An in-console link (keeps the SPA router, works with open-in-new-tab). */
export function A({ to, children, className = 'font-semibold text-primary-text hover:underline' }: { to: string; children: ReactNode; className?: string }) {
  return <a href={to} className={className} onClick={(e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); navigate(to) }}>{children}</a>
}

/** Text typed before it is applied; follows the address when that changes (back button, 필터 지우기). */
export function useSynced(value: string) {
  const [v, setV] = useState(value)
  useEffect(() => setV(value), [value])
  return [v, setV] as const
}

// Filter rows: two columns on a phone, one line on a desktop.
export const filters = 'grid grid-cols-2 items-end gap-x-2 gap-y-3 md:flex md:flex-wrap md:gap-3'
export const filterLabel = 'grid min-w-0 gap-1 text-[13px] font-semibold text-sub'
export const filterInput = 'h-12 w-full min-w-0 rounded-[14px] border border-field bg-white px-3 text-[15px] md:w-auto'

/** A date or month reaches the address (one DB read each) only when it is whole: browsers report a half-typed year as
 * 0002-12-01, and a browser without a month picker reports every key. */
export function DateInput({ value, onDate, ...p }: { value: string; onDate: (v: string) => void } & Omit<ComponentProps<'input'>, 'value' | 'onChange'>) {
  const [v, setV] = useSynced(value)
  return <input {...p} value={v} onBlur={() => setV(value)} onChange={(e) => {
    const x = e.target.value
    setV(x)
    if (x ? /^20\d\d-(0[1-9]|1[0-2])(-\d\d)?$/.test(x) : !e.target.validity.badInput) onDate(x)
  }} />
}

export function DateRange({ search, set, label = '' }: { search: URLSearchParams; set: (p: Record<string, string | null>) => void; label?: string }) {
  const since = search.get('since') ?? '', until = search.get('until') ?? ''
  return (
    <>
      {([['since', '부터', since], ['until', '까지', until]] as const).map(([k, text, v]) => (
        <label key={k} className={filterLabel}>{label}{text}<DateInput type="date" className={filterInput} value={v} onDate={(d) => set({ [k]: d })} /></label>
      ))}
      {since && until && since > until && <p role="status" className="col-span-2 self-center text-[13px] text-err">시작일이 종료일보다 늦어요.</p>}
    </>
  )
}

/** Search box that applies on Enter or 검색 (not on every key: each search is one DB read). */
export function SearchBox({ value, onSearch, label }: { value: string; onSearch: (q: string) => void; label: string }) {
  const [q, setQ] = useSynced(value)
  return (
    <form role="search" className="col-span-2 flex min-w-0 gap-2 md:flex-1" onSubmit={(e) => { e.preventDefault(); onSearch(q.trim()) }}>
      <input aria-label={label} placeholder={label} className={`${inputMd} min-w-0 flex-1`} value={q} maxLength={200} onChange={(e) => setQ(e.target.value)} />
      <button className={btn('grey')} type="submit">검색</button>
    </form>
  )
}

/** used null: nothing counts it right now, which is not the same as 0. */
export function Meter({ label, used, cap, fmt = num }: { label: string; used: number | null; cap: number; fmt?: (n: number) => string }) {
  if (used === null) return <p className="flex justify-between gap-3 text-[14px]"><span className="font-semibold">{label}</span><span className="text-sub">측정 안 함</span></p>
  const pct = cap ? (100 * used) / cap : 0
  return (
    <div className="grid gap-1.5">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 text-[14px]">
        <span className="font-semibold">{label}</span>
        <span className="tabular-nums text-sub">{fmt(used)} / {fmt(cap)} · {pct.toFixed(1)}%</span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-grey-100" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(100, Math.round(pct))} aria-valuetext={`${pct.toFixed(1)}%`}>
        <div className={`h-full rounded-full ${pct >= 80 ? 'bg-err' : pct >= 60 ? 'bg-warn' : 'bg-primary'}`} style={{ width: `${Math.min(100, pct)}%` }} />
      </div>
    </div>
  )
}

/** Label/value rows for detail pages. */
export function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[max-content_minmax(0,1fr)] items-baseline gap-x-4 gap-y-2 md:gap-x-6 md:gap-y-3">
      {rows.map(([k, v]) => <div key={k} className="contents"><dt className="text-[13px] font-semibold text-sub">{k}</dt><dd className="min-w-0 break-all text-[14px] tabular-nums">{v}</dd></div>)}
    </dl>
  )
}

/** An id with its copy button. */
export function Id({ v }: { v: string | null | undefined }) {
  return v ? <span className="inline-flex max-w-full items-center gap-2 align-middle"><code className="min-w-0 break-all text-[12px]">{v}</code><CopyButton text={v} size="sm" /></span> : <>—</>
}

export const JobError = ({ j }: { j: { error_code: string | null; error_ko: string | null } }) => j.error_code
  ? <span className="block min-w-0">{j.error_ko && <span className="block text-[13px]">{j.error_ko}</span>}<code className="text-[12px] text-err">{j.error_code}</code></span> : <>—</>
export const JobChip = ({ state }: { state: string }) => <Chip tone={jobTone(state)}>{JOB_KO[state] ?? state}</Chip>

export type Action = { title: string; body: ReactNode; ok: string; tone: 'danger' | 'primary'; run: (reason: string) => Promise<unknown>; done: string | ((result: unknown) => string) }

/** What went wrong, for a toast. */
export const why = (e: unknown) => e instanceof ApiError ? e.problem.error_message : '연결을 확인해 주세요.'

/** Confirm with a required reason (kept in the audit trail). Native dialog: focus trap and Esc. Success is a toast, a
 * failure stays in the dialog. The page is read again either way: a refusal often means another tab changed it first. */
export function ReasonDialog({ action, onClose, onChanged }: { action: Action | null; onClose: () => void; onChanged: () => void }) {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const changed = useRef(false), shown = useRef(action), running = useRef(false)
  useEffect(() => {
    setReason(''); setError(null); shown.current = action
    if (action) changed.current = false
    // the button that opened the dialog may be gone after the change; the dialog's own effect (focus back) ran before this
    else if (changed.current) document.getElementById('main')?.focus({ preventScroll: true })
  }, [action])
  const go = async () => {
    if (!action || running.current) return
    running.current = true; setBusy(true); setError(null)
    try {
      const r = await action.run(reason.trim())
      toast(typeof action.done === 'string' ? action.done : action.done(r))
      if (shown.current === action) { changed.current = true; onClose() }  // else: closed meanwhile, maybe for another one
    } catch (e) { if (shown.current === action) setError(e); else toast(`${action.title}: 하지 못했어요. ${why(e)}`, 'err') }
    finally { running.current = false; setBusy(false); onChanged() }
  }
  const lost = !!error && [null, 'NET.UNREACHABLE'].includes(errorCode(error))  // no answer: it may have been done
  return (
    <Dialog open={!!action} onClose={onClose} title={action?.title ?? ''}>
      <div className="text-[15px] leading-relaxed text-body">{action?.body}<p className="mt-2 text-[14px] text-sub">사유는 내 조치 기록에 남아요.</p></div>
      {error ? <div className="mt-4 grid gap-2"><ErrorBox error={error} />{lost && <p className="text-[14px] text-body">서버가 처리했는지 알 수 없어요. 창을 닫고 지금 상태를 확인한 뒤 다시 해 주세요.</p>}</div> : null}
      <form id="reason-form" className="mt-4" onSubmit={(e) => { e.preventDefault(); if (reason.trim()) void go() }}>
        <Field label="사유"><input className={inputMd} value={reason} maxLength={500} required onChange={(e) => setReason(e.target.value)} autoFocus /></Field>
      </form>
      <div className={dialogFooter}>
        <button type="button" className={btn('grey', 'lg')} onClick={onClose}>닫기</button>
        <button type="submit" form="reason-form" className={btn(action?.tone ?? 'danger', 'lg')} disabled={busy || !reason.trim()}>{busy ? '처리 중…' : action?.ok}</button>
      </div>
    </Dialog>
  )
}

export const post = <T,>(path: string, body: unknown) => api<T>(path, { method: 'POST', body: JSON.stringify(body) })
