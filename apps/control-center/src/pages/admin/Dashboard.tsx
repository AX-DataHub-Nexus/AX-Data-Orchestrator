import type { ReactNode } from 'react'
import { STATUS_PARTS } from '../../lib/labels'
import { Chip, type Tone } from '../../lib/ui'
import { A, bytes, Card, JOB_KO, jobTone, kstDay, Load, Meter, num, Refresh, Title, useGet, when } from './kit'

type Counter = { counter: string; used: number; cap: number }
type Alert = { kind: 'meter'; counter: string; pct: number } | { kind: 'failed_spike'; n: number; avg: number } | { kind: 'valkey_down' }
  | { kind: 'component_down'; component: string } | { kind: 'migration_mismatch'; head: string | null; latest: string | null }
  | { kind: 'backup_stale'; at: string | null } | { kind: 'mail_failed'; n: number } | { kind: 'blocks_new'; n: number }
type Overview = {
  kpis: { members: number; new_7d: number; new_30d: number; workspaces: number; workspaces_active: number; workspaces_used_7d: number; failed_24h: number; failed_prev_7d: number }
  signups_daily: { day: string; n: number }[]
  jobs_24h: { kind: string; state: string; n: number }[]
  free_tier: { guard_on: boolean; usage: Counter[] }
  mail: { sent_today: number; cap: number; workspaces_at_optional_cap: number } | null
  neon: { status: 'ok' | 'off' | 'error'; usage: Counter[] }
  status: { status: string; components: Record<string, string>; at: string }
  alerts: Alert[]
}
const COUNTER_KO: Record<string, string> = {
  egress_bytes: 'Render 송신량', r2_class_a: 'R2 쓰기 요청 (A)', r2_class_b: 'R2 읽기 요청 (B)', r2_storage_bytes: 'R2 저장 용량 (현재)', firecrawl_credits: 'Firecrawl 크레딧', mail: '오늘 보낸 메일 (Brevo, 받는 사람 수)',
  neon_compute_seconds: 'Neon 컴퓨트 (CU-시간)', neon_transfer_bytes: 'Neon 송신량', neon_storage_bytes: 'Neon DB 크기 (현재)',
}
// where to look when a meter is high; the rest open the usage table on its default order
const COUNTER_TO: Record<string, string> = {
  mail: '/admin/mail', r2_class_a: '/admin/usage?sort=r2_class_a', r2_class_b: '/admin/usage?sort=r2_class_b', r2_storage_bytes: '/admin/usage?sort=bytes',
  neon_compute_seconds: '/admin/jobs', neon_transfer_bytes: '/admin/jobs', neon_storage_bytes: '/admin/system',
}
// counted whether or not the free-plan guard is on; every other platform counter stays at 0 without it
const ALWAYS = ['r2_storage_bytes', 'firecrawl_credits']

const fmtOf = (counter: string) => counter.endsWith('bytes') ? bytes : counter === 'neon_compute_seconds' ? (n: number) => (n / 3600).toFixed(1) : undefined

function FreeTier({ free, mail, neon }: Pick<Overview, 'mail' | 'neon'> & { free: Overview['free_tier'] }) {
  const meter = (u: Counter, off = false) => <Meter key={u.counter} label={COUNTER_KO[u.counter] ?? u.counter} used={off ? null : u.used} cap={u.cap} fmt={fmtOf(u.counter)} />
  return (
    <Card title="무료 플랜 사용량 (이번 달, UTC)" action={free.guard_on ? <Chip tone="ok">한도 보호 켜짐</Chip> : <Chip tone="warn">한도 보호 꺼짐</Chip>}>
      <div className="grid gap-x-10 gap-y-3.5 md:grid-cols-2">
        {free.usage.map((u) => meter(u, !free.guard_on && !ALWAYS.includes(u.counter)))}
        {neon.usage.map((u) => meter(u))}
        {mail ? <Meter label={COUNTER_KO.mail} used={mail.sent_today} cap={mail.cap} /> : <p className="text-[14px] text-sub">메일 수를 읽지 못했어요 (Valkey).</p>}
      </div>
      <p className="mt-3.5 text-[13px] text-sub">{neon.status === 'ok' ? 'Neon 값은 이번 청구 기간 기준이고 조금 늦게 반영돼요.'
        : neon.status === 'off' ? 'Neon 컴퓨트 시간과 송신량은 Neon 콘솔에서 확인해 주세요.' : 'Neon 컴퓨트·송신량을 읽지 못했어요. API 키가 유효한지 확인해 주세요.'}</p>
    </Card>
  )
}

