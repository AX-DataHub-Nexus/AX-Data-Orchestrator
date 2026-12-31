import { useCallback, useEffect, useState } from 'react'
import { api, download, type Device, type Me } from '../lib/api'
import { deleteAccount, logout } from '../lib/auth'
import { Dialog, dialogFooter } from '../lib/dialog'
import { Icon } from '../lib/icons'
import { btn, Card, Chip, ErrorBox, input, PageTitle, Skeleton } from '../lib/ui'

const when = (s: number | null) => (s ? new Date(s * 1000).toLocaleString('ko-KR', { month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '-')
const name = (d: Device) => [d.os && d.os !== 'Other' ? `${d.os} ${d.os_version && d.os_version !== 'Unknown' ? d.os_version : ''}`.trim() : null,
  d.device && d.device !== 'Other' ? d.device : null].filter(Boolean).join(' · ') || '알 수 없는 기기'
const browser = (b: string | null) => (b && !b.startsWith('Other') ? b.replace('/', ' ') : '알 수 없는 브라우저')

type End = { id: string; label: string; current: boolean }

export function Security({ tenant, wsName }: { tenant: string; wsName: string }) {
  const [devices, setDevices] = useState<Device[] | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [end, setEnd] = useState<End | null>(null)
  const [busy, setBusy] = useState(false)
  const load = useCallback(() => api<Device[]>('/me/devices').then(setDevices, setError), [])
  useEffect(() => { void load() }, [load])

  const finish = async () => {
    if (!end) return
    setBusy(true)
    try {
      await api(`/me/sessions/${encodeURIComponent(end.id)}`, { method: 'DELETE' })
      if (end.current) return void logout()
      setEnd(null)
      void load()
    } catch (err) { setError(err); setEnd(null) } finally { setBusy(false) }
  }
  const sessions = (devices?.flatMap((d) => d.sessions.map((s) => ({ d, s }))) ?? [])
    .sort((a, b) => Number(b.s.current) - Number(a.s.current) || (b.s.last_access ?? 0) - (a.s.last_access ?? 0))

  return (
    <>
      <PageTitle title="보안 · 기기 관리" sub="내 계정으로 로그인된 기기예요. 모르는 기기가 있으면 로그아웃하세요." />
      <ErrorBox error={error} onRetry={devices ? undefined : () => { setError(null); void load() }} />
      <Card title={`로그인된 기기${devices ? ` ${sessions.length}개` : ''}`}>
        {!devices && !error && <Skeleton className="h-20" count={2} />}
        {devices && sessions.length === 0 && <p className="text-[15px] text-sub">로그인된 기기 정보를 받지 못했어요. 잠시 후 다시 열어 주세요.</p>}
        <ul className="grid gap-2">
          {sessions.map(({ d, s }, i) => (
            <li key={s.id} style={{ '--i': i } as React.CSSProperties} className="rise flex flex-wrap items-center gap-3 rounded-xl border border-grey-200 p-4">
              <span className="grid size-10 shrink-0 place-items-center rounded-lg border border-grey-200 bg-grey-50 text-body"><Icon name={d.mobile ? 'key' : 'box'} className="size-5" /></span>
              <div className="min-w-0 flex-1 max-sm:basis-[calc(100%-52px)]">
                <p className="flex flex-wrap items-center gap-2 text-[15px] font-semibold">
                  <span className="min-w-0 break-words">{name(d)}</span>{s.current && <Chip tone="blue">지금 이 기기</Chip>}
                </p>
                <p className="break-words text-[13px] tabular-nums text-sub">{browser(s.browser)} · IP {s.ip ?? '-'} · 마지막 사용 {when(s.last_access)}</p>
                <p className="text-[13px] tabular-nums text-sub">로그인 {when(s.started)} · 만료 {when(s.expires)}</p>
              </div>
              <button className={`${btn(s.current ? 'grey' : 'weak', 'sm')} max-sm:ml-[52px]`} onClick={() => setEnd({ id: s.id, label: name(d), current: s.current })}>로그아웃</button>
            </li>
          ))}
        </ul>
      </Card>
      <Card title="로그인 방법">
        <div className="grid gap-3 text-[15px]">
          <p className="flex items-start gap-2"><Icon name="shield" className="mt-0.5 size-4 shrink-0 text-primary" /><span className="min-w-0">구글 계정으로만 로그인해요. 비밀번호와 2단계 인증은 구글 계정 설정에서 관리해요.</span></p>
          <p className="flex items-start gap-2"><Icon name="lock" className="mt-0.5 size-4 shrink-0 text-primary" /><span className="min-w-0">로그인 상태는 스크립트가 읽을 수 없는 보안 쿠키(HttpOnly)로만 유지되고, 30분 동안 쓰지 않거나 10시간이 지나면 끝나요.</span></p>
          <div className="flex flex-wrap gap-2 pt-1">
            <a className={btn('grey', 'sm')} href="https://myaccount.google.com/security" target="_blank" rel="noreferrer">구글 보안 설정</a>
          </div>
        </div>
      </Card>
      <Dialog open={!!end} onClose={() => setEnd(null)} title="이 기기를 로그아웃할까요?">
        <p className="text-[15px] text-body">{end?.current ? '지금 쓰고 있는 기기예요. 로그아웃하면 다시 로그인해야 해요.' : `${end?.label}에서 바로 로그아웃돼요. 다시 쓰려면 그 기기에서 새로 로그인해야 해요.`}</p>
        <div className={dialogFooter}>
          <button className={btn('grey')} onClick={() => setEnd(null)}>취소</button>
          <button className={btn('danger')} disabled={busy} onClick={() => void finish()}>로그아웃</button>
        </div>
      </Dialog>
      <Notifications tenant={tenant} wsName={wsName} />
      <MyData />
      <DeleteAccount />
    </>
  )
}

// M3: optional mail for this workspace (GET/PUT /me/notifications). Security and invitation mails always go out.
function Notifications({ tenant, wsName }: { tenant: string; wsName: string }) {
  const [on, setOn] = useState<boolean | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  useEffect(() => {
    api<{ job_failures: boolean }>('/me/notifications', { tenant }).then((r) => setOn(r.job_failures), setError)
  }, [tenant])
  const set = async (v: boolean) => {
    setBusy(true); setError(null)
    try { setOn((await api<{ job_failures: boolean }>('/me/notifications', { tenant, method: 'PUT', body: JSON.stringify({ job_failures: v }) })).job_failures) }
    catch (e) { setError(e) } finally { setBusy(false) }
  }
  return (
    <Card title={`알림 메일 · ${wsName}`}>
      <div className="grid gap-3">
        <label className="flex min-h-11 items-center gap-3 text-[15px] text-body">
          <input type="checkbox" className="size-5 accent-primary" checked={!!on} disabled={on === null || busy} onChange={(e) => void set(e.target.checked)} />
          <span>수집·가공 작업이 실패하면 메일로 알려 주세요</span>
        </label>
        <p className="text-[13px] text-sub">이 워크스페이스에만 적용돼요. 초대, 보안, 키 만료, 삭제 안내 메일은 끌 수 없어요.</p>
        <ErrorBox error={error} />
      </div>
    </Card>
  )
}

// M2: the person's own data as a JSON file (GET /me/export, 3 an hour).
function MyData() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const get = async () => {
    setBusy(true); setError(null)
    try { await download('/me/export', null, 'nexus-my-data.json') } catch (e) { setError(e) } finally { setBusy(false) }
  }
  return (
    <Card title="내 데이터 내려받기">
      <div className="grid gap-3">
        <p className="text-[14px] leading-relaxed text-sub">내 계정 정보, 약관 동의 기록, 로그인 기기, 속한 워크스페이스, 내가 한 활동 기록을 JSON 파일로 받아요. 한 시간에 3번까지 받을 수 있어요.</p>
        <div><button className={btn('grey', 'sm')} disabled={busy} onClick={() => void get()}><Icon name="download" />{busy ? '준비하는 중…' : '내 데이터 내려받기'}</button></div>
        <ErrorBox error={error} />
      </div>
    </Card>
  )
}

// Removes the user's memberships and sessions (DELETE /me). The Google account stays the user's. Sole owners act first.
function DeleteAccount() {
  const [open, setOpen] = useState(false)
  const [me, setMe] = useState<Me | null>(null)
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const start = async () => {
    setOpen(true); setError(null); setTyped('')
    try { setMe(await api<Me>('/me')) } catch (e) { setError(e) }
  }
  const owned = (me?.memberships ?? []).filter((m) => m.role === 'owner' && m.state !== 'DELETION_SCHEDULED')
  const scheduled = (me?.memberships ?? []).filter((m) => m.role === 'owner' && m.state === 'DELETION_SCHEDULED')
  const submit = async () => {
    setBusy(true); setError(null)
    try { await api('/me', { method: 'DELETE' }); await deleteAccount() } catch (e) { setError(e); setBusy(false) }
  }
  return (
    <>
      <Card className="border-err/25!">
        <div className="flex flex-wrap items-center gap-4">
          <div className="min-w-0 flex-1">
            <p className="text-[16px] font-bold text-ink">계정 삭제</p>
            <p className="mt-1 text-[14px] leading-relaxed text-sub">모든 워크스페이스에서 나가고 이 서비스의 계정 정보를 지워요. 되돌릴 수 없어요.</p>
          </div>
          <button className={btn('danger')} onClick={() => void start()}>계정 삭제</button>
        </div>
      </Card>
      <Dialog open={open} onClose={() => setOpen(false)} title="계정을 삭제할까요?">
        <div className="grid gap-4">
          {owned.length > 0 && (
            <div className="rounded-2xl bg-warn-weak px-4 py-3 text-[14px] leading-relaxed text-body">
              <p className="font-semibold text-warn">먼저 정리할 워크스페이스가 있어요</p>
              <p className="mt-1">혼자 소유자인 워크스페이스는 다른 멤버를 소유자로 정하거나 멤버 화면에서 워크스페이스를 삭제해야 해요: {owned.map((m) => m.name).join(', ')}</p>
            </div>
          )}
          <ul className="grid gap-1.5 rounded-2xl bg-err-weak px-4 py-3 text-[14px] leading-relaxed text-body">
            <li>· 속한 모든 워크스페이스에서 나가요.</li>
            {scheduled.length > 0 && <li>· 삭제 예정인 {scheduled.map((m) => m.name).join(', ')}은(는) 더 이상 복구할 수 없게 돼요.</li>}
            <li>· 모든 기기에서 로그아웃돼요. 구글 계정은 지워지지 않아요.</li>
            <li>· 결제 기록과 활동 기록은 법에 따라 보관하고, 이름 대신 식별 번호로만 남아요.</li>
          </ul>
          <label className="grid gap-2">
            <span className="text-[15px] font-semibold">확인을 위해 <b>탈퇴</b>라고 입력해 주세요</span>
            <input className={input} value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="탈퇴" autoComplete="off" />
          </label>
          <ErrorBox error={error} />
        </div>
        <div className={dialogFooter}>
          <button className={btn('grey', 'lg')} onClick={() => setOpen(false)}>취소</button>
          <button className={btn('danger', 'lg')} disabled={typed !== '탈퇴' || busy} onClick={() => void submit()}>{busy ? '처리 중…' : '계정 삭제'}</button>
        </div>
      </Dialog>
    </>
  )
}
