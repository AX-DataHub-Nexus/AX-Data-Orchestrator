import { useState } from 'react'
import { ACTION_KO } from '../../lib/labels'
import { btn, Chip, Empty, ROLE_KO } from '../../lib/ui'
import { A, Card, DateRange, Facts, filterInput, filterLabel, filters, Id, Load, long, NoRows, nowrap, num, post, qs, ReasonDialog, Refresh, SearchBox, STATE_KO, Table, Title, useGet, useSearch, when, type Action, type Paged } from './kit'

type Member = { user_sub: string; email: string | null; signed_up_at: string; workspaces: number }
type Detail = {
  profile: Member; sessions: { count: number; last_login: number | null; last_seen: number | null } | null
  workspaces: { tenant_id: string; slug: string; name: string; state: string; role: keyof typeof ROLE_KO; joined_at: string }[]
  consents: { doc: string; version: string; accepted_at: string }[]
  audit: { tenant_id: string; slug: string; seq: number; occurred_at: string; action: string; target_type: string | null; target_id: string | null }[]
  block: { id: number; reason: string; created_at: string; by_email: string | null } | null  // by_email: the block sits on another account with this address
  self?: boolean; sign_in: 'ok' | 'blocked' | 'unknown'; sole_owner_of: { id: string; slug: string }[]
}
type Block = { id: number; user_sub: string; email: string | null; reason: string; tenant_id: string | null; created_at: string; lifted_at: string | null; lifted_by: string | null }
type BlockResult = { blocked: boolean; cleanup_failed: number; sessions_ended: boolean }
const DOC_KO: Record<string, string> = { terms: '이용약관', privacy: '개인정보 처리방침', age14: '만 14세 이상' }
const REASON_KO: Record<string, string> = { 'security.exploit_extraction': '보안: 시스템 정보 탈취 시도', 'security.egress_metadata': '보안: 내부 메타데이터 접근 시도', 'operator.manual': '운영자가 직접 제한' }
const SIGN_IN = { ok: ['ok', '로그인할 수 있어요'], blocked: ['err', '로그인이 막혀 있어요'], unknown: ['warn', '알 수 없음'] } as const
const memberUrl = (sub: string) => `/admin/members/${encodeURIComponent(sub)}`

const liftAction = (name: string, id: number): Action => ({
  title: `${name} 이용 제한 해제`, body: '다시 로그인할 수 있어요. 폐기된 API 토큰, 닫힌 대화, 취소된 작업은 돌아오지 않아요.',
  ok: '제한 해제', tone: 'primary',
  done: (r) => (r as { still_blocked: boolean }).still_blocked ? '이 제한은 해제했지만, 같은 이메일의 다른 계정이 제한돼 있어 아직 로그인할 수 없어요' : '이용 제한을 해제했어요',
  run: (reason) => post(`/admin/account-blocks/${id}/lift`, { reason }),
})

export function Members() {
  const [search, set] = useSearch()
  const q = search.get('q') ?? ''
  const get = useGet<Paged<Member>>(`/admin/members${qs({ q, since: search.get('since'), until: search.get('until'), has_workspace: search.get('ws'),
    sort: search.get('sort'), desc: search.get('desc'), page: search.get('page') })}`)
  return (
    <>
      <Title sub="이용약관에 처음 동의한 때가 가입 시각이에요. 이메일은 워크스페이스에 들어온 사람만 보여요." action={<Refresh get={get} />} />
      <div className={filters}>
        <SearchBox label="이메일 일부 또는 계정 ID 전체" value={q} onSearch={(v) => set({ q: v })} />
        <DateRange search={search} set={set} label="가입일 " />
        <label className={`${filterLabel} max-md:col-span-2`}>워크스페이스
          <select className={filterInput} value={search.get('ws') ?? ''} onChange={(e) => set({ ws: e.target.value })}>
            <option value="">전체</option><option value="true">있음</option><option value="false">없음</option>
          </select>
        </label>
      </div>
      <Table search={search} set={set} get={get} rowKey={(r) => r.user_sub} sort="signed_up_at" minWidth={680}
        empty={<NoRows filtered={!!(q || search.get('since') || search.get('until') || search.get('ws'))} onClear={() => set({ q: null, since: null, until: null, ws: null })} />}
        cols={[
          { label: '이메일', sort: 'email', render: (r) => <A to={memberUrl(r.user_sub)}>{r.email ?? '(이메일 없음)'}</A>, className: long },
          { label: '가입', sort: 'signed_up_at', render: (r) => when(r.signed_up_at), className: nowrap },
          { label: '워크스페이스', sort: 'workspaces', render: (r) => num(r.workspaces), right: true },
          { label: '계정 ID', render: (r) => <span className="font-mono text-[12px] text-sub">{r.user_sub}</span>, className: long, wide: true },
        ]} />
    </>
  )
}

