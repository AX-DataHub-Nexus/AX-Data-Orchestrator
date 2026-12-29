import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type Connection, type DatasetSummary, type Preset, type Role } from '../lib/api'
import { Icon } from '../lib/icons'
import { ago, JOB, unusable } from '../lib/labels'
import { navigate } from '../lib/nav'
import { Tabs } from '../lib/tabs'
import { btn, Card, Chip, Empty, ErrorBox, PageTitle, Skeleton } from '../lib/ui'
import { Detail } from '../components/data/DatasetDetail'
import { Browser } from '../components/data/CatalogBrowser'
import { NewHttpDataset } from '../components/data/NewHttpDataset'

// How fresh the last good version is. Quiet when it is on time; a chip only when it is late.
// shortcut: judged from version_at and the schedule only (the API has no auto-pause flag yet); add one when it does.
function freshness(s: DatasetSummary, now: number): string | null {
  if (!s.version_at) return null
  const hours = (now - new Date(s.version_at).getTime()) / 3_600_000
  const late = s.sync_every_hours ? hours > s.sync_every_hours * 2 + 1 : hours > 24 * 7
  if (!late) return null
  const days = Math.floor(hours / 24)
  return `${days >= 1 ? `${days}일` : `${Math.floor(hours)}시간`} 전 데이터${s.sync_every_hours ? ' · 새로고침 늦어짐' : ''}`
}

// Need → research → dataset → result and suggestions (docs/architecture/12). Writes need an editor; viewers read.
export function Data({ tenant, role }: { tenant: string; role: Role }) {
  const edit = role !== 'viewer'
  const [conns, setConns] = useState<Connection[] | null>(null)
  const [presets, setPresets] = useState<Preset[]>([])
  const [tab, setTab] = useState<'browse' | 'sets'>(() => ['connection', 'dataset'].some((k) => new URLSearchParams(window.location.search).has(k)) ? 'sets' : 'browse')
  const [sets, setSets] = useState<DatasetSummary[] | null>(null)
  const [open, setOpen] = useState<string | null>(() => new URLSearchParams(window.location.search).get('dataset'))  // ?dataset=: opened by the overview demo
  const [error, setError] = useState<unknown>(null)
  const chose = useRef(tab === 'sets')  // a tab the user (or a link) picked is kept; otherwise datasets open first once there are any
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
  useEffect(() => { api<Preset[]>('/connection-presets').then(setPresets, setError) }, [])
  const busy = sets?.some((s) => s.job_state && !['COMPLETED', 'FAILED', 'CANCELLED'].includes(s.job_state))
  useEffect(() => {
    if (!busy) return
    const t = setInterval(() => { if (!document.hidden) load(true) }, 5000)  // a background tab does not poll
    return () => clearInterval(t)
  }, [busy, load])

  const httpConns = (conns ?? []).filter((c) => !unusable(c) && ['http', 'sample'].includes(presets.find((p) => p.key === c.preset)?.kind ?? ''))
  const TABS = [['browse', '원본 둘러보기'], ['sets', `내 데이터셋${sets?.length ? ` ${sets.length}` : ''}`]] as const
  return (
    <>
      <PageTitle title="데이터셋" sub="연결한 곳의 표, 컬렉션, 파일을 여기서 열어 봐요." />
      <ErrorBox error={error} onRetry={conns ? undefined : load} />
      <p role="status" className="sr-only">{news}</p>
      <Tabs label="데이터셋 보기" tabs={TABS} value={tab} onChange={(t) => { chose.current = true; setTab(t); if (t === 'sets') load() }}>
      {tab === 'browse' && (conns
        ? <Browser tenant={tenant} edit={edit} conns={conns.filter((c) => c.preset !== 'webhook_out')} presets={presets} />
        : !error && <div className="grid gap-5 lg:grid-cols-[300px_minmax(0,1fr)]"><Skeleton className="h-64" /><Skeleton className="h-96" /></div>)}
      {tab === 'sets' && edit && httpConns.length > 0 && <NewHttpDataset tenant={tenant} conns={httpConns} onCreated={load} />}
      {tab === 'sets' && (
      <Card title="내 데이터셋" className="rise">
        {!sets && !error && <Skeleton className="h-16" count={3} />}
        {sets && sets.length === 0 && <Empty icon="table" title="아직 가져온 데이터가 없어요" body="에이전트에게 필요한 데이터를 말하면 데이터셋을 제안해요. 승인하면 여기에 쌓여요."
          action={<button className={btn('grey')} onClick={() => navigate('/app/assistant')}>에이전트에게 묻기</button>} />}
        {sets && sets.length > 0 && (
          <ul className="grid gap-2">
            {sets.map((s) => {
              const [label, tone] = JOB[s.job_state ?? ''] ?? ['—', 'grey']
              const origin = s.source.pipeline_id ? '데이터 가공 결과' : s.source.sql ? 'SQL 조회' : 'API에서 가져옴'
              const stale = freshness(s, now)
              return (
                <li key={s.id}>
                  <button className="flex w-full items-center gap-3 rounded-2xl border border-grey-100 px-4 py-3 text-left hover:bg-grey-50" aria-expanded={open === s.id}
                    onClick={() => setOpen(open === s.id ? null : s.id)}>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[16px] font-semibold">{s.name}</span>
                      <span className="block truncate text-[13px] text-sub" title={s.source.path ? `GET ${s.source.path}` : undefined}>{origin} · {s.row_count != null ? `${s.row_count.toLocaleString('ko-KR')}행` : '데이터 없음'}{s.version_at ? ` · ${ago(s.version_at)}` : ''}</span>
                    </span>
                    {s.warnings > 0 && <Chip tone="warn">확인 {s.warnings}</Chip>}
                    {stale && s.job_state !== 'FAILED' && <Chip tone="warn">{stale}</Chip>}
                    {s.job_state !== 'COMPLETED' && <Chip tone={tone}>{label}</Chip>}
                    <Icon name="chevron" className={`size-5 text-grey-400 transition-transform ${open === s.id ? 'rotate-90' : ''}`} />
                  </button>
                  {s.job_state === 'FAILED' && s.job_error && <p className="px-4 pt-1 text-[13px] text-err">실패 이유: {s.job_error_message ?? s.job_error}</p>}
                  {open === s.id && <Detail tenant={tenant} id={s.id} edit={edit} jobState={s.job_state} onRefreshed={load} />}
                </li>
              )
            })}
          </ul>
        )}
      </Card>
      )}
      </Tabs>
    </>
  )
}
