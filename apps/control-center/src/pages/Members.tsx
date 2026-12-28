import { useCallback, useEffect, useState } from 'react'
import { api, type Invitation, type Member, type Role } from '../lib/api'
import { Dialog, dialogFooter } from '../lib/dialog'
import { Avatar, btn, Card, Chip, ErrorBox, input, PageTitle, ROLE_KO, Skeleton } from '../lib/ui'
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
  const manager = role === 'owner' || role === 'admin'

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
      <PageTitle title="멤버" sub="함께 쓸 팀원을 초대하고 역할을 정해요." />
      <ErrorBox error={error} onRetry={members ? undefined : () => void load()} />

      {manager && (
        <Card title="팀원 초대하기">
          <form className="flex flex-col gap-2 sm:flex-row" onSubmit={(e) => {
            e.preventDefault()
            void run(async () => {
              await api('/invitations', { tenant, method: 'POST', body: JSON.stringify({ email, role: inviteRole }) })
              setSent(email)
              setEmail('')
            })
          }}>
            <label className="sr-only" htmlFor="invite-email">초대할 이메일</label>
            <input id="invite-email" type="email" required placeholder="초대할 사람의 이메일" className={`${input} flex-1`}
              value={email} onChange={(e) => { setEmail(e.target.value); setSent(null) }} />
            <Select label="역할" size="lg" className="w-full sm:w-36" value={inviteRole} onChange={(v) => setInviteRole(v as Role)}
              options={ASSIGNABLE[role].filter((r) => r !== 'owner').map((r) => ({ value: r, label: ROLE_KO[r] }))} />
            <button className={btn('primary', 'lg')} disabled={busy} aria-busy={busy}>초대하기</button>
          </form>
          {sent && <p role="status" className="mt-3 text-[14px] font-medium text-ok">{sent}님에게 초대 메일을 보냈어요.</p>}
          {invites.length > 0 && (
            <ul className="mt-6 divide-y divide-grey-100 border-t border-grey-200 pt-1">
              {invites.map((i) => (
                <li key={i.id} className="flex items-center gap-3 py-2.5">
                  <span className="min-w-0 flex-1 truncate text-[15px] font-medium">{i.email}</span>
                  <Chip>{ROLE_KO[i.role]}</Chip>
                  <span className="hidden text-[13px] tabular-nums text-sub sm:inline">{new Date(i.expires_at).toLocaleDateString('ko-KR', { month: 'long', day: 'numeric' })}까지</span>
                  <button className={btn('grey', 'sm')} onClick={() => run(() => api(`/invitations/${i.id}`, { tenant, method: 'DELETE' }))}>취소</button>
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}

      <Card title={members ? `멤버 ${members.length}명` : '멤버'}>
        {!members && !error && <Skeleton className="h-16" count={3} />}
        {members?.length === 1 && manager && <p className="mb-3 rounded-xl border border-grey-200 bg-grey-50 px-4 py-3 text-[14px] text-sub">아직 혼자예요. 위에서 팀원을 초대하면 데이터 연결과 에이전트를 함께 쓸 수 있어요.</p>}
        <ul className="-mx-2 divide-y divide-grey-100">
          {(members ?? []).map((m) => {
            const self = m.user_sub === me
            const editable = ASSIGNABLE[role].includes(m.role)
            return (
              <li key={m.user_sub} className="flex items-center gap-3 px-2 py-3">
                <Avatar text={m.email ?? '?'} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[15px] font-semibold">{m.email ?? m.user_sub}{self && <span className="ml-1.5 text-[14px] font-medium text-sub">(나)</span>}</span>
                  <span className="block text-[13px] tabular-nums text-sub">{new Date(m.created_at).toLocaleDateString('ko-KR', { year: 'numeric', month: 'long', day: 'numeric' })} 참여</span>
                </span>
                {editable ? (
                  <Select label={`${m.email} 역할`} size="sm" className="w-28" value={m.role}
                    onChange={(v) => {
                      if (v === 'owner' && !window.confirm('소유자 권한을 주면 이 사람도 워크스페이스를 삭제할 수 있어요. 계속할까요?')) return
                      void run(() => api(`/members/${m.user_sub}`, { tenant, method: 'PATCH', body: JSON.stringify({ role: v }) }), m.user_sub === me)
                    }}
                    options={ASSIGNABLE[role].map((r) => ({ value: r, label: ROLE_KO[r] }))} />
                ) : <Chip>{ROLE_KO[m.role]}</Chip>}
                {(self || editable) && <button className={btn('grey', 'sm')} onClick={() => setRemoving(m)}>{self ? '나가기' : '내보내기'}</button>}
              </li>
            )
          })}
        </ul>
      </Card>

      <Dialog open={!!removing} onClose={() => setRemoving(null)}
        title={removing?.user_sub === me ? '이 워크스페이스에서 나갈까요?' : `${removing?.email}님을 내보낼까요?`}>
        <p className="text-[16px] leading-relaxed text-body">다시 들어오려면 초대를 받아야 해요.</p>
        <div className={dialogFooter}>
          <button className={btn('grey', 'lg')} onClick={() => setRemoving(null)}>취소</button>
          <button className={btn('primary', 'lg')} onClick={() => {
            const m = removing!
            setRemoving(null)
            void run(() => api(`/members/${m.user_sub}`, { tenant, method: 'DELETE' }), m.user_sub === me)
          }}>{removing?.user_sub === me ? '나가기' : '내보내기'}</button>
        </div>
      </Dialog>
      {role === 'owner' && <DeleteWorkspace tenant={tenant} slug={slug} onDone={onChanged} />}
    </>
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
