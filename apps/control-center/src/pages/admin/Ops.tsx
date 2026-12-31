import { useState } from 'react'
import { Dialog } from '../../lib/dialog'
import { ACTION_KO, STATUS_PARTS } from '../../lib/labels'
import { Tabs } from '../../lib/tabs'
import { btn, Chip, Empty } from '../../lib/ui'
import { A, bytes, Card, DateRange, Facts, filterInput, filterLabel, filters, Id, JOB_KO, JobChip, JobError, Load, long, Meter, NoRows, nowrap, num, post, qs, ReasonDialog, Refresh, Table, Title, useGet, useSearch, useSynced, when, type Action, type Paged } from './kit'

type Job = { id: string; tenant_id: string; slug: string; kind: string; state: string; attempt: number; max_attempts: number; error_code: string | null; error_ko: string | null; created_at: string; updated_at: string }
type JobDetail = Job & { trace_id: string | null; next_attempt_at: string; cancellable: boolean; history: { from_state: string; to_state: string; reason_code: string | null; actor_id: string | null; created_at: string }[] }
const KINDS = ['dataset.ingest', 'ontology.extract', 'ontology.validate', 'ontology.bind']  // what udcp/worker.py runs
const GROUP_KO = { failed: '실패 · 시간 초과', running: '진행 · 대기', done: '완료 · 취소' }

