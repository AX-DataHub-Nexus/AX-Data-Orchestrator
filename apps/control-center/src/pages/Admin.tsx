import { useCallback, useEffect, useState } from 'react'
import { api, type Me } from '../lib/api'
import { logout } from '../lib/auth'
import { Dialog, dialogFooter } from '../lib/dialog'
import { navigate } from '../lib/nav'
import { btn, Card, Chip, Empty, ErrorBox, Field, inputMd, PageTitle, skip, Skeleton } from '../lib/ui'

// Platform operator console (ADR-0017): GET /admin/overview, only for UDCP_PLATFORM_ADMINS. Everyone else sees "없는 페이지".
type Workspace = { id: string; slug: string; state: string; created_at: string; owner_email: string | null; members: number; bytes: number }
type Signup = { user_sub: string; signed_up_at: string; email: string | null; workspaces: number }
type Overview = {
  workspaces: Workspace[]; signups_7d: Signup[]; jobs_24h: { kind: string; state: string; n: number }[]; failures_24h: number
  free_tier: { guard_on: boolean; usage: { counter: string; used: number; cap: number }[] }
  mail: { sent_today: number; cap: number; workspaces_at_optional_cap: number } | null
}
const COUNTER_KO: Record<string, string> = {
  egress_bytes: 'Render 송신량', r2_class_a: 'R2 쓰기 요청 (A)', r2_class_b: 'R2 읽기 요청 (B)', r2_storage_bytes: 'R2 저장 용량',
  firecrawl_credits: 'Firecrawl 크레딧',
}
const STATE_KO: Record<string, string> = { ACTIVE: '사용 중', SUSPENDED: '정지', DELETION_SCHEDULED: '삭제 예정' }
const bytes = (n: number) => n < 1024 ** 2 ? `${(n / 1024).toFixed(0)} KB` : n < 1024 ** 3 ? `${(n / 1024 ** 2).toFixed(1)} MB` : `${(n / 1024 ** 3).toFixed(2)} GB`
const when = (iso: string) => new Date(iso).toLocaleString('ko-KR', { dateStyle: 'short', timeStyle: 'short' })
const th = 'px-4 py-2.5 text-left text-[13px] font-semibold text-sub'
const td = 'px-4 py-3 text-[14px] tabular-nums'

