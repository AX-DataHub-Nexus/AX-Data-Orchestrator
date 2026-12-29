import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { api } from '../../lib/api'
import { Dialog, dialogFooter } from '../../lib/dialog'
import { navigate } from '../../lib/nav'
import { toast } from '../../lib/toast'
import { btn, Card, Empty, ErrorBox, Field, inputMd, Skeleton } from '../../lib/ui'

// Shared pieces of the operator console pages (ADR-0017): list state in the address (deep links and the back button
// keep filters and page), a paged table with loading / empty / error states, and the reason dialog every action uses.
export type Paged<T> = { items: T[]; total: number; page: number; size: number }

export const bytes = (n: number) => n < 1024 ** 2 ? `${(n / 1024).toFixed(0)} KB` : n < 1024 ** 3 ? `${(n / 1024 ** 2).toFixed(1)} MB` : `${(n / 1024 ** 3).toFixed(2)} GB`
export const when = (iso: string | number | null | undefined) => iso == null ? '—' : new Date(typeof iso === 'number' ? iso * 1000 : iso).toLocaleString('ko-KR', { dateStyle: 'short', timeStyle: 'short' })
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

/** GET path once per change of path; reload() after an action. */
export function useGet<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [n, setN] = useState(0)
  useEffect(() => {
    if (!path) return
    let live = true
    setError(null); setData(null)
    api<T>(path).then((d) => { if (live) setData(d) }, (e) => { if (live) setError(e) })
    return () => { live = false }
  }, [path, n])
  return { data, error, reload: () => setN((x) => x + 1) }
}

export function qs(p: Record<string, string | number | boolean | null | undefined>) {
  const s = new URLSearchParams(Object.entries(p).filter(([, v]) => v !== null && v !== undefined && v !== '').map(([k, v]) => [k, String(v)])).toString()
  return s ? `?${s}` : ''
}

export const th = 'px-4 py-2.5 text-left text-[13px] font-semibold text-sub whitespace-nowrap'
export const td = 'px-4 py-3 text-[14px] tabular-nums align-top'

export type Col<T> = { label: string; sort?: string; render: (r: T) => ReactNode; className?: string }

/** A paged, sortable table. Sorting and paging live in the address (sort, desc, page). */
export function Table<T>({ cols, data, error, reload, rowKey, empty, search, set, minWidth = 720 }: {
  cols: Col<T>[]; data: Paged<T> | null; error: unknown; reload: () => void; rowKey: (r: T) => string; empty: ReactNode
  search: URLSearchParams; set: (p: Record<string, string | null>) => void; minWidth?: number
}) {
  const sort = search.get('sort'), desc = search.get('desc') !== 'false'
  if (error) return <ErrorBox error={error} onRetry={reload} />
  if (!data) return <Card><div role="status" aria-label="불러오는 중이에요"><Skeleton className="h-11" count={6} /></div></Card>
  if (data.items.length === 0) return <>{empty}</>
  const pages = Math.max(1, Math.ceil(data.total / data.size))
  return (
    <Card className="p-0 md:p-0">
      <div className="relative overflow-x-auto">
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
      <nav aria-label="페이지" className="flex flex-wrap items-center justify-between gap-3 border-t border-grey-100 px-4 py-3 text-[13px] text-sub">
        <span>총 {num(data.total)}개 · {num((data.page - 1) * data.size + 1)}–{num((data.page - 1) * data.size + data.items.length)}</span>
        <span className="flex items-center gap-2">
          <button type="button" className={btn('grey', 'sm')} disabled={data.page <= 1} onClick={() => set({ page: String(data.page - 1) })}>이전</button>
          <span aria-current="page" className="tabular-nums">{data.page} / {pages}</span>
          <button type="button" className={btn('grey', 'sm')} disabled={data.page >= pages} onClick={() => set({ page: String(data.page + 1) })}>다음</button>
        </span>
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

/** Search box that applies on Enter or 검색 (not on every key: each search is one DB read). */
export function SearchBox({ value, onSearch, label }: { value: string; onSearch: (q: string) => void; label: string }) {
  const [q, setQ] = useState(value)
  useEffect(() => setQ(value), [value])
  return (
    <form role="search" className="flex w-full min-w-0 gap-2 md:w-auto md:flex-1" onSubmit={(e) => { e.preventDefault(); onSearch(q.trim()) }}>
      <input aria-label={label} placeholder={label} className={`${inputMd} min-w-0 flex-1`} value={q} maxLength={200} onChange={(e) => setQ(e.target.value)} />
      <button className={btn('grey')} type="submit">검색</button>
    </form>
  )
}

export function Meter({ label, used, cap, fmt = num }: { label: string; used: number; cap: number; fmt?: (n: number) => string }) {
  const pct = cap ? Math.min(100, (100 * used) / cap) : 0
  return (
    <div className="grid gap-1.5">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 text-[14px]">
        <span className="font-semibold">{label}</span>
        <span className="tabular-nums text-sub">{fmt(used)} / {fmt(cap)} · {pct.toFixed(1)}%</span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-grey-100" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct)}>
        <div className={`h-full rounded-full ${pct >= 80 ? 'bg-err' : pct >= 60 ? 'bg-warn' : 'bg-primary'}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}

/** Label/value rows for detail pages. */
export function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-[max-content_1fr]">
      {rows.map(([k, v]) => <div key={k} className="contents"><dt className="text-[13px] font-semibold text-sub sm:py-0.5">{k}</dt><dd className="min-w-0 break-all text-[14px] tabular-nums">{v}</dd></div>)}
    </dl>
  )
}

export type Action = { title: string; body: ReactNode; ok: string; tone: 'danger' | 'primary'; run: (reason: string) => Promise<unknown>; done: string }

/** Confirm with a required reason (kept in the audit trail). Native dialog: focus trap and Esc. Toast on the outcome. */
export function ReasonDialog({ action, onClose }: { action: Action | null; onClose: (changed: boolean) => void }) {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  useEffect(() => { setReason(''); setError(null) }, [action])
  const go = async () => {
    if (!action) return
    setBusy(true); setError(null)
    try { await action.run(reason.trim()); toast(action.done); onClose(true) }
    catch (e) { setError(e); toast(`${action.ok}하지 못했어요`, 'err') }
    finally { setBusy(false) }
  }
  return (
    <Dialog open={!!action} onClose={() => onClose(false)} title={action?.title ?? ''}>
      <div className="text-[15px] leading-relaxed text-body">{action?.body} 사유는 운영자 기록에 남아요.</div>
      {error ? <div className="mt-4"><ErrorBox error={error} /></div> : null}
      <form id="reason-form" className="mt-4" onSubmit={(e) => { e.preventDefault(); if (reason.trim()) void go() }}>
        <Field label="사유"><input className={inputMd} value={reason} maxLength={500} required onChange={(e) => setReason(e.target.value)} autoFocus /></Field>
      </form>
      <div className={dialogFooter}>
        <button type="button" className={btn('grey', 'lg')} onClick={() => onClose(false)}>취소</button>
        <button type="submit" form="reason-form" className={btn(action?.tone ?? 'danger', 'lg')} disabled={busy || !reason.trim()}>{busy ? '처리 중…' : action?.ok}</button>
      </div>
    </Dialog>
  )
}

export const post = (path: string, body: unknown) => api(path, { method: 'POST', body: JSON.stringify(body) })
