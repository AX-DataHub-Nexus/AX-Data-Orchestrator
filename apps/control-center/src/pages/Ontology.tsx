import { useCallback, useEffect, useState } from 'react'
import { api, type DatasetSummary, type Role } from '../lib/api'
import { Icon } from '../lib/icons'
import { ago } from '../lib/labels'
import { navigate } from '../lib/nav'
import { Tabs } from '../lib/tabs'
import { toast, Toaster } from '../lib/toast'
import { btn, Card, Empty, ErrorBox, PageTitle, Skeleton } from '../lib/ui'
import { Explore } from '../components/ontology/Explore'
import { History } from '../components/ontology/History'
import { ObjectMap } from '../components/ontology/ObjectMap'
import { PickDatasets } from '../components/ontology/PickDatasets'
import { Review } from '../components/ontology/Review'
import { active, go, usePlace, type Draft, type Published, type Run } from '../components/ontology/model'

type All = { onto: Published; draft: Draft | null; runs: Run[]; sets: DatasetSummary[] }
const VIEWS = [['find', '찾아보기'], ['map', '관계 지도'], ['draft', '초안'], ['history', '이전 판']] as const

// Datasets → draft → people decide → check → publish → use (docs/architecture/13 §0).
export function Ontology({ tenant, role }: { tenant: string; role: Role }) {
  const edit = role !== 'viewer'
  const [all, setAll] = useState<All | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [picking, setPicking] = useState(false)
  const [busy, setBusy] = useState(false)
  const place = usePlace()

  const load = useCallback(async (poll = false) => {
    const o = { tenant, poll }
    try {
      const [onto, draft, runs, sets] = await Promise.all([api<Published>('/ontology', o), api<Draft | null>('/ontology/draft', o), api<Run[]>('/ontology/runs', o), api<DatasetSummary[]>('/datasets', o)])
      setAll({ onto, draft, runs, sets }); setError(null)
    } catch (e) { setError(e) }
  }, [tenant])
  useEffect(() => { void load() }, [load])

  const working = all?.runs.some(active) ?? false
  useEffect(() => {
    if (!working) return
    // ADR-0016 §7: while a job runs only /runs is read, every 5 s and not in a background tab
    const t = setInterval(() => {
      if (document.hidden) return
      api<Run[]>('/ontology/runs', { tenant, poll: true }).then((runs) => {
        if (runs.some(active)) { setError(null); setAll((a) => a && { ...a, runs }) } else void load(true)
      }, setError)
    }, 5000)
    return () => clearInterval(t)
  }, [working, tenant, load])

  const newDraft = async () => {
    setBusy(true); setError(null)
    try { await api('/ontology/draft', { tenant, method: 'POST', body: '{}' }); await load() } catch (e) { setError(e) } finally { setBusy(false) }
  }

  const { onto, draft, runs = [], sets = [] } = all ?? {}
  const version = onto?.version
  const making = runs.find((r) => r.kind === 'ontology.extract')
  const known = new Set([...(draft ?? onto)?.definition?.object_types ?? [], ...(draft?.items.filter((i) => i.kind === 'object').map((i) => i.proposed) ?? [])].map((o) => ('dataset_id' in o ? o.dataset_id : '')))
  const view = place.view === 'map' || place.view === 'draft' || place.view === 'history' ? place.view : 'find'
  const ready = sets.some((s) => s.version_id)
  const pick = () => setPicking(true)

  const start = (
    <Card className="rise">
      <div className="grid gap-6">
        <div className="grid gap-2">
          <h2 className="text-[20px] font-bold">표를 업무에서 쓰는 말로 바꿔요</h2>
          <p className="max-w-[60ch] text-[15px] leading-relaxed text-body">데이터셋을 고르면 그 안에서 고객, 주문 같은 대상과 서로의 관계를 찾아 초안을 만들어요. 무엇을 쓸지는 직접 정해요.</p>
        </div>
        <figure className="grid gap-2 rounded-2xl bg-grey-50 p-4">
          <figcaption className="text-[13px] font-semibold text-sub">이런 모양이 돼요 (예시)</figcaption>
          <div className="flex flex-wrap items-center gap-2 text-[15px] font-semibold">
            <span className="rounded-xl border border-grey-200 bg-white px-4 py-2.5">주문</span>
            <span className="inline-flex items-center gap-1 text-[13px] font-medium text-sub">주문한 고객<Icon name="arrow" className="size-4" /></span>
            <span className="rounded-xl border border-grey-200 bg-white px-4 py-2.5">고객</span>
          </div>
        </figure>
        {!edit ? <p className="text-[15px] leading-relaxed text-sub">아직 만들어진 온톨로지가 없어요. 초안은 편집자, 관리자, 소유자가 만들 수 있어요.</p>
          : ready ? <div><button className={btn()} onClick={pick}>데이터셋 골라 초안 만들기</button></div>
          : <div className="grid justify-items-start gap-3">
              <p className="text-[15px] leading-relaxed text-body">먼저 데이터가 든 데이터셋이 하나 이상 있어야 해요.</p>
              <button className={btn()} onClick={() => navigate('/app/data')}>데이터셋 추가하러 가기</button>
            </div>}
      </div>
    </Card>
  )
  const review = draft && onto && <Review key={draft.id} tenant={tenant} role={role} draft={draft} onto={onto} runs={runs} reload={load} onPick={pick}
    onPublished={() => { toast('게시했어요. 이제 객체를 찾아볼 수 있어요'); go({}); void load() }} />

  return (
    <>
      <PageTitle title="온톨로지" sub={version ? <>{version.version_no}번째 판 · {version.published_at && ago(version.published_at)} 게시 · 객체 {version.object_types}종류, 관계 {version.link_types}개</>
        : '표의 행과 열을 고객, 주문처럼 업무에서 쓰는 말로 정리한 것이에요. 정리해 두면 표를 몰라도 대상 하나와 그에 이어진 것을 찾아볼 수 있어요.'} />
      <ErrorBox error={error} onRetry={() => void load()} />
      {!all && !error && <div role="status" aria-label="불러오는 중이에요"><Skeleton className="h-28" count={3} /></div>}
      {making && <Making run={making} draft={draft ?? null} edit={edit} onAgain={pick} />}
      {all && onto && !version && (draft ? review : !(making && active(making)) && start)}
      {all && onto && version && (
        <Tabs label="온톨로지 보기" tabs={VIEWS} value={view} onChange={(v) => go(v === 'find' ? {} : { view: v })}>
          {view === 'find' && <Explore key={version.id} tenant={tenant} onto={onto} place={place} edit={edit} reload={() => load(true)} />}
          {view === 'map' && <ObjectMap definition={onto.definition!} />}
          {view === 'history' && <History key={version.id} tenant={tenant} now={onto.definition!} edit={edit} hasDraft={!!draft} reload={load} />}
          {view === 'draft' && (review || (
            <Empty icon="layers" title="열려 있는 초안이 없어요" body={edit ? '초안에서 이름을 고치거나 객체를 더하고 뺄 수 있어요. 게시하기 전까지 지금 쓰는 내용은 바뀌지 않아요.' : '초안은 편집자, 관리자, 소유자가 만들 수 있어요.'}
              action={edit && <>
                <button className={btn()} disabled={busy} onClick={() => void newDraft()}>지금 내용으로 초안 열기</button>
                <button className={btn('grey')} disabled={!!making && active(making)} onClick={pick}>데이터셋 더 넣기</button></>} />
          ))}
        </Tabs>
      )}
      {onto && <PickDatasets tenant={tenant} open={picking} sets={sets} known={known} limits={onto.limits!} onClose={() => setPicking(false)} onStarted={async () => { await load(); setPicking(false) }} />}
      <Toaster />
    </>
  )
}

