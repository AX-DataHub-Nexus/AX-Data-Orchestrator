import { useEffect, useState, type ReactNode } from 'react'
import { api, ApiError, type Role } from '../../lib/api'
import { useConfirm } from '../../lib/dialog'
import { ago } from '../../lib/labels'
import { Tabs } from '../../lib/tabs'
import { toast } from '../../lib/toast'
import { btn, Card, Chip, Empty, ErrorBox } from '../../lib/ui'
import { EditEntry } from './EditEntry'
import { active, changes, entries, isLink, isRule, keyText, labelOf, num, objectName, reasons, sentence, SEVERITY, STATE, swipe, waitsFor,
  type Draft, type Entry, type Item, type Kind, type ObjectType, type Published, type Run, type Value } from './model'

type Step = Kind | 'check'
const GUIDE: Record<Kind, string> = {
  object: '객체는 고객, 주문처럼 하나씩 셀 수 있는 대상이에요. 여기부터 정해야 관계와 규칙을 고를 수 있어요.',
  link: '관계는 어느 고객이 한 주문인지처럼 객체끼리 이어 주는 것이에요. 양쪽 객체를 먼저 승인해야 해요.',
  rule: '규칙은 출고일이 주문일보다 빠르지 않은지처럼 데이터가 지켜야 할 모습이에요. 맞지 않는 객체에 표시만 해요.',
}
const NONE: Record<Kind, [string, string]> = {
  object: ['찾은 객체가 없어요', '다른 데이터셋을 더 넣어 보세요.'],
  link: ['찾은 관계가 없어요', '서로 이어진 데이터셋을 함께 넣으면 관계를 찾아요. 예를 들어 주문과 고객이에요.'],
  rule: ['따로 정할 규칙이 없어요', '데이터에서 바로 보이는 규칙은 객체 안에 들어 있어요. 객체를 고칠 때 넣고 뺄 수 있어요.'],
}

