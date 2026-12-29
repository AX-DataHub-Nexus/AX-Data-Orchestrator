import { useEffect, useState } from 'react'
import { api, ApiError } from '../../lib/api'
import { ACTION_KO } from '../../lib/labels'
import { btn, Card, Chip, Empty, ErrorBox, PageTitle, ROLE_KO, Skeleton } from '../../lib/ui'
import { A, Facts, NoRows, post, qs, ReasonDialog, SearchBox, STATE_KO, Table, useGet, useSearch, when, type Action, type Paged } from './kit'

type Member = { user_sub: string; email: string | null; signed_up_at: string; workspaces: number }
type Detail = {
  profile: Member; sessions: { count: number; last_login: number | null; last_seen: number | null } | null
  workspaces: { tenant_id: string; slug: string; name: string; state: string; role: keyof typeof ROLE_KO; joined_at: string }[]
  consents: { doc: string; version: string; accepted_at: string }[]
  audit: { tenant_id: string; slug: string; seq: number; occurred_at: string; action: string; target_type: string | null; target_id: string | null }[]
}
// account blacklist of ADR-0018 (feat/chat-moderation): GET /admin/account-blocks, POST /admin/account-blocks/{id}/lift
type Block = { id: number; user_sub: string; email: string | null; reason: string; tenant_id: string | null; created_at: string; lifted_at: string | null; lifted_by: string | null }
const DOC_KO: Record<string, string> = { terms: '이용약관', privacy: '개인정보 처리방침', age14: '만 14세 이상' }
const REASON_KO: Record<string, string> = { 'security.exploit_extraction': '보안: 시스템 정보 탈취 시도', 'security.egress_metadata': '보안: 내부 메타데이터 접근 시도' }
const memberUrl = (sub: string) => `/admin/members/${encodeURIComponent(sub)}`

/** The blacklist, or 'off' while its API is not deployed (404 from the server). */
function useBlocks() {
  const [blocks, setBlocks] = useState<Block[] | 'off' | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [n, setN] = useState(0)
  useEffect(() => {
    api<Block[]>('/admin/account-blocks').then(setBlocks, (e) => {
      if (e instanceof ApiError && e.problem.error_code === 'VAL.NOT_FOUND') setBlocks('off')
      else setError(e)
    })
  }, [n])
  return { blocks, error, reload: () => { setError(null); setN((x) => x + 1) } }
}

export function Members() {
  const [search, set] = useSearch()
  const q = search.get('q') ?? ''
  const path = `/admin/members${qs({ q, since: search.get('since'), until: search.get('until'), has_workspace: search.get('ws'),
    sort: search.get('sort'), desc: search.get('desc'), page: search.get('page') })}`
  const { data, error, reload } = useGet<Paged<Member>>(path)
  const filtered = !!(q || search.get('since') || search.get('until') || search.get('ws'))
  const date = 'h-12 rounded-[14px] border border-field bg-white px-3 text-[15px]'
  return (
    <>
      <PageTitle title="회원" sub="이용약관에 처음 동의한 때를 가입 시각으로 봐요. 이메일은 워크스페이스 멤버십에 있는 것만 보여요." />
      <div className="flex flex-wrap items-end gap-3">
        <SearchBox label="이메일 또는 계정 ID" value={q} onSearch={(v) => set({ q: v })} />
        <label className="grid gap-1 text-[13px] font-semibold text-sub">가입일 부터<input type="date" className={date} value={search.get('since') ?? ''} onChange={(e) => set({ since: e.target.value })} /></label>
        <label className="grid gap-1 text-[13px] font-semibold text-sub">까지<input type="date" className={date} value={search.get('until') ?? ''} onChange={(e) => set({ until: e.target.value })} /></label>
        <label className="grid gap-1 text-[13px] font-semibold text-sub">상태
          <select className={date} value={search.get('ws') ?? ''} onChange={(e) => set({ ws: e.target.value })}>
            <option value="">전체</option><option value="true">워크스페이스 있음</option><option value="false">워크스페이스 없음</option>
          </select>
        </label>
      </div>
      <Table search={search} set={set} data={data} error={error} reload={reload} rowKey={(r) => r.user_sub}
        empty={<NoRows filtered={filtered} onClear={() => set({ q: null, since: null, until: null, ws: null })} />}
        cols={[
          { label: '이메일', sort: 'email', render: (r) => <A to={memberUrl(r.user_sub)}>{r.email ?? <span className="text-sub">(이메일 없음)</span>}</A>, className: 'break-all' },
          { label: '계정 ID', render: (r) => <span className="font-mono text-[12px] text-sub">{r.user_sub}</span>, className: 'break-all' },
          { label: '가입', sort: 'signed_up_at', render: (r) => when(r.signed_up_at) },
          { label: '워크스페이스', sort: 'workspaces', render: (r) => r.workspaces },
        ]} />
    </>
  )
}

