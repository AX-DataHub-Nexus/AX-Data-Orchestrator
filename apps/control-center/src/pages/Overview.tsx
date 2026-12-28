import { useCallback, useEffect, useState } from 'react'
import { api, type AuditPage, type Connection, type DatasetSummary, type Invitation, type Member } from '../lib/api'
import { Icon } from '../lib/icons'
import { ACTION_KO, ago } from '../lib/labels'
import { appUrl, navigate } from '../lib/nav'
import { btn, Card, Empty, ErrorBox, PageTitle, Skeleton } from '../lib/ui'

type Data = { members: Member[]; conns: Connection[]; sets: DatasetSummary[]; invites: Invitation[] | null; audit: AuditPage | null }

// "1분 데모": a key-free World Bank connection (sources.py world_bank, auth none) and one sample dataset, via the same calls
// as AddDialog and NewHttpDataset. Path and records_path copy the preset's first sample.
const DEMO = { preset: 'world_bank', name: '세계은행 지표 (데모)', dataset: '한·미·일 GDP (데모)',
  path: '/country/KR;US;JP/indicator/NY.GDP.MKTP.CD?format=json&date=2000:2025&per_page=1000', records_path: '1' }

export function Overview({ tenant, name, manager, canEdit }: { tenant: string; name: string; manager: boolean; canEdit: boolean }) {
  const [data, setData] = useState<Data | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [demoBusy, setDemoBusy] = useState(false)
  const load = useCallback(() => {
    setError(null)
    Promise.all([
      api<Member[]>('/members', { tenant }),
      api<Connection[]>('/connections', { tenant }),
      api<DatasetSummary[]>('/datasets', { tenant }),
      manager ? api<Invitation[]>('/invitations', { tenant }) : null,
      manager ? api<AuditPage>('/audit-events?limit=6&verify=false', { tenant }) : null,
    ]).then(([members, conns, sets, invites, audit]) => setData({ members, conns, sets, invites, audit }), setError)
  }, [tenant, manager])
  useEffect(load, [load])
  const demo = async () => {
    setDemoBusy(true); setError(null)
    try {
      const c = await api<Connection>('/connections', { tenant, method: 'POST', body: JSON.stringify({ preset: DEMO.preset, name: DEMO.name, auth_type: 'none', config: {} }) })
      await api(`/connections/${c.id}/test`, { tenant, method: 'POST' })
      const d = await api<{ id: string }>('/datasets', { tenant, method: 'POST', body: JSON.stringify({ connection_id: c.id, name: DEMO.dataset, path: DEMO.path, records_path: DEMO.records_path }) })
      navigate(`/app/data?dataset=${d.id}`)
    } catch (err) { setError(err); setDemoBusy(false); load() }
  }

  const connected = data?.conns.filter((c) => c.state === 'CONNECTED').length
  const stats = [
    ['연결된 서비스', data ? `${connected}/${data.conns.length}` : '—', '/app/sources'],
    ['멤버', data ? `${data.members.length}명` : '—', '/app/members'],
    ['대기 중인 초대', data?.invites ? `${data.invites.length}건` : '—', '/app/members'],
  ] as const
  const steps = [
    { label: '워크스페이스 만들기', done: true },
    { label: '데이터 연결하기', done: (connected ?? 0) > 0, to: '/app/sources' },
    { label: '팀원 초대하기', done: (data?.members.length ?? 0) > 1, to: '/app/members' },
    { label: '데이터셋 만들기', done: (data?.sets.length ?? 0) > 0, to: '/app/data' },
  ]
  const go = (to: string) => (e: React.MouseEvent) => { e.preventDefault(); navigate(to) }

  return (
    <>
      <PageTitle title={name} sub="지금 상태와 남은 설정이에요." />
      <ErrorBox error={error} onRetry={data ? undefined : load} />
      <div className="grid gap-3 sm:grid-cols-3">
        {stats.map(([label, value, to]) => (
          <a key={label} href={to} onClick={go(to)} className="group rounded-[var(--radius-card)] border border-grey-200 bg-white px-5 py-4 transition-colors hover:border-grey-300 active:bg-grey-50">
            <p className="flex items-center justify-between text-[13px] font-medium text-sub">{label}<Icon name="chevron" className="size-4 text-grey-400 transition-transform group-hover:translate-x-0.5" /></p>
            {data ? <p className="mt-1.5 text-[26px] font-bold leading-tight tracking-tight tabular-nums">{value}</p> : <span aria-hidden="true" className="mt-2 block h-8 w-20 animate-pulse rounded-lg bg-grey-100" />}
          </a>
        ))}
      </div>

      {canEdit && data && data.conns.length === 0 && (
        <Card title="1분 데모">
          <div className="flex flex-wrap items-center gap-3">
            <p className="min-w-0 flex-1 text-[15px] text-body">키 없이 쓰는 세계은행 공개 API를 연결하고, 한·미·일 GDP 데이터셋을 바로 만들어 볼 수 있어요. 나중에 언제든 지울 수 있어요.</p>
            <button className={btn()} disabled={demoBusy} onClick={() => void demo()}>{demoBusy ? '만드는 중…' : '데모 데이터 만들기'}</button>
          </div>
        </Card>
      )}

      <Card title="시작하기">
        <ol className="-mx-2 divide-y divide-grey-100">
          {steps.map((s, i) => {
            const row = (
              <>
                <span className={`grid size-6 shrink-0 place-items-center rounded-full text-[12px] font-semibold tabular-nums ${s.done ? 'bg-primary text-white' : 'border border-grey-300 text-sub'}`}>
                  {s.done ? <Icon name="check" className="size-3.5" /> : i + 1}
                </span>
                <span className={`flex-1 text-[15px] ${s.done ? 'text-sub line-through decoration-grey-300' : 'font-semibold text-ink'}`}>{s.label}</span>
                {!s.done && s.to && <Icon name="chevron" className="size-5 text-grey-400" />}
              </>
            )
            return (
              <li key={s.label}>
                {s.to && !s.done
                  ? <a href={s.to} onClick={go(s.to)} className="flex min-h-12 items-center gap-3.5 rounded-lg px-2 py-3 transition-colors hover:bg-grey-50">{row}</a>
                  : <div className="flex min-h-12 items-center gap-3.5 px-2 py-3">{row}</div>}
              </li>
            )
          })}
        </ol>
      </Card>

      {manager && (
        <Card title="최근 활동" action={
          <a href={appUrl('/app/audit')} onClick={go('/app/audit')} className="inline-flex h-9 items-center rounded-lg px-2 text-[14px] font-semibold text-primary-text hover:bg-primary-weak">전체 보기</a>}>
          {!data ? <Skeleton className="h-10" count={3} /> : !data.audit?.events.length ? <Empty icon="log" title="아직 기록이 없어요" body="연결이나 초대를 하면 여기에 남아요." /> : (
            <ul className="divide-y divide-grey-100">
              {data.audit.events.map((e) => (
                <li key={e.seq} className="flex items-center justify-between gap-4 py-2.5 text-[14px]">
                  <span className="font-medium">{ACTION_KO[e.action] ?? e.action}</span>
                  <time className="shrink-0 text-[13px] text-sub">{ago(e.occurred_at)}</time>
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
    </>
  )
}