/** The open draft: decide on objects, then relations and rules, check against the data, publish. */
export function Review({ tenant, role, draft, onto, runs, reload, onPick, onPublished }: {
  tenant: string; role: Role; draft: Draft; onto: Published; runs: Run[]; reload: () => Promise<void>; onPick: () => void; onPublished: () => void
}) {
  const edit = role !== 'viewer'
  const [step, setStep] = useState<Step>('object')
  const [picked, setPicked] = useState<string[]>([])
  const [editing, setEditing] = useState<Entry | null>(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [failed, setFailed] = useState<string[]>([])  // of a bulk approval, with the server's reason
  const [ask, confirmEl] = useConfirm()
  const [target, setTarget] = useState<string | null>(null)

  const all = { object: entries(draft, 'object'), link: entries(draft, 'link'), rule: entries(draft, 'rule') }
  const open = (k: Kind) => all[k].filter((e) => e.state === 'PROPOSED')
  const undecided = open('object').length + open('link').length + open('rule').length
  const extracting = runs.some((r) => r.kind === 'ontology.extract' && active(r))
  const named = (id: string) => objectName(draft, id)

  useEffect(() => {  // from a problem in the check to the card it is about
    if (!target) return
    const el = document.getElementById(`onto-${target}`)
    el?.scrollIntoView({ block: 'center', inline: 'center' })
    el?.focus({ preventScroll: true })
    setTarget(null)
  }, [target, step])

  const post = <T,>(path: string, body: unknown, method = 'POST') => api<T>(`/ontology/draft${path}`, { tenant, method, body: JSON.stringify(body) })
  const act = async (name: string, f: () => Promise<unknown>) => {
    setBusy(name); setError(null); setFailed([])
    try { await f() } catch (e) { setError(e) }
    await reload()  // also after a failure: someone else may have changed the draft
    setBusy('')
  }
  const decide = (item: Item, to: 'accept' | 'reject' | 'reset') => act(item.id, async () => {
    const r = await post<{ reopened: string[] }>(`/items/${item.id}/${to}`, { row_version: item.row_version })
    setPicked((p) => p.filter((x) => x !== item.id))
    if (r.reopened.length) toast(`이 객체에 딸린 관계와 규칙 ${r.reopened.length}개는 다시 정해야 해요`)
  })
  const approvable = (e: Entry) => edit && e.state === 'PROPOSED' && !waitsFor(draft, e.value).length && !(e.kind === 'object' && !(e.value as ObjectType).key.length)
  const approveAll = (list: Entry[]) => act('bulk', async () => {
    let n = 0
    const bad: string[] = []
    for (const e of list) {  // one by one: each changes the same draft
      try { await post(`/items/${e.item!.id}/accept`, { row_version: e.item!.row_version }); n++ }
      catch (err) {
        if (!(err instanceof ApiError) || !/^(VAL|CONFLICT)\./.test(err.problem.error_code)) throw err  // not about this one: the rest would fail too
        bad.push(`${labelOf(e.value)}: ${err.problem.error_message}`)
      }
    }
    setPicked([]); setFailed(bad)
    if (n) toast(`${n}개를 승인했어요`)
  })
  const save = async (e: Entry, v: Value) => {
    if (e.item) await post(`/items/${e.item.id}`, { row_version: e.item.row_version, final: v }, 'PUT')
    else await post('', { row_version: draft.row_version, definition: {
      object_types: draft.definition.object_types.map((o) => (o.id === e.id ? v : o)), link_types: draft.definition.link_types.map((l) => (l.id === e.id ? v : l)) } }, 'PUT')
    setEditing(null)
    await reload()
  }
  const drop = async (e: Entry) => {  // something published before, which has no proposal to reject
    const links = draft.definition.link_types.filter((l) => l.id === e.id || l.from_id === e.id || l.to_id === e.id)
    if (!(await ask({ title: `'${labelOf(e.value)}'을(를) 뺄까요?`, ok: '빼기',
      body: `${e.kind === 'object' && links.length ? `이어진 관계 ${links.length}개도 함께 빠져요. ` : ''}게시하기 전까지 지금 쓰는 내용은 그대로예요.` }))) return
    await act(e.id, async () => {
      let version = draft.row_version
      // proposals accepted on top of it go back to undecided first, so the list and the draft agree
      const on = e.kind !== 'object' ? [] : [...all.link, ...all.rule].filter(({ item, state, value: v }) => item && (state === 'ACCEPTED' || state === 'EDITED') &&
        (isRule(v) ? v.object_type_id === e.id : isLink(v) && (v.from_id === e.id || v.to_id === e.id)))
      for (const x of on) version = (await post<{ draft: { row_version: number } }>(`/items/${x.item!.id}/reset`, { row_version: x.item!.row_version })).draft.row_version
      await post('', { row_version: version, definition: { object_types: draft.definition.object_types.filter((o) => o.id !== e.id), link_types: draft.definition.link_types.filter((l) => !links.includes(l)) } }, 'PUT')
    })
  }
  const discard = async () => {
    if (!(await ask({ title: '초안을 버릴까요?', body: '지금까지 승인하고 고친 내용이 사라져요. 이미 게시한 온톨로지와 데이터는 그대로예요.', ok: '버리기' }))) return
    await act('discard', () => api('/ontology/draft', { tenant, method: 'DELETE' }))
  }

  const TABS: [Step, string][] = [['object', `객체 ${all.object.length}`], ['link', `관계 ${all.link.length}`], ['rule', `규칙 ${all.rule.length}`], ['check', '검사와 게시']]
  const card = (e: Entry) => (
    <EntryCard key={e.id} entry={e} draft={draft} busy={!!busy} edit={edit} picked={picked.includes(e.item?.id ?? '')} canApprove={approvable(e)}
      onPick={(on) => setPicked((p) => on ? [...p, e.item!.id] : p.filter((x) => x !== e.item!.id))}
      onDecide={(to) => void decide(e.item!, to)} onEdit={() => setEditing(e)} onDrop={() => void drop(e)} />
  )
  const kind = step === 'check' ? null : step
  const can = kind ? all[kind].filter(approvable) : []
  const chosen = can.filter((e) => picked.includes(e.item!.id))
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-[14px] text-sub">{undecided ? <><b className="font-semibold text-ink">{undecided}개</b>를 아직 정하지 않았어요</> : '모두 정했어요. 검사하고 게시해 보세요'}</p>
        {edit && <div className="flex gap-2">
          <button className={btn('grey', 'sm')} disabled={!!busy || extracting} onClick={onPick}>데이터셋 더 넣기</button>
          <button className={btn('grey', 'sm')} disabled={!!busy || extracting} onClick={() => void discard()}>초안 버리기</button>
        </div>}
      </div>
      {!edit && <p className="rounded-xl bg-grey-100 px-4 py-3 text-[14px] text-body">뷰어는 초안을 볼 수만 있어요. 승인하고 고치는 일은 편집자, 관리자, 소유자가 해요.</p>}
      <ErrorBox error={error} />
      {failed.length > 0 && <div role="alert" className="rounded-xl border border-err/20 bg-err-weak px-4 py-3 text-[14px] text-err"><p className="font-semibold">{failed.length}개는 승인하지 못했어요</p><ul className="mt-1 grid gap-1">{failed.map((f) => <li key={f}>{f}</li>)}</ul></div>}
      <Tabs label="초안 단계" tabs={TABS} value={step} onChange={(s) => { setStep(s); setPicked([]) }} panelClassName="grid grid-cols-[minmax(0,1fr)] gap-4">
        {kind ? <>
          <p className="text-[14px] leading-relaxed text-body">{GUIDE[kind]}</p>
          {can.length > 1 && (
            <div className="flex min-h-11 flex-wrap items-center justify-between gap-3">
              <label className="flex min-h-11 items-center gap-3 text-[14px] font-semibold text-body">
                <input type="checkbox" className="size-5 accent-primary" checked={chosen.length === can.length} onChange={(e) => setPicked(e.target.checked ? can.map((x) => x.item!.id) : [])} />승인할 수 있는 {can.length}개 모두 고르기
              </label>
              <button className={btn('primary', 'sm')} disabled={!chosen.length || !!busy} onClick={() => void approveAll(chosen)}>{busy === 'bulk' ? '승인하는 중…' : `고른 ${chosen.length}개 승인`}</button>
            </div>
          )}
          {all[kind].length ? <ul className={swipe} aria-label={{ object: '객체', link: '관계', rule: '규칙' }[kind]}>{all[kind].map(card)}</ul>
            : <Empty icon="search" title={NONE[kind][0]} body={NONE[kind][1]} action={edit && kind !== 'rule' && <button className={btn('grey')} disabled={extracting} onClick={onPick}>데이터셋 더 넣기</button>} />}
        </> : <Check tenant={tenant} role={role} draft={draft} onto={onto} runs={runs} undecided={undecided} reload={reload} onPublished={onPublished}
          onShow={(id) => { setStep(draft.definition.link_types.some((l) => l.id === id) ? 'link' : 'object'); setTarget(id) }} />}
      </Tabs>
      {editing && <EditEntry key={editing.id} entry={editing} named={named} onClose={() => setEditing(null)} onSave={(v) => save(editing, v)}
        fixed={!!onto.definition && [...onto.definition.object_types, ...onto.definition.link_types].some((x) => x.id === editing.id)} />}
      {confirmEl}
    </div>
  )
}

