import { useState } from 'react'
import { api, type Proposal } from '../../lib/api'
import { navigate } from '../../lib/nav'
import { btn, Chip, ErrorBox } from '../../lib/ui'
import { RunStatus } from './RunStatus'

// Plain names for the proposal's fields; the values stay exactly as they will be sent.
const FIELD_KO: Record<string, string> = {
  title: '제목', goal: '목표', summary: '요약', fields: '필요한 항목', name: '이름', connection_id: '연결 ID', path: '가져올 경로',
  records_path: '목록 위치', page_param: '페이지 파라미터', next_path: '다음 커서 위치', max_pages: '최대 페이지 수', page_size: '페이지당 행 수',
  sql: '조회 SQL', brief_id: '니즈 명세 ID', dataset_id: '데이터셋 ID',
}

const EMPTY_OK = new Set(['records_path', 'page_param', 'next_path']) // blank means "auto" or "no paging": not worth a row

export function ProposalCard({ p, tenant, edit }: { p: Proposal; tenant: string; edit: boolean }) {
  const [done, setDone] = useState(false)
  const [run, setRun] = useState<string | null>(null)  // the dataset made: its import is tracked in place
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const i = p.input as Record<string, string | string[]>
  const approve = async () => {
    if (busy) return // a double click must not create two datasets
    setBusy(true); setError(null)
    try {
      const r = await api<{ id: string }>(p.type === 'brief' ? '/briefs' : '/datasets', { tenant, method: 'POST', body: JSON.stringify({ ...p.input, proposal_id: p.id }) })  // approved once: a restored chat gets the same result
      setDone(true)
      if (p.type === 'dataset') setRun(r.id)
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  return (
    <div className="mt-3 rounded-2xl border border-grey-200 bg-white p-4">
      <p className="mb-2 flex items-center gap-2 text-[14px] font-semibold"><Chip tone="blue">{p.type === 'brief' ? '니즈 명세 제안' : '데이터셋 제안'}</Chip>승인하면 실행돼요</p>
      {/* show exactly what will run: the AI's text never replaces these fields */}
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[14px]">
        {Object.entries(i).filter(([k, v]) => !(EMPTY_OK.has(k) && v === '') && !(k === 'max_pages' && String(v) === '1')).map(([k, v]) => (
          <div key={k} className="contents"><dt className="text-sub" title={k}>{FIELD_KO[k] ?? k}</dt><dd className={k === 'sql' || k === 'path' ? 'break-all font-mono text-[13px]' : 'break-all'}>{Array.isArray(v) ? v.join(', ') : String(v)}</dd></div>
        ))}
      </dl>
      <ErrorBox error={error} />
      <div className="mt-3">
        {done ? <Chip tone="ok">승인했어요</Chip>
          : edit ? <button className={btn('primary', 'sm')} disabled={busy} aria-busy={busy} onClick={() => void approve()}>{busy ? '만드는 중…' : '승인하고 만들기'}</button>
          : <span className="text-[13px] text-sub">편집자 이상만 승인할 수 있어요.</span>}
        {done && !run && <button className="ml-2 text-[14px] font-semibold text-primary-text" onClick={() => navigate('/app/data')}>데이터셋에서 보기</button>}
      </div>
      {run && <div className="mt-3"><RunStatus tenant={tenant} id={run} /></div>}
    </div>
  )
}
