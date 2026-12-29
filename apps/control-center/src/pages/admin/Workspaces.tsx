import { useState } from 'react'
import { download } from '../../lib/api'
import { toast } from '../../lib/toast'
import { btn, Card, Chip, ErrorBox, PageTitle, ROLE_KO, Skeleton } from '../../lib/ui'
import { FreeTier } from './Dashboard'
import { A, bytes, Facts, JOB_KO, jobTone, NoRows, num, post, qs, ReasonDialog, SearchBox, STATE_KO, Table, useGet, useSearch, when, type Action, type Paged } from './kit'

type Ws = { id: string; slug: string; name: string; state: string; created_at: string; owner_email: string | null; members: number; bytes: number }
type WsDetail = {
  workspace: Ws & { delete_after: string | null; datasets: number; connections: number; pipelines: number; jobs_30d: number; failed_30d: number; ai_messages: number; ai_tokens: number; credits: number }
  members: { user_sub: string; email: string | null; role: keyof typeof ROLE_KO; joined_at: string }[]
  history: { from_state: string; to_state: string; reason_code: string | null; reason_text: string | null; actor_id: string | null; created_at: string }[]
  jobs: { id: string; kind: string; state: string; error_code: string | null; updated_at: string }[]
}
const stateTone = (s: string) => s === 'ACTIVE' ? 'ok' : s === 'SUSPENDED' ? 'err' : 'warn'
const select = 'h-12 rounded-[14px] border border-field bg-white px-3 text-[15px]'

function suspendAction(w: { id: string; slug: string; state: string }): Action {
  const resume = w.state === 'SUSPENDED'
  return {
    title: `${w.slug} ${resume ? '다시 열기' : '정지'}`, tone: resume ? 'primary' : 'danger', ok: resume ? '다시 열기' : '정지',
    body: resume ? '멤버가 다시 쓸 수 있어요.' : '멤버의 모든 요청과 예약 작업이 멈춰요. 데이터는 지우지 않아요. 워크스페이스 활동 기록에도 남아요.',
    done: resume ? '워크스페이스를 다시 열었어요' : '워크스페이스를 정지했어요',
    run: (reason) => post(`/admin/workspaces/${w.id}/state`, { state: resume ? 'ACTIVE' : 'SUSPENDED', reason }),
  }
}

