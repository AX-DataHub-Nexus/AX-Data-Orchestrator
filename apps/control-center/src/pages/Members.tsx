import { useCallback, useEffect, useState } from 'react'
import { api, download, type Invitation, type Member, type Role } from '../lib/api'
import { Dialog, dialogFooter, useConfirm } from '../lib/dialog'
import { Avatar, btn, Card, Chip, ErrorBox, Field, input, PageTitle, ROLE_KO, Skeleton } from '../lib/ui'
import { Select } from '../lib/select'

const ASSIGNABLE: Record<Role, Role[]> = {
  owner: ['owner', 'admin', 'editor', 'viewer'], admin: ['editor', 'viewer'], editor: [], viewer: [],
}

export function Members({ tenant, role, me, slug, onChanged }: { tenant: string; role: Role; me: string; slug: string; onChanged: () => void }) {
  const [members, setMembers] = useState<Member[] | null>(null)
  const [invites, setInvites] = useState<Invitation[]>([])
  const [email, setEmail] = useState('')
  const [inviteRole, setInviteRole] = useState<Role>('viewer')
  const [error, setError] = useState<unknown>(null)
  const [sent, setSent] = useState<string | null>(null)
  const [removing, setRemoving] = useState<Member | null>(null)
  const [busy, setBusy] = useState(false)
  const [emailErr, setEmailErr] = useState<string | undefined>()
  const [removeErr, setRemoveErr] = useState<unknown>(null)
  const [ask, confirmEl] = useConfirm()
  const manager = role === 'owner' || role === 'admin'
  const checkEmail = (v: string) => (!v.trim() ? '초대할 사람의 이메일을 적어 주세요.' : !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v.trim()) ? '이메일 형식이 맞지 않아요. 예: name@company.com' : undefined)
  const invite = (to: string, r: Role) => run(async () => {
    await api('/invitations', { tenant, method: 'POST', body: JSON.stringify({ email: to, role: r }) })
    setSent(to)
    setEmail((e) => (e.trim() === to ? '' : e))  // only after it was sent: a failure keeps what was typed
  })

  const load = useCallback(async () => {
    setError(null)
    try {
      setMembers(await api<Member[]>('/members', { tenant }))
      if (manager) setInvites(await api<Invitation[]>('/invitations', { tenant }))
    } catch (err) {
      setError(err)
    }
  }, [tenant, manager])
  useEffect(() => void load(), [load])

  async function run(fn: () => Promise<unknown>, self = false) {
    if (busy) return // one change at a time: a double click must not send two invitations
    setBusy(true)
    setError(null)
    try {
      await fn()
      await load()
      if (self) onChanged() // my own role or membership changed: refresh the workspace list and my role
    } catch (err) {
      setError(err)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      {confirmEl}
      <PageTitle title="멤버" sub="함께 쓸 팀원을 초대하고 역할을 정해요." />
      <ErrorBox error={error} onRetry={members ? undefined : () => void load()} />

      {manager && (
        <Card title="팀원 초대하기">
          <form noValidate className="flex flex-col gap-2 sm:flex-row sm:items-end" onSubmit={(e) => {
            e.preventDefault()
            const bad = checkEmail(email)
            setEmailErr(bad)
            if (bad) return
            void invite(email.trim(), inviteRole)
          }}>
            <div className="min-w-0 flex-1"><Field label="초대할 이메일" error={emailErr}>
              <input type="email" autoComplete="email" placeholder="name@company.com" className={input}
                value={email} onBlur={() => email && setEmailErr(checkEmail(email))} onChange={(e) => { setEmail(e.target.value); setSent(null); if (emailErr) setEmailErr(checkEmail(e.target.value)) }} />
            </Field></div>
            <Select label="역할" size="lg" className="w-full sm:w-36" value={inviteRole} onChange={(v) => setInviteRole(v as Role)}
              options={ASSIGNABLE[role].filter((r) => r !== 'owner').map((r) => ({ value: r, label: ROLE_KO[r] }))} />
            <button className={btn('primary', 'lg')} disabled={busy} aria-busy={busy}>초대하기</button>
          </form>
          <div role="status">{sent && <p className="mt-3 text-[14px] font-medium text-ok">{sent}님에게 초대 메일을 보냈어요.</p>}</div>
          {invites.length > 0 && (
            <ul className="mt-6 divide-y divide-grey-100 border-t border-grey-200 pt-1">
              {invites.map((i) => (
                <li key={i.id} className="flex items-center gap-3 py-2.5 max-sm:flex-wrap">
                  <span className="min-w-0 flex-1 break-all text-[15px] font-medium max-sm:basis-4/5">{i.email}</span>
                  <Chip>{ROLE_KO[i.role]}</Chip>
                  <span className="hidden text-[13px] tabular-nums text-sub sm:inline">{new Date(i.expires_at).toLocaleDateString('ko-KR', { month: 'long', day: 'numeric' })}까지</span>
                  <button className={btn('grey', 'sm')} disabled={busy} aria-label={`초대 다시 보내기: ${i.email}`} onClick={() => void invite(i.email, i.role)}>다시 보내기</button>
                  <button className={btn('grey', 'sm')} disabled={busy} aria-label={`초대 취소: ${i.email}`} onClick={async () => {
                    if (await ask({ title: `${i.email}님 초대를 취소할까요?`, body: '보낸 초대 링크는 바로 쓸 수 없게 돼요.', ok: '초대 취소', tone: 'danger' }))
                      void run(() => api(`/invitations/${i.id}`, { tenant, method: 'DELETE' }))
                  }}>초대 취소</button>
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
      {!manager && <p className="rounded-[var(--radius-card)] border border-grey-200 bg-white px-5 py-4 text-[14px] text-sub">팀원 초대는 소유자나 관리자가 할 수 있어요. 필요하면 워크스페이스 소유자에게 요청해 주세요.</p>}

      <Card title={members ? `멤버 ${members.length}명` : '멤버'}>
        {!members && !error && <Skeleton className="h-16" count={3} />}
        {members?.length === 1 && manager && <p className="mb-3 rounded-xl border border-grey-200 bg-grey-50 px-4 py-3 text-[14px] text-sub">아직 혼자예요. 위에서 팀원을 초대하면 데이터 연결과 에이전트를 함께 쓸 수 있어요.</p>}
        <ul className="-mx-2 divide-y divide-grey-100">
          {(members ?? []).map((m) => {
            const self = m.user_sub === me
            const editable = ASSIGNABLE[role].includes(m.role)
            return (
              <li key={m.user_sub} className="flex items-center gap-3 px-2 py-3 max-sm:flex-wrap">
                <Avatar text={m.email ?? '?'} />
                <span className="min-w-0 flex-1 max-sm:basis-[calc(100%-48px)]">
                  <span className="block break-all text-[15px] font-semibold">{m.email ?? m.user_sub}{self && <span className="ml-1.5 text-[14px] font-medium text-sub">(나)</span>}</span>
                  <span className="block text-[13px] tabular-nums text-sub">{new Date(m.created_at).toLocaleDateString('ko-KR', { year: 'numeric', month: 'long', day: 'numeric' })} 참여</span>
                </span>
                {editable ? (
                  <Select label={`${m.email} 역할`} size="sm" className="w-28 max-sm:ml-12 max-sm:flex-1" value={m.role}
                    onChange={async (v) => {
                      // the select keeps showing the current role until this is confirmed
                      if (v === 'owner' && !(await ask({ title: `${m.email}님을 소유자로 바꿀까요?`, body: '소유자는 워크스페이스를 삭제할 수도 있어요.', ok: '소유자로 바꾸기', tone: 'danger' }))) return
                      void run(() => api(`/members/${m.user_sub}`, { tenant, method: 'PATCH', body: JSON.stringify({ role: v }) }), m.user_sub === me)
                    }}
                    options={ASSIGNABLE[role].map((r) => ({ value: r, label: ROLE_KO[r] }))} />
                ) : <Chip>{ROLE_KO[m.role]}</Chip>}
                {(self || editable) && <button className={btn('grey', 'sm')} aria-label={self ? undefined : `내보내기: ${m.email ?? m.user_sub}`} onClick={() => { setRemoveErr(null); setRemoving(m) }}>{self ? '나가기' : '내보내기'}</button>}
              </li>
            )
          })}
        </ul>
      </Card>

      <Dialog open={!!removing} onClose={() => setRemoving(null)}
        title={removing?.user_sub === me ? '이 워크스페이스에서 나갈까요?' : `${removing?.email}님을 내보낼까요?`}>
        <div className="grid gap-3">
          <p className="text-[16px] leading-relaxed text-body">다시 들어오려면 초대를 받아야 해요.</p>
          <ErrorBox error={removeErr} />
        </div>
        <div className={dialogFooter}>
          <button className={btn('grey', 'lg')} onClick={() => setRemoving(null)}>취소</button>
          <button className={btn('danger', 'lg')} disabled={busy} onClick={async () => {
            const m = removing!
            setBusy(true); setRemoveErr(null)
            try {
              await api(`/members/${m.user_sub}`, { tenant, method: 'DELETE' })
              setRemoving(null)
              await load()
              if (m.user_sub === me) onChanged()
            } catch (err) { setRemoveErr(err) } finally { setBusy(false) }  // a failure stays in the dialog
          }}>{busy ? (removing?.user_sub === me ? '나가는 중…' : '내보내는 중…') : removing?.user_sub === me ? '나가기' : '내보내기'}</button>
        </div>
      </Dialog>
      {role === 'owner' && <ExportWorkspace tenant={tenant} slug={slug} />}
      {role === 'owner' && <DeleteWorkspace tenant={tenant} slug={slug} onDone={onChanged} />}
    </>
  )
}

// M2, owner only: the workspace's definitions as JSON (GET /tenants/current/export). Row data has its own CSV download.
function ExportWorkspace({ tenant, slug }: { tenant: string; slug: string }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const get = async () => {
    setBusy(true); setError(null)
    try { await download('/tenants/current/export', tenant, `nexus-${slug}.json`) } catch (e) { setError(e) } finally { setBusy(false) }
  }
  return (
    <Card title="워크스페이스 내보내기">
      <div className="grid gap-3">
        <p className="text-[14px] leading-relaxed text-sub">멤버, 연결(키 제외), 데이터셋, 파이프라인 설정을 JSON 파일로 받아요. 데이터셋의 행 데이터는 각 데이터셋에서 CSV로 받아요. 한 시간에 3번까지 받을 수 있어요.</p>
        <div><button className={btn('grey', 'sm')} disabled={busy} onClick={() => void get()}>{busy ? '준비하는 중…' : '워크스페이스 내보내기'}</button></div>
        <ErrorBox error={error} />
      </div>
    </Card>
  )
}

// Owner only. Closes the workspace now; the data is purged after 7 days unless an owner restores it (tenants.py).
function DeleteWorkspace({ tenant, slug, onDone }: { tenant: string; slug: string; onDone: () => void }) {
  const [open, setOpen] = useState(false)
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const close = () => { setOpen(false); setTyped(''); setError(null) }
  const submit = async () => {
    setBusy(true); setError(null)
    try { await api('/tenants/current/delete', { tenant, method: 'POST', body: JSON.stringify({ confirm: typed }) }); close(); onDone() }
    catch (e) { setError(e) } finally { setBusy(false) }
  }
  return (
    <>
      <Card className="border-err/25!">
        <div className="flex flex-wrap items-center gap-4">
          <div className="min-w-0 flex-1">
            <p className="text-[16px] font-bold text-ink">워크스페이스 삭제</p>
            <p className="mt-1 text-[14px] leading-relaxed text-sub">바로 닫히고 7일 뒤에 연결, 키, 데이터셋, 멤버가 모두 지워져요. 7일 안에는 복구할 수 있어요.</p>
          </div>
          <button className={btn('danger')} onClick={() => setOpen(true)}>삭제하기</button>
        </div>
      </Card>
      <Dialog open={open} onClose={close} title="워크스페이스를 삭제할까요?">
        <div className="grid gap-4">
          <ul className="grid gap-1.5 rounded-2xl bg-err-weak px-4 py-3 text-[14px] leading-relaxed text-body">
            <li>· 지금부터 아무도 이 워크스페이스를 쓸 수 없어요.</li>
            <li>· 남은 크레딧은 복구하면 그대로 남아 있어요.</li>
            <li>· 7일 뒤 연결 정보, 저장한 키, 가져온 데이터, 멤버가 지워지고 되돌릴 수 없어요.</li>
            <li>· 결제 기록과 활동 기록은 법에 따라 보관해요.</li>
          </ul>
          <label className="grid gap-2">
            <span className="text-[15px] font-semibold">확인을 위해 <code className="rounded bg-grey-100 px-1.5 py-0.5 text-[14px]">{slug}</code>를 입력해 주세요</span>
            <input className={input} value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={slug} autoComplete="off" spellCheck={false} />
          </label>
          <ErrorBox error={error} />
        </div>
        <div className={dialogFooter}>
          <button className={btn('grey', 'lg')} onClick={close}>취소</button>
          <button className={btn('danger', 'lg')} disabled={typed !== slug || busy} onClick={() => void submit()}>{busy ? '삭제 예약 중…' : '삭제 예약'}</button>
        </div>
      </Dialog>
    </>
  )
}
