import { useCallback, useEffect, useState } from 'react'
import { api, type ApiToken, type AuditPage, type Connection, type DatasetSummary, type Invitation, type Member } from '../lib/api'
import { Icon } from '../lib/icons'
import { ACTION_KO, ago, STATE } from '../lib/labels'
import { appUrl, navigate } from '../lib/nav'
import { btn, Card, Chip, Empty, ErrorBox, PageTitle, Skeleton } from '../lib/ui'

type Data = { members: Member[]; conns: Connection[]; sets: DatasetSummary[]; invites: Invitation[] | null; audit: AuditPage | null; pipes: number; tokens: number | null }

// "1분 데모": the built-in sample data (api udcp/sample.py), so it works without a key or any outside service
const DEMO = { preset: 'sample', name: '예시 데이터 (데모)', dataset: '가상 주문 (데모)', path: '/orders', records_path: 'data' }

export function Overview({ tenant, name, manager, canEdit, onTour }: { tenant: string; name: string; manager: boolean; canEdit: boolean; onTour: () => void }) {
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
      api<{ items: unknown[] }>('/pipelines', { tenant }).then((r) => r.items.length, () => 0),
      // API tokens are listed for owners and admins only; for others the step links to the API page without a tick
      manager ? api<ApiToken[]>('/api-tokens', { tenant }).then((t) => t.filter((x) => !x.revoked_at && new Date(x.expires_at) > new Date()).length, () => null) : null,
    ]).then(([members, conns, sets, invites, audit, pipes, tokens]) => setData({ members, conns, sets, invites, audit, pipes, tokens }), setError)
  }, [tenant, manager])
  useEffect(load, [load])
  const demo = async () => {
    setDemoBusy(true); setError(null)
    try {
      // a try that stopped halfway left its connection: go on from there
      const c = (await api<Connection[]>('/connections', { tenant })).find((x) => x.preset === DEMO.preset)
        ?? await api<Connection>('/connections', { tenant, method: 'POST', body: JSON.stringify({ preset: DEMO.preset, name: DEMO.name, auth_type: 'none', config: {} }) })
      if (c.state !== 'CONNECTED') await api(`/connections/${c.id}/test`, { tenant, method: 'POST' })
      const d = await api<{ id: string }>('/datasets', { tenant, method: 'POST', body: JSON.stringify({ connection_id: c.id, name: DEMO.dataset, path: DEMO.path, records_path: DEMO.records_path }) })
      navigate(`/app/data?dataset=${d.id}`)
    } catch (err) { load(); setError(err); setDemoBusy(false) }
  }

  const connected = data?.conns.filter((c) => c.state === 'CONNECTED').length ?? 0
  const failing = data?.conns.filter((c) => STATE[c.state][1] === 'err').length ?? 0
  const stats: [string, string, string, string?][] = [
    ['연결', data ? `${data.conns.length}개` : '—', '/app/sources', data && data.conns.length ? `정상 ${connected}개` : undefined],
    ['멤버', data ? `${data.members.length}명` : '—', '/app/members'],
    manager ? ['대기 중인 초대', data?.invites ? `${data.invites.length}건` : '—', '/app/members'] : ['데이터셋', data ? `${data.sets.length}개` : '—', '/app/data'],
  ]
  // the product path: connect -> dataset -> process -> publish as API. Inviting is optional, so a solo user can finish.
  // A viewer can do none of it, and only owners and admins make API tokens.
  const steps = !canEdit ? [] : [
    { label: '워크스페이스 만들기', done: true },
    { label: '데이터 연결하기', done: connected > 0, to: '/app/sources' },
    { label: '데이터셋 만들기', done: (data?.sets.length ?? 0) > 0, to: '/app/data' },
    { label: '데이터 가공하기 (파이프라인 1개 저장)', done: (data?.pipes ?? 0) > 0, to: '/app/pipelines' },
    ...(manager ? [{ label: 'API로 공개하기 (API 토큰 만들기)', done: (data?.tokens ?? 0) > 0, to: '/app/api-docs' }] : []),
  ]
  const allDone = !!data && steps.every((s) => s.done)
  const go = (to: string) => (e: React.MouseEvent) => { e.preventDefault(); navigate(to) }

  return (
    <>
      <PageTitle title={name} sub={canEdit ? '지금 상태와 남은 설정이에요.' : '지금 상태예요. 데이터셋을 열어 보거나 에이전트에게 물어볼 수 있어요.'} action={<button className={btn('grey', 'sm')} onClick={onTour}><Icon name="grid" />Nexus 둘러보기</button>} />
      <ErrorBox error={error} onRetry={data ? undefined : load} />
      <div className="grid grid-cols-3 gap-2 sm:gap-3">
        {stats.map(([label, value, to, note]) => (
          <a key={label} href={to} onClick={go(to)} className="group rounded-[var(--radius-card)] border border-grey-200 bg-white px-3 py-3 sm:px-5 sm:py-4 transition-colors hover:border-grey-300 active:bg-grey-50">
            <p className="flex items-center justify-between text-[13px] font-medium text-sub">{label}<Icon name="chevron" className="size-4 text-grey-400 transition-transform group-hover:translate-x-0.5" /></p>
            {data || error ? <p className="mt-1.5 text-[22px] sm:text-[26px] font-bold leading-tight tracking-tight tabular-nums">{value}</p> : <span aria-hidden="true" className="mt-2 block h-8 w-20 animate-pulse rounded-lg bg-grey-100" />}
            {label === '연결' && (note || failing > 0) && <p className="mt-1 flex flex-wrap items-center gap-2 text-[13px] text-sub">{note}{failing > 0 && <Chip tone="err">실패 {failing}개</Chip>}</p>}
          </a>
        ))}
      </div>

      {canEdit && data && !data.sets.length && data.conns.every((c) => c.preset === DEMO.preset) && (
        <Card title="1분 데모">
          <div className="flex flex-wrap items-center gap-3">
            <p className="min-w-0 flex-[1_1_16rem] text-[15px] text-body">가상 주문 200건을 연결하고 데이터셋으로 만드는 과정을 바로 해 볼 수 있어요. 키가 필요 없고, 나중에 언제든 지울 수 있어요.</p>
            <button className={btn()} disabled={demoBusy} onClick={() => void demo()}>{demoBusy ? '만드는 중…' : '데모 데이터 만들기'}</button>
          </div>
        </Card>
      )}

      {!canEdit ? null : allDone ? <p className="flex items-center gap-2 rounded-[var(--radius-card)] border border-grey-200 bg-white px-5 py-4 text-[15px] text-body"><Icon name="check" className="size-5 text-primary" />시작하기를 모두 마쳤어요. 연결부터 {manager ? 'API 공개' : '가공'}까지 준비됐어요.</p> : <Card title="시작하기">
        <ol className="-mx-2 divide-y divide-grey-100">
          {steps.map((s, i) => {
            const row = (
              <>
                <span className={`grid size-6 shrink-0 place-items-center rounded-full text-[12px] font-semibold tabular-nums ${s.done ? 'bg-primary text-white' : 'border border-grey-300 text-sub'}`}>
                  {s.done ? <Icon name="check" className="size-3.5" /> : i + 1}
                </span>
                <span className={`flex-1 text-[15px] ${s.done ? 'text-sub line-through decoration-grey-300' : 'font-semibold text-ink'}`}>{s.done && <span className="sr-only">완료: </span>}{s.label}</span>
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
        {manager && (data?.members.length ?? 0) < 2 && (
          <p className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-grey-100 pt-3 text-[14px] text-sub">선택: 함께 쓸 팀원이 있다면 초대해요.
            <a href={appUrl('/app/members')} onClick={go('/app/members')} className="font-semibold text-primary-text hover:underline">팀원 초대하기</a></p>
        )}
      </Card>}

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