/** Daily sign-ups as bars; the summary is the accessible name, each bar has its own title. */
function Trend({ days }: { days: Overview['signups_daily'] }) {
  const max = Math.max(1, ...days.map((d) => d.n))
  const total = days.reduce((a, d) => a + d.n, 0)
  const top = days.reduce((a, d) => (d.n > a.n ? d : a), days[0])
  return (
    <Card title="일별 가입 (최근 30일)" action={<span className="text-[13px] text-sub">합계 {num(total)}명</span>}>
      {days.length === 0 ? <p className="text-[14px] text-sub">기록이 없어요.</p> : <><svg role="img" aria-label={`최근 30일 가입 ${total}명, 가장 많은 날 ${top?.day ?? ''} ${top?.n ?? 0}명`} viewBox={`0 0 ${days.length * 10} 60`} preserveAspectRatio="none" className="h-20 w-full md:h-24">
        {days.map((d, i) => {
          const h = (d.n / max) * 56
          return <rect key={d.day} x={i * 10 + 1} y={60 - Math.max(h, 1)} width={8} height={Math.max(h, 1)} rx={1.5} className={d.n ? 'fill-primary' : 'fill-grey-200'}><title>{`${d.day} ${d.n}명`}</title></rect>
        })}
      </svg>
      <div className="mt-1 flex justify-between text-[12px] text-sub"><span>{days[0]?.day.slice(5)}</span><span>오늘</span></div></>}
    </Card>
  )
}

function describe(a: Alert): { chip: string; tone: Tone; text: string; to: string; link: string } {
  switch (a.kind) {
    case 'meter': return { chip: `${a.pct}%`, tone: 'err', text: `${COUNTER_KO[a.counter] ?? a.counter}: 무료 한도${a.pct > 100 ? '를 넘었어요' : '의 80%를 넘었어요'}.`, to: COUNTER_TO[a.counter] ?? '/admin/usage', link: '자세히 보기' }
    case 'failed_spike': return { chip: `실패 ${num(a.n)}건`, tone: 'err', text: `24시간 동안 실패한 작업이 지난주 하루 평균(${a.avg}건)의 두 배를 넘었어요.`, to: '/admin/jobs?group=failed', link: '실패한 작업 보기' }
    case 'valkey_down': return { chip: '캐시', tone: 'err', text: '캐시(Valkey)를 읽지 못했어요. 로그인과 요청 한도가 영향을 받을 수 있어요.', to: '/admin/system', link: '시스템 상태 보기' }
    case 'component_down': return { chip: STATUS_PARTS[a.component]?.[0] ?? a.component, tone: 'err', text: '응답하지 않아요.', to: '/admin/system', link: '시스템 상태 보기' }
    case 'migration_mismatch': return { chip: 'DB 구조', tone: 'err', text: `DB는 ${a.head ?? '알 수 없음'}, 코드는 ${a.latest ?? '알 수 없음'}이라 서로 달라요.`, to: '/admin/system', link: '버전 보기' }
    case 'backup_stale': return { chip: '백업', tone: 'err', text: a.at ? `마지막 백업이 ${when(a.at)}이라 26시간을 넘었어요.` : '성공한 백업 기록이 없어요.', to: '/admin/system', link: '백업 보기' }
    case 'mail_failed': return { chip: `메일 실패 ${num(a.n)}건`, tone: 'warn', text: '오늘 보내지 못한 메일이 있어요.', to: '/admin/mail', link: '메일 보기' }
    case 'blocks_new': return { chip: `차단 ${num(a.n)}명`, tone: 'warn', text: '24시간 안에 이용이 제한된 계정이에요.', to: '/admin/blocks', link: '차단 목록 보기' }
    default: return { chip: '알림', tone: 'warn', text: '이 화면이 아직 모르는 알림이에요. 페이지를 새로 열어 주세요.', to: '/admin/system', link: '시스템 상태 보기' }  // a newer API
  }
}

