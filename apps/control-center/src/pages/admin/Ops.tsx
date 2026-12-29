import { useState } from 'react'
import { Dialog } from '../../lib/dialog'
import { ACTION_KO, STATUS_PARTS } from '../../lib/labels'
import { btn, Card, Chip, ErrorBox, inputMd, PageTitle, Skeleton } from '../../lib/ui'
import { A, Facts, JOB_KO, jobTone, Meter, NoRows, num, post, qs, ReasonDialog, Table, useGet, useSearch, when, type Action, type Paged } from './kit'

type Job = { id: string; tenant_id: string; slug: string; kind: string; state: string; attempt: number; max_attempts: number; error_code: string | null; created_at: string; updated_at: string }
type JobDetail = Job & { trace_id: string | null; next_attempt_at: string; cancellable: boolean; history: { from_state: string; to_state: string; reason_code: string | null; actor_id: string | null; created_at: string }[] }
const select = 'h-12 rounded-[14px] border border-field bg-white px-3 text-[15px]'
const GROUP_KO = { failed: '실패 · 시간 초과', running: '진행 · 대기', done: '완료 · 취소' }

export function Jobs() {
  const [search, set] = useSearch()
  const p = { group: search.get('group'), kind: search.get('kind'), tenant: search.get('tenant') }
  const { data, error, reload } = useGet<Paged<Job>>(`/admin/jobs${qs({ ...p, page: search.get('page') })}`)
  const [kind, setKind] = useState(p.kind ?? '')
  return (
    <>
      <PageTitle title="작업" sub="모든 워크스페이스의 작업이에요. 오류는 코드만 보여요(내용·결과는 안 보여요). 실패한 작업은 상태 머신상 끝난 상태라 다시 실행할 수 없어요." />
      <div className="flex flex-wrap items-end gap-3">
        <label className="grid gap-1 text-[13px] font-semibold text-sub">상태
          <select className={select} value={p.group ?? ''} onChange={(e) => set({ group: e.target.value })}>
            <option value="">전체</option>{Object.entries(GROUP_KO).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); set({ kind: kind.trim() }) }}>
          <label className="grid gap-1 text-[13px] font-semibold text-sub">종류<input className={`${inputMd} w-[200px]`} placeholder="예: dataset.ingest" value={kind} maxLength={60} onChange={(e) => setKind(e.target.value)} /></label>
          <button className={btn('grey')} type="submit">적용</button>
        </form>
        {p.tenant && <button className={btn('grey', 'sm')} onClick={() => set({ tenant: null })}>워크스페이스 필터 지우기</button>}
      </div>
      <Table search={search} set={set} data={data} error={error} reload={reload} rowKey={(r) => r.id}
        empty={<NoRows filtered={!!(p.group || p.kind || p.tenant)} onClear={() => { setKind(''); set({ group: null, kind: null, tenant: null }) }} />}
        cols={[
          { label: '종류', render: (r) => <A to={`/admin/jobs/${r.id}`}>{r.kind}</A> },
          { label: '워크스페이스', render: (r) => <A to={`/admin/workspaces/${r.tenant_id}`} className="hover:underline">{r.slug}</A> },
          { label: '상태', render: (r) => <Chip tone={jobTone(r.state)}>{JOB_KO[r.state] ?? r.state}</Chip> },
          { label: '오류 코드', render: (r) => r.error_code ? <code className="text-[12px] text-err">{r.error_code}</code> : '—' },
          { label: '시도', render: (r) => `${r.attempt}/${r.max_attempts}` },
          { label: '바뀐 때', render: (r) => when(r.updated_at) },
        ]} />
    </>
  )
}

