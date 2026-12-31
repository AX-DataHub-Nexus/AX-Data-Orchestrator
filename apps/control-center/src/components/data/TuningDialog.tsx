import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, type Recommendation } from '../../lib/api'
import { Dialog, dialogFooter } from '../../lib/dialog'
import { Icon } from '../../lib/icons'
import { btn, Chip, ErrorBox, type Tone } from '../../lib/ui'

// ---- tuning: scan, pick, confirm, apply -------------------------------------------------------------------
const SEVERITY: Record<Recommendation['severity'], [string, Tone]> = { high: ['높음', 'err'], medium: ['보통', 'warn'], low: ['낮음', 'grey'] }

const SEVERITY_ORDER = { high: 0, medium: 1, low: 2 }

const GROUPS: [Recommendation['category'], string, string][] = [
  ['optimize', '최적화', '공간과 통계: 정리되지 않은 빈 공간, 오래된 통계, 쓰이지 않는 색인'],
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
