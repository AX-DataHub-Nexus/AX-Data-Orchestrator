import { memo, useState } from 'react'

const brief = (x: unknown) => (x == null ? 'null' : typeof x === 'object' ? (Array.isArray(x) ? '[…]' : '{…}') : String(x).slice(0, 24))

// One table cell value. Nested JSON (objects/arrays) shows a one-line preview; clicking opens it formatted in place.
// Values come from collected data (untrusted): rendered as text only.
export const ValueCell = memo(function ValueCell({ v, num }: { v: unknown; num?: boolean }) {
  const [open, setOpen] = useState(false)
  if (v == null) return null
  if (typeof v !== 'object') {
    const s = typeof v === 'number' && num ? v.toLocaleString('ko-KR') : String(v)
    return <span title={s.length > 30 ? s : undefined}>{s}</span>
  }
  const keys = Array.isArray(v) ? null : Object.keys(v)
  const short = keys ? `{ ${keys.slice(0, 3).join(', ')}${keys.length > 3 ? ', …' : ''} }` : `[${(v as unknown[]).length}] ${(v as unknown[]).slice(0, 3).map(brief).join(', ')}`
  return (
    <span className="grid min-w-0 justify-items-start gap-1">
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} title={open ? '접기' : '펼쳐 보기'}
        className="inline-flex max-w-full min-w-0 items-center gap-1 rounded-md bg-grey-100 px-1.5 py-0.5 font-mono text-[12px] text-body hover:bg-grey-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40">
        <span aria-hidden="true" className="shrink-0 text-sub">{open ? '▾' : '▸'}</span><span className="min-w-0 truncate">{short}</span>
      </button>
      {open && <pre className="max-h-60 max-w-full overflow-auto whitespace-pre rounded-md border border-grey-200 bg-grey-50 p-2 font-mono text-[12px] leading-relaxed text-ink">{JSON.stringify(v, null, 2)}</pre>}
    </span>
  )
})
