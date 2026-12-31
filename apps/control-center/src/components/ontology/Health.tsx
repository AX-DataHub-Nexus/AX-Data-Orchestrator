import { useState } from 'react'
import { api } from '../../lib/api'
import { ago } from '../../lib/labels'
import { navigate } from '../../lib/nav'
import { btn, ErrorBox } from '../../lib/ui'
import { go, num, type Binding, type Definition, type ObjectType } from './model'

/** What is wrong with the data behind one object type: why newer data is not used yet, and problems in what is shown. */
export function Health({ tenant, o, bound: b, definition, edit, issue, reload }:
  { tenant: string; o: ObjectType; bound: Binding; definition: Definition; edit: boolean; issue: string | null; reload: () => Promise<void> }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const check = async () => {
    setBusy(true); setError(null)
    try { await api(`/ontology/bindings/${b.dataset_id}/check`, { tenant, method: 'POST' }); await reload() } catch (e) { setError(e) } finally { setBusy(false) }
  }
  const again = (label: string) => edit && <button className={btn('grey', 'sm')} disabled={busy} onClick={() => void check()}>{busy ? '맡기는 중…' : label}</button>
  const problems = [
    ...(b.quality?.issues ?? []).map((i) => ({ text: i.message, issue: i.rule_id && `rule:${i.rule_id}` })),
    ...(b.quality?.links ?? []).filter((l) => l.matched < l.rows).map((l) => {
      const link = definition.link_types.find((x) => x.id === l.link_id)
      return { text: `${link?.label ?? '관계'}: ${num(l.rows - l.matched)}개는 상대를 찾지 못했어요${l.verified ? '' : ' (원본 일부만 있어 확실하지 않아요)'}`, issue: link && `link:${link.api_name}` }
    }),
  ]
  return (
    <>
      <ErrorBox error={error} />
      {b.status === 'checking' && <p role="status" className="rounded-xl bg-grey-100 px-4 py-3 text-[14px] text-body">새 데이터를 확인하고 있어요. 지금은 {ago(b.data_at)} 데이터예요.</p>}
      {b.status === 'waiting' && (
        <div role="note" className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-grey-100 px-4 py-3 text-[14px] text-body">
          <p>새 데이터가 있지만 아직 확인하지 않았어요. 지금은 {ago(b.data_at)} 데이터예요.</p>{again('지금 확인')}
        </div>)}
      {b.status === 'refused' && (
        <div role="note" className="grid justify-items-start gap-3 rounded-xl border border-warn/20 bg-warn-weak px-4 py-3 text-[14px] leading-relaxed text-body">
          <p><b className="font-semibold text-warn">새 데이터가 검사를 통과하지 못했어요.</b> {b.error_message} 그때까지 {ago(b.data_at)} 데이터를 보여 줘요.</p>
          {b.issues.length > 0 && <ul className="grid list-disc gap-1 pl-5">{b.issues.map((i, n) => <li key={n}>{i.message}</li>)}</ul>}
          {edit && <p>원본을 고친 뒤 다시 확인하거나, 바뀐 열에 맞춰 초안을 고쳐 주세요.</p>}
          {edit && <div className="flex flex-wrap gap-2">
            <button className={btn('grey', 'sm')} onClick={() => navigate('/app/data')}>데이터셋 보기</button>
            <button className={btn('grey', 'sm')} onClick={() => go({ view: 'draft' })}>초안에서 고치기</button>{again('다시 확인')}
          </div>}
        </div>)}
      {problems.length > 0 && (
        <details className="rounded-xl border border-grey-200 bg-white px-4 py-3 text-[14px] text-body" open={!!issue}>
          <summary className="min-h-9 cursor-pointer content-center font-semibold">확인할 점 {problems.length}가지</summary>
          <ul className="mt-2 grid gap-2">{problems.map((p, n) => (
            <li key={n} className="flex flex-wrap items-center justify-between gap-2 border-t border-grey-100 pt-2"><span className="min-w-0 break-words">{p.text}</span>
              {p.issue && <button className={btn('grey', 'sm')} aria-pressed={issue === p.issue} aria-label={`${p.text} 해당하는 ${o.label} 보기`} onClick={() => go({ type: o.api_name, issue: p.issue! })}>해당하는 것 보기</button>}</li>))}
          </ul>
        </details>)}
      {b.status === 'ok' && !b.quality && edit && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-grey-100 px-4 py-3 text-[14px] text-body"><p>이 데이터의 규칙과 관계는 아직 세어 보지 않았어요.</p>{again('확인하기')}</div>)}
    </>
  )
}
