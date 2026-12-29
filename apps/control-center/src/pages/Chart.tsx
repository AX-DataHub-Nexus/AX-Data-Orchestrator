import { useMemo, useState } from 'react'
import type { FieldSpec } from '../lib/api'
import { toNum as num } from '../lib/labels'
import { Select } from '../lib/select'

// Dataset chart: one numeric measure over one column, optionally split by a category (at most 3 series).
// Dates and numbers on x draw a line; anything else draws bars sorted by value. Series colours are the --color-series
// tokens (index.css), fixed by series order and never cycled; lines also differ by dash, so colour is not the only cue.
const SERIES = ['var(--color-series-1)', 'var(--color-series-2)', 'var(--color-series-3)']
const DASH = [undefined, '6 4', '2 3']
const MAX_SERIES = 3
const MAX_BARS = 20
const W = 720
const H = 280
const PAD = { l: 56, r: 16, t: 12, b: 40 }

type Row = Record<string, unknown>
type Agg = 'sum' | 'avg' | 'count'
const fmt = (v: number) => Math.abs(v) >= 1e8 ? `${(v / 1e8).toFixed(1)}억` : Math.abs(v) >= 1e4 ? `${(v / 1e4).toFixed(1)}만` : v.toLocaleString('ko-KR', { maximumFractionDigits: 2 })

