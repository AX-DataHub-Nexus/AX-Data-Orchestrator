import { useCallback, useEffect, useState } from 'react'
import { FlowMap } from '../components/FlowMap'
import type { Pipeline } from '../components/pipelines/model'
import { api, type ApiToken, type AuditPage, type Connection, type DatasetSummary, type Member } from '../lib/api'
import { buildAlerts, buildFlow, type Lists } from '../lib/flow'
import { Icon } from '../lib/icons'
import { ACTION_KO, ago } from '../lib/labels'
import { appUrl, navigate } from '../lib/nav'
import { btn, Card, Chip, Empty, ErrorBox, PageTitle, Skeleton } from '../lib/ui'

// null: that list could not be read. The rest of the page still shows, and nothing unread is shown as zero.
type Data = Lists & { members: Member[] | null; audit: AuditPage | null; tokens: number | null; now: number }
const MAX_ALERTS = 5

// "1분 데모": the built-in sample data (api udcp/sample.py), so it works without a key or any outside service
const DEMO = { preset: 'sample', name: '예시 데이터 (데모)', dataset: '가상 주문 (데모)', path: '/orders', records_path: 'data' }

export function Overview({ tenant, name, manager, canEdit, onTour }: { tenant: string; name: string; manager: boolean; canEdit: boolean; onTour: () => void }) {
  const [data, setData] = useState<Data | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [demoBusy, setDemoBusy] = useState(false)
  const load = useCallback(() => {
    setError(null)
    let failed: unknown = null
    const read = <T,>(path: string, main = true) => api<T>(path, { tenant }).catch((e: unknown) => { if (main) failed ??= e; return null })
    void Promise.all([
      read<Connection[]>('/connections'), read<DatasetSummary[]>('/datasets'), read<{ items: Pipeline[] }>('/pipelines'), read<Member[]>('/members', false),
      manager ? read<AuditPage>('/audit-events?limit=8&verify=false', false) : null,
      // API tokens are listed for owners and admins only
      manager ? read<ApiToken[]>('/api-tokens', false) : null,
    ]).then(([conns, sets, pipes, members, audit, tokens]) => {
      const now = Date.now()
      setError(failed)
      setData({ conns, sets, pipes: pipes?.items ?? null, members, audit, now, tokens: tokens && tokens.filter((x) => !x.revoked_at && new Date(x.expires_at).getTime() > now).length })
    })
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

  const connected = data?.conns?.filter((c) => c.state === 'CONNECTED').length ?? 0
  const nodes = data ? buildFlow(data, data.now) : []
  const alerts = data ? buildAlerts(data, data.now) : []
  const failed = data ? [...(data.conns ? [] : [0]), ...(data.sets ? [] : [1, 3]), ...(data.pipes ? [] : [2])] : []
  // the product path: connect -> dataset -> process -> publish as API. Inviting is optional, so a solo user can finish.
  // A viewer can do none of it, and only owners and admins make API tokens.
  const steps = !canEdit ? [] : [
    { label: '워크스페이스 만들기', done: true },
    { label: '데이터 연결하기', done: connected > 0, to: '/app/sources' },
    { label: '데이터셋 만들기', done: (data?.sets?.length ?? 0) > 0, to: '/app/data' },
    { label: '데이터 가공하기 (파이프라인 1개 저장)', done: (data?.pipes?.length ?? 0) > 0, to: '/app/pipelines' },
    ...(manager ? [{ label: 'API로 공개하기 (API 토큰 만들기)', done: (data?.tokens ?? 0) > 0, to: '/app/api-docs' }] : []),
  ]
  const showSteps = !!data && !failed.length && steps.some((s) => !s.done)  // no step is called unfinished while its list is unread
  const go = (to: string) => (e: React.MouseEvent) => { e.preventDefault(); navigate(to) }

  return (
    <>
      <PageTitle title={name} sub="데이터가 어디서 와서 어디까지 갔는지, 지금 손볼 곳이 있는지 보여요."
        action={<button className={btn('grey', 'sm')} onClick={onTour}><Icon name="grid" />Nexus 둘러보기</button>} />
      <ErrorBox error={error} onRetry={load} />
      {!data && <div role="status" aria-label="불러오는 중이에요"><Skeleton className="h-72" /></div>}

      {alerts.length > 0 && (
        <Card title={`확인할 것 ${alerts.length}건`}>
          <ul className="-mt-2 divide-y divide-grey-100">
            {alerts.slice(0, MAX_ALERTS).map((a) => (
              <li key={a.id}>
                <a href={appUrl(a.to)} onClick={go(a.to)} className="-mx-2 flex items-center gap-3 rounded-lg px-2 py-2.5 text-[14px] transition-colors hover:bg-grey-50">
                  <Chip tone={a.tone}>{a.tone === 'err' ? '실패' : '주의'}</Chip>
                  <span className="min-w-0 flex-1"><b className="line-clamp-2 font-semibold text-ink">{a.name}</b><span className="block text-[13px] text-body">{a.text}</span></span>
                  <span className="shrink-0 text-[13px] font-semibold text-primary-text max-sm:sr-only">{a.go}</span>
                  <Icon name="chevron" className="size-4 shrink-0 text-grey-400" />
                </a>
              </li>
            ))}
          </ul>
          {alerts.length > MAX_ALERTS && <p className="border-t border-grey-100 pt-3 text-[13px] text-sub">외 {alerts.length - MAX_ALERTS}건은 데이터 연결과 데이터셋 화면에 표시돼 있어요.</p>}
        </Card>
      )}

      {(nodes.length > 0 || failed.length > 0) && (
        <Card title="데이터 흐름" action={!failed.length && !alerts.length && <span className="flex items-center gap-1.5 text-[13px] text-sub"><Icon name="check" className="size-4 text-ok" />실패하거나 늦어진 데이터가 없어요</span>}>
          <FlowMap nodes={nodes} failed={failed} />
        </Card>
      )}
      {!canEdit && data && !nodes.length && !failed.length && <Empty icon="plug" title="아직 데이터가 없어요" body="편집자 이상이 데이터를 연결하면 어디서 와서 어디로 가는지 여기에 보여요." />}

      {canEdit && data?.sets?.length === 0 && data.conns?.every((c) => c.preset === DEMO.preset) && (
        <Card title="1분 데모">
          <div className="flex flex-wrap items-center gap-3">
            <p className="min-w-0 flex-[1_1_16rem] text-[15px] text-body">가상 주문 200건을 연결하고 데이터셋으로 만드는 과정을 바로 해 볼 수 있어요. 키가 필요 없고, 나중에 언제든 지울 수 있어요.</p>
            <button className={btn()} disabled={demoBusy} onClick={() => void demo()}>{demoBusy ? '만드는 중…' : '데모 데이터 만들기'}</button>
          </div>
        </Card>
      )}

      {showSteps && <Card title="시작하기">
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
        {manager && data?.members && data.members.length < 2 && (
          <p className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-grey-100 pt-3 text-[14px] text-sub">선택: 함께 쓸 팀원이 있다면 초대해요.
            <a href={appUrl('/app/members')} onClick={go('/app/members')} className="font-semibold text-primary-text hover:underline">팀원 초대하기</a></p>
        )}
      </Card>}

      {manager && (
        <Card title="최근 활동" action={
          <a href={appUrl('/app/audit')} onClick={go('/app/audit')} className="inline-flex h-9 items-center rounded-lg px-2 text-[14px] font-semibold text-primary-text hover:bg-primary-weak">전체 보기</a>}>
          {!data ? <Skeleton className="h-10" count={3} /> : !data.audit ? <p className="text-[14px] text-sub">활동 기록을 불러오지 못했어요. 잠시 후 다시 열어 주세요.</p> : !data.audit.events.length ? <Empty icon="log" title="아직 기록이 없어요" body="연결이나 초대를 하면 여기에 남아요." /> : (
            <ul className="divide-y divide-grey-100">
              {data.audit.events.map((e) => (
                <li key={e.seq} className="flex items-center justify-between gap-4 py-2.5 text-[14px]">
                  <span className="min-w-0"><span className="font-medium">{ACTION_KO[e.action] ?? '기타 작업을 했어요'}</span>
                    {typeof e.detail.name === 'string' && <span className="block truncate text-[13px] text-sub">{e.detail.name}</span>}</span>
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