export function MemberDetail({ sub }: { sub: string }) {
  const get = useGet<Detail>(`/admin/members/${encodeURIComponent(sub)}`)
  const [action, setAction] = useState<Action | null>(null)
  const [left, setLeft] = useState<BlockResult | null>(null)
  const blockAction = (name: string, email: string | null, own: Detail['sole_owner_of']): Action => ({
    title: `${name} 이용 제한`, ok: '이용 제한', tone: 'danger', done: '이용을 제한했어요',
    run: async (reason) => { setLeft(null); setLeft(await post<BlockResult>(`/admin/members/${encodeURIComponent(sub)}/block`, { reason })) },
    body: (
      <>
        <p>모든 기기에서 로그아웃되고 다시 로그인할 수 없어요.</p>
        <ul className="mt-2 grid list-disc gap-1 pl-5">
          <li>{email ? '같은 이메일로 만든 다른 계정도 함께 막혀요.' : '이메일을 알 수 없어 이 계정만 막혀요. 같은 사람이 다른 계정으로 가입하는 것은 막지 못해요.'}</li>
          <li>API 토큰, 열린 대화, 기다리던 작업은 제한을 풀어도 돌아오지 않아요.</li>
          {own.length > 0 && (
            <li>혼자 소유한 워크스페이스 {own.length}곳은 그대로 남고 예약 작업도 계속 돌아요. 멈추려면 따로 정지해 주세요:{' '}
              {own.map((w, i) => <span key={w.id}>{i > 0 && ', '}<A to={`/admin/workspaces/${w.id}`}>{w.slug}</A></span>)}</li>
          )}
        </ul>
      </>
    ),
  })
  return (
    <>
      <Load get={get} missing="/admin/members">{(data) => {
        const p = data.profile, name = p.email ?? p.user_sub, [tone, signIn] = SIGN_IN[data.sign_in], b = data.block
        return (
          <>
            <Title title={name} sub={<Id v={p.user_sub} />}
              action={<><Refresh get={get} />{data.self ? <Chip tone="blue">내 계정</Chip> : <>
                <button className={btn('grey', 'sm')} disabled={data.sessions?.count === 0} onClick={() => setAction({
                  title: `${name} 세션 강제 종료`, body: `로그인된 세션 ${data.sessions ? `${num(data.sessions.count)}개` : '전부'}가 바로 끝나요. 다시 로그인하는 것은 막지 않고, 이 사람이 만든 API 토큰도 그대로예요.`,
                  ok: '세션 종료', tone: 'danger', done: '세션을 모두 종료했어요', run: (reason) => post(`/admin/members/${encodeURIComponent(sub)}/revoke-sessions`, { reason }),
                })}>세션 강제 종료</button>
                <button className={btn(b ? 'primary' : 'danger', 'sm')} onClick={() => setAction(b ? liftAction(name, b.id) : blockAction(name, p.email, data.sole_owner_of))}>{b ? '이용 제한 해제' : '이용 제한'}</button>
              </>}</>} />
            {b && <p role="status" className="rounded-xl border border-err/20 bg-err-weak px-4 py-3 text-[14px] text-err">이용 제한 중 · {REASON_KO[b.reason] ?? b.reason} · {when(b.created_at)}{b.by_email && ` · 같은 이메일(${b.by_email})을 쓰는 다른 계정이 제한돼서 함께 막혔어요`}</p>}
            {!b && data.sign_in === 'blocked' && <p role="status" className="rounded-xl border border-err/20 bg-err-weak px-4 py-3 text-[14px] text-err">운영자 명령(CLI)으로 로그인이 막혀 있어요. 풀려면 같은 명령을 쓰거나, 여기서 이용 제한을 했다가 해제해 주세요.</p>}
            {b && left && (left.cleanup_failed > 0 || !left.sessions_ended) && (
              <div role="alert" className="grid gap-1 rounded-xl border border-warn/20 bg-warn-weak px-4 py-3 text-[14px] text-warn">
                <p className="font-semibold">제한은 됐지만 정리하지 못한 것이 있어요</p>
                {!left.sessions_ended && <p>로그인된 세션을 끝내지 못했어요. 잠시 뒤 세션 강제 종료를 눌러 주세요.</p>}
                {left.cleanup_failed > 0 && <p>워크스페이스 {left.cleanup_failed}곳에서 열린 대화나 기다리는 작업이 남아 있을 수 있어요. 아래 목록에서 확인해 주세요.</p>}
              </div>
            )}
            <Card title="기본 정보">
              <Facts rows={[
                ['로그인', <span className="inline-flex flex-wrap items-center gap-x-2"><Chip tone={tone}>{signIn}</Chip>{data.sign_in === 'unknown' && <span className="text-[13px] text-sub">세션 저장소를 읽지 못했어요</span>}</span>],
                ['유효한 세션', data.sessions ? `${num(data.sessions.count)}개` : '알 수 없음'],
                ['최근 로그인', data.sessions ? (data.sessions.last_login ? when(data.sessions.last_login) : '—') : '알 수 없음'],
                ['최근 활동', data.sessions ? when(data.sessions.last_seen) : '알 수 없음'],
                ['가입', when(p.signed_up_at)],
              ]} />
              <p className="mt-3 text-[12px] text-sub">지금 유효한 세션(최대 10시간) 기준이에요. 이 화면을 연 것도 내 조치 기록에 남아요.</p>
            </Card>
            <Card title={`워크스페이스 ${data.workspaces.length}곳`}>
              {data.workspaces.length === 0 ? <p className="text-[14px] text-sub">속한 워크스페이스가 없어요.</p> : (
                <ul className="divide-y divide-grey-100">
                  {data.workspaces.map((w) => (
                    <li key={w.tenant_id} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-2 text-[14px]">
                      <A to={`/admin/workspaces/${w.tenant_id}`}>{w.name} <span className="font-normal text-sub">({w.slug})</span></A>
                      <span className="flex flex-wrap items-center gap-2"><Chip tone="blue">{ROLE_KO[w.role] ?? w.role}</Chip><Chip tone={w.state === 'ACTIVE' ? 'ok' : 'err'}>{STATE_KO[w.state] ?? w.state}</Chip><span className="text-[13px] text-sub">{when(w.joined_at)}</span></span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card title="동의 기록">
              {data.consents.length === 0 ? <p className="text-[14px] text-sub">없어요.</p> : (
                <ul className="grid gap-1.5 text-[14px]">{data.consents.map((c) => <li key={c.doc + c.accepted_at}>{DOC_KO[c.doc] ?? c.doc} · {c.version} · {when(c.accepted_at)}</li>)}</ul>
              )}
            </Card>
            <Card title="최근 활동 10건" action={<A to={`/admin/audit?actor=${encodeURIComponent(sub)}`}>활동 전체</A>}>
              {data.audit.length === 0 ? <p className="text-[14px] text-sub">기록이 없어요.</p> : (
                <ul className="divide-y divide-grey-100">
                  {data.audit.slice(0, 10).map((e) => (
                    <li key={e.tenant_id + e.seq} className="flex flex-wrap justify-between gap-x-4 py-2 text-[14px]">
                      <span><span className="font-semibold">{ACTION_KO[e.action] ?? e.action}</span> <span className="text-sub">· {e.slug}</span></span>
                      <time className="text-[13px] tabular-nums text-sub" dateTime={e.occurred_at}>{when(e.occurred_at)}</time>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </>
        )
      }}</Load>
      <ReasonDialog action={action} onClose={() => setAction(null)} onChanged={get.reload} />
    </>
  )
}

export function Blocks() {
  const [search, set] = useSearch()
  const { data, ...rest } = useGet<Block[]>('/admin/account-blocks')
  const [action, setAction] = useState<Action | null>(null)
  return (
    <>
      <Title sub="같은 Google 계정과 이메일로는 다시 로그인할 수 없어요. 새로 제한하려면 회원 상세에서 해 주세요. 최근 200건까지 보여요." action={<Refresh get={{ ...rest, data }} />} />
      <Table search={search} set={set} rowKey={(b) => String(b.id)}
        get={{ ...rest, data: data && { items: data, total: data.length, page: 1, size: Math.max(1, data.length) } }}
        empty={<Empty icon="shield" title="차단된 계정이 없어요" />}
        cols={[
          { label: '계정', render: (b) => <A to={memberUrl(b.user_sub)}>{b.email ?? b.user_sub}</A>, className: long },
          { label: '상태', render: (b) => b.lifted_at ? <Chip>해제됨 · {when(b.lifted_at)}</Chip> : <span className="inline-flex items-center gap-2"><Chip tone="err">차단 중</Chip>
            <button className={btn('grey', 'sm')} onClick={() => setAction(liftAction(b.email ?? b.user_sub, b.id))}>해제</button></span>, wide: true },
          { label: '사유', render: (b) => REASON_KO[b.reason] ?? b.reason, className: 'md:whitespace-nowrap', wide: true },
          { label: '차단한 때', render: (b) => when(b.created_at), className: nowrap, wide: true },
        ]} />
      <ReasonDialog action={action} onClose={() => setAction(null)} onChanged={rest.reload} />
    </>
  )
}

type Signup = { mode: 'open' | 'invite'; env_allow: number; allowlist: { entry: string; added_at: string }[]; waitlist: Paged<{ email: string; created_at: string }> }

export function SignupPage() {
  const [search, set] = useSearch()
  const get = useGet<Signup>(`/admin/signup${qs({ page: search.get('page') })}`)
  return (
    <>
      <Title h1="가입 관리" sub="지금은 보기만 할 수 있어요. 가입 방식과 허용 목록은 서버 설정과 운영자 명령으로 바꿔요." action={<Refresh get={get} />} />
      <Load get={get}>{(data) => (
        <>
          <Card title="가입 방식" action={data.mode === 'open' ? <Chip tone="ok">누구나 가입</Chip> : <Chip tone="warn">초대·허용 목록만</Chip>}>
            <Facts rows={[['허용 목록', `${data.allowlist.length}개`], ['서버 설정 허용', `${data.env_allow}개`]]} />
            {data.allowlist.length > 0 && <ul className="mt-3 flex flex-wrap gap-2">{data.allowlist.map((a) => <li key={a.entry} className="break-all rounded-md bg-grey-50 px-2 py-0.5 text-[12px] font-semibold ring-1 ring-inset ring-grey-200">{a.entry}</li>)}</ul>}
          </Card>
          <h2 className="text-[16px] font-semibold">대기자 명단 <span className="text-[13px] font-normal text-sub">허용 목록에 없어 거절된 사람, 90일 보관</span></h2>
          <Table search={search} set={set} get={{ ...get, error: null, data: data.waitlist }} rowKey={(r) => r.email} minWidth={0}
            empty={<Empty icon="users" title="대기자가 없어요" body={data.mode === 'open' ? '누구나 가입할 수 있어서 대기자가 생기지 않아요.' : undefined} />}
            cols={[{ label: '이메일', render: (r) => r.email, className: long }, { label: '신청', render: (r) => when(r.created_at), className: nowrap }]} />
        </>
      )}</Load>
    </>
  )
}