function Meter({ label, used, cap, fmt = (n: number) => n.toLocaleString('ko-KR') }: { label: string; used: number; cap: number; fmt?: (n: number) => string }) {
  const pct = cap ? Math.min(100, (100 * used) / cap) : 0
  return (
    <div className="grid gap-1.5">
      <div className="flex items-baseline justify-between gap-3 text-[14px]">
        <span className="font-semibold">{label}</span>
        <span className="tabular-nums text-sub">{fmt(used)} / {fmt(cap)} · {pct.toFixed(1)}%</span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-grey-100" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct)}>
        <div className={`h-full rounded-full ${pct >= 80 ? 'bg-err' : pct >= 60 ? 'bg-warn' : 'bg-primary'}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}

export function Admin() {
  const [allowed, setAllowed] = useState<boolean | null>(null)
  const [data, setData] = useState<Overview | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [target, setTarget] = useState<Workspace | null>(null)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const load = useCallback(() => {
    setError(null)
    api<Overview>('/admin/overview').then(setData, setError)
  }, [])
  useEffect(() => {
    api<Me>('/me').then((me) => { setAllowed(!!me.platform_admin); if (me.platform_admin) load() }, setError)
  }, [load])

  const change = async () => {
    if (!target) return
    setBusy(true); setError(null)
    try {
      await api(`/admin/workspaces/${target.id}/state`, { method: 'POST', body: JSON.stringify({ state: target.state === 'SUSPENDED' ? 'ACTIVE' : 'SUSPENDED', reason }) })
      setTarget(null); setReason(''); load()
    } catch (err) { setError(err) } finally { setBusy(false) }
  }

  if (allowed === false) {
    return (
      <main id="main" className="grid min-h-screen place-items-center px-4">
        <Empty icon="lock" title="없는 페이지예요" body="주소를 다시 확인해 주세요." action={<button className={btn('grey')} onClick={() => navigate('/app')}>콘솔로 가기</button>} />
      </main>
    )
  }
  const usage = data?.free_tier.usage ?? []
  return (
    <div className="min-h-screen bg-grey-50">
      <a href="#main" className={skip}>본문으로 건너뛰기</a>
      <header className="flex h-14 items-center justify-between border-b border-grey-200 bg-white px-4 md:px-8">
        <span className="text-[15px] font-bold">Nexus 운영자 콘솔</span>
        <div className="flex gap-2">
          <button className={btn('grey', 'sm')} onClick={() => navigate('/app')}>콘솔로</button>
          <button className={btn('grey', 'sm')} onClick={() => void logout()}>로그아웃</button>
        </div>
      </header>
      <main id="main" tabIndex={-1} className="mx-auto grid max-w-[1100px] gap-6 px-4 py-6 outline-none md:px-8 md:py-10">
        <PageTitle title="서비스 현황" sub="가입한 사람, 워크스페이스, 무료 플랜 한도를 한눈에 봐요. 열 때마다 한 번 읽어요."
          action={<button className={btn('grey', 'sm')} onClick={load} disabled={!allowed}>새로 고침</button>} />
        <ErrorBox error={error} onRetry={data ? undefined : load} />
        {!data && !error && <Card><Skeleton className="h-12" count={4} /></Card>}
        {data && (
          <>
            <div className="grid gap-4 md:grid-cols-3">
              <Card title="워크스페이스"><p className="text-[28px] font-bold tabular-nums">{data.workspaces.length}</p></Card>
              <Card title="최근 7일 가입"><p className="text-[28px] font-bold tabular-nums">{data.signups_7d.length}</p></Card>
              <Card title="24시간 실패한 작업">
                <p className={`text-[28px] font-bold tabular-nums ${data.failures_24h ? 'text-err' : ''}`}>{data.failures_24h}</p>
              </Card>
            </div>

            <Card title="무료 플랜 사용량 (이번 달)" action={data.free_tier.guard_on ? <Chip tone="ok">한도 보호 켜짐</Chip> : <Chip tone="warn">한도 보호 꺼짐</Chip>}>
              <div className="grid gap-4">
                {usage.map((u) => <Meter key={u.counter} label={COUNTER_KO[u.counter] ?? u.counter} used={u.used} cap={u.cap} fmt={u.counter.endsWith('bytes') ? bytes : undefined} />)}
                {data.mail
                  ? <Meter label="오늘 보낸 메일 (Brevo)" used={data.mail.sent_today} cap={data.mail.cap} />
                  : <p className="text-[14px] text-sub">메일 카운터를 읽지 못했어요 (Valkey).</p>}
                {data.mail && data.mail.workspaces_at_optional_cap > 0 && <p className="text-[14px] text-warn">오늘 알림 메일 한도에 닿은 워크스페이스 {data.mail.workspaces_at_optional_cap}곳</p>}
                <p className="text-[13px] text-sub">Neon 컴퓨트 시간과 송신량은 앱이 볼 수 없어요. Neon 콘솔에서 주마다 확인하세요.</p>
              </div>
            </Card>

            <Card title="최근 24시간 작업">
              {data.jobs_24h.length === 0 ? <p className="text-[14px] text-sub">작업이 없어요.</p> : (
                <ul className="flex flex-wrap gap-2">
                  {data.jobs_24h.map((j) => <li key={j.kind + j.state}><Chip tone={j.state === 'FAILED' || j.state === 'TIMEOUT' ? 'err' : j.state === 'COMPLETED' ? 'ok' : 'grey'}>{j.kind} · {j.state} {j.n}</Chip></li>)}
                </ul>
              )}
            </Card>

            <Card title="최근 7일 가입자" className="overflow-x-auto">
              {data.signups_7d.length === 0 ? <p className="text-[14px] text-sub">아직 없어요.</p> : (
                <table className="w-full min-w-[560px]">
                  <thead><tr className="border-b border-grey-100"><th className={th}>이메일</th><th className={th}>가입</th><th className={th}>만든 워크스페이스</th></tr></thead>
                  <tbody className="divide-y divide-grey-100">
                    {data.signups_7d.map((s) => (
                      <tr key={s.user_sub}><td className={`${td} break-all`}>{s.email ?? <span className="text-sub">워크스페이스 없음</span>}</td><td className={td}>{when(s.signed_up_at)}</td><td className={td}>{s.workspaces}</td></tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>

            <Card title="워크스페이스" className="overflow-x-auto">
              {data.workspaces.length === 0 ? <p className="text-[14px] text-sub">아직 없어요.</p> : (
                <table className="w-full min-w-[760px]">
                  <thead><tr className="border-b border-grey-100">
                    <th className={th}>주소</th><th className={th}>만든 사람</th><th className={th}>상태</th><th className={th}>멤버</th><th className={th}>저장</th><th className={th}>만든 날</th><th className={th}><span className="sr-only">동작</span></th>
                  </tr></thead>
                  <tbody className="divide-y divide-grey-100">
                    {data.workspaces.map((w) => (
                      <tr key={w.id}>
                        <td className={`${td} font-semibold`}>{w.slug}</td>
                        <td className={`${td} break-all`}>{w.owner_email ?? '—'}</td>
                        <td className={td}><Chip tone={w.state === 'ACTIVE' ? 'ok' : w.state === 'SUSPENDED' ? 'err' : 'warn'}>{STATE_KO[w.state] ?? w.state}</Chip></td>
                        <td className={td}>{w.members}</td>
                        <td className={td}>{bytes(w.bytes)}</td>
                        <td className={td}>{when(w.created_at)}</td>
                        <td className={`${td} text-right`}>
                          {(w.state === 'ACTIVE' || w.state === 'SUSPENDED') && (
                            <button className={btn(w.state === 'ACTIVE' ? 'grey' : 'primary', 'sm')} onClick={() => { setReason(''); setTarget(w) }}>
                              {w.state === 'ACTIVE' ? '정지' : '다시 열기'}
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>
          </>
        )}
      </main>
      <Dialog open={!!target} onClose={() => setTarget(null)} title={target?.state === 'SUSPENDED' ? `${target.slug} 다시 열기` : `${target?.slug ?? ''} 정지`}>
        <p className="text-[15px] leading-relaxed text-body">
          {target?.state === 'SUSPENDED' ? '멤버가 다시 쓸 수 있어요.' : '멤버의 모든 요청과 예약 작업이 멈춰요. 데이터는 지우지 않아요.'} 사유는 활동 기록에 남아요.
        </p>
        {target && error ? <div className="mt-4"><ErrorBox error={error} /></div> : null}
        <div className="mt-4"><Field label="사유"><input className={inputMd} value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} autoFocus /></Field></div>
        <div className={dialogFooter}>
          <button type="button" className={btn('grey', 'lg')} onClick={() => setTarget(null)}>취소</button>
          <button type="button" className={btn(target?.state === 'SUSPENDED' ? 'primary' : 'danger', 'lg')} disabled={busy || !reason.trim()} onClick={() => void change()}>
            {busy ? '처리 중…' : target?.state === 'SUSPENDED' ? '다시 열기' : '정지'}
          </button>
        </div>
      </Dialog>
    </div>
  )
}