export function MemberDetail({ sub }: { sub: string }) {
  const { data, error, reload } = useGet<Detail>(`/admin/members/${encodeURIComponent(sub)}`)
  const { blocks, reload: reloadBlocks } = useBlocks()
  const [action, setAction] = useState<Action | null>(null)
  const live = Array.isArray(blocks) ? blocks.find((b) => b.user_sub === sub && !b.lifted_at) : undefined
  if (error) return <><PageTitle title="회원" /><ErrorBox error={error} onRetry={reload} /></>
  if (!data) return <div role="status" aria-label="불러오는 중이에요" className="grid gap-4"><Skeleton className="h-10 w-48" /><Skeleton className="h-40" count={2} /></div>
  const p = data.profile
  const name = p.email ?? p.user_sub
  return (
    <>
      <PageTitle title={name} sub={<span className="font-mono text-[13px]">{p.user_sub}</span>}
        action={<>
          <button className={btn('grey', 'sm')} disabled={!data.sessions?.count} onClick={() => setAction({
            title: `${name} 세션 강제 종료`, body: `로그인된 기기 ${data.sessions?.count ?? 0}곳이 바로 로그아웃돼요. 다시 로그인하는 것은 막지 않고, 이 사람이 만든 API 토큰도 그대로예요.`,
            ok: '종료', tone: 'danger', done: '세션을 모두 종료했어요', run: (reason) => post(`/admin/members/${encodeURIComponent(sub)}/revoke-sessions`, { reason }),
          })}>세션 강제 종료</button>
          {live ? (
            <button className={btn('primary', 'sm')} onClick={() => setAction({
              title: `${name} 이용 제한 해제`, body: '다시 로그인할 수 있어요. 폐기된 API 토큰과 닫힌 대화는 그대로예요.',
              ok: '해제', tone: 'primary', done: '이용 제한을 해제했어요', run: (reason) => post(`/admin/account-blocks/${live.id}/lift`, { reason }),
            })}>이용 제한 해제</button>
          ) : (
            <span className="inline-flex flex-wrap items-center gap-2">
              <button className={btn('grey', 'sm')} disabled aria-describedby="block-soon">이용 제한</button>
              <span id="block-soon" className="text-[12px] text-sub">준비 중 · 지금은 에이전트 보안 위반 때 자동으로만 차단돼요</span>
            </span>
          )}
        </>} />
      {live && <p role="status" className="rounded-xl border border-err/20 bg-err-weak px-4 py-3 text-[14px] text-err">이용 제한됨 · {REASON_KO[live.reason] ?? live.reason} · {when(live.created_at)}</p>}
      <Card title="기본 정보">
        <Facts rows={[
          ['이메일', p.email ?? '—'], ['가입', when(p.signed_up_at)], ['워크스페이스', `${p.workspaces}곳`],
          ['로그인된 기기', data.sessions ? `${data.sessions.count}곳` : '알 수 없음 (Valkey)'],
          ['최근 로그인', data.sessions?.last_login ? when(data.sessions.last_login) : '유효한 세션 없음'],
          ['최근 활동', data.sessions?.last_seen ? when(data.sessions.last_seen) : '—'],
        ]} />
        <p className="mt-3 text-[12px] text-sub">로그인 기록은 따로 남기지 않아요. 지금 유효한 세션(최대 10시간) 기준이에요. 이 화면을 연 것도 운영자 기록에 남아요.</p>
      </Card>
      <Card title="워크스페이스와 역할" className="overflow-x-auto">
        {data.workspaces.length === 0 ? <p className="text-[14px] text-sub">속한 워크스페이스가 없어요.</p> : (
          <ul className="divide-y divide-grey-100">
            {data.workspaces.map((w) => (
              <li key={w.tenant_id} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                <A to={`/admin/workspaces/${w.tenant_id}`}>{w.name} <span className="font-normal text-sub">({w.slug})</span></A>
                <span className="flex gap-2"><Chip tone="blue">{ROLE_KO[w.role] ?? w.role}</Chip><Chip tone={w.state === 'ACTIVE' ? 'ok' : 'err'}>{STATE_KO[w.state] ?? w.state}</Chip><span className="text-[13px] text-sub">{when(w.joined_at)} 참여</span></span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="동의 기록">
        {data.consents.length === 0 ? <p className="text-[14px] text-sub">없어요.</p> : (
          <ul className="grid gap-1.5 text-[14px]">{data.consents.map((c) => <li key={c.doc + c.accepted_at}>{DOC_KO[c.doc] ?? c.doc} · 버전 {c.version} · {when(c.accepted_at)}</li>)}</ul>
        )}
      </Card>
      <Card title="최근 활동 기록 (최대 50건)" action={<A to={`/admin/audit?actor=${encodeURIComponent(sub)}`}>감사 로그에서 보기</A>}>
        {data.audit.length === 0 ? <p className="text-[14px] text-sub">기록이 없어요.</p> : (
          <ul className="divide-y divide-grey-100">
            {data.audit.map((e) => (
              <li key={e.tenant_id + e.seq} className="flex flex-wrap justify-between gap-x-4 gap-y-1 py-2.5 text-[14px]">
                <span><span className="font-semibold">{ACTION_KO[e.action] ?? e.action}</span> <span className="text-sub">· {e.slug}</span></span>
                <time className="text-[13px] tabular-nums text-sub" dateTime={e.occurred_at}>{when(e.occurred_at)}</time>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <ReasonDialog action={action} onClose={(changed) => { setAction(null); if (changed) { reload(); reloadBlocks() } }} />
    </>
  )
}

export function Blocks() {
  const { blocks, error, reload } = useBlocks()
  const [action, setAction] = useState<Action | null>(null)
  return (
    <>
      <PageTitle title="차단 목록" sub="에이전트 대화에서 보안 위반으로 자동 차단된 계정이에요(ADR-0018). 같은 Google 계정과 이메일로는 다시 로그인할 수 없어요." />
      <ErrorBox error={error} onRetry={reload} />
      {blocks === null && !error && <Card><div role="status" aria-label="불러오는 중이에요"><Skeleton className="h-11" count={4} /></div></Card>}
      {blocks === 'off' && <Empty icon="lock" title="차단 기능이 아직 배포되지 않았어요" body="계정 차단(ADR-0018, feat/chat-moderation)이 반영되면 이 화면에서 목록을 보고 해제할 수 있어요." />}
      {Array.isArray(blocks) && (blocks.length === 0 ? <Empty icon="shield" title="차단된 계정이 없어요" /> : (
        <Card className="p-0 md:p-0">
          <div className="relative overflow-x-auto">
            <table className="w-full min-w-[720px]">
              <thead><tr className="border-b border-grey-100">{['계정', '사유', '차단', '상태', ''].map((h) => <th key={h} scope="col" className="px-4 py-2.5 text-left text-[13px] font-semibold text-sub">{h || <span className="sr-only">동작</span>}</th>)}</tr></thead>
              <tbody className="divide-y divide-grey-100">
                {blocks.map((b) => (
                  <tr key={b.id}>
                    <td className="break-all px-4 py-3 text-[14px]"><A to={memberUrl(b.user_sub)}>{b.email ?? b.user_sub}</A></td>
                    <td className="px-4 py-3 text-[14px]">{REASON_KO[b.reason] ?? b.reason}</td>
                    <td className="px-4 py-3 text-[14px] tabular-nums">{when(b.created_at)}</td>
                    <td className="px-4 py-3 text-[14px]">{b.lifted_at ? <Chip>해제됨 · {when(b.lifted_at)}</Chip> : <Chip tone="err">차단 중</Chip>}</td>
                    <td className="px-4 py-3 text-right">{!b.lifted_at && <button className={btn('grey', 'sm')} onClick={() => setAction({
                      title: `${b.email ?? b.user_sub} 차단 해제`, body: '다시 로그인할 수 있어요. 폐기된 API 토큰과 닫힌 대화는 그대로예요.',
                      ok: '해제', tone: 'primary', done: '차단을 해제했어요', run: (reason) => post(`/admin/account-blocks/${b.id}/lift`, { reason }),
                    })}>해제</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      ))}
      <ReasonDialog action={action} onClose={(changed) => { setAction(null); if (changed) reload() }} />
    </>
  )
}

type Signup = { mode: 'open' | 'invite'; env_allow: number; allowlist: { entry: string; added_at: string }[]; waitlist: Paged<{ email: string; created_at: string }> }

export function SignupPage() {
  const [search, set] = useSearch()
  const { data, error, reload } = useGet<Signup>(`/admin/signup${qs({ page: search.get('page') })}`)
  return (
    <>
      <PageTitle title="가입 관리" sub="가입 방식과 허용 목록, 대기자 명단이에요. 바꾸는 것은 지금은 운영자 CLI(python -m udcp.admin allow)로 해요." />
      <ErrorBox error={error} onRetry={reload} />
      {!data && !error && <Card><Skeleton className="h-12" count={3} /></Card>}
      {data && (
        <>
          <Card title="가입 방식">
            <Facts rows={[
              ['방식', data.mode === 'open' ? <Chip tone="ok">누구나 가입</Chip> : <Chip tone="warn">초대·허용 목록만</Chip>],
              ['허용 목록 (DB)', `${data.allowlist.length}개`], ['허용 목록 (환경 변수)', `${data.env_allow}개`],
            ]} />
            {data.allowlist.length > 0 && <ul className="mt-3 flex flex-wrap gap-2">{data.allowlist.map((a) => <li key={a.entry}><Chip>{a.entry}</Chip></li>)}</ul>}
          </Card>
          <h2 className="text-[16px] font-semibold">대기자 명단 <span className="text-sub">(허용 목록에 없어 거절된 사람, 90일 보관)</span></h2>
          <Table search={search} set={set} data={data.waitlist} error={null} reload={reload} rowKey={(r) => r.email} minWidth={420}
            empty={<Empty icon="users" title="대기자가 없어요" body={data.mode === 'open' ? '누구나 가입할 수 있어서 대기자가 생기지 않아요.' : undefined} />}
            cols={[{ label: '이메일', render: (r) => r.email, className: 'break-all' }, { label: '신청', render: (r) => when(r.created_at) }]} />
        </>
      )}
    </>
  )
}