function EntryCard({ entry: e, draft, edit, busy, picked, canApprove, onPick, onDecide, onEdit, onDrop }: {
  entry: Entry; draft: Draft; edit: boolean; busy: boolean; picked: boolean; canApprove: boolean
  onPick: (on: boolean) => void; onDecide: (to: 'accept' | 'reject' | 'reset') => void; onEdit: () => void; onDrop: () => void
}) {
  const v = e.value, name = labelOf(v), why = reasons(e), wait = waitsFor(draft, v)
  const [label, tone] = STATE[e.state]
  const noKey = e.kind === 'object' && !(v as ObjectType).key.length
  const check = e.kind === 'link' && draft.validation?.links.find((l) => l.link_id === e.id)
  return (
    <li id={`onto-${e.id}`} tabIndex={-1} aria-label={name} className="grid min-w-0 gap-3 rounded-[var(--radius-card)] border border-grey-200 bg-white p-4 md:p-5">
      <div className="flex items-start gap-3">
        {canApprove && <label className="-m-3 grid size-11 shrink-0 place-items-center"><input type="checkbox" className="size-5 accent-primary" aria-label={`${name} 고르기`} checked={picked} onChange={(x) => onPick(x.target.checked)} /></label>}
        <div className="min-w-0 flex-1">
          <h3 className="break-words text-[17px] font-bold leading-snug">{name}</h3>
          {!isRule(v) && v.description && <p className="mt-0.5 text-[14px] leading-relaxed text-body">{v.description}</p>}
        </div>
        <Chip tone={tone}>{label}</Chip>
      </div>
      {isRule(v) ? <p className="text-[14px] text-body">{objectName(draft, v.object_type_id)}에 적용해요 · 맞지 않으면 '{SEVERITY[v.rule.severity][0]}'(으)로 표시</p>
        : isLink(v) ? <p className="text-[14px] leading-relaxed text-body">{sentence(v, objectName(draft, v.from_id), objectName(draft, v.to_id))}</p>
        : <ObjectSummary o={v} />}
      {(why.length > 0 || check) && (
        <div className="rounded-xl bg-grey-50 px-3.5 py-3">
          {why.length > 0 && <><p className="text-[13px] font-semibold text-sub">제안한 이유</p>
            <ul className="mt-1 grid gap-1 text-[14px] leading-relaxed text-body">{why.map((w) => <li key={w}>{w}</li>)}</ul></>}
          {check && !check.verified && <p className="mt-1 text-[14px] text-body"><Chip tone="warn">미검증</Chip> 데이터가 일부만 있어 검사로도 확인하지 못했어요.</p>}
        </div>
      )}
      {edit && e.state === 'PROPOSED' && wait.length > 0 && <p className="text-[14px] text-warn">먼저 승인해 주세요: {wait.join(', ')}</p>}
      {edit && (
        <div className="flex flex-wrap gap-2">
          {e.state === 'PROPOSED' && <>
            {noKey ? <button className={btn('primary', 'sm')} disabled={busy} onClick={onEdit}>구분하는 열 고르기</button>
              : <button className={btn('primary', 'sm')} disabled={busy || !canApprove} aria-label={`${name} 승인`} onClick={() => onDecide('accept')}>승인</button>}
            {!noKey && <button className={btn('grey', 'sm')} disabled={busy || wait.length > 0} aria-label={`${name} 고치기`} onClick={onEdit}>고치기</button>}
            <button className={btn('grey', 'sm')} disabled={busy} aria-label={`${name} 거절`} onClick={() => onDecide('reject')}>거절</button>
          </>}
          {(e.state === 'ACCEPTED' || e.state === 'EDITED' || e.state === 'KEPT') && <button className={btn('grey', 'sm')} disabled={busy} aria-label={`${name} 고치기`} onClick={onEdit}>고치기</button>}
          {e.state === 'KEPT' ? <button className={btn('grey', 'sm')} disabled={busy} aria-label={`${name} 빼기`} onClick={onDrop}>빼기</button>
            : e.state !== 'PROPOSED' && <button className={btn('grey', 'sm')} disabled={busy} aria-label={`${name} 결정 되돌리기`} onClick={() => onDecide('reset')}>결정 되돌리기</button>}
        </div>
      )}
    </li>
  )
}