export function Jobs() {
  const [search, set] = useSearch()
  const p = { group: search.get('group'), kind: search.get('kind'), tenant: search.get('tenant') }
  const get = useGet<Paged<Job>>(`/admin/jobs${qs({ ...p, page: search.get('page') })}`)
  const [kind, setKind] = useSynced(p.kind ?? '')
  return (
    <>
      <Title h1="작업" sub="모든 워크스페이스의 작업이에요. 데이터 내용은 보이지 않고, 끝난 작업은 다시 실행할 수 없어요." action={<Refresh get={get} />} />
      <form className={`${filters} max-md:grid-cols-[1fr_1fr_auto]`} onSubmit={(e) => { e.preventDefault(); set({ kind: kind.trim() }) }}>
        <label className={filterLabel}>상태
          <select className={filterInput} value={p.group ?? ''} onChange={(e) => set({ group: e.target.value })}>
            <option value="">전체</option>{Object.entries(GROUP_KO).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <label className={filterLabel}>종류<input className={filterInput} list="job-kinds" placeholder="예: dataset.ingest" value={kind} maxLength={60} onChange={(e) => setKind(e.target.value)} /></label>
        <datalist id="job-kinds">{KINDS.map((k) => <option key={k} value={k} />)}</datalist>
        <button className={btn('grey')} type="submit">적용</button>
        {p.tenant && <button type="button" className={btn('grey')} onClick={() => set({ tenant: null })}>{get.data?.items[0]?.slug ?? p.tenant.slice(0, 8)}만 보는 중 · 해제</button>}
      </form>
      <Table search={search} set={set} get={get} rowKey={(r) => r.id} minWidth={940}
        empty={<NoRows filtered={!!(p.group || p.kind || p.tenant)} onClear={() => { setKind(''); set({ group: null, kind: null, tenant: null }) }} />}
        cols={[
          { label: '종류', render: (r) => <A to={`/admin/jobs/${r.id}`}>{r.kind}</A>, className: nowrap },
          { label: '상태', render: (r) => <JobChip state={r.state} /> },
          { label: '바뀐 때', render: (r) => when(r.updated_at), className: nowrap },
          { label: '워크스페이스', render: (r) => <A to={`/admin/workspaces/${r.tenant_id}`} className="hover:underline">{r.slug}</A>, className: nowrap },
          { label: '오류', render: (r) => r.error_code && <JobError j={r} />, className: 'md:min-w-[340px]', wide: true },
          { label: '시도', render: (r) => `${r.attempt}/${r.max_attempts}`, right: true },
        ]} />
    </>
  )
}

export function JobDetailPage({ id }: { id: string }) {
  const get = useGet<JobDetail>(`/admin/jobs/${id}`)
  const [action, setAction] = useState<Action | null>(null)
  return (
    <>
      <Load get={get} missing="/admin/jobs">{(data) => (
        <>
          <Title title={data.kind} sub={<span className="inline-flex flex-wrap items-center gap-2"><JobChip state={data.state} />{!data.cancellable && '시작했거나 끝난 작업은 취소할 수 없어요'}</span>}
            action={<><Refresh get={get} />{data.cancellable && <button className={btn('danger', 'sm')} onClick={() => setAction({
              title: `${data.kind} 작업 취소`, body: '아직 시작하지 않은 작업을 취소해요. 워크스페이스 활동 기록에도 남아요.', ok: '작업 취소', tone: 'danger', done: '작업을 취소했어요',
              run: (reason) => post(`/admin/jobs/${id}/cancel`, { reason }) })}>작업 취소</button>}</>} />
          <Card title="정보">
            <Facts rows={[
              ['워크스페이스', <A to={`/admin/workspaces/${data.tenant_id}`}>{data.slug}</A>], ['오류', <JobError j={data} />],
              ['시도', `${data.attempt}/${data.max_attempts}`], ['만든 때', when(data.created_at)], ['바뀐 때', when(data.updated_at)],
              ...(data.cancellable ? [['다음 시도', when(data.next_attempt_at)] as [string, string]] : []), ['추적 ID', <Id v={data.trace_id} />], ['작업 ID', <Id v={data.id} />],
            ]} />
          </Card>
          <Card title="상태 변경 이력">
            {data.history.length === 0 ? <p className="text-[14px] text-sub">기록이 없어요.</p> : (
              <ol className="grid gap-2">{data.history.map((h, i) => (
                <li key={i} className="text-[14px]"><span className="font-semibold">{JOB_KO[h.from_state] ?? h.from_state} → {JOB_KO[h.to_state] ?? h.to_state}</span>
                  <span className="text-sub"> · {when(h.created_at)}{h.reason_code ? ` · ${h.reason_code}` : ''}{h.actor_id?.startsWith('operator:') ? ' · 운영자' : ''}</span></li>
              ))}</ol>
            )}
          </Card>
        </>
      )}</Load>
      <ReasonDialog action={action} onClose={() => setAction(null)} onChanged={get.reload} />
    </>
  )
}

type Mail = {
  cap: number; days: { day: string; n: number; failed: number }[]; today_by_kind: Record<string, number>; recent: { at: number; kind: string; n: number }[]
  summary: { sent_today: number; workspaces_at_optional_cap: number } | null; failed_today: number; last_failure: { at: string | number; reason: string } | null
}
const KIND_KO: Record<string, string> = { invitation: '초대', notice: '알림' }

/** Sent and failed mail a day, 14 upright bars that fit a phone. Each bar's words are for screen readers. */
function MailDays({ days, cap }: Pick<Mail, 'days' | 'cap'>) {
  const max = Math.max(1, ...days.map((d) => d.n + d.failed))
  return (
    <Card title="최근 14일 (UTC 날짜)" action={<span className="flex gap-3 text-[12px] text-sub"><span><i aria-hidden="true" className="mr-1 inline-block size-2 rounded-sm bg-primary" />보냄</span><span><i aria-hidden="true" className="mr-1 inline-block size-2 rounded-sm bg-err" />실패</span></span>}>
      <ul className="flex items-end gap-1 md:gap-3">
        {days.map((d) => (
          <li key={d.day} className="min-w-0 flex-1 whitespace-nowrap text-center text-[10px] tabular-nums md:text-[13px]" title={`${d.day} 보냄 ${d.n}명, 실패 ${d.failed}건`}>
            <span className="sr-only">{d.day} 보냄 {d.n}명{d.n >= cap * 0.8 ? ', 한도의 80% 이상' : ''}, 실패 {d.failed}건</span>
            <span aria-hidden="true" className="grid gap-0.5">
              <span>{d.n || ''}</span>
              <span className="grid overflow-hidden rounded-sm">
                {d.failed > 0 && <span className="bg-err" style={{ height: Math.max(3, (72 * d.failed) / max) }} />}
                <span className={d.n ? 'bg-primary' : 'bg-grey-200'} style={{ height: Math.max(2, (72 * d.n) / max) }} />
              </span>
              <span className="text-sub">{Number(d.day.slice(8))}</span>
            </span>
          </li>
        ))}
      </ul>
    </Card>
  )
}

const Sent = ({ rows }: { rows: Mail['recent'] }) => (
  <ul className="grid gap-x-10 md:grid-cols-2">{rows.map((r, i) => (
    <li key={i} className="flex justify-between gap-3 py-1 text-[14px]"><span>{KIND_KO[r.kind] ?? r.kind} · {num(r.n)}명</span><span className="tabular-nums text-sub">{when(r.at)}</span></li>
  ))}</ul>
)

export function MailPage() {
  const get = useGet<Mail>('/admin/mail')
  return (
    <>
      <Title sub="하루 한도는 받는 사람 수 기준이고 UTC 0시(한국 시간 오전 9시)에 다시 세요. 받는 사람 주소와 본문은 저장하지 않아요." action={<Refresh get={get} />} />
      <Load get={get}>{(data) => (
        <>
          <Card title="오늘 (UTC)">
            <div className="grid gap-3">
              <Meter label="보낸 메일" used={data.days.at(-1)?.n ?? 0} cap={data.cap} />
              <p className="flex flex-wrap items-center gap-2 text-[14px]">
                {data.failed_today ? <Chip tone="err">실패 {num(data.failed_today)}건</Chip> : <Chip>실패 0건</Chip>}
                {Object.entries(data.today_by_kind).map(([k, n]) => <Chip key={k}>{KIND_KO[k] ?? k} {num(n)}</Chip>)}
              </p>
              <p className="text-[14px] text-body">{data.last_failure ? <>마지막 실패 · {when(data.last_failure.at)} · <code className="text-[13px] text-err">{data.last_failure.reason}</code></> : <span className="text-sub">남아 있는 실패 기록이 없어요.</span>}</p>
              {!!data.summary?.workspaces_at_optional_cap && <p className="text-[14px] text-warn">오늘 알림 메일 한도에 닿은 워크스페이스 {data.summary.workspaces_at_optional_cap}곳</p>}
            </div>
          </Card>
          <MailDays days={data.days} cap={data.cap} />
          <Card title="최근 보낸 메일 (최대 50건)">
            {data.recent.length === 0 ? <p className="text-[14px] text-sub">기록이 없어요.</p> : <Sent rows={data.recent.slice(0, 10)} />}
            {data.recent.length > 10 && <details className="mt-1"><summary className="cursor-pointer py-2 text-[14px] font-semibold text-primary-text">{data.recent.length - 10}건 더 보기</summary><Sent rows={data.recent.slice(10)} /></details>}
          </Card>
        </>
      )}</Load>
    </>
  )
}

type Ev = { id: number; tenant_id: string; slug: string; seq: number; occurred_at: string; actor_sub: string | null; action: string; target_type: string | null; target_id: string | null; detail: Record<string, unknown>; trace_id: string | null }

export function AuditLog() {
  const [search, set] = useSearch()
  const p = { tenant: search.get('tenant'), action: search.get('action'), actor: search.get('actor'), since: search.get('since'), until: search.get('until') }
  const get = useGet<Paged<Ev>>(`/admin/audit${qs({ ...p, page: search.get('page') })}`)
  const [open, setOpen] = useState<Ev | null>(null)
  const [action, setAction] = useSynced(p.action ?? '')
  const [actor, setActor] = useSynced(p.actor ?? '')
  return (
    <>
      <Title h1="워크스페이스 활동" sub="모든 워크스페이스의 활동 기록이에요. 이 목록을 연 것도 내 조치 기록에 남아요. 회원이 붙인 이름과 SQL은 가려서 보여요." action={<Refresh get={get} />} />
      <form className={filters} onSubmit={(e) => { e.preventDefault(); set({ action: action.trim(), actor: actor.trim() }) }}>
        <label className={filterLabel}>동작(앞부분)<input className={filterInput} list="audit-actions" placeholder="예: member." value={action} pattern="[a-z_.]*" title="영문 소문자, 밑줄, 마침표만 쓸 수 있어요" maxLength={60} onChange={(e) => setAction(e.target.value)} /></label>
        <datalist id="audit-actions">{Object.entries(ACTION_KO).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</datalist>
        <label className={filterLabel}>누가(계정 ID)<input className={filterInput} value={actor} maxLength={255} onChange={(e) => setActor(e.target.value)} /></label>
        <DateRange search={search} set={set} />
        <button className={`${btn('grey')} ${p.tenant ? '' : 'max-md:col-span-2'}`} type="submit">적용</button>
        {p.tenant && <button type="button" className={btn('grey')} onClick={() => set({ tenant: null })}>{get.data?.items[0]?.slug ?? p.tenant.slice(0, 8)}만 보는 중 · 해제</button>}
      </form>
      <Table search={search} set={set} get={get} rowKey={(r) => String(r.id)}
        empty={<NoRows filtered={Object.values(p).some(Boolean)} onClear={() => { setAction(''); setActor(''); set({ tenant: null, action: null, actor: null, since: null, until: null }) }} />}
        cols={[
          { label: '동작', render: (r) => <button type="button" className="text-left font-semibold text-primary-text hover:underline" onClick={() => setOpen(r)}>{ACTION_KO[r.action] ?? r.action}</button> },
          { label: '때', render: (r) => when(r.occurred_at), className: nowrap },
          { label: '워크스페이스', render: (r) => <button type="button" className="hover:underline" onClick={() => set({ tenant: r.tenant_id })}>{r.slug}</button> },
          { label: '누가', render: (r) => r.actor_sub ? (r.actor_sub.includes(':') && !r.actor_sub.startsWith('operator:') && !r.actor_sub.startsWith('system:') && !r.actor_sub.startsWith('token:')
            ? <A to={`/admin/members/${encodeURIComponent(r.actor_sub)}`} className="font-mono text-[12px] text-primary-text hover:underline">{r.actor_sub}</A> : <span className="font-mono text-[12px]">{r.actor_sub}</span>) : '—', className: long, wide: true },
        ]} />
      <Dialog open={!!open} onClose={() => setOpen(null)} title={open ? ACTION_KO[open.action] ?? open.action : ''}>
        {open && <Facts rows={[
          ['동작', <code>{open.action}</code>], ['때', when(open.occurred_at)], ['워크스페이스', <A to={`/admin/workspaces/${open.tenant_id}`}>{open.slug}</A>],
          ['순번', `#${open.seq}`], ['누가', open.actor_sub ?? '—'], ['대상', open.target_type ? `${open.target_type} ${open.target_id ?? ''}` : '—'],
          ['추적 ID', <Id v={open.trace_id} />], ['세부', <pre className="whitespace-pre-wrap break-all rounded-lg bg-grey-50 p-2 font-mono text-[12px]">{JSON.stringify(open.detail, null, 2)}</pre>],
        ]} />}
      </Dialog>
    </>
  )
}

type OpRow = { id: number; at: string; operator_sub: string; action: string; target_type: string | null; target_id: string | null; detail: Record<string, unknown>; trace_id: string | null }
const OP_KO: Record<string, string> = {
  'member.listed': '회원 목록을 열었어요', 'workspace.listed': '워크스페이스 목록을 열었어요', 'audit.listed': '워크스페이스 활동을 열었어요', 'waitlist.listed': '가입 관리를 열었어요',
  'member.viewed': '회원 상세를 열었어요', 'job.viewed': '작업 상세를 열었어요', 'member.sessions_revoked': '회원 세션을 종료했어요', 'member.blocked': '회원 이용을 제한했어요', 'member.unblocked': '회원 이용 제한을 해제했어요', 'block.listed': '차단 목록을 열었어요', 'workspace.viewed': '워크스페이스 상세를 열었어요',
  'workspace.suspended': '워크스페이스를 정지했어요', 'workspace.resumed': '워크스페이스를 다시 열었어요', 'job.cancelled': '작업을 취소했어요', 'usage.exported': '사용량 CSV를 받았어요',
}

export function OperatorLog() {
  const [search, set] = useSearch()
  const all = search.get('acts_only') === 'false'
  const get = useGet<Paged<OpRow>>(`/admin/operator-log${qs({ acts_only: !all, page: search.get('page') })}`)
  return (
    <>
      <Title h1="내 조치 기록" sub="운영자 콘솔에서 바꾼 것과 열어 본 것의 기록이에요. 지우거나 고칠 수 없어요." action={<Refresh get={get} />} />
      <Tabs label="보기" tabs={[['acts', '조치만'], ['all', '열람 포함']]} value={all ? 'all' : 'acts'} onChange={(k) => set({ acts_only: k === 'all' ? 'false' : null })}>
      <Table search={search} set={set} get={get} rowKey={(r) => String(r.id)} minWidth={640}
        empty={<Empty title={all ? '아직 없어요' : '아직 바꾼 것이 없어요'} />}
        cols={[
          { label: '한 일', render: (r) => <span className="font-semibold">{OP_KO[r.action] ?? r.action}</span> },
          { label: '때', render: (r) => when(r.at), className: nowrap },
          { label: '대상', render: (r) => r.target_type === 'user' && r.target_id ? <A to={`/admin/members/${encodeURIComponent(r.target_id)}`}>{r.target_id}</A>
            : r.target_type === 'tenant' && r.target_id ? <A to={`/admin/workspaces/${r.target_id}`}>{r.target_id.slice(0, 8)}</A>
            : r.target_type === 'job' && r.target_id ? <A to={`/admin/jobs/${r.target_id}`}>{r.target_id.slice(0, 8)}</A> : (r.target_id ?? '—'), className: long, wide: true },
          { label: '사유', render: (r) => typeof r.detail.reason === 'string' && r.detail.reason, className: long, wide: true },
        ]} />
      </Tabs>
    </>
  )
}

type Sys = {
  status: { status: string; components: Record<string, string>; at: string }; environment: string; api_version: string; commit: string | null
  migration_head: string; migration_latest: string | null; backups: { backup: string | null; restore_check: string | null }; admins_configured: number
  signup_mode: 'open' | 'invite'; db_tables: { name: string; bytes: number }[]
  ai: { id: string; configured: boolean; resting_s: number; last_error: { code: string | number; at: string | number } | null }[]
}
const part = (state?: string) => state === 'UP' ? <Chip tone="ok">정상</Chip> : state ? <Chip tone="err">문제 있음</Chip> : <Chip>알 수 없음</Chip>
const stale = (iso: string) => Date.now() - Date.parse(iso) > 26 * 3_600_000  // the same limit as the backup alert

export function SystemPage() {
  const get = useGet<Sys>('/admin/system')
  return (
    <>
      <Title sub="열거나 새로 고칠 때 지금 상태를 한 번 확인해요." action={<Refresh get={get} />} />
      <Load get={get}>{(data) => (
        <>
          <Card title="구성 요소" action={<span className="text-[13px] text-sub">{when(data.status.at)} 확인</span>}>
            <ul className="grid grid-cols-2 gap-2 md:grid-cols-5">
              {Object.entries(STATUS_PARTS).map(([k, [name, what]]) => (
                <li key={k} title={what} className="flex flex-wrap items-center justify-between gap-1 rounded-xl bg-grey-50 px-3 py-2 text-[13px] font-semibold">{name}{part(data.status.components[k])}</li>
              ))}
            </ul>
          </Card>
          <div className="grid gap-4 md:grid-cols-2 md:gap-5">
            <Card title="버전과 가입">
              <Facts rows={[
                ['환경', data.environment], ['API 버전', data.api_version], ['커밋', data.commit ? <code>{data.commit.slice(0, 12)}</code> : '알 수 없음'],
                ['DB 구조', <span className="inline-flex flex-wrap items-center gap-2"><code>{data.migration_head}</code>{!data.migration_latest ? <Chip>코드 버전 알 수 없음</Chip>
                  : data.migration_head === data.migration_latest ? <Chip tone="ok">코드와 같음</Chip> : <Chip tone="err">코드는 {data.migration_latest}</Chip>}</span>],
                ['운영자 계정', data.admins_configured === 1 ? '1개' : <Chip tone="warn">{data.admins_configured}개</Chip>],
                ['가입 방식', <span className="inline-flex flex-wrap items-center gap-x-2">{data.signup_mode === 'open' ? '누구나 가입' : '초대·허용 목록만'}<A to="/admin/signup">가입 관리</A></span>],
              ]} />
            </Card>
            <Card title="백업">
              <Facts rows={([['마지막 백업', data.backups.backup], ['복원 점검', data.backups.restore_check]] as const).map(([k, at], i) =>
                [k, !at ? <Chip tone="warn">기록 없음</Chip> : <span className="inline-flex flex-wrap items-center gap-2">{when(at)}{i === 0 && stale(at) && <Chip tone="err">26시간 넘음</Chip>}</span>])} />
            </Card>
            <Card title="무료 AI">
              <ul className="grid gap-2 text-[14px]">
                {data.ai.filter((a) => a.configured).map((a) => (
                  <li key={a.id} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-0.5">
                    <span className="font-semibold">{a.id}</span>
                    {a.resting_s > 0 ? <Chip tone="warn">쉬는 중 · {num(Math.ceil(a.resting_s))}초 남음</Chip> : <Chip tone="blue">키 있음</Chip>}
                    {a.last_error && <span className="w-full text-[13px] text-sub">마지막 오류 <code className="text-err">{a.last_error.code}</code> · {when(a.last_error.at)}</span>}
                  </li>
                ))}
                {data.ai.some((a) => !a.configured) && <li className="text-sub">키 없음 · {data.ai.filter((a) => !a.configured).map((a) => a.id).join(', ')}</li>}
              </ul>
              <p className="mt-3 text-[12px] text-sub">서버가 켜진 뒤의 기록만 보여요. 여기서 따로 호출해 확인하지는 않아요.</p>
            </Card>
            <Card title="큰 테이블 10개">
              <ul className="grid gap-1.5 text-[13px] tabular-nums">
                {data.db_tables.map((t) => <li key={t.name} className="flex justify-between gap-3"><code className="min-w-0 break-all">{t.name}</code><span className="shrink-0 text-sub">{bytes(t.bytes)}</span></li>)}
              </ul>
            </Card>
          </div>
        </>
      )}</Load>
    </>
  )
}
