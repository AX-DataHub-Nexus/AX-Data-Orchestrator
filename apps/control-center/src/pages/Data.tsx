import { useCallback, useEffect, useState } from 'react'
import { api, type Connection, type DatasetSummary, type Preset, type Role } from '../lib/api'
import { Icon } from '../lib/icons'
import { ago, JOB, unusable } from '../lib/labels'
import { navigate } from '../lib/nav'
import { Tabs } from '../lib/tabs'
import { btn, Card, Chip, Empty, ErrorBox, PageTitle, Skeleton } from '../lib/ui'
import { Detail } from '../components/data/DatasetDetail'
import { Browser } from '../components/data/CatalogBrowser'
import { NewHttpDataset } from '../components/data/NewHttpDataset'

// Need → research → dataset → result and suggestions (docs/architecture/12). Writes need an editor; viewers read.
export function Data({ tenant, role }: { tenant: string; role: Role }) {
  const edit = role !== 'viewer'
  const [conns, setConns] = useState<Connection[] | null>(null)
  const [presets, setPresets] = useState<Preset[]>([])
  const [tab, setTab] = useState<'browse' | 'sets'>(() => ['connection', 'dataset'].some((k) => new URLSearchParams(window.location.search).has(k)) ? 'sets' : 'browse')
  const [sets, setSets] = useState<DatasetSummary[] | null>(null)
  const [open, setOpen] = useState<string | null>(() => new URLSearchParams(window.location.search).get('dataset'))  // ?dataset=: opened by the overview demo
  const [error, setError] = useState<unknown>(null)
  const load = useCallback((poll?: unknown) => {
    const o = { tenant, poll: poll === true }  // only the interval below passes true
    Promise.all([api<Connection[]>('/connections', o), api<DatasetSummary[]>('/datasets', o)])
      .then(([c, d]) => { setConns(c); setSets(d) }, setError)
  }, [tenant])
  useEffect(load, [load])
  useEffect(() => { api<Preset[]>('/connection-presets').then(setPresets, setError) }, [])
  const busy = sets?.some((s) => s.job_state && !['COMPLETED', 'FAILED', 'CANCELLED'].includes(s.job_state))
  useEffect(() => {
    if (!busy) return
    const t = setInterval(() => { if (!document.hidden) load(true) }, 3000)  // a background tab does not poll
    return () => clearInterval(t)
  }, [busy, load])

  const httpConns = (conns ?? []).filter((c) => !unusable(c) && ['http', 'sample'].includes(presets.find((p) => p.key === c.preset)?.kind ?? ''))
  const TABS = [['browse', '연결된 데이터'], ['sets', `가져온 데이터${sets?.length ? ` ${sets.length}` : ''}`]] as const
  return (
    <>
      <PageTitle title="데이터셋" sub="연결한 곳의 표, 컬렉션, 파일을 여기서 열어 봐요." />
      <ErrorBox error={error} onRetry={conns ? undefined : load} />
      <Tabs label="데이터셋 보기" tabs={TABS} value={tab} onChange={(t) => { setTab(t); if (t === 'sets') load() }}>
      {tab === 'browse' && (conns
        ? <Browser tenant={tenant} edit={edit} conns={conns.filter((c) => c.preset !== 'webhook_out')} presets={presets} />
        : !error && <div className="grid gap-5 lg:grid-cols-[300px_minmax(0,1fr)]"><Skeleton className="h-64" /><Skeleton className="h-96" /></div>)}
      {tab === 'sets' && edit && httpConns.length > 0 && <NewHttpDataset tenant={tenant} conns={httpConns} onCreated={load} />}
      {tab === 'sets' && (
      <Card title="가져온 데이터" className="rise">
        {!sets && !error && <Skeleton className="h-16" count={3} />}
        {sets && sets.length === 0 && <Empty icon="table" title="아직 가져온 데이터가 없어요" body="에이전트에게 필요한 데이터를 말하면 데이터셋을 제안해요. 승인하면 여기에 쌓여요."
          action={<button className={btn('grey')} onClick={() => navigate('/app/assistant')}>에이전트에게 묻기</button>} />}
        {sets && sets.length > 0 && (
          <ul className="grid gap-2">
            {sets.map((s) => {
              const [label, tone] = JOB[s.job_state ?? ''] ?? ['—', 'grey']
              return (
                <li key={s.id}>
                  <button className="flex w-full items-center gap-3 rounded-2xl border border-grey-100 px-4 py-3 text-left hover:bg-grey-50" aria-expanded={open === s.id}
                    onClick={() => setOpen(open === s.id ? null : s.id)}>
                    <span className="flex-1">
                      <span className="block text-[16px] font-semibold">{s.name}</span>
                      <span className="block text-[13px] text-sub">{s.source.pipeline_id ? '데이터 가공 결과' : s.source.sql ? 'SQL 조회' : `GET ${s.source.path}`} · {s.row_count != null ? `${s.row_count.toLocaleString()}행` : '데이터 없음'}{s.version_at ? ` · ${ago(s.version_at)}` : ''}</span>
                    </span>
                    {s.warnings > 0 && <Chip tone="warn">확인 {s.warnings}</Chip>}
                    <Chip tone={tone}>{label}</Chip>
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
