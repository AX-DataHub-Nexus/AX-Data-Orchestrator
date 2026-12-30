import { useState } from 'react'
import { type FlowNode, related, visibleStages } from '../lib/flow'
import { Icon, type IconName } from '../lib/icons'
import { useWide } from '../lib/media'
import { appUrl, navigate } from '../lib/nav'

const STAGES: { title: string; icon: IconName; to: string; none: string }[] = [
  { title: '연결', icon: 'plug', to: '/app/sources', none: '연결이 없어요' },
  { title: '데이터', icon: 'table', to: '/app/data', none: '가져온 데이터가 없어요' },
  { title: '가공', icon: 'layers', to: '/app/pipelines', none: '저장한 가공이 없어요' },
  { title: '결과', icon: 'check', to: '/app/data', none: '저장한 결과가 없어요' },
]
const DOT = { ok: 'bg-ok', warn: 'bg-warn', err: 'bg-err', blue: 'bg-primary', grey: 'bg-grey-400' }
const TEXT = { ok: 'text-body', warn: 'text-warn', err: 'text-err', blue: 'text-body', grey: 'text-body' }
const ROW = 60, GAP = 8, GUTTER = 44
const mid = (i: number) => i * (ROW + GAP) + ROW / 2

// Right-angled connector with rounded elbows (DESIGN.md: wires never run as free curves).
function wire(a: number, b: number) {
  const y1 = mid(a), y2 = mid(b), x = GUTTER / 2
  if (y1 === y2) return `M4 ${y1}H${GUTTER - 4}`
  const d = y2 > y1 ? 8 : -8
  return `M4 ${y1}H${x - 8}Q${x} ${y1} ${x} ${y1 + d}V${y2 - d}Q${x} ${y2} ${x + 8} ${y2}H${GUTTER - 4}`
}

/** The workspace's data path. failed: stages whose list could not be read (said so, never shown as empty). */
export function FlowMap({ nodes, failed }: { nodes: FlowNode[]; failed: number[] }) {
  const wide = useWide()
  const [at, setAt] = useState<string | null>(null)
  const stages = visibleStages(nodes, wide ? 6 : 3)
  const lit = at ? related(nodes, at) : null
  const height = Math.max(1, ...stages.map((s) => s.length)) * (ROW + GAP) - GAP
  const go = (to: string) => (e: React.MouseEvent) => {
    if (e.metaKey || e.ctrlKey) return
    e.preventDefault(); navigate(to)
  }
  return (
    <div onMouseLeave={() => setAt(null)}
      className="grid grid-cols-[minmax(0,1fr)] gap-5 lg:grid-cols-[minmax(0,1fr)_44px_minmax(0,1fr)_44px_minmax(0,1fr)_44px_minmax(0,1fr)] lg:gap-0">
      {STAGES.map((s, i) => {
        const all = nodes.filter((n) => n.stage === i).length
        const wires = stages[i + 1]?.flatMap((n, b) => n.from.map((f) => ({ a: stages[i].findIndex((p) => p.id === f), b, key: f + n.id, on: !!lit?.has(f) && lit.has(n.id) })))
          .filter((w) => w.a >= 0).sort((x, y) => Number(x.on) - Number(y.on))  // the lit path is drawn on top
        return (
          <section key={s.title} aria-label={s.title} className="contents">
            <div className="min-w-0">
              <h3 className="flex h-8 items-center gap-1.5 text-[13px] font-semibold text-body">
                <Icon name={s.icon} className="size-4 text-sub" />{s.title}
                {!failed.includes(i) && <span className="tabular-nums text-sub">{all.toLocaleString('ko-KR')}</span>}
                {all > stages[i].length && <a href={appUrl(s.to)} onClick={go(s.to)} className="ml-auto inline-flex min-h-8 items-center rounded-lg px-1 text-primary-text hover:underline max-lg:min-h-11">모두 보기</a>}
              </h3>
              {stages[i].length === 0
                ? <p style={{ height: ROW }} className="mt-2 grid place-items-center rounded-2xl border border-dashed border-grey-300 px-3 text-center text-[13px] text-sub">{failed.includes(i) ? '불러오지 못했어요' : s.none}</p>
                : (
                  <ul className="mt-2 grid" style={{ gap: GAP }}>
                    {stages[i].map((n) => (
                      <li key={n.id} className="min-w-0">
                        <a href={appUrl(n.to)} onClick={go(n.to)} title={`${n.name}\n${n.note}`} style={{ height: ROW }}
                          onMouseEnter={() => setAt(n.id)} onFocus={() => setAt(n.id)} onBlur={() => setAt(null)}
                          className={`flex flex-col justify-center gap-0.5 rounded-2xl border bg-white px-3 transition-colors ${lit?.has(n.id) ? 'border-primary' : 'border-grey-200 hover:border-grey-400'}`}>
                          <span className="truncate text-[14px] font-semibold text-ink">{n.name}</span>
                          <span className="flex min-w-0 items-center gap-1.5 text-[12px] tabular-nums text-sub">
                            {n.status && <>
                              <span aria-hidden="true" className={`size-1.5 shrink-0 rounded-full ${DOT[n.tone]}`} />
                              <span className={`max-w-[70%] shrink-0 truncate font-semibold ${TEXT[n.tone]}`}>{n.status}</span>
                            </>}
                            <span className="truncate">{n.note}</span>
                          </span>
                        </a>
                      </li>
                    ))}
                  </ul>
                )}
            </div>
            {wide && wires && (
              <svg aria-hidden="true" width={GUTTER} height={height} className="mt-10" fill="none" strokeWidth={1.5}>
                {wires.map((w) => (
                  <g key={w.key} className={`transition-[stroke] duration-150 ${w.on ? 'stroke-primary' : 'stroke-grey-400'}`}>
                    <path d={wire(w.a, w.b)} />
                    <circle cx={4} cy={mid(w.a)} r={2.5} className="fill-white" /><circle cx={GUTTER - 4} cy={mid(w.b)} r={2.5} className="fill-white" />
                  </g>
                ))}
              </svg>
            )}
          </section>
        )
      })}
    </div>
  )
}
