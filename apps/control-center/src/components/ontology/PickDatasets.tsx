import { useState } from 'react'
import { api, type DatasetSummary } from '../../lib/api'
import { Dialog, dialogFooter } from '../../lib/dialog'
import { navigate } from '../../lib/nav'
import { btn, Chip, Empty, ErrorBox } from '../../lib/ui'
import { num, type Published } from './model'

/** Which datasets to build a draft from. Nothing is ticked beforehand. */
export function PickDatasets({ tenant, open, sets, known, limits, onClose, onStarted }: {
  tenant: string; open: boolean; sets: DatasetSummary[]; known: Set<string>; limits: Published['limits']; onClose: () => void; onStarted: () => Promise<void>
}) {
  const [picked, setPicked] = useState<string[]>([])
  const [ai, setAi] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const why = (s: DatasetSummary) => known.has(s.id) ? '이미 들어 있어요' : !s.version_id || !s.row_count ? '데이터가 없어요' : s.row_count > limits.dataset_rows ? '너무 커요' : null
  const usable = sets.filter((s) => !why(s))
  const start = async () => {
    setBusy(true); setError(null)
    try {
      await api('/ontology/extract', { tenant, method: 'POST', body: JSON.stringify({ dataset_ids: picked, ai }) })
      await onStarted()  // closes once the progress is on screen
      setPicked([])
    } catch (e) { setError(e) } finally { setBusy(false) }
  }
  return (
    <Dialog open={open} onClose={onClose} title="어떤 데이터셋으로 만들까요?">
      {sets.length === 0
        ? <Empty icon="table" title="아직 데이터셋이 없어요" body="파일을 올리거나 연결한 곳에서 데이터를 가져오면 여기서 고를 수 있어요."
            action={<button className={btn()} onClick={() => navigate('/app/data')}>데이터셋 추가하러 가기</button>} />
        : <>
          <p className="text-[15px] leading-relaxed text-body">서로 이어진 데이터를 같이 고르면 관계도 찾아요. 예를 들어 고객과 주문을 함께 골라 보세요.</p>
          <fieldset className="mt-4 grid gap-1">
            <legend className="sr-only">데이터셋 고르기</legend>
            {usable.length > 1 && (
              <label className="flex min-h-11 items-center gap-3 px-3 text-[14px] font-semibold text-body">
                <input type="checkbox" className="size-5 accent-primary" checked={picked.length === usable.length} onChange={(e) => setPicked(e.target.checked ? usable.map((s) => s.id) : [])} />모두 고르기
              </label>
            )}
            {sets.map((s) => {
              const no = why(s)
              return (
                <label key={s.id} className={`flex min-h-12 items-center gap-3 rounded-xl border border-grey-200 px-3 py-2 ${no ? 'bg-grey-50' : 'hover:bg-grey-50'}`}>
                  <input type="checkbox" className="size-5 shrink-0 accent-primary" disabled={!!no} checked={picked.includes(s.id)}
                    onChange={(e) => setPicked((p) => e.target.checked ? [...p, s.id] : p.filter((x) => x !== s.id))} />
                  <span className="min-w-0 flex-1"><span className="block truncate text-[15px] font-semibold">{s.name}</span>
                    {s.row_count != null && <span className="block text-[13px] tabular-nums text-sub">{num(s.row_count)}행</span>}</span>
                  {no && <Chip>{no}</Chip>}
                </label>
              )
            })}
          </fieldset>
          <label className="mt-4 flex min-h-11 items-start gap-3 rounded-xl bg-grey-50 p-3">
            <input type="checkbox" className="mt-0.5 size-5 shrink-0 accent-primary" checked={ai} onChange={(e) => setAi(e.target.checked)} />
            <span><span className="block text-[15px] font-semibold">AI로 이름과 설명 다듬기</span>
              <span className="block text-[13px] leading-relaxed text-sub">AI를 최대 {limits.ai_calls}번 써요. 열 정보와 예시 몇 행을 보내고, 개인정보로 보이는 값은 가려요. 꺼도 초안은 만들어져요.</span></span>
          </label>
          <p className="mt-3 text-[13px] leading-relaxed text-sub">데이터셋 하나에 {num(limits.dataset_rows)}행, 행과 열을 곱해 {num(limits.dataset_cells)}칸까지 읽을 수 있어요. 초안 만들기는 하루 {limits.extracts_per_day}번까지예요.</p>
          <div className={dialogFooter}>
            {!!error && <div className="col-span-2"><ErrorBox error={error} /></div>}
            <button type="button" className={btn('grey', 'lg')} onClick={onClose}>취소</button>
            <button type="button" className={btn('primary', 'lg')} disabled={busy || !picked.length} onClick={() => void start()}>{busy ? '시작하는 중…' : `${picked.length ? `${picked.length}개로 ` : ''}만들기`}</button>
          </div>
        </>}
    </Dialog>
  )
}
