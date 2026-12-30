import { useCallback, useEffect, useRef, useState, type ComponentProps, type ReactNode } from 'react'
import { api } from '../../lib/api'
import { Dialog, dialogFooter } from '../../lib/dialog'
import { navigate } from '../../lib/nav'
import { toast } from '../../lib/toast'
import { btn, Card as BaseCard, Chip, CopyButton, Empty, ErrorBox, Field, inputMd, Skeleton } from '../../lib/ui'

// Shared pieces of the operator console pages (ADR-0017): list state in the address (deep links and the back button
// keep filters and page), a paged table with loading / empty / error states, and the reason dialog every action uses.
// capped: counting stopped at 10,000, the real total is higher
export type Paged<T> = { items: T[]; total: number; page: number; size: number; capped?: boolean }

export const bytes = (n: number) => n < 1024 ** 2 ? `${(n / 1024).toFixed(0)} KB` : n < 1024 ** 3 ? `${(n / 1024 ** 2).toFixed(1)} MB` : `${(n / 1024 ** 3).toFixed(2)} GB`
export const when = (iso: string | number | null | undefined) => iso == null ? '—' : new Date(typeof iso === 'number' ? iso * 1000 : iso).toLocaleString('ko-KR', { dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Seoul' })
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
export type Got<T> = { data: T | null; error: unknown; busy: boolean; reload: () => void }
export function useGet<T>(path: string): Got<T> {
  const [got, setGot] = useState<{ path: string; data: T | null; error: unknown } | null>(null)
  const [busy, setBusy] = useState(true)
  const [n, setN] = useState(0)
  useEffect(() => {
    let live = true
    setBusy(true)
    api<T>(path).then((data) => { if (live) setGot({ path, data, error: null }) },
      (error) => { if (live) setGot((g) => ({ path, data: g?.path === path ? g.data : null, error })) })
      .finally(() => { if (live) setBusy(false) })
    return () => { live = false }
  }, [path, n])
  const mine = got?.path === path ? got : null
  return { data: mine?.data ?? null, error: mine?.error ?? null, busy, reload: () => setN((x) => x + 1) }
}

/** The page body of one GET: placeholder, error with retry, then the content (still shown while it reloads). */
export function Load<T>({ get, children }: { get: Got<T>; children: (data: T) => ReactNode }) {
  return (
    <>
      <ErrorBox error={get.error} onRetry={get.reload} />
      {get.data ? <div aria-busy={get.busy} className="grid grid-cols-[minmax(0,1fr)] gap-4 md:gap-5">{children(get.data)}</div>
        : !get.error && <div role="status" aria-label="불러오는 중이에요"><Skeleton className="h-28" count={3} /></div>}
    </>
  )
}

export function Refresh({ get }: { get: Got<unknown> }) {
  return <button type="button" className={btn('grey', 'sm')} aria-disabled={get.busy} onClick={() => { if (!get.busy) get.reload() }}>{get.busy ? '읽는 중…' : '새로 고침'}</button>
}

/** Page heading. title: a detail page's own name. h1: a list page's, which the phone's top bar already shows.
 * Neither: a page under tabs, whose h1 the shell draws. */
export function Title({ title, h1, sub, action }: { title?: string; h1?: string; sub?: ReactNode; action?: ReactNode }) {
  return (
    <div className={`flex items-start justify-between gap-x-4 gap-y-3 md:items-end ${title ? 'flex-wrap' : ''}`}>
      <div className="min-w-0">
        {(title || h1) && <h1 className={`text-[20px] font-bold leading-tight tracking-tight text-ink md:text-[26px] ${title ? 'break-all' : 'max-md:sr-only'}`}>{title ?? h1}</h1>}
        {sub && <div className="max-w-[64ch] text-[13px] leading-relaxed text-sub md:mt-1.5 md:text-[15px]">{sub}</div>}
      </div>
      {action && <div className="flex shrink-0 flex-wrap items-center gap-2">{action}</div>}
    </div>
  )
}

export function qs(p: Record<string, string | number | boolean | null | undefined>) {
  const s = new URLSearchParams(Object.entries(p).filter(([, v]) => v !== null && v !== undefined && v !== '').map(([k, v]) => [k, String(v)])).toString()
  return s ? `?${s}` : ''
}

export const th = 'px-3 md:px-4 py-2.5 text-left text-[13px] font-semibold text-sub whitespace-nowrap'
export const td = 'px-3 py-2.5 md:px-4 md:py-3 text-[14px] tabular-nums align-top'

export type Col<T> = { label: string; sort?: string; render: (r: T) => ReactNode; className?: string }

/** The house card with less air on a phone. */
export const Card = ({ className = '', ...p }: ComponentProps<typeof BaseCard>) => <BaseCard className={`max-md:p-4 max-md:[&>header]:mb-2 ${className}`} {...p} />

export const nowrap = 'whitespace-nowrap'

/** A paged, sortable table. Sorting and paging live in the address (sort, desc, page); sort is the API's default column. */
export function Table<T>({ cols, get, rowKey, empty, search, set, sort: byDefault, minWidth = 720 }: {
  cols: Col<T>[]; get: Got<Paged<T>>; rowKey: (r: T) => string; empty: ReactNode; sort?: string
  search: URLSearchParams; set: (p: Record<string, string | null>) => void; minWidth?: number
}) {
  const { data, error, busy, reload } = get
  const sort = search.get('sort') ?? byDefault, desc = search.get('desc') !== 'false'
  if (error) return <ErrorBox error={error} onRetry={reload} />
  if (!data) return <Card><div role="status" aria-label="불러오는 중이에요"><Skeleton className="h-11" count={6} /></div></Card>
  if (data.items.length === 0) {
    return data.page > 1
      ? <Empty title="이 페이지에는 항목이 없어요" action={<button className={btn('grey')} onClick={() => set({ page: null })}>첫 페이지로</button>} />
      : <>{empty}</>
  }
  const pages = Math.max(data.page, Math.ceil(data.total / data.size)), more = data.capped ? '+' : ''
  const first = (data.page - 1) * data.size + 1
  const last = data.capped ? data.items.length < data.size : data.page >= pages
  return (
    <Card className="p-0! md:p-0!">
      <div className="relative overflow-x-auto" aria-busy={busy}>
        <table className="w-full" style={{ minWidth }}>
          <thead><tr className="border-b border-grey-100">
            {cols.map((c) => (
              <th key={c.label} scope="col" className={th} aria-sort={c.sort && sort === c.sort ? (desc ? 'descending' : 'ascending') : undefined}>
                {c.sort ? (
                  <button type="button" className="inline-flex items-center gap-1 rounded hover:text-ink" onClick={() => set({ sort: c.sort!, desc: sort === c.sort && desc ? 'false' : 'true' })}>
                    {c.label}<span aria-hidden="true">{sort === c.sort ? (desc ? '↓' : '↑') : '↕'}</span>
                  </button>
                ) : c.label}
              </th>
            ))}
          </tr></thead>
          <tbody className="divide-y divide-grey-100">
            {data.items.map((r) => <tr key={rowKey(r)} className="hover:bg-grey-50">{cols.map((c) => <td key={c.label} className={`${td} ${c.className ?? ''}`}>{c.render(r)}</td>)}</tr>)}
          </tbody>
        </table>
      </div>
      <nav aria-label="페이지" className="flex flex-wrap items-center justify-between gap-2 border-t border-grey-100 px-3 py-2.5 md:px-4 text-[13px] text-sub">
        <span>총 {num(data.total)}{more}개 · {num(first)}–{num(first + data.items.length - 1)}</span>
        {(data.page > 1 || !last) && <span className="flex items-center gap-2">
          <button type="button" className={btn('grey', 'sm')} disabled={data.page <= 1} onClick={() => set({ page: String(data.page - 1) })}>이전</button>
          <span aria-current="page" className="tabular-nums">{num(data.page)} / {num(pages)}{more}</span>
          <button type="button" className={btn('grey', 'sm')} disabled={last} onClick={() => set({ page: String(data.page + 1) })}>다음</button>
        </span>}
      </nav>
    </Card>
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

export function DateRange({ search, set, label = '' }: { search: URLSearchParams; set: (p: Record<string, string | null>) => void; label?: string }) {
  return <>{([['since', '부터'], ['until', '까지']] as const).map(([k, text]) => (
    <label key={k} className={filterLabel}>{label}{text}<input type="date" className={filterInput} value={search.get(k) ?? ''} onChange={(e) => set({ [k]: e.target.value })} /></label>
  ))}</>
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

/** Confirm with a required reason (kept in the audit trail). Native dialog: focus trap and Esc. Success is a toast, a failure stays in the dialog. */
export function ReasonDialog({ action, onClose }: { action: Action | null; onClose: (changed: boolean) => void }) {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const changed = useRef(false), shown = useRef(action)
  useEffect(() => {
    setReason(''); setError(null); shown.current = action
    if (action) changed.current = false
    // the button that opened the dialog may be gone after the change; the dialog's own effect (focus back) ran before this
    else if (changed.current) document.getElementById('main')?.focus({ preventScroll: true })
  }, [action])
  const go = async () => {
    if (!action) return
    setBusy(true); setError(null)
    try { const r = await action.run(reason.trim()); toast(typeof action.done === 'string' ? action.done : action.done(r)); changed.current = true; onClose(true) }
    catch (e) { if (shown.current === action) setError(e); else toast(`${action.title}: 하지 못했어요`, 'err') }
    finally { setBusy(false) }
  }
  return (
    <Dialog open={!!action} onClose={() => onClose(false)} title={action?.title ?? ''}>
      <div className="text-[15px] leading-relaxed text-body">{action?.body}<p className="mt-2 text-[14px] text-sub">사유는 내 조치 기록에 남아요.</p></div>
      {error ? <div className="mt-4"><ErrorBox error={error} /></div> : null}
      <form id="reason-form" className="mt-4" onSubmit={(e) => { e.preventDefault(); if (reason.trim()) void go() }}>
        <Field label="사유"><input className={inputMd} value={reason} maxLength={500} required onChange={(e) => setReason(e.target.value)} autoFocus /></Field>
      </form>
      <div className={dialogFooter}>
        <button type="button" className={btn('grey', 'lg')} onClick={() => onClose(false)}>닫기</button>
        <button type="submit" form="reason-form" className={btn(action?.tone ?? 'danger', 'lg')} disabled={busy || !reason.trim()}>{busy ? '처리 중…' : action?.ok}</button>
      </div>
    </Dialog>
  )
}

export const post = <T,>(path: string, body: unknown) => api<T>(path, { method: 'POST', body: JSON.stringify(body) })
