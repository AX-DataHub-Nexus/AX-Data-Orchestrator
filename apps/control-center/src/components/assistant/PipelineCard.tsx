import { useState } from 'react'
import { api, type Proposal } from '../../lib/api'
import { navigate } from '../../lib/nav'
import { btn, Chip, ErrorBox } from '../../lib/ui'
import { graphError, invalid } from '../pipelines/model'

type PipelineInput = { name: string; dataset_name: string; request: string; graph: unknown }

// The agent's propose_pipeline: data -> auto clean -> AI step (its request sentence) -> result, created on approval.
export function PipelineCard({ p, tenant, edit, done }: { p: Proposal; tenant: string; edit: boolean; done?: string | null }) {
  const i = p.input as PipelineInput
  const [made, setMade] = useState<string | null>(done ?? null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const approve = async () => {
    if (busy) return
    const bad = graphError(i.graph)
    if (bad) { setError(invalid(bad)); return }
    setBusy(true); setError(null)
    try {  // proposal_id: approved once, so a restored chat opens the same pipeline instead of making a second
      const r = await api<{ id: string }>('/pipelines', { tenant, method: 'POST', body: JSON.stringify({ name: i.name, graph: i.graph, proposal_id: p.id }) })
      setMade(r.id)
      navigate(`/app/pipelines?id=${r.id}`)
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  return (
    <div className="mt-3 rounded-2xl border border-grey-200 bg-white p-4">
      <p className="mb-2 flex items-center gap-2 text-[14px] font-semibold"><Chip tone="blue">파이프라인 제안</Chip>승인하면 만들어요</p>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[14px]">
        <dt className="text-sub">이름</dt><dd className="break-all">{i.name}</dd>
        <dt className="text-sub">데이터셋</dt><dd className="break-all">{i.dataset_name}</dd>
        <dt className="text-sub">순서</dt><dd>데이터셋 → 자동 정리 → AI 단계 → 결과</dd>
        <dt className="text-sub">AI 요청</dt><dd className="break-all">{i.request}</dd>
      </dl>
      <ErrorBox error={error} />
      <div className="mt-3">
        {made ? <><Chip tone="ok">만들었어요</Chip><button className="ml-2 text-[14px] font-semibold text-primary-text" onClick={() => navigate(`/app/pipelines?id=${made}`)}>데이터 가공에서 열기</button></>
          : edit ? <button className={btn('primary', 'sm')} disabled={busy} aria-busy={busy} onClick={() => void approve()}>{busy ? '만드는 중…' : '승인하고 만들기'}</button>
          : <span className="text-[13px] text-sub">편집자 이상만 승인할 수 있어요.</span>}
      </div>
    </div>
  )
}