function ObjectSummary({ o }: { o: ObjectType }) {
  const some = o.properties.slice(0, 6)
  return (
    <div className="grid gap-2 text-[14px] text-body">
      <ul aria-label="속성" className="flex flex-wrap gap-1.5">
        {some.map((p) => <li key={p.id} className="max-w-full truncate rounded-md bg-grey-100 px-2 py-0.5 text-[13px]">{p.label}</li>)}
        {o.properties.length > some.length && <li className="px-1 py-0.5 text-[13px] text-sub">외 {o.properties.length - some.length}개</li>}
      </ul>
      {o.key.length > 0 && <p>하나씩 구분하는 열(키): <b className="font-semibold">{keyText(o)}</b></p>}
      {o.rules.length > 0 && (
        <details>
          <summary className="min-h-11 content-center font-semibold text-sub sm:min-h-0">함께 넣을 규칙 {o.rules.length}개</summary>
          <ul className="mt-1 grid gap-1 pl-4">{o.rules.map((r) => <li key={r.id} className="list-disc">{r.label}</li>)}</ul>
        </details>
      )}
    </div>
  )
}

function Check({ tenant, role, draft, onto, runs, undecided, reload, onShow, onPublished }: {
  tenant: string; role: Role; draft: Draft; onto: Published; runs: Run[]; undecided: number; reload: () => Promise<void>; onShow: (id: string) => void; onPublished: () => void
}) {
  const edit = role !== 'viewer', manager = role === 'owner' || role === 'admin'
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [ask, confirmEl] = useConfirm()
  const last = runs.find((r) => r.kind === 'ontology.validate')
  const checking = !!last && active(last)
  const v = draft.validation
  const passed = draft.state === 'READY' && !!v?.ok
  const list = changes(onto.definition, draft.definition)
  const empty = !draft.definition.object_types.length
  const act = async (f: () => Promise<unknown>, done: () => void | Promise<void>) => {
    setBusy(true); setError(null)
    try { await f(); await done() } catch (e) { setError(e); await reload() } finally { setBusy(false) }
  }
  const check = () => act(() => api('/ontology/draft/validate', { tenant, method: 'POST' }), reload)
  const summary = (
    <ul className="grid gap-1.5">{list.map((c) => (
      <li key={c.what + c.kind + c.label} className="flex items-baseline gap-2 text-[15px]"><Chip tone={c.what === '빠져요' ? 'err' : c.what === '바뀌어요' ? 'warn' : 'ok'}>{c.what}</Chip><span className="min-w-0 break-words">{c.kind} · {c.label}</span></li>
    ))}</ul>
  )
  const publish = async () => {
    if (!(await ask({ title: '이대로 게시할까요?', ok: '게시', tone: 'primary', body: <div className="grid gap-3">
      <p>워크스페이스의 모든 멤버가 이 내용으로 객체를 찾아봐요. 원본 데이터는 바뀌지 않아요.</p>
      {list.length ? summary : <p>지금 게시된 것과 다른 점은 없어요.</p>}
      {list.some((c) => c.what === '빠져요') && <p className="text-err">빠지는 것은 앱이나 API에서도 더 이상 읽을 수 없어요.</p>}
      {undecided > 0 && <p>정하지 않은 제안 {undecided}개는 들어가지 않아요.</p>}
    </div> }))) return
    await act(() => api('/ontology/draft/publish', { tenant, method: 'POST', body: JSON.stringify({ row_version: draft.row_version }) }), onPublished)
  }
  const issues = (title: ReactNode, items: NonNullable<typeof v>['errors']) => items.length > 0 && (
    <div className="grid gap-2">
      <h3 className="text-[15px] font-semibold">{title}</h3>
      <ul className="grid gap-2">{items.map((i, n) => (
        <li key={n} className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-grey-50 px-4 py-3">
          <span className="min-w-0 flex-1 basis-56 text-[14px] leading-relaxed">{i.message}</span>
          {i.target_id && <button className={btn('grey', 'sm')} onClick={() => onShow(i.target_id!)}>해당 항목 보기</button>}
        </li>))}</ul>
    </div>
  )
  return (
    <>
      <Card title="1. 데이터로 검사">
        <div className="grid gap-4">
          <p className="text-[14px] leading-relaxed text-body">승인한 내용이 지금 데이터의 모든 행과 맞는지 확인해요. 통과해야 게시할 수 있어요.</p>
          <ErrorBox error={error} />
          {checking ? <p role="status" className="flex items-center gap-3 text-[15px] font-semibold"><span aria-hidden="true" className="hub-dot" />{last.state === 'QUEUED' ? '검사 차례를 기다리고 있어요' : '검사하고 있어요'}</p>
            : last?.state === 'FAILED' && !v ? <p role="alert" className="text-[14px] text-err">검사를 마치지 못했어요. {last.error_message} 다시 검사해 주세요.</p>
            : last?.result?.stale && !v ? <p className="text-[14px] text-warn">검사하는 동안 초안이 바뀌어서 결과를 쓰지 않았어요. 다시 검사해 주세요.</p>
            : v ? <p role="status" className="flex flex-wrap items-center gap-2 text-[15px] font-semibold"><Chip tone={v.ok ? 'ok' : 'err'}>{v.ok ? '통과' : '고칠 것이 있어요'}</Chip><span className="text-[13px] font-medium text-sub">{ago(v.checked_at)} 검사했어요</span></p>
            : empty ? <p className="text-[14px] text-warn">승인한 객체가 아직 없어요. 객체를 하나 이상 승인해 주세요.</p>
            : <p className="text-[14px] text-sub">아직 검사하지 않았거나, 검사한 뒤에 내용이 바뀌었어요.</p>}
          {v && !checking && <>
            {[...v.errors, ...v.warnings].some((i) => i.message.includes('키')) && <p className="text-[13px] leading-relaxed text-sub">키는 고객번호처럼 객체를 하나씩 구분하는 열이에요.</p>}
            {issues(`게시 전에 고칠 것 ${v.errors.length}개`, v.errors)}
            {issues(`알아 두면 좋은 것 ${v.warnings.length}개 (게시는 할 수 있어요)`, v.warnings)}
            {v.links.length > 0 && <div className="grid gap-2">
              <h3 className="text-[15px] font-semibold">관계 확인</h3>
              <ul className="grid gap-1.5 text-[14px] text-body">{v.links.map((l) => {
                const link = draft.definition.link_types.find((x) => x.id === l.link_id)
                return <li key={l.link_id} className="flex flex-wrap items-center gap-2"><b className="font-semibold">{link?.label}</b>값이 있는 {num(l.rows)}행 중 {num(l.matched)}행이 이어져요{!l.verified && <Chip tone="warn">미검증</Chip>}</li>
              })}</ul>
              {v.links.some((l) => !l.verified) && <p className="text-[13px] leading-relaxed text-sub">미검증은 원본을 전부 가져왔는지 확인되지 않아 이 숫자를 믿기 어렵다는 뜻이에요.</p>}
            </div>}
          </>}
          {edit && <div><button className={btn(passed ? 'grey' : 'primary')} disabled={busy || checking || empty} onClick={() => void check()}>{v ? '다시 검사' : '검사 시작'}</button></div>}
        </div>
      </Card>
      <Card title="2. 게시">
        <div className="grid gap-4">
          {list.length ? <><p className="text-[14px] text-body">게시하면 이렇게 달라져요.</p>{summary}</> : <p className="text-[14px] text-sub">{empty ? '아직 게시할 내용이 없어요.' : '지금 게시된 것과 다른 점이 없어요.'}</p>}
          {undecided > 0 && <p className="text-[14px] text-sub">정하지 않은 제안 {undecided}개는 게시에 들어가지 않아요.</p>}
          {manager ? <div className="grid justify-items-start gap-2">
              <button className={btn()} disabled={!passed || busy || checking} onClick={() => void publish()}>게시하기</button>
              {!passed && <p className="text-[13px] text-sub">검사를 통과하면 게시할 수 있어요.</p>}
            </div>
            : <p className="rounded-xl bg-grey-100 px-4 py-3 text-[14px] leading-relaxed text-body">게시는 소유자와 관리자가 할 수 있어요.{passed && ' 검사를 통과했으니 게시를 부탁해 주세요.'}</p>}
        </div>
      </Card>
      {confirmEl}
    </>
  )
}
