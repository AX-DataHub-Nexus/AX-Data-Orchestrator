import { useState } from 'react'
import { download } from '../../lib/api'
import { toast } from '../../lib/toast'
import { btn, Chip, ROLE_KO } from '../../lib/ui'
import { A, bytes, Card, DateInput, Facts, filterInput, filterLabel, filters, Id, JobChip, JobError, Load, long, NoRows, nowrap, num, post, qs, ReasonDialog, Refresh, SearchBox, STATE_KO, Table, Title, useGet, useSearch, when, why, type Action, type Paged } from './kit'

type Ws = { id: string; slug: string; name: string; state: string; created_at: string; owner_email: string | null; members: number; bytes: number }
type WsDetail = {
  workspace: Ws & { delete_after: string | null; datasets: number; connections: number; pipelines: number; jobs_30d: number; failed_30d: number; ai_messages: number; ai_tokens: number; credits: number }
  members: { user_sub: string; email: string | null; role: keyof typeof ROLE_KO; joined_at: string }[]
  history: { from_state: string; to_state: string; reason_code: string | null; reason_text: string | null; actor_id: string | null; created_at: string }[]
  jobs: { id: string; kind: string; state: string; error_code: string | null; error_ko: string | null; updated_at: string }[]
}
const stateTone = (s: string) => s === 'ACTIVE' ? 'ok' : s === 'SUSPENDED' ? 'err' : 'warn'

function suspendAction(w: { id: string; slug: string; state: string }): Action {
  const resume = w.state === 'SUSPENDED'
  return {
    title: `${w.slug} ${resume ? '다시 열기' : '정지'}`, tone: resume ? 'primary' : 'danger', ok: resume ? '다시 열기' : '정지',
    body: resume ? '멤버가 다시 쓸 수 있고, 정지된 동안 기다리던 작업과 예약 작업도 이어서 실행돼요.' : '멤버의 요청과 새 예약 작업이 멈춰요. 이미 실행 중인 작업은 끝까지 돌고, 기다리는 작업은 다시 열면 실행돼요. 데이터는 지우지 않아요. 멤버가 보는 활동 기록에도 남아요.',
    done: resume ? '워크스페이스를 다시 열었어요' : '워크스페이스를 정지했어요',
    run: (reason) => post(`/admin/workspaces/${w.id}/state`, { state: resume ? 'ACTIVE' : 'SUSPENDED', reason }),
  }
}

export function Workspaces() {
  const [search, set] = useSearch()
  const q = search.get('q') ?? ''
  const get = useGet<Paged<Ws>>(`/admin/workspaces${qs({ q, state: search.get('state'), sort: search.get('sort'), desc: search.get('desc'), page: search.get('page') })}`)
  const [action, setAction] = useState<Action | null>(null)
  return (
    <>
      <Title h1="워크스페이스" sub="삭제된 곳은 빼고 보여요. 저장 용량은 데이터셋 버전을 모두 더한 값이에요." action={<Refresh get={get} />} />
      <div className={filters}>
        <SearchBox label="주소, 이름, 만든 사람 이메일" value={q} onSearch={(v) => set({ q: v })} />
        <label className={`${filterLabel} max-md:col-span-2`}>상태
          <select className={filterInput} value={search.get('state') ?? ''} onChange={(e) => set({ state: e.target.value })}>
            <option value="">전체</option>{Object.entries(STATE_KO).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
      </div>
      <Table search={search} set={set} get={get} rowKey={(r) => r.id} sort="created_at" minWidth={960}
        empty={<NoRows filtered={!!(q || search.get('state'))} onClear={() => set({ q: null, state: null })} />}
        cols={[
          { label: '주소', sort: 'slug', render: (r) => <A to={`/admin/workspaces/${r.id}`}>{r.slug}</A>, className: nowrap },
          { label: '상태', render: (r) => <Chip tone={stateTone(r.state)}>{STATE_KO[r.state] ?? r.state}</Chip> },
          { label: '이름', render: (r) => r.name, className: long, wide: true },
          { label: '만든 사람', render: (r) => r.owner_email ?? '—', className: long, wide: true },
          { label: '멤버', sort: 'members', render: (r) => num(r.members), right: true },
          { label: '저장', sort: 'bytes', render: (r) => bytes(r.bytes), className: nowrap, right: true },
          { label: '만든 날', sort: 'created_at', render: (r) => when(r.created_at), className: nowrap },
          { label: '동작', render: (r) => (r.state === 'ACTIVE' || r.state === 'SUSPENDED') && (
            <button className={btn(r.state === 'ACTIVE' ? 'grey' : 'primary', 'sm')} onClick={() => setAction(suspendAction(r))}>{r.state === 'ACTIVE' ? '정지' : '다시 열기'}</button>) },
        ]} />
      <ReasonDialog action={action} onClose={() => setAction(null)} onChanged={get.reload} />
    </>
  )
}

export function WorkspaceDetail({ id }: { id: string }) {
  const get = useGet<WsDetail>(`/admin/workspaces/${id}`)
  const [action, setAction] = useState<Action | null>(null)
  return (
    <>
      <Load get={get} missing="/admin/workspaces">{({ workspace: w, ...data }) => (
        <>
          <Title title={w.name} sub={<span className="inline-flex flex-wrap items-center gap-2">{w.slug}<Chip tone={stateTone(w.state)}>{STATE_KO[w.state] ?? w.state}</Chip></span>}
            action={<><Refresh get={get} />{(w.state === 'ACTIVE' || w.state === 'SUSPENDED') && <button className={btn(w.state === 'ACTIVE' ? 'danger' : 'primary', 'sm')} onClick={() => setAction(suspendAction(w))}>{w.state === 'ACTIVE' ? '정지' : '다시 열기'}</button>}</>} />
          <Card title="요약">
            <Facts rows={[
              ['만든 사람', w.owner_email ?? '—'], ['만든 날', when(w.created_at)], ...(w.delete_after ? [['삭제 예정일', when(w.delete_after)] as [string, string]] : []),
              ['멤버', `${num(w.members)}명`], ['데이터 연결', `${num(w.connections)}개`], ['데이터셋', `${num(w.datasets)}개`], ['가공 파이프라인', `${num(w.pipelines)}개`],
              ['저장 용량', bytes(w.bytes)], ['작업 (30일)', `${num(w.jobs_30d)}건 · 실패 ${num(w.failed_30d)}건`],
              ['AI (이번 달, UTC)', `${num(w.ai_messages)}회 · 토큰 ${num(w.ai_tokens)}`], ['크레딧 잔액', num(w.credits)], ['ID', <Id v={w.id} />],
            ]} />
          </Card>
          <Card title={`멤버 ${data.members.length}명`}>
            {data.members.length === 0 && <p className="text-[14px] text-sub">멤버가 없어요.</p>}
            <ul className="divide-y divide-grey-100">
              {data.members.map((m) => (
                <li key={m.user_sub} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-2 text-[14px]">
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
                  <li key={j.id} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-2 text-[14px]">
                    <A to={`/admin/jobs/${j.id}`}>{j.kind}</A>
                    <span className="flex items-center gap-2"><JobChip state={j.state} /><span className="text-[13px] text-sub">{when(j.updated_at)}</span></span>
                    {j.error_code && <span className="w-full"><JobError j={j} /></span>}
                  </li>
                ))}
              </ul>
            )}
          </Card>
          <Card title="상태 변경 이력" action={<A to={`/admin/audit?tenant=${w.id}`}>활동 전체</A>}>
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
        </>
      )}</Load>
      <ReasonDialog action={action} onClose={() => setAction(null)} onChanged={get.reload} />
    </>
  )
}

