import { useCallback, useEffect, useState } from 'react'
import { api } from '../../lib/api'
import { useConfirm } from '../../lib/dialog'
import { ago } from '../../lib/labels'
import { btn, Chip, Empty, ErrorBox, Skeleton } from '../../lib/ui'
import { changes, go, type Definition, type Version } from './model'

/** Earlier published versions: what going back would change, and a draft made from one. Nothing changes until that is published. */
export function History({ tenant, now, edit, hasDraft, reload }:
  { tenant: string; now: Definition; edit: boolean; hasDraft: boolean; reload: () => Promise<void> }) {
  const [list, setList] = useState<Version[] | null>(null)
  const [open, setOpen] = useState<{ id: string; definition: Definition } | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [ask, dialog] = useConfirm()
  const load = useCallback(() => {
    setError(null)
    api<Version[]>('/ontology/versions', { tenant }).then((v) => setList(v.filter((x) => x.published_at)), setError)
  }, [tenant])
  useEffect(load, [load])
  const act = async (f: () => Promise<void>) => { setBusy(true); setError(null); try { await f() } catch (e) { setError(e) } finally { setBusy(false) } }
  const compare = (id: string) => open?.id === id ? setOpen(null) : void act(async () => setOpen({ id, definition: (await api<{ definition: Definition }>(`/ontology/versions/${id}`, { tenant })).definition }))
  const restore = async (v: Version) => {
    if (!await ask({ title: `${v.version_no}번째 판으로 초안을 만들까요?`, body: '지금 쓰는 내용은 그대로예요. 초안을 검사하고 게시해야 바뀌어요.', ok: '초안 만들기', tone: 'primary' })) return
    await act(async () => { await api('/ontology/draft', { tenant, method: 'POST', body: JSON.stringify({ from_version_id: v.id }) }); await reload(); go({ view: 'draft' }) })
  }
  const diff = open ? changes(now, open.definition) : []
  return (
    <>
      <ErrorBox error={error} onRetry={list ? undefined : load} />
      {!list && !error && <div role="status" aria-label="불러오는 중이에요"><Skeleton count={3} /></div>}
      {list?.length === 1 && <Empty icon="layers" title="이전 판이 아직 없어요" body="내용을 바꿔 다시 게시하면 지금 판이 여기에 남아서, 비교하고 되돌릴 수 있어요." />}
      {list && list.length > 1 && <ul aria-label="게시한 판" className="grid gap-3">
        {list.map((v) => (
          <li key={v.id} className="grid gap-3 rounded-[var(--radius-card)] border border-grey-200 bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="min-w-0"><p className="flex items-center gap-2 text-[16px] font-semibold">{v.version_no}번째 판{v.state === 'PUBLISHED' && <Chip tone="ok">지금 쓰는 판</Chip>}</p>
                <p className="text-[13px] text-sub">{ago(v.published_at!)} 게시 · 객체 {v.object_types}종류, 관계 {v.link_types}개</p></div>
              {v.state !== 'PUBLISHED' && <div className="flex flex-wrap gap-2">
                <button className={btn('grey', 'sm')} disabled={busy} aria-expanded={open?.id === v.id} aria-label={`${v.version_no}번째 판과 비교`} onClick={() => compare(v.id)}>지금과 비교</button>
                {edit && <button className={btn('grey', 'sm')} disabled={busy || hasDraft} aria-label={`${v.version_no}번째 판으로 되돌리기`} onClick={() => void restore(v)}>되돌리기</button>}
              </div>}
            </div>
            {open?.id === v.id && <div className="border-t border-grey-100 pt-3 text-[14px]">
              <p className="font-semibold">이 판으로 되돌리면</p>
              {diff.length ? <ul className="mt-1.5 grid gap-1 text-body">{diff.map((c) => <li key={`${c.kind}${c.what}${c.label}`}>{c.kind} '{c.label}' {c.what}</li>)}</ul> : <p className="mt-1.5 text-body">객체와 관계가 지금과 같아요.</p>}
            </div>}
          </li>))}
      </ul>}
      {edit && hasDraft && list && list.length > 1 && <p className="text-[14px] text-sub">열려 있는 초안이 있어요. 게시하거나 버린 뒤에 되돌릴 수 있어요.</p>}
      {dialog}
    </>
  )
}