export function JobDetailPage({ id }: { id: string }) {
  const { data, error, reload } = useGet<JobDetail>(`/admin/jobs/${id}`)
  const [action, setAction] = useState<Action | null>(null)
  if (error) return <><PageTitle title="작업" /><ErrorBox error={error} onRetry={reload} /></>
  if (!data) return <div role="status" aria-label="불러오는 중이에요"><Skeleton className="h-40" count={2} /></div>
  return (
    <>
      <PageTitle title={data.kind} sub={<Chip tone={jobTone(data.state)}>{JOB_KO[data.state] ?? data.state}</Chip>}
        action={data.cancellable
          ? <button className={btn('danger', 'sm')} onClick={() => setAction({ title: `${data.kind} 작업 취소`, body: '아직 시작하지 않은 작업을 취소해요. 워크스페이스 활동 기록에도 남아요.', ok: '취소', tone: 'danger', done: '작업을 취소했어요', run: (reason) => post(`/admin/jobs/${id}/cancel`, { reason }) })}>작업 취소</button>
          : <span className="text-[12px] text-sub">시작했거나 끝난 작업은 취소할 수 없어요</span>} />
      <Card title="정보">
        <Facts rows={[
          ['워크스페이스', <A to={`/admin/workspaces/${data.tenant_id}`}>{data.slug}</A>], ['오류 코드', data.error_code ? <code className="text-err">{data.error_code}</code> : '—'],
          ['시도', `${data.attempt}/${data.max_attempts}`], ['만든 때', when(data.created_at)], ['바뀐 때', when(data.updated_at)],
          ['다음 시도', when(data.next_attempt_at)], ['추적 ID', data.trace_id ? <code className="text-[12px]">{data.trace_id}</code> : '—'], ['작업 ID', <code className="text-[12px]">{data.id}</code>],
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
      <ReasonDialog action={action} onClose={(changed) => { setAction(null); if (changed) reload() }} />
    </>
  )
}

type Mail = { cap: number; days: { day: string; n: number }[]; today_by_kind: Record<string, number>; recent: { at: number; kind: string; n: number }[]; summary: { sent_today: number; workspaces_at_optional_cap: number } | null }
const KIND_KO: Record<string, string> = { invitation: '초대', notice: '알림' }

export function MailPage() {
  const { data, error, reload } = useGet<Mail>('/admin/mail')
  const max = Math.max(data?.cap ?? 300, ...(data?.days.map((d) => d.n) ?? [0]))
  return (
    <>
      <PageTitle title="메일" sub="Brevo 무료는 하루 300명(받는 사람 수 기준)이에요. 받는 사람 주소와 본문은 저장하지 않아요." action={<button className={btn('grey', 'sm')} onClick={reload}>새로 고침</button>} />
      <ErrorBox error={error} onRetry={reload} />
      {!data && !error && <Card><Skeleton className="h-12" count={4} /></Card>}
      {data && (
        <>
          <Card title="오늘">
            <div className="grid gap-3">
              <Meter label="오늘 보낸 메일" used={data.days.at(-1)?.n ?? 0} cap={data.cap} />
              <p className="flex flex-wrap gap-2 text-[14px]">{Object.entries(data.today_by_kind).map(([k, n]) => <Chip key={k}>{KIND_KO[k] ?? k} {num(n)}</Chip>)}{!Object.keys(data.today_by_kind).length && <span className="text-sub">오늘 보낸 메일이 없어요.</span>}</p>
              {!!data.summary?.workspaces_at_optional_cap && <p className="text-[14px] text-warn">오늘 알림 메일 한도에 닿은 워크스페이스 {data.summary.workspaces_at_optional_cap}곳</p>}
            </div>
          </Card>
          <Card title="최근 14일">
            <ul className="grid gap-1.5">
              {data.days.map((d) => (
                <li key={d.day} className="grid grid-cols-[52px_1fr_48px] items-center gap-2 text-[13px] tabular-nums">
                  <span className="text-sub">{d.day.slice(5)}</span>
                  <span className="h-2 overflow-hidden rounded-full bg-grey-100"><span className={`block h-full rounded-full ${d.n >= data.cap * 0.8 ? 'bg-err' : 'bg-primary'}`} style={{ width: `${(100 * d.n) / max}%` }} /></span>
                  <span className="text-right">{num(d.n)}</span>
                </li>
              ))}
            </ul>
          </Card>
          <Card title="최근 보낸 메일 (최대 50건)">
            {data.recent.length === 0 ? <p className="text-[14px] text-sub">기록이 없어요. (이 기능 배포 뒤부터 쌓여요)</p> : (
              <ul className="divide-y divide-grey-100">{data.recent.map((r, i) => (
                <li key={i} className="flex justify-between gap-3 py-2 text-[14px]"><span>{KIND_KO[r.kind] ?? r.kind} · 받는 사람 {r.n}명</span><span className="tabular-nums text-sub">{when(r.at)}</span></li>
              ))}</ul>
            )}
          </Card>
        </>
      )}
    </>
  )
}

type Ev = { id: number; tenant_id: string; slug: string; seq: number; occurred_at: string; actor_sub: string | null; action: string; target_type: string | null; target_id: string | null; detail: Record<string, unknown>; trace_id: string | null }

export function AuditLog() {
  const [search, set] = useSearch()
  const p = { tenant: search.get('tenant'), action: search.get('action'), actor: search.get('actor'), since: search.get('since'), until: search.get('until') }
  const { data, error, reload } = useGet<Paged<Ev>>(`/admin/audit${qs({ ...p, page: search.get('page') })}`)
  const [open, setOpen] = useState<Ev | null>(null)
  const [f, setF] = useState({ action: p.action ?? '', actor: p.actor ?? '' })
  return (
    <>
      <PageTitle title="감사 로그" sub="모든 워크스페이스의 활동 기록이에요. 각 워크스페이스의 기록은 해시 체인으로 묶여 있어요." />
      <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); set({ action: f.action.trim(), actor: f.actor.trim() }) }}>
        <label className="grid gap-1 text-[13px] font-semibold text-sub">동작(앞부분)<input className={`${inputMd} w-[180px]`} placeholder="예: member." value={f.action} pattern="[a-z_.]*" maxLength={60} onChange={(e) => setF({ ...f, action: e.target.value })} /></label>
        <label className="grid gap-1 text-[13px] font-semibold text-sub">누가(계정 ID)<input className={`${inputMd} w-[220px]`} value={f.actor} maxLength={255} onChange={(e) => setF({ ...f, actor: e.target.value })} /></label>
        <label className="grid gap-1 text-[13px] font-semibold text-sub">부터<input type="date" className={select} value={p.since ?? ''} onChange={(e) => set({ since: e.target.value })} /></label>
        <label className="grid gap-1 text-[13px] font-semibold text-sub">까지<input type="date" className={select} value={p.until ?? ''} onChange={(e) => set({ until: e.target.value })} /></label>
        <button className={btn('grey')} type="submit">적용</button>
        {p.tenant && <button type="button" className={btn('grey', 'sm')} onClick={() => set({ tenant: null })}>워크스페이스 필터 지우기</button>}
      </form>
      <Table search={search} set={set} data={data} error={error} reload={reload} rowKey={(r) => String(r.id)}
        empty={<NoRows filtered={Object.values(p).some(Boolean)} onClear={() => { setF({ action: '', actor: '' }); set({ tenant: null, action: null, actor: null, since: null, until: null }) }} />}
        cols={[
          { label: '때', render: (r) => when(r.occurred_at) },
          { label: '동작', render: (r) => <button type="button" className="text-left font-semibold text-primary-text hover:underline" onClick={() => setOpen(r)}>{ACTION_KO[r.action] ?? r.action}</button> },
          { label: '워크스페이스', render: (r) => <button type="button" className="hover:underline" onClick={() => set({ tenant: r.tenant_id })}>{r.slug}</button> },
          { label: '누가', render: (r) => r.actor_sub ? (r.actor_sub.includes(':') && !r.actor_sub.startsWith('operator:') && !r.actor_sub.startsWith('system:') && !r.actor_sub.startsWith('token:')
            ? <A to={`/admin/members/${encodeURIComponent(r.actor_sub)}`} className="font-mono text-[12px] text-primary-text hover:underline">{r.actor_sub}</A> : <span className="font-mono text-[12px]">{r.actor_sub}</span>) : '—', className: 'break-all' },
        ]} />
      <Dialog open={!!open} onClose={() => setOpen(null)} title={open ? ACTION_KO[open.action] ?? open.action : ''}>
        {open && <Facts rows={[
          ['동작', <code>{open.action}</code>], ['때', when(open.occurred_at)], ['워크스페이스', <A to={`/admin/workspaces/${open.tenant_id}`}>{open.slug}</A>],
          ['순번', `#${open.seq}`], ['누가', open.actor_sub ?? '—'], ['대상', open.target_type ? `${open.target_type} ${open.target_id ?? ''}` : '—'],
          ['추적 ID', open.trace_id ?? '—'], ['세부', <pre className="whitespace-pre-wrap break-all rounded-lg bg-grey-50 p-2 font-mono text-[12px]">{JSON.stringify(open.detail, null, 2)}</pre>],
        ]} />}
      </Dialog>
    </>
  )
}