/** The newest run that builds a draft: its progress, why it failed, or what it left out. */
function Making({ run, draft, edit, onAgain }: { run: Run; draft: Draft | null; edit: boolean; onAgain: () => void }) {
  if (active(run)) {
    return (
      <div role="status" className="flex items-start gap-3 rounded-[var(--radius-card)] border border-primary/20 bg-primary-weak p-5">
        <span aria-hidden="true" className="hub-dot mt-1.5 shrink-0" />
        <div className="grid gap-1">
          <p className="text-[16px] font-semibold">{run.state === 'QUEUED' ? '차례를 기다리고 있어요' : run.state === 'RETRYING' ? '문제가 생겨 잠시 뒤 다시 시도해요' : '데이터를 읽고 초안을 만들고 있어요'}</p>
          <p className="text-[14px] leading-relaxed text-body">{ago(run.created_at)} 시작했어요. 다른 화면으로 가도 계속 진행돼요.</p>
        </div>
      </div>
    )
  }
  if (run.state === 'CANCELLED' || run.state === 'FAILED') {
    return (
      <div role="alert" className="grid justify-items-start gap-3 rounded-[var(--radius-card)] border border-err/20 bg-err-weak p-5">
        <div className="grid gap-1">
          <p className="text-[16px] font-semibold text-err">초안을 만들지 못했어요</p>
          <p className="text-[14px] leading-relaxed text-body">{run.error_message ?? '작업이 중간에 멈췄어요.'}</p>
          <p className="text-[14px] leading-relaxed text-body">데이터와 이미 정한 내용은 그대로예요. 다시 만들거나, 데이터셋을 줄여서 해 보세요.</p>
        </div>
        {edit && <button className={btn('grey', 'sm')} onClick={onAgain}>다시 만들기</button>}
      </div>
    )
  }
  const r = run.result
  if (!r || !draft || r.draft_id !== draft.id) return null  // about a draft that is gone
  const notes = [
    ...(r.proposed === 0 ? ['새로 제안할 것을 찾지 못했어요.'] : []),
    ...(r.skipped ?? []).map((s) => `'${s.name}' 데이터셋은 뺐어요. ${s.error_message ?? '데이터를 읽지 못했어요.'}`),
    ...(r.ai?.error_code ? ['AI가 끝까지 돕지 못했어요. 그 부분은 열 이름을 그대로 썼으니 직접 고쳐 주세요.'] : []),
    ...(r.ai?.not_sent.length ? [`너무 커서 AI에 보내지 않은 데이터셋: ${r.ai.not_sent.join(', ')}`] : []),
  ]
  if (!notes.length) return null
  return (
    <div role="note" className="rounded-[var(--radius-card)] border border-warn/20 bg-warn-weak p-4 text-[14px] leading-relaxed text-body">
      <p className="font-semibold text-warn">초안을 만들면서 알게 된 점</p>
      <ul className="mt-1 grid gap-1">{notes.map((n) => <li key={n}>{n}</li>)}</ul>
    </div>
  )
}