type Usage = Paged<{ id: string; slug: string; state: string; bytes: number; jobs: number; ai_messages: number; ai_tokens: number; egress_bytes: number; r2_class_a: number; r2_class_b: number }> & { month: string }

export function UsagePage() {
  const [search, set] = useSearch()
  const month = search.get('month') ?? ''
  const params = { month, sort: search.get('sort') ?? 'egress_bytes', desc: search.get('desc') }
  const get = useGet<Usage>(`/admin/usage${qs({ ...params, page: search.get('page') })}`)
  const data = get.data
  const [busy, setBusy] = useState(false)
  const csv = async () => {
    setBusy(true)
    try { await download(`/admin/usage${qs({ ...params, format: 'csv' })}`, null, `nexus-usage-${data?.month ?? 'month'}.csv`); toast('CSV를 받았어요') }
    catch (e) { toast(`CSV를 받지 못했어요. ${why(e)}`, 'err') } finally { setBusy(false) }
  }
  return (
    <>
      <Title h1="사용량" sub="워크스페이스별 한 달(UTC) 사용량이에요. 송신과 R2 요청은 한도 보호가 켜졌을 때만 세요. 꺼져 있으면 0으로 보여요." action={<Refresh get={get} />} />
      <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-2 text-[13px] font-semibold text-sub">달 (UTC)
            <DateInput type="month" max={new Date().toISOString().slice(0, 7)} className="h-9 rounded-[10px] border border-field bg-white px-2 text-[14px]" value={month || (data?.month ?? '')} onDate={(m) => set({ month: m })} />
          </label>
          <button className={btn('grey', 'sm')} disabled={busy || !data?.items.length} onClick={() => void csv()}>{busy ? '받는 중…' : 'CSV 내보내기'}</button>
      </div>
      <Table search={search} set={set} get={get} rowKey={(r) => r.id} sort="egress_bytes" minWidth={860}
        empty={<NoRows filtered={false} onClear={() => undefined} />}
        cols={[
          { label: '워크스페이스', render: (r) => <A to={`/admin/workspaces/${r.id}`}>{r.slug}</A>, className: nowrap },
          { label: '송신', sort: 'egress_bytes', render: (r) => bytes(r.egress_bytes), className: nowrap, right: true },
          { label: '저장 (현재)', sort: 'bytes', render: (r) => bytes(r.bytes), className: nowrap, right: true },
          { label: '작업', sort: 'jobs', render: (r) => num(r.jobs), right: true },
          { label: 'AI 호출', sort: 'ai_messages', render: (r) => num(r.ai_messages), right: true },
          { label: 'AI 토큰', sort: 'ai_tokens', render: (r) => num(r.ai_tokens), right: true },
          { label: 'R2 쓰기', sort: 'r2_class_a', render: (r) => num(r.r2_class_a), right: true },
          { label: 'R2 읽기', sort: 'r2_class_b', render: (r) => num(r.r2_class_b), right: true },
        ]} />
    </>
  )
}
