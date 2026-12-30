import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type Connection, type DatasetSummary, type Preset, type Role } from '../lib/api'
import { Icon } from '../lib/icons'
import { ago, JOB, unusable } from '../lib/labels'
import { navigate } from '../lib/nav'
import { Tabs } from '../lib/tabs'
import { btn, Card, Chip, Empty, ErrorBox, inputMd, PageTitle, Skeleton } from '../lib/ui'
import { Dialog } from '../lib/dialog'
import { UploadCard } from '../components/assistant/UploadCard'
import { Detail } from '../components/data/DatasetDetail'
import { Browser } from '../components/data/CatalogBrowser'
import { NewHttpDataset } from '../components/data/NewHttpDataset'

// How fresh the last good version is. Quiet when it is on time; a chip only when it is late.
// shortcut: judged from version_at and the schedule only (the API has no auto-pause flag yet); add one when it does.
function freshness(s: DatasetSummary, now: number): string | null {
  if (!s.version_at || s.source.upload) return null  // a file has no source to be late against
  const hours = (now - new Date(s.version_at).getTime()) / 3_600_000
  const late = s.sync_every_hours ? hours > s.sync_every_hours * 2 + 1 : hours > 24 * 7
  if (!late) return null
  const days = Math.floor(hours / 24)
  return `${days >= 1 ? `${days}일` : `${Math.floor(hours)}시간`} 전 데이터${s.sync_every_hours ? ' · 새로고침 늦어짐' : ''}`
}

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
  const shown = sets?.filter((s) => s.name.toLowerCase().includes(text))
  const TABS = [['browse', '원본 둘러보기'], ['sets', `내 데이터셋${sets?.length ? ` ${sets.length}` : ''}`]] as const
  return (
    <>
      <PageTitle title="데이터셋" sub="연결한 곳의 표, 컬렉션, 파일을 여기서 열어 봐요."
        action={edit && <button className={btn('grey')} onClick={() => setUploading(true)}><Icon name="plus" className="size-5" />파일 올리기</button>} />
      <ErrorBox error={error} onRetry={conns ? undefined : load} />
      <p role="status" className="sr-only">{news}</p>
      <Tabs label="데이터셋 보기" tabs={TABS} value={tab} onChange={(t) => { chose.current = true; setTab(t); if (t === 'sets') load() }}>
      {tab === 'browse' && (ready
        ? <Browser tenant={tenant} edit={edit} conns={conns.filter((c) => c.preset !== 'webhook_out')} presets={presets} initial={want} />
        : !error && <div className="grid gap-5 lg:grid-cols-[300px_minmax(0,1fr)]"><Skeleton className="h-64" /><Skeleton className="h-96" /></div>)}
      {tab === 'sets' && edit && httpConns.length > 0 && <NewHttpDataset tenant={tenant} conns={httpConns} presets={presets} onCreated={(id) => { setQ(''); setOpen(id); fresh.current = id; load() }} />}
      {tab === 'sets' && (
      <Card title="내 데이터셋" className="rise">
        {!sets && !error && <Skeleton className="h-16" count={3} />}
        {sets && sets.length === 0 && <Empty icon="table" title="아직 가져온 데이터가 없어요" body="에이전트에게 필요한 데이터를 말하면 데이터셋을 제안해요. 승인하면 여기에 쌓여요."
          action={<button className={btn('grey')} onClick={() => navigate('/app/assistant')}>에이전트에게 묻기</button>} />}
        {sets && sets.length > 8 && (
          <input className={`${inputMd} mb-3`} type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="이름으로 찾기" aria-label="데이터셋 찾기" />
        )}
        {shown?.length === 0 && q && <Empty icon="search" title={`'${q}'와 맞는 데이터셋이 없어요`} body="다른 이름이나 일부 글자로 찾아보세요." />}
        {shown && shown.length > 0 && (
          <ul className="grid grid-cols-[minmax(0,1fr)] gap-2">
            {shown.map((s) => {
              const [label, tone] = JOB[s.job_state ?? ''] ?? ['—', 'grey']
              const origin = s.source.pipeline_id ? '데이터 가공 결과' : s.source.upload ? '올린 파일' : s.source.sql ? 'SQL 조회' : 'API에서 가져옴'
              const stale = freshness(s, now)
              return (
                <li key={s.id} ref={(el) => { if (el && fresh.current === s.id) { fresh.current = null; el.scrollIntoView({ block: 'nearest' }) } }}>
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
      <Dialog open={uploading} onClose={() => setUploading(false)} title="파일 올리기">
        <UploadCard tenant={tenant} edit={edit} onDone={(id) => { chose.current = true; setUploading(false); setQ(''); setTab('sets'); setOpen(id); load() }} />
      </Dialog>
    </>
  )
}
