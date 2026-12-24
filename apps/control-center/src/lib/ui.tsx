import { useEffect, useState, type ReactNode } from 'react'
import { ApiError } from './api'
import { Icon, type IconName } from './icons'

export const ROLE_KO = { owner: '소유자', admin: '관리자', editor: '편집자', viewer: '뷰어' } as const

// onRetry: for load failures, so the page is not stuck on an error until a full reload.
export function ErrorBox({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  if (!error) return null
  const p = error instanceof ApiError ? error.problem : null
  const offline = !p && typeof navigator !== 'undefined' && !navigator.onLine
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-2xl bg-err-weak px-4 py-3.5 text-[15px] text-err">
      <div className="min-w-0 flex-1">
        <p className="font-medium">{p?.error_message ?? (offline ? '인터넷 연결이 끊겼어요. 연결을 확인해 주세요.' : '문제가 생겼어요. 잠시 후 다시 시도해 주세요.')}</p>
        {p?.trace_id && <p className="mt-1 break-all text-[13px] text-sub">문의할 때 이 코드를 알려 주세요 · {p.trace_id}</p>}
      </div>
      {onRetry && <button className={btn('grey', 'sm')} onClick={onRetry}>다시 시도</button>}
    </div>
  )
}

/** Placeholder blocks shaped like the content that is loading. */
export function Skeleton({ className = 'h-14', count = 1 }: { className?: string; count?: number }) {
  return (
    <div className="grid gap-2" aria-hidden="true">
      {Array.from({ length: count }, (_, i) => <div key={i} className={`animate-pulse rounded-2xl bg-grey-100 ${className}`} />)}
    </div>
  )
}

/** Nothing here yet: say why, and offer the next step. */
export function Empty({ icon = 'box', title, body, action }: { icon?: IconName; title: string; body?: ReactNode; action?: ReactNode }) {
  return (
    <div className="rise grid justify-items-center gap-3 rounded-2xl border border-dashed border-grey-200 px-6 py-10 text-center">
      <span className="grid size-12 place-items-center rounded-2xl bg-grey-50 text-sub"><Icon name={icon} className="size-6" /></span>
      <p className="text-[17px] font-bold">{title}</p>
      {body && <p className="max-w-[440px] text-[15px] leading-relaxed text-sub">{body}</p>}
      {action && <div className="mt-1 flex flex-wrap justify-center gap-2">{action}</div>}
    </div>
  )
}

export function Card({ title, children, action, className = '' }:
  { title?: string; children: ReactNode; action?: ReactNode; className?: string }) {
  return (
    <section className={`rounded-[var(--radius-card)] bg-white p-6 md:p-7 ${className}`}>
      {(title || action) && (
        <header className="mb-5 flex items-center justify-between gap-4">
          {title && <h2 className="text-[19px] font-bold">{title}</h2>}
          {action}
        </header>
      )}
      {children}
    </section>
  )
}

const TONES = {
  ok: 'bg-ok-weak text-ok', warn: 'bg-warn-weak text-warn', err: 'bg-err-weak text-err',
  blue: 'bg-primary-weak text-primary-text', grey: 'bg-grey-100 text-body',
} as const
export type Tone = keyof typeof TONES
export function Chip({ tone = 'grey', children }: { tone?: Tone; children: ReactNode }) {
  return <span className={`inline-flex h-7 items-center whitespace-nowrap rounded-lg px-2.5 text-[13px] font-semibold ${TONES[tone]}`}>{children}</span>
}

const base = 'inline-flex select-none items-center justify-center gap-1.5 whitespace-nowrap font-semibold transition-[background-color,transform] duration-150 active:scale-[0.98] disabled:pointer-events-none disabled:opacity-40'
const SIZES = { lg: 'h-14 rounded-2xl px-6 text-[17px]', md: 'h-12 rounded-[14px] px-5 text-base', sm: 'h-9 rounded-[10px] px-3.5 text-[14px]' }
const KINDS = {
  primary: 'bg-primary text-white hover:bg-primary-press',
  weak: 'bg-primary-weak text-primary-text hover:bg-[#dcebfd]',
  grey: 'bg-grey-100 text-body hover:bg-grey-200',
  danger: 'bg-err-weak text-err hover:bg-[#ffe0e0]',
}
export const btn = (kind: keyof typeof KINDS = 'primary', size: keyof typeof SIZES = 'md') => `${base} ${SIZES[size]} ${KINDS[kind]}`

export const input =
  'h-14 w-full rounded-2xl border border-grey-200 bg-white px-4 text-[17px] text-ink placeholder:text-sub ' +
  'transition-colors focus:border-primary focus:outline-none focus:ring-4 focus:ring-primary/15'
export const select =
  'h-12 rounded-[14px] border border-grey-200 bg-white px-3.5 text-base text-ink focus:border-primary focus:outline-none focus:ring-4 focus:ring-primary/15'

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="grid gap-2">
      <span className="text-[15px] font-semibold text-body">{label}</span>
      {children}
      {hint && <span className="text-[13px] leading-relaxed text-sub">{hint}</span>}
    </label>
  )
}

export function PageTitle({ title, sub, action }: { title: string; sub?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-[26px] font-bold leading-tight">{title}</h1>
        {sub && <p className="mt-1.5 text-[15px] text-sub">{sub}</p>}
      </div>
      {action}
    </div>
  )
}

export function Avatar({ text }: { text: string }) {
  return (
    <span aria-hidden="true" className="grid size-10 shrink-0 place-items-center rounded-xl bg-grey-100 text-[15px] font-bold text-body">
      {text.slice(0, 1).toUpperCase()}
    </span>
  )
}

// The public addresses Nexus connects from (EGRESS_IPS on the server), for customers' firewall allowlists.
export function EgressNote() {
  const [ips, setIps] = useState<string[] | null>(null)
  useEffect(() => {
    fetch('/api/v1/meta/egress').then((r) => r.json()).then((b: { ips: string[] }) => setIps(b.ips), () => setIps([]))
  }, [])
  if (ips === null) return null
  if (!ips.length) return <span>고정 접속 주소는 아직 정해지지 않았어요. 정해지면 이 자리에 표시돼요.</span>
  return (
    <span>이 주소에서 접속해요. 방화벽 허용 목록에 넣어 주세요:{' '}
      {ips.map((ip) => <code key={ip} className="mr-1 inline-block rounded-md bg-grey-100 px-1.5 py-0.5 font-mono text-[13px] text-ink">{ip}</code>)}
    </span>
  )
}