export function Workspaces() {
  const [search, set] = useSearch()
  const q = search.get('q') ?? ''
  const { data, error, reload } = useGet<Paged<Ws>>(`/admin/workspaces${qs({ q, state: search.get('state'), sort: search.get('sort'), desc: search.get('desc'), page: search.get('page') })}`)
  const [action, setAction] = useState<Action | null>(null)
  return (
    <>
      <PageTitle title="워크스페이스" sub="삭제된 곳은 빼고 보여요. 저장 용량은 데이터셋 버전 합계예요." />
      <div className="flex flex-wrap items-end gap-3">
        <SearchBox label="주소, 이름, 만든 사람 이메일" value={q} onSearch={(v) => set({ q: v })} />
        <label className="grid gap-1 text-[13px] font-semibold text-sub">상태
          <select className={select} value={search.get('state') ?? ''} onChange={(e) => set({ state: e.target.value })}>
            <option value="">전체</option>{Object.entries(STATE_KO).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
      </div>
      <Table search={search} set={set} data={data} error={error} reload={reload} rowKey={(r) => r.id}
        empty={<NoRows filtered={!!(q || search.get('state'))} onClear={() => set({ q: null, state: null })} />}
        cols={[
          { label: '주소', sort: 'slug', render: (r) => <A to={`/admin/workspaces/${r.id}`}>{r.slug}</A> },
          { label: '이름', render: (r) => r.name },
          { label: '만든 사람', render: (r) => r.owner_email ?? '—', className: 'break-all' },
          { label: '상태', render: (r) => <Chip tone={stateTone(r.state)}>{STATE_KO[r.state] ?? r.state}</Chip> },
          { label: '멤버', sort: 'members', render: (r) => r.members },
          { label: '저장', sort: 'bytes', render: (r) => bytes(r.bytes) },
          { label: '만든 날', sort: 'created_at', render: (r) => when(r.created_at) },
          { label: '동작', render: (r) => (r.state === 'ACTIVE' || r.state === 'SUSPENDED') && (
            <button className={btn(r.state === 'ACTIVE' ? 'grey' : 'primary', 'sm')} onClick={() => setAction(suspendAction(r))}>{r.state === 'ACTIVE' ? '정지' : '다시 열기'}</button>) },
        ]} />
      <ReasonDialog action={action} onClose={(changed) => { setAction(null); if (changed) reload() }} />
    </>
  )
}

export function WorkspaceDetail({ id }: { id: string }) {
  const { data, error, reload } = useGet<WsDetail>(`/admin/workspaces/${id}`)
  const [action, setAction] = useState<Action | null>(null)
  if (error) return <><PageTitle title="워크스페이스" /><ErrorBox error={error} onRetry={reload} /></>
  if (!data) return <div role="status" aria-label="불러오는 중이에요" className="grid gap-4"><Skeleton className="h-10 w-48" /><Skeleton className="h-40" count={2} /></div>
  const w = data.workspace
  return (
    <>
      <PageTitle title={w.name} sub={<>{w.slug} · <Chip tone={stateTone(w.state)}>{STATE_KO[w.state] ?? w.state}</Chip></>}
        action={(w.state === 'ACTIVE' || w.state === 'SUSPENDED') && <button className={btn(w.state === 'ACTIVE' ? 'danger' : 'primary', 'sm')} onClick={() => setAction(suspendAction(w))}>{w.state === 'ACTIVE' ? '정지' : '다시 열기'}</button>} />
      <Card title="요약">
        <Facts rows={[
          ['만든 사람', w.owner_email ?? '—'], ['만든 날', when(w.created_at)], ...(w.delete_after ? [['삭제 예정일', when(w.delete_after)] as [string, string]] : []),
          ['멤버', `${w.members}명`], ['데이터 연결', `${w.connections}개`], ['데이터셋', `${w.datasets}개`], ['가공 파이프라인', `${w.pipelines}개`],
          ['저장 용량', bytes(w.bytes)], ['작업 (30일)', `${num(w.jobs_30d)}건 · 실패 ${num(w.failed_30d)}건`],
          ['AI (이번 달)', `${num(w.ai_messages)}회 · 토큰 ${num(w.ai_tokens)}`], ['크레딧 잔액', num(w.credits)],
        ]} />
      </Card>
      <Card title={`멤버 ${data.members.length}명`}>
        <ul className="divide-y divide-grey-100">
          {data.members.map((m) => (
            <li key={m.user_sub} className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-[14px]">
              <A to={`/admin/members/${encodeURIComponent(m.user_sub)}`}>{m.email ?? m.user_sub}</A>
              <span className="flex items-center gap-2"><Chip tone="blue">{ROLE_KO[m.role] ?? m.role}</Chip><span className="text-[13px] text-sub">{when(m.joined_at)}</span></span>
            </li>
          ))}
        </ul>
      </Card>
      <Card title="최근 작업" action={<A to={`/admin/jobs?tenant=${w.id}`}>작업 전체</A>}>
        {data.jobs.length === 0 ? <p className="text-[14px] text-sub">작업이 없어요.</p> : (
          <ul className="divide-y divide-grey-100">
            {data.jobs.map((j) => (
              <li key={j.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-[14px]">
                <A to={`/admin/jobs/${j.id}`}>{j.kind}</A>
                <span className="flex items-center gap-2">{j.error_code && <code className="text-[12px] text-err">{j.error_code}</code>}<Chip tone={jobTone(j.state)}>{JOB_KO[j.state] ?? j.state}</Chip><span className="text-[13px] text-sub">{when(j.updated_at)}</span></span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="상태 변경 이력">
        {data.history.length === 0 ? <p className="text-[14px] text-sub">바뀐 적이 없어요.</p> : (
          <ol className="grid gap-2">
            {data.history.map((h, i) => (
              <li key={i} className="text-[14px]">
                <span className="font-semibold">{STATE_KO[h.from_state] ?? h.from_state} → {STATE_KO[h.to_state] ?? h.to_state}</span>
                <span className="text-sub"> · {when(h.created_at)}{h.reason_text ? ` · ${h.reason_text}` : ''}{h.actor_id?.startsWith('operator:') ? ' · 운영자' : ''}</span>
              </li>
            ))}
          </ol>
        )}
      </Card>
      <ReasonDialog action={action} onClose={(changed) => { setAction(null); if (changed) reload() }} />
    </>
  )
}

type Usage = Paged<{ id: string; slug: string; state: string; bytes: number; jobs: number; ai_messages: number; ai_tokens: number; egress_bytes: number; r2_class_a: number; r2_class_b: number }> & {
  month: string; free_tier: { guard_on: boolean; usage: { counter: string; used: number; cap: number }[] }
}

export function UsagePage() {
  const [search, set] = useSearch()
  const month = search.get('month') ?? ''
  const params = { month, sort: search.get('sort') ?? 'egress_bytes', desc: search.get('desc') }
  const { data, error, reload } = useGet<Usage>(`/admin/usage${qs({ ...params, page: search.get('page') })}`)
  const [busy, setBusy] = useState(false)
  const csv = async () => {
    setBusy(true)
    try { await download(`/admin/usage${qs({ ...params, format: 'csv' })}`, null, `nexus-usage-${data?.month ?? 'month'}.csv`); toast('CSV를 받았어요') }
    catch { toast('CSV를 받지 못했어요', 'err') } finally { setBusy(false) }
  }
  return (
    <>
      <PageTitle title="이용률 · 사용량" sub="워크스페이스별 한 달 사용량이에요. 송신량과 R2 요청은 무료 플랜 보호가 켜졌을 때만 세요."
        action={<>
          <label className="flex items-center gap-2 text-[13px] font-semibold text-sub">달
            <input type="month" className="h-9 rounded-[10px] border border-field bg-white px-2 text-[14px]" value={month || (data?.month ?? '')} onChange={(e) => set({ month: e.target.value })} />
          </label>
          <button className={btn('grey', 'sm')} disabled={busy || !data?.items.length} onClick={() => void csv()}>{busy ? '받는 중…' : 'CSV 내보내기'}</button>
        </>} />
      {data && <FreeTier free={data.free_tier} />}
      <h2 className="text-[16px] font-semibold">많이 쓰는 곳 <span className="text-[13px] font-normal text-sub">(열 제목으로 정렬)</span></h2>
      <Table search={search} set={set} data={data} error={error} reload={reload} rowKey={(r) => r.id} minWidth={860}
        empty={<NoRows filtered={false} onClear={() => undefined} />}
        cols={[
          { label: '워크스페이스', render: (r) => <A to={`/admin/workspaces/${r.id}`}>{r.slug}</A> },
          { label: '송신', sort: 'egress_bytes', render: (r) => bytes(r.egress_bytes) },
          { label: '저장', sort: 'bytes', render: (r) => bytes(r.bytes) },
          { label: '작업', sort: 'jobs', render: (r) => num(r.jobs) },
          { label: 'AI 호출', sort: 'ai_messages', render: (r) => num(r.ai_messages) },
          { label: 'AI 토큰', sort: 'ai_tokens', render: (r) => num(r.ai_tokens) },
          { label: 'R2 A', sort: 'r2_class_a', render: (r) => num(r.r2_class_a) },
          { label: 'R2 B', sort: 'r2_class_b', render: (r) => num(r.r2_class_b) },
        ]} />
    </>
  )
}