type OpRow = { id: number; at: string; operator_sub: string; action: string; target_type: string | null; target_id: string | null; detail: Record<string, unknown>; trace_id: string | null }
const OP_KO: Record<string, string> = {
  'member.listed': '회원 목록을 열었어요', 'workspace.listed': '워크스페이스 목록을 열었어요', 'audit.listed': '감사 로그를 열었어요', 'waitlist.listed': '가입 관리를 열었어요',
  'member.viewed': '회원 상세를 열었어요', 'member.sessions_revoked': '회원 세션을 종료했어요', 'member.unblocked': '계정 차단을 해제했어요', 'workspace.viewed': '워크스페이스 상세를 열었어요',
  'workspace.suspended': '워크스페이스를 정지했어요', 'workspace.resumed': '워크스페이스를 다시 열었어요', 'job.cancelled': '작업을 취소했어요', 'usage.exported': '사용량 CSV를 받았어요',
}

export function OperatorLog() {
  const [search, set] = useSearch()
  const { data, error, reload } = useGet<Paged<OpRow>>(`/admin/operator-log${qs({ page: search.get('page') })}`)
  return (
    <>
      <PageTitle title="운영자 기록" sub="운영자 콘솔에서 한 일과 회원·워크스페이스 상세를 연 기록이에요. 지우거나 고칠 수 없어요." />
      <Table search={search} set={set} data={data} error={error} reload={reload} rowKey={(r) => String(r.id)} minWidth={640}
        empty={<NoRows filtered={false} onClear={() => undefined} />}
        cols={[
          { label: '때', render: (r) => when(r.at) },
          { label: '한 일', render: (r) => <span className="font-semibold">{OP_KO[r.action] ?? r.action}</span> },
          { label: '대상', render: (r) => r.target_type === 'user' && r.target_id ? <A to={`/admin/members/${encodeURIComponent(r.target_id)}`}>{r.target_id}</A>
            : r.target_type === 'tenant' && r.target_id ? <A to={`/admin/workspaces/${r.target_id}`}>{r.target_id.slice(0, 8)}</A>
            : r.target_type === 'job' && r.target_id ? <A to={`/admin/jobs/${r.target_id}`}>{r.target_id.slice(0, 8)}</A> : (r.target_id ?? '—'), className: 'break-all' },
          { label: '사유', render: (r) => typeof r.detail.reason === 'string' ? r.detail.reason : '—', className: 'break-all' },
        ]} />
    </>
  )
}

