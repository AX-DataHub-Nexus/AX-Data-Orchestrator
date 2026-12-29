import { btn, Card, Chip, ErrorBox, PageTitle, Skeleton } from '../../lib/ui'
import { A, bytes, JOB_KO, jobTone, Meter, num, useGet } from './kit'

type Overview = {
  kpis: { members: number; new_7d: number; new_30d: number; workspaces: number; workspaces_active: number; workspaces_used_7d: number; failed_24h: number; failed_prev_7d: number }
  signups_daily: { day: string; n: number }[]
  jobs_24h: { kind: string; state: string; n: number }[]
  free_tier: { guard_on: boolean; usage: { counter: string; used: number; cap: number }[] }
  mail: { sent_today: number; cap: number; workspaces_at_optional_cap: number } | null
  neon: { status: 'ok' | 'off' | 'error'; usage: { counter: string; used: number; cap: number }[] }
  alerts: ({ kind: 'meter'; counter: string; pct: number } | { kind: 'failed_spike'; n: number; avg: number } | { kind: 'valkey_down' })[]
}
export const COUNTER_KO: Record<string, string> = {
  egress_bytes: 'Render 송신량', r2_class_a: 'R2 쓰기 요청 (A)', r2_class_b: 'R2 읽기 요청 (B)', r2_storage_bytes: 'R2 저장 용량', firecrawl_credits: 'Firecrawl 크레딧', mail: '오늘 보낸 메일 (Brevo)',
  neon_compute_seconds: 'Neon 컴퓨트 (CU-시간)', neon_transfer_bytes: 'Neon 송신량', neon_storage_bytes: 'Neon DB 크기',
}

const fmtOf = (counter: string) => counter.endsWith('bytes') ? bytes : counter === 'neon_compute_seconds' ? (n: number) => (n / 3600).toFixed(1) : undefined

export function FreeTier({ free, mail, neon }: { free: Overview['free_tier']; mail?: Overview['mail']; neon?: Overview['neon'] }) {
  return (
    <Card title="무료 플랜 사용량 (이번 달)" action={free.guard_on ? <Chip tone="ok">한도 보호 켜짐</Chip> : <Chip tone="warn">한도 보호 꺼짐</Chip>}>
      <div className="grid gap-4">
        {free.usage.map((u) => <Meter key={u.counter} label={COUNTER_KO[u.counter] ?? u.counter} used={u.used} cap={u.cap} fmt={fmtOf(u.counter)} />)}
        {neon?.usage.map((u) => <Meter key={u.counter} label={COUNTER_KO[u.counter] ?? u.counter} used={u.used} cap={u.cap} fmt={fmtOf(u.counter)} />)}
        {mail !== undefined && (mail ? <Meter label={COUNTER_KO.mail} used={mail.sent_today} cap={mail.cap} /> : <p className="text-[14px] text-sub">메일 카운터를 읽지 못했어요 (Valkey).</p>)}
        {neon && <p className="text-[13px] text-sub">{neon.status === 'ok' ? 'Neon 값은 Neon API가 알려 준 이번 청구 기간 값이고 조금 늦게 반영돼요(15분마다 새로 읽음).'
          : neon.status === 'off' ? 'Neon 컴퓨트 시간과 송신량은 Neon 콘솔에서 확인하세요. 관리 권한이 있는 키를 서버에 두지 않으려고 꺼 두었어요.' : 'Neon 컴퓨트·송신량을 읽지 못했어요. API 키가 유효한지 확인해 주세요.'}</p>}
      </div>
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
      <svg role="img" aria-label={`최근 30일 가입 ${total}명, 가장 많은 날 ${top?.day ?? ''} ${top?.n ?? 0}명`} viewBox={`0 0 ${days.length * 10} 60`} preserveAspectRatio="none" className="h-24 w-full">
        {days.map((d, i) => {
          const h = (d.n / max) * 56
          return <rect key={d.day} x={i * 10 + 1} y={60 - Math.max(h, 1)} width={8} height={Math.max(h, 1)} rx={1.5} className={d.n ? 'fill-primary' : 'fill-grey-200'}><title>{`${d.day} ${d.n}명`}</title></rect>
        })}
      </svg>
      <div className="mt-1 flex justify-between text-[12px] text-sub"><span>{days[0]?.day.slice(5)}</span><span>오늘</span></div>
    </Card>
  )
}