export function DatasetChart({ rows, fields }: { rows: Row[]; fields: FieldSpec[] }) {
  const numeric = fields.filter((f) => f.type === 'integer' || f.type === 'number').map((f) => f.name)
  const firstX = fields.find((f) => f.format === 'date')?.name ?? fields.find((f) => f.type === 'string')?.name ?? fields[0]?.name ?? ''
  const [x, setX] = useState(firstX)
  const firstY = numeric.find((n) => n !== firstX) ?? ''
  const [y, setY] = useState(firstY)
  const [group, setGroup] = useState('')
  const [agg, setAgg] = useState<Agg>(firstY ? 'sum' : 'count')  // only numeric column is the x axis: count rows
  const [hover, setHover] = useState<number | null>(null)

  const chart = useMemo(() => {
    const fx = fields.find((f) => f.name === x)
    const line = fx?.format === 'date' || fx?.type === 'integer' || fx?.type === 'number'
    const totals = new Map<string, number>()
    const cells = new Map<string, Map<string, { s: number; n: number }>>()  // x -> series -> sum, count
    for (const r of rows) {
      const xv = r[x]
      if (xv == null || xv === '') continue
      const v = agg === 'count' ? 1 : num(r[y])
      if (v == null) continue
      const sk = group ? String(r[group] ?? '(없음)') : ''
      const xk = String(xv)
      totals.set(sk, (totals.get(sk) ?? 0) + Math.abs(v))
      const m = cells.get(xk) ?? new Map<string, { s: number; n: number }>()
      const c = m.get(sk) ?? { s: 0, n: 0 }
      c.s += v; c.n += 1; m.set(sk, c); cells.set(xk, m)
    }
    const series = [...totals.entries()].sort((a, b) => b[1] - a[1]).slice(0, MAX_SERIES).map(([k]) => k)
    const val = (c?: { s: number; n: number }) => (c ? (agg === 'avg' ? c.s / c.n : c.s) : null)
    let xs = [...cells.keys()]
    if (line) xs.sort((a, b) => { const na = num(a), nb = num(b); return na != null && nb != null ? na - nb : a.localeCompare(b) })
    else xs = xs.sort((a, b) => (val(cells.get(b)?.get(series[0])) ?? 0) - (val(cells.get(a)?.get(series[0])) ?? 0)).slice(0, MAX_BARS)
    const points = xs.map((k) => series.map((s) => val(cells.get(k)?.get(s))))
    const all = points.flat().filter((v): v is number => v != null)
    const lo = Math.min(0, ...all), hi = Math.max(0, ...all)
    return { line, xs, series, points, lo, hi: hi === lo ? lo + 1 : hi, dropped: totals.size - series.length }
  }, [rows, fields, x, y, group, agg])

  const { line, xs, series, points, lo, hi, dropped } = chart
  const iw = W - PAD.l - PAD.r, ih = H - PAD.t - PAD.b
  const sy = (v: number) => PAD.t + ih - ((v - lo) / (hi - lo)) * ih
  const step = xs.length ? iw / xs.length : iw
  const sx = (i: number) => PAD.l + step * i + step / 2
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((t) => lo + (hi - lo) * t)
  const labelEvery = Math.max(1, Math.ceil(xs.length / 8))
  const barW = Math.max(2, Math.min(28, (step - 4) / Math.max(1, series.length) - 2))
  const measure = agg === 'count' ? '행 수' : `${y} ${agg === 'avg' ? '평균' : '합계'}`
  const opts = (names: string[]) => names.map((n) => ({ value: n, label: n }))

  if (!fields.length) return null
  return (
    <figure className="grid gap-3 rounded-xl bg-white p-4" aria-label={`${measure} 차트`}>
      <div className="flex flex-wrap gap-2">
        <Select size="sm" label="가로축" className="w-44" value={x} onChange={setX} options={opts(fields.map((f) => f.name))} />
        <Select size="sm" label="값" className="w-44" value={agg === 'count' ? '' : y}
          onChange={(v) => { setY(v); setAgg(v ? (agg === 'count' ? 'sum' : agg) : 'count') }} options={[{ value: '', label: '행 수 세기' }, ...opts(numeric)]} />
        {agg !== 'count' && <Select size="sm" label="계산" className="w-28" value={agg} onChange={(v) => setAgg(v as Agg)} options={[{ value: 'sum', label: '합계' }, { value: 'avg', label: '평균' }]} />}
        <Select size="sm" label="나눠 보기" className="w-44" value={group}
          onChange={setGroup} options={[{ value: '', label: '나누지 않음' }, ...opts(fields.filter((f) => f.type === 'string' && f.name !== x).map((f) => f.name))]} />
      </div>
      {xs.length === 0 ? <p className="py-10 text-center text-[14px] text-sub">그릴 값이 없어요. 가로축이나 값 열을 바꿔 보세요.</p> : (
        <div className="relative">
          <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" role="group" aria-label={`${x}별 ${measure} 차트. 좌우 화살표로 값을 옮겨 봐요.`} onMouseLeave={() => setHover(null)}
            onKeyDown={(e) => {
              const at = hover ?? 0
              const to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: xs.length - 1 }[e.key]
              if (to === undefined) return
              e.preventDefault()
              const i = Math.max(0, Math.min(xs.length - 1, to))
              setHover(i)
              e.currentTarget.querySelectorAll<SVGRectElement>('[data-hit]')[i]?.focus()
            }}>
            {ticks.map((t) => (
              <g key={t}>
                <line x1={PAD.l} x2={W - PAD.r} y1={sy(t)} y2={sy(t)} stroke="var(--color-grey-100)" />
                <text x={PAD.l - 8} y={sy(t)} textAnchor="end" dominantBaseline="middle" fontSize="11" fill="var(--color-sub)">{fmt(t)}</text>
              </g>
            ))}
            <line x1={PAD.l} x2={W - PAD.r} y1={sy(0)} y2={sy(0)} stroke="var(--color-grey-300)" />
            {xs.map((k, i) => i % labelEvery === 0 && (
              <text key={k} x={sx(i)} y={H - PAD.b + 16} textAnchor="middle" fontSize="11" fill="var(--color-sub)">{k.length > 10 ? `${k.slice(0, 9)}…` : k}</text>
            ))}
            {hover != null && <line x1={sx(hover)} x2={sx(hover)} y1={PAD.t} y2={PAD.t + ih} stroke="var(--color-grey-400)" strokeDasharray="3 3" />}
            {series.map((s, si) => line ? (
              <g key={s}>
                <polyline fill="none" stroke={SERIES[si]} strokeWidth="2" strokeLinejoin="round" strokeDasharray={DASH[si]}
                  points={points.map((p, i) => (p[si] == null ? '' : `${sx(i)},${sy(p[si]!)}`)).filter(Boolean).join(' ')} />
                {hover != null && points[hover][si] != null && <circle cx={sx(hover)} cy={sy(points[hover][si]!)} r="4" fill={SERIES[si]} stroke="var(--color-white)" strokeWidth="2" />}
              </g>
            ) : (
              <g key={s}>
                {points.map((p, i) => p[si] == null ? null : (
                  <rect key={xs[i]} x={sx(i) - (barW + 2) * series.length / 2 + si * (barW + 2)} width={barW}
                    y={Math.min(sy(p[si]!), sy(0))} height={Math.max(1, Math.abs(sy(0) - sy(p[si]!)))} rx="2" fill={SERIES[si]} opacity={hover == null || hover === i ? 1 : 0.45} />
                ))}
              </g>
            ))}
            {xs.map((k, i) => (  // hit targets: the whole column, wider than the mark; focusable for keyboard users
              <rect key={k} data-hit x={PAD.l + step * i} y={PAD.t} width={step} height={ih} fill="transparent" role="img" tabIndex={i === (hover ?? 0) ? 0 : -1}
                className="outline-none focus-visible:stroke-primary focus-visible:stroke-2"
                aria-label={`${k}: ${series.map((s, si) => `${s || measure} ${points[i][si] == null ? '없음' : fmt(points[i][si]!)}`).join(', ')}`}
                onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} onBlur={() => setHover(null)} />
            ))}
          </svg>
          {hover != null && (
            <div aria-hidden="true" className="pointer-events-none absolute top-2 rounded-lg bg-white px-3 py-2 text-[12px] shadow-[0_4px_16px_rgba(0,23,51,0.12)] ring-1 ring-grey-200"
              style={{ left: `min(calc(${(sx(hover) / W) * 100}% + 12px), calc(100% - 180px))` }}>
              <p className="font-semibold text-ink">{xs[hover]}</p>
              {series.map((s, si) => (
                <p key={s} className="flex items-center gap-1.5 text-body"><span className="size-2 rounded-full" style={{ background: SERIES[si] }} />{s || measure}: {points[hover][si] == null ? '없음' : fmt(points[hover][si]!)}</p>
              ))}
            </div>
          )}
        </div>
      )}
      {xs.length > 0 && (
        <details className="text-[13px]">
          <summary className="cursor-pointer text-sub hover:text-ink">데이터 표로 보기</summary>
          <div className="mt-2 max-h-72 overflow-auto">
            <table className="w-full text-left tabular-nums">
              <caption className="sr-only">{x}별 {measure}</caption>
              <thead><tr className="text-sub"><th scope="col" className="py-1 pr-4 font-medium">{x}</th>{series.map((s) => <th key={s} scope="col" className="py-1 pr-4 font-medium">{s || measure}</th>)}</tr></thead>
              <tbody>{xs.map((k, i) => (
                <tr key={k} className="border-t border-grey-100"><th scope="row" className="py-1 pr-4 font-normal text-ink">{k}</th>{series.map((s, si) => <td key={s} className="py-1 pr-4 text-body">{points[i][si] == null ? '없음' : fmt(points[i][si]!)}</td>)}</tr>
              ))}</tbody>
            </table>
          </div>
        </details>
      )}
      <figcaption className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-sub">
        {series.length > 1 && series.map((s, si) => <span key={s} className="flex items-center gap-1.5 text-body">{line
          ? <svg viewBox="0 0 16 4" className="h-1 w-4" aria-hidden="true"><line x1="0" x2="16" y1="2" y2="2" stroke={SERIES[si]} strokeWidth="2.5" strokeDasharray={DASH[si]} /></svg>
          : <span className="size-2.5 rounded-sm" style={{ background: SERIES[si] }} />}{s}</span>)}
        <span>{measure} · 처음 {rows.length.toLocaleString()}행 기준{!line && xs.length >= MAX_BARS ? ` · 상위 ${MAX_BARS}개` : ''}{dropped > 0 ? ` · 나머지 ${dropped}개 묶음은 뺐어요(상위 ${MAX_SERIES}개)` : ''}</span>
      </figcaption>
    </figure>
  )
}