type Sys = { status: { status: string; components: Record<string, string>; at: string }; environment: string; api_version: string; commit: string | null; migration_head: string; migration_latest: string | null; backups: { backup: string | null; restore_check: string | null } | null; admins_configured: number }

export function SystemPage() {
  const { data, error, reload } = useGet<Sys>('/admin/system')
  const behind = data && data.migration_latest && data.migration_head !== data.migration_latest
  return (
    <>
      <PageTitle title="시스템 상태" sub="지금 한 번 확인한 결과예요(공개 상태 페이지는 60초 캐시)." action={<button className={btn('grey', 'sm')} onClick={reload}>다시 확인</button>} />
      <ErrorBox error={error} onRetry={reload} />
      {!data && !error && <Card><Skeleton className="h-12" count={4} /></Card>}
      {data && (
        <>
          <Card title="구성 요소" action={<Chip tone={data.status.status === 'UP' ? 'ok' : 'err'}>{data.status.status === 'UP' ? '모두 정상' : '문제 있음'}</Chip>}>
            <ul className="divide-y divide-grey-100">
              {Object.entries(STATUS_PARTS).map(([k, [name, what]]) => (
                <li key={k} className="flex items-center gap-4 py-3">
                  <span className="min-w-0 flex-1"><span className="block text-[15px] font-semibold">{name}</span><span className="block text-[13px] text-sub">{what}</span></span>
                  <Chip tone={data.status.components[k] === 'UP' ? 'ok' : 'err'}>{data.status.components[k] === 'UP' ? '정상' : '문제 있음'}</Chip>
                </li>
              ))}
            </ul>
          </Card>
          <Card title="버전">
            <Facts rows={[
              ['환경', data.environment], ['API 버전', data.api_version], ['커밋', data.commit ? <code>{data.commit.slice(0, 12)}</code> : '알 수 없음 (RENDER_GIT_COMMIT 없음)'],
              ['DB 마이그레이션', <span className="inline-flex flex-wrap items-center gap-2"><code>{data.migration_head}</code>{behind ? <Chip tone="err">코드는 {data.migration_latest}: 적용 필요</Chip> : <Chip tone="ok">최신</Chip>}</span>],
              ['마지막 백업', data.backups ? when(data.backups.backup) : '알 수 없음'], ['복원 점검', data.backups ? when(data.backups.restore_check) : '알 수 없음'],
              ['운영자 계정 수', data.admins_configured === 1 ? '1 (정상)' : <Chip tone="warn">{data.admins_configured}</Chip>],
            ]} />
          </Card>
        </>
      )}
    </>
  )
}