function Alerts({ alerts, at }: { alerts: Alert[]; at: string }) {
  if (!alerts.length) return <p className="rounded-[var(--radius-card)] border border-grey-200 bg-white px-4 py-3 text-[14px] text-body md:px-6">감지된 알림이 없어요 <span className="text-sub">· {when(at)} 확인</span></p>
  return (
    <Card title={`알림 ${alerts.length}건`}>
      <ul className="grid gap-2">
        {alerts.map((a, i) => {
          const d = describe(a)
          return (
            <li key={i} className={`rounded-xl px-3 py-2 text-[14px] leading-6 ${d.tone === 'err' ? 'bg-err-weak/60' : 'bg-warn-weak/60'}`}>
              <Chip tone={d.tone}>{d.chip}</Chip> {d.text} <A to={d.to}>{d.link}</A>
            </li>
          )
        })}
      </ul>
    </Card>
  )
}

export function Dashboard() {
  const get = useGet<Overview>('/admin/overview')
  const tiles = ({ kpis: k, mail }: Overview): [string, ReactNode, string?, boolean?][] => [
    ['누적 가입', num(k.members), '/admin/members'], ['최근 7일 가입', num(k.new_7d), `/admin/members?since=${kstDay(7)}`],
    ['사용 중 워크스페이스', num(k.workspaces_active), '/admin/workspaces?state=ACTIVE'], ['7일 내 작업이 생긴 곳', num(k.workspaces_used_7d)],
    ['24시간 실패 작업', num(k.failed_24h), '/admin/jobs?group=failed', !!k.failed_24h], ['오늘 메일 (UTC)', mail ? num(mail.sent_today) : '알 수 없음', '/admin/mail'],
  ]
  return (
    <>
      <Title h1="대시보드" sub="저절로 새로 고치지 않아요." action={<Refresh get={get} />} />
      <Load get={get}>{(data) => (
        <>
          <Alerts alerts={data.alerts} at={data.status.at} />
          <ul className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
            {tiles(data).map(([label, v, to, bad]) => (
              <li key={label} className="relative flex flex-col justify-between gap-1 rounded-[var(--radius-card)] border border-grey-200 bg-white p-3 md:p-4">
                {/* the link covers the tile: a full-size target for a thumb */}
                <p className="text-[12px] font-semibold text-sub md:text-[13px]">{to ? <A to={to} className="underline decoration-grey-300 underline-offset-4 after:absolute after:inset-0 after:rounded-[inherit] hover:text-ink">{label}</A> : label}</p>
                <p className={`break-all font-bold tabular-nums ${v === '알 수 없음' ? 'text-[14px] text-sub' : 'text-[20px] md:text-[24px]'} ${bad ? 'text-err' : ''}`}>{v}</p>
              </li>
            ))}
          </ul>
          <Trend days={data.signups_daily} />
          <FreeTier free={data.free_tier} mail={data.mail} neon={data.neon} />
          <Card title="최근 24시간 작업" action={<A to="/admin/jobs">작업 전체</A>}>
            {data.jobs_24h.length === 0 ? <p className="text-[14px] text-sub">작업이 없어요.</p> : (
              <ul className="flex flex-wrap gap-2">
                {data.jobs_24h.map((j) => <li key={j.kind + j.state}><Chip tone={jobTone(j.state)}>{j.kind} · {JOB_KO[j.state] ?? j.state} {num(j.n)}</Chip></li>)}
              </ul>
            )}
          </Card>
        </>
      )}</Load>
    </>
  )
}