function Alerts({ alerts }: { alerts: Overview['alerts'] }) {
  if (!alerts.length) return <Card title="알림"><p className="flex items-center gap-2 text-[14px] text-sub"><Chip tone="ok">정상</Chip>살펴볼 일이 없어요.</p></Card>
  return (
    <Card title={`알림 ${alerts.length}건`}>
      <ul className="grid gap-2">
        {alerts.map((a, i) => (
          <li key={i} className="flex flex-wrap items-center gap-2 rounded-xl bg-err-weak/60 px-3 py-2.5 text-[14px]">
            {a.kind === 'meter' ? <><Chip tone="err">{a.pct}%</Chip>{COUNTER_KO[a.counter] ?? a.counter}이(가) 무료 한도의 80%를 넘었어요.</>
              : a.kind === 'failed_spike' ? <><Chip tone="err">실패 {a.n}건</Chip>24시간 실패한 작업이 지난주 하루 평균({a.avg}건)의 두 배를 넘었어요. <A to="/admin/jobs?group=failed">실패한 작업 보기</A></>
              : <><Chip tone="warn">Valkey</Chip>캐시에 연결하지 못했어요. 로그인과 요청 한도가 영향을 받을 수 있어요.</>}
          </li>
        ))}
      </ul>
    </Card>
  )
}

export function Dashboard() {
  const { data, error, reload } = useGet<Overview>('/admin/overview')
  const k = data?.kpis
  const tiles: [string, number | undefined, string?, boolean?][] = [
    ['총 회원', k?.members, '/admin/members'], ['7일 신규', k?.new_7d, '/admin/members?sort=signed_up_at'], ['30일 신규', k?.new_30d],
    ['활성 워크스페이스', k?.workspaces_active, '/admin/workspaces?state=ACTIVE'], ['7일 안에 작업한 곳', k?.workspaces_used_7d],
    ['24시간 실패 작업', k?.failed_24h, '/admin/jobs?group=failed', !!k?.failed_24h], ['오늘 메일', data?.mail?.sent_today, '/admin/mail'],
  ]
  return (
    <>
      <PageTitle title="대시보드" sub="가입, 워크스페이스, 무료 플랜 한도를 한눈에 봐요. 열 때마다 한 번 읽어요(자동 새로 고침 없음, Neon이 잠들 수 있게)."
        action={<button className={btn('grey', 'sm')} onClick={reload}>새로 고침</button>} />
      <ErrorBox error={error} onRetry={reload} />
      {!data && !error && <div role="status" aria-label="불러오는 중이에요" className="grid gap-4"><Skeleton className="h-24" count={3} /></div>}
      {data && (
        <>
          <Alerts alerts={data.alerts} />
          <ul className="grid grid-cols-2 gap-3 md:grid-cols-4">
            {tiles.map(([label, v, to, bad]) => (
              <li key={label} className="rounded-[var(--radius-card)] border border-grey-200 bg-white p-4">
                <p className="text-[13px] font-semibold text-sub">{to ? <A to={to} className="hover:underline">{label}</A> : label}</p>
                <p className={`mt-1 text-[26px] font-bold tabular-nums ${bad ? 'text-err' : ''}`}>{v == null ? '—' : num(v)}</p>
              </li>
            ))}
          </ul>
          <Trend days={data.signups_daily} />
          <FreeTier free={data.free_tier} mail={data.mail} neon={data.neon} />
          <Card title="최근 24시간 작업" action={<A to="/admin/jobs">작업 전체</A>}>
            {data.jobs_24h.length === 0 ? <p className="text-[14px] text-sub">작업이 없어요.</p> : (
              <ul className="flex flex-wrap gap-2">
                {data.jobs_24h.map((j) => <li key={j.kind + j.state}><Chip tone={jobTone(j.state)}>{j.kind} · {JOB_KO[j.state] ?? j.state} {j.n}</Chip></li>)}
              </ul>
            )}
          </Card>
        </>
      )}
    </>
  )
}
