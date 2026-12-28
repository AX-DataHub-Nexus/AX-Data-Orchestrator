import { useEffect, useState } from 'react'
import { api, type Dataset } from '../../lib/api'
import { Icon } from '../../lib/icons'
import { navigate } from '../../lib/nav'
import { btn, Chip, ErrorBox } from '../../lib/ui'
import { TAP } from './Ext'

const DONE = ['COMPLETED', 'FAILED', 'CANCELLED']

// One import run in the chat: polls briefly (no endless polling), then offers the next steps of the flow.
export function RunStatus({ tenant, id }: { tenant: string; id: string }) {
  const [d, setD] = useState<Dataset | null>(null)
  const [late, setLate] = useState(false)
  const [error, setError] = useState<unknown>(null)
  useEffect(() => {
    let n = 0, stop = false, t: ReturnType<typeof setTimeout>
    const tick = async () => {
      try {
        const x = await api<Dataset>(`/datasets/${id}`, { tenant, poll: n > 0 })
        if (stop) return
        setD(x)
        if (x.job_state && DONE.includes(x.job_state)) return
      } catch (err) { if (!stop) setError(err); return }
      if (++n >= 45) { setLate(true); return }  // about 90 seconds; the data page keeps tracking it
      t = setTimeout(() => void tick(), 2000)
    }
    void tick()
    return () => { stop = true; clearTimeout(t) }
  }, [tenant, id])
  const st = d?.job_state ?? 'QUEUED'
  return (
    <div role="status" className="grid gap-2.5 rounded-xl bg-grey-50 px-3 py-3 text-[14px]">
      {st === 'COMPLETED' ? <p className="flex flex-wrap items-center gap-2"><Chip tone="ok">가져왔어요</Chip><span className="text-body">{(d?.row_count ?? 0).toLocaleString()}행</span></p>
        : st === 'FAILED' || st === 'CANCELLED' ? <p className="text-err">가져오지 못했어요{d?.job_error_message || d?.job_error ? `: ${d.job_error_message ?? d.job_error}` : ''}</p>
        : <p className="flex items-center gap-2 text-sub"><span aria-hidden="true" className="size-3.5 shrink-0 animate-spin rounded-full border-2 border-primary/25 border-t-primary" />{late ? '아직 가져오는 중이에요. 데이터 화면에서 이어서 볼 수 있어요.' : '데이터를 가져오는 중이에요'}</p>}
      <ErrorBox error={error} />
      <div className="flex flex-wrap gap-2">
        {st === 'COMPLETED' && <>
          <button type="button" className={`${btn('primary', 'sm')} ${TAP}`} onClick={() => navigate(`/app/pipelines?dataset=${id}`)}><Icon name="layers" className="size-4" />데이터 가공하기</button>
          <button type="button" className={`${btn('weak', 'sm')} ${TAP}`} onClick={() => navigate(`/app/api-docs?dataset=${id}`)}><Icon name="code" className="size-4" />API 문서</button>
        </>}
        <button type="button" className={`${btn('grey', 'sm')} ${TAP}`} onClick={() => navigate('/app/data')}>데이터 화면에서 보기</button>
      </div>
    </div>
  )
}
