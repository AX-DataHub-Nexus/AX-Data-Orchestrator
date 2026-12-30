import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type Connection, type DatasetSummary, type Preset, type Role } from '../lib/api'
import { Icon } from '../lib/icons'
import { ago, freshness, JOB, unusable } from '../lib/labels'
import { navigate } from '../lib/nav'
import { Tabs } from '../lib/tabs'
import { btn, Chip, Empty, ErrorBox, inputMd, PageTitle, Skeleton } from '../lib/ui'
import { Dialog } from '../lib/dialog'
import { UploadCard } from '../components/assistant/UploadCard'
import { Detail } from '../components/data/DatasetDetail'
import { Browser } from '../components/data/CatalogBrowser'
import type { Pipeline } from '../components/pipelines/model'
import { buildFlow } from '../lib/flow'
import { NewHttpDataset } from '../components/data/NewHttpDataset'

// name | status | rows | fetched | schedule | chevron; two columns on phones
const COLS = 'grid-cols-[minmax(0,1fr)_20px] gap-x-4 px-4 lg:grid-cols-[minmax(0,1fr)_9rem_9rem_12rem_7rem_20px]'

const param = (k: string) => new URLSearchParams(window.location.search).get(k)

// Need → research → dataset → result and suggestions (docs/architecture/12). Writes need an editor; viewers read.
export function Data({ tenant, role }: { tenant: string; role: Role }) {
  const edit = role !== 'viewer'
  const [conns, setConns] = useState<Connection[] | null>(null)
  const [presets, setPresets] = useState<Preset[]>([])
  const [want] = useState(() => param('connection'))  // ?connection=: a connection to take data from or look into
  const [picked, setTab] = useState<'browse' | 'sets' | null>(() => param('dataset') ? 'sets' : null)
  const [sets, setSets] = useState<DatasetSummary[] | null>(null)
  const [open, setOpen] = useState<string | null>(() => param('dataset'))  // ?dataset=: opened by the overview demo
  const [error, setError] = useState<unknown>(null)
  const [uploading, setUploading] = useState(false)
  const [fetching, setFetching] = useState<boolean | null>(null)  // the 'from an API' dialog; null until the person opens or closes it
  const [pipes, setPipes] = useState<Pipeline[] | null>(null)  // only for 'where it is used'; null: not read
  const [q, setQ] = useState('')
  const chose = useRef(!!(want || picked))  // a tab the user (or a link) picked is kept; otherwise datasets open first once there are any
  const fresh = useRef<string | null>(null)  // just made above the list: brought into view once its row is there
  const [now, setNow] = useState(() => Date.now())
  const [news, setNews] = useState('')  // finished or failed imports, read out by screen readers
  const prev = useRef<Record<string, string | null>>({})
  const take = useCallback((sets: DatasetSummary[]) => {
    setSets(sets)
    setNow(Date.now())
    if (!chose.current && sets.length > 0) { chose.current = true; setTab('sets') }
    const msg = sets.filter((s) => prev.current[s.id] !== undefined && prev.current[s.id] !== s.job_state && (s.job_state === 'COMPLETED' || s.job_state === 'FAILED'))
      .map((s) => `${s.name} 가져오기 ${s.job_state === 'COMPLETED' ? '완료' : '실패'}`).join(', ')
    if (msg) setNews(msg)
    prev.current = Object.fromEntries(sets.map((s) => [s.id, s.job_state]))
  }, [])
  const load = useCallback((poll?: unknown) => {
    const o = { tenant, poll: poll === true }  // only the interval below passes true
    // ADR-0016 §7: a poll only reads /datasets (connections do not change while a job runs)
    if (o.poll) { api<DatasetSummary[]>('/datasets', o).then(take, setError); return }
    Promise.all([api<Connection[]>('/connections', o), api<DatasetSummary[]>('/datasets', o)])
      .then(([c, d]) => { setConns(c); take(d) }, setError)
  }, [tenant, take])
  useEffect(load, [load])
  useEffect(() => { api<{ items: Pipeline[] }>('/pipelines', { tenant }).then((r) => setPipes(r.items), () => setPipes(null)) }, [tenant])
  useEffect(() => { api<Preset[]>('/connection-presets').then(setPresets, setError) }, [])
  const busy = sets?.some((s) => s.job_state && !['COMPLETED', 'FAILED', 'CANCELLED'].includes(s.job_state))
  useEffect(() => {
    if (!busy) return
    const t = setInterval(() => { if (!document.hidden) load(true) }, 5000)  // a background tab does not poll
    return () => clearInterval(t)
  }, [busy, load])

  const by = (c: Connection) => presets.find((p) => p.key === c.preset)?.dataset
  const httpConns = (conns ?? []).filter((c) => !unusable(c) && by(c) === 'path')
  // a wanted API connection opens the form that reads it; every other kind opens in the browser
  const tab = picked ?? (edit && httpConns.some((c) => c.id === want) ? 'sets' : 'browse')
  const ready = conns && (!want || presets.length > 0 || error)  // until the kind is known, neither view is right yet
  const text = q.trim().toLowerCase()
  const flow = buildFlow({ conns, sets, pipes }, now)
  const shown = sets?.filter((s) => s.name.toLowerCase().includes(text))
  const TABS = [['browse', '원본 둘러보기'], ['sets', `내 데이터셋${sets?.length ? ` ${sets.length}` : ''}`]] as const
  return (
    <>
      <PageTitle title="데이터셋" sub="연결한 곳의 표, 컬렉션, 파일을 여기서 열어 봐요."
        action={edit && <>
          {httpConns.length > 0 && <button className={btn('grey')} onClick={() => setFetching(true)}><Icon name="download" />API에서 가져오기</button>}
          <button className={btn('grey')} onClick={() => setUploading(true)}><Icon name="plus" />파일 올리기</button></>} />
      <ErrorBox error={error} onRetry={conns ? undefined : load} />
      <p role="status" className="sr-only">{news}</p>
      <Tabs label="데이터셋 보기" tabs={TABS} value={tab} onChange={(t) => { chose.current = true; setTab(t); if (t === 'sets') load() }}>
      {tab === 'browse' && (ready
        ? <Browser tenant={tenant} edit={edit} conns={conns.filter((c) => c.preset !== 'webhook_out')} presets={presets} initial={want} />
        : !error && <div className="grid gap-5 lg:grid-cols-[300px_minmax(0,1fr)]"><Skeleton className="h-64" /><Skeleton className="h-96" /></div>)}
      {tab === 'sets' && (
      <section aria-label="내 데이터셋" className="grid grid-cols-[minmax(0,1fr)] gap-3">
        {!sets && !error && <Skeleton className="h-14" count={5} />}
        {sets && sets.length === 0 && <Empty icon="table" title="아직 가져온 데이터가 없어요" body="에이전트에게 필요한 데이터를 말하면 데이터셋을 제안해요. 승인하면 여기에 쌓여요."
          action={<button className={btn('grey')} onClick={() => navigate('/app/assistant')}>에이전트에게 묻기</button>} />}
        {sets && sets.length > 8 && (
          <div className="max-w-[360px]"><input className={inputMd} type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="이름으로 찾기" aria-label="데이터셋 찾기" /></div>
        )}
        {shown?.length === 0 && q && <Empty icon="search" title={`'${q}'와 맞는 데이터셋이 없어요`} body="다른 이름이나 일부 글자로 찾아보세요." />}
        {shown && shown.length > 0 && (
          <div className="overflow-hidden rounded-[var(--radius-card)] border border-grey-200 bg-white">
          <div aria-hidden="true" className={`${COLS} hidden h-9 items-center border-b border-grey-200 bg-grey-50 text-[12px] font-semibold text-body lg:grid`}>
            <span>이름</span><span>상태</span><span className="text-right">행 수</span><span>마지막으로 가져옴</span><span>자동 새로고침</span>
          </div>
          <ul className="divide-y divide-grey-100">
            {shown.map((s) => {
              const [label, tone] = JOB[s.job_state ?? ''] ?? ['—', 'grey']
              const origin = s.source.pipeline_id ? '데이터 가공 결과' : s.source.upload ? '올린 파일' : s.source.sql ? 'SQL 조회' : 'API에서 가져옴'
              const stale = s.job_state === 'FAILED' ? null : freshness(s, now)
              const on = open === s.id
              return (
                <li key={s.id} ref={(el) => { if (el && fresh.current === s.id) { fresh.current = null; el.scrollIntoView({ block: 'nearest' }) } }}>
                  <button className={`${COLS} grid w-full items-center gap-y-1.5 py-2.5 text-left transition-colors hover:bg-grey-50 ${on ? 'bg-grey-50' : ''}`} aria-expanded={on}
                    onClick={() => setOpen(on ? null : s.id)}>
                    <span className="min-w-0">
                      <span className="line-clamp-2 text-[15px] font-semibold text-ink" title={s.name}>{s.name}</span>
                      <span className="block truncate text-[13px] text-sub" title={s.source.path ? `GET ${s.source.path}` : undefined}>{origin}</span>
                    </span>
                    <Icon name="chevron" className={`size-5 text-grey-400 transition-transform lg:order-last ${on ? 'rotate-90' : ''}`} />
                    {/* one line under the name on phones, columns from lg */}
                    <span className="col-span-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[13px] tabular-nums text-body lg:contents">
                      <span className="flex flex-wrap gap-1.5">
                        <Chip tone={tone}>{label}</Chip>
                        {s.warnings > 0 && <Chip tone="warn">확인 {s.warnings}</Chip>}
                      </span>
                      <span className="lg:text-right">{s.row_count != null ? `${s.row_count.toLocaleString('ko-KR')}행` : <span className="text-sub">데이터 없음</span>}</span>
                      <span className={stale ? 'font-semibold text-warn' : ''}>{stale ?? (s.version_at ? ago(s.version_at) : <span className="text-sub max-lg:hidden">아직 없음</span>)}</span>
                      <span className={s.sync_every_hours ? '' : 'text-sub max-lg:hidden'}>{s.source.upload ? '파일이라 없음' : s.sync_every_hours === 24 ? '매일' : s.sync_every_hours ? `${s.sync_every_hours}시간마다` : '꺼짐'}</span>
                    </span>
                  </button>
                  {s.job_state === 'FAILED' && s.job_error && <p className="px-4 pb-2.5 text-[13px] text-err">실패 이유: {s.job_error_message ?? '이유를 받지 못했어요. 다시 가져와 보세요.'}</p>}
                  {on && <Detail tenant={tenant} id={s.id} edit={edit} jobState={s.job_state} onRefreshed={load} path={{ nodes: flow, unread: pipes === null, file: s.source.upload?.filename }} />}
                </li>
              )
            })}
          </ul>
          </div>
        )}
      </section>
      )}
      </Tabs>
      {/* a link from an API connection (?connection=) opens it at once: that is what the person came to do */}
      <Dialog open={fetching ?? (edit && httpConns.some((c) => c.id === want))} onClose={() => setFetching(false)} title="API에서 데이터셋 만들기">
        <NewHttpDataset tenant={tenant} conns={httpConns} presets={presets}
          onCreated={(id) => { setFetching(false); chose.current = true; setTab('sets'); setQ(''); setOpen(id); fresh.current = id; load() }} />
      </Dialog>
      <Dialog open={uploading} onClose={() => setUploading(false)} title="파일 올리기">
        <UploadCard tenant={tenant} edit={edit} onDone={(id) => { chose.current = true; setUploading(false); setQ(''); setTab('sets'); setOpen(id); load() }} />
      </Dialog>
    </>
  )
}
