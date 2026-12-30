import { cloneElement, useEffect, useId, useState, type ReactElement, type ReactNode } from 'react'
import { ApiError } from './api'
import { Icon, type IconName } from './icons'

export const ROLE_KO = { owner: '소유자', admin: '관리자', editor: '편집자', viewer: '뷰어' } as const

// onRetry: for load failures, so the page is not stuck on an error until a full reload. action: another way forward.
export function ErrorBox({ error, onRetry, action }: { error: unknown; onRetry?: () => void; action?: ReactNode }) {
  if (!error) return null
  const p = error instanceof ApiError ? error.problem : null
  const offline = !p && typeof navigator !== 'undefined' && !navigator.onLine
  return (
    <div role="alert" className="flex flex-wrap items-start gap-3 rounded-xl border border-err/20 bg-err-weak px-4 py-3 text-[14px] text-err">
      <Icon name="x" className="mt-0.5 size-4 shrink-0" />
      <div className="min-w-0 flex-1">
        <p className="font-semibold leading-relaxed">{p?.error_message ?? (offline ? '인터넷 연결이 끊겼어요. 연결을 확인해 주세요.' : '문제가 생겼어요. 잠시 후 다시 시도해 주세요.')}</p>
        {p?.trace_id && <p className="mt-1 break-all text-[12px] text-sub">문의할 때 이 코드를 알려 주세요 · <span className="font-mono">{p.trace_id}</span></p>}
      </div>
      {onRetry && <button className={btn('grey', 'sm')} onClick={onRetry}>다시 시도</button>}
      {action}
    </div>
  )
}

/** Placeholder blocks shaped like the content that is loading. */
export function Skeleton({ className = 'h-14', count = 1 }: { className?: string; count?: number }) {
  return (
    <div className="grid gap-2" aria-hidden="true">
      {Array.from({ length: count }, (_, i) => <div key={i} className={`animate-pulse rounded-xl bg-grey-100 ${className}`} />)}
    </div>
  )
}

/** Nothing here yet: say why, and offer the next step. */
export function Empty({ icon = 'box', title, body, action }: { icon?: IconName; title: string; body?: ReactNode; action?: ReactNode }) {
  return (
    <div className="rise grid justify-items-center gap-2 rounded-[var(--radius-card)] border border-dashed border-grey-300 bg-white px-6 py-12 text-center">
      <span className="mb-1 grid size-11 place-items-center rounded-xl border border-grey-200 bg-grey-50 text-sub"><Icon name={icon} className="size-5" /></span>
      <p className="text-[16px] font-semibold text-ink">{title}</p>
      {body && <p className="max-w-[440px] text-[14px] leading-relaxed text-sub">{body}</p>}
      {action && <div className="mt-3 flex flex-wrap justify-center gap-2">{action}</div>}
    </div>
  )
}

export function Card({ title, children, action, className = '' }:
  { title?: string; children: ReactNode; action?: ReactNode; className?: string }) {
  const pad = /(^|\s)p-/.test(className) ? '' : 'p-5 md:p-6'  // a caller's own padding replaces the default instead of losing to it
  return (
    <section className={`rounded-[var(--radius-card)] border border-grey-200 bg-white ${pad} ${className}`}>
      {(title || action) && (
        <header className="mb-3 flex min-h-9 flex-wrap items-center justify-between gap-x-4 gap-y-2">
          {title && <h2 className="text-[16px] font-semibold tracking-tight text-ink">{title}</h2>}
          {action}
        </header>
      )}
      {children}
    </section>
  )
}

const TONES = {
  ok: 'bg-ok-weak text-ok ring-ok/15', warn: 'bg-warn-weak text-warn ring-warn/15', err: 'bg-err-weak text-err ring-err/15',
  blue: 'bg-primary-weak text-primary-text ring-primary/15', grey: 'bg-grey-50 text-body ring-grey-200',
} as const
export type Tone = keyof typeof TONES
export function Chip({ tone = 'grey', children }: { tone?: Tone; children: ReactNode }) {
  return <span className={`inline-flex h-6 items-center whitespace-nowrap rounded-md px-2 text-[12px] font-semibold tabular-nums ring-1 ring-inset ${TONES[tone]}`}>{children}</span>
}

const base = 'relative inline-flex select-none items-center justify-center gap-1.5 whitespace-nowrap font-semibold transition-[background-color,box-shadow,transform] duration-150 ease-out active:scale-[0.98] disabled:pointer-events-none disabled:opacity-40'
// sm stays 36px tall but reaches 44px for fingers: the ::before extends the hit area on touch screens.
const SIZES = { lg: 'h-12 rounded-xl px-5 text-base', md: 'h-10 rounded-xl px-4 text-[15px] max-md:h-11', sm: 'h-9 rounded-lg px-3.5 text-[14px] pointer-coarse:before:absolute pointer-coarse:before:-inset-y-1 pointer-coarse:before:inset-x-0' }
const KINDS = {
  primary: 'bg-primary text-white hover:bg-primary-press',
  weak: 'bg-primary-weak text-primary-text hover:bg-primary-weak-hover',
  grey: 'bg-white text-grey-800 ring-1 ring-inset ring-grey-300 hover:bg-grey-50 hover:ring-grey-400',
  danger: 'bg-err-weak text-err hover:bg-err-weak-hover',
}
export const btn = (kind: keyof typeof KINDS = 'primary', size: keyof typeof SIZES = 'md') => `${base} ${SIZES[size]} ${KINDS[kind]}`

// Inputs pair with button heights: input 48px (lg), inputMd 40px (md, 44px on phones), inputSm 36px (sm, toolbars and inline
// forms). Text is 16px on phones, or iOS zooms the page in on focus.
const field = 'w-full border border-field bg-white text-ink placeholder:text-sub transition-[border-color,box-shadow] hover:border-body ' +
  'focus:border-primary focus:outline-hidden focus:ring-4 focus:ring-primary/15 aria-invalid:border-err'
export const input = `${field} h-12 rounded-xl px-3.5 text-base`
export const inputMd = `${field} h-10 rounded-xl px-3 text-[15px] max-md:h-11 max-md:text-base`
export const inputSm = `${field} h-9 rounded-lg px-2.5 text-[14px] max-md:text-base`

// The label points at the control (not wrapping it), so its name stays short; hint and Korean error are linked as descriptions.
// Forms using error should set noValidate so the browser's own bubbles (in the browser's language) never show.
export function Field({ label, hint, error, children }:
  { label: string; hint?: string; error?: string; children: ReactElement<Record<string, unknown>> }) {
  const id = useId()
  const describedBy = [hint && `${id}-hint`, error && `${id}-err`].filter(Boolean).join(' ') || undefined
  return (
    <div className="grid gap-2">
      <label htmlFor={id} className="text-[14px] font-semibold text-body">{label}</label>
      {cloneElement(children, { id, 'aria-describedby': describedBy, 'aria-invalid': error ? true : undefined })}
      {hint && <span id={`${id}-hint`} className="text-[13px] leading-relaxed text-sub">{hint}</span>}
      {error && <span id={`${id}-err`} className="text-[13px] text-err">{error}</span>}
    </div>
  )
}

// Skip link to #main (the page's <main id="main" tabIndex={-1}>), visible only when focused.
export const skip = 'sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[60] focus:rounded-lg focus:bg-white focus:px-4 focus:py-2 focus:text-[15px] focus:font-semibold focus:text-ink'

export function PageTitle({ title, sub, action }: { title: string; sub?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 border-b border-grey-200 pb-4">
      <div className="min-w-0">
        <h1 className="text-[22px] font-bold leading-tight tracking-tight text-ink md:text-[24px]">{title}</h1>
        {sub && <p className="mt-1.5 max-w-[64ch] text-[14px] leading-relaxed text-sub">{sub}</p>}
      </div>
      {action && <div className="flex min-w-0 flex-wrap items-center gap-2">{action}</div>}
    </div>
  )
}

export function Avatar({ text }: { text: string }) {
  return (
    <span aria-hidden="true" className="grid size-9 shrink-0 place-items-center rounded-full border border-grey-200 bg-grey-50 text-[14px] font-semibold text-body">
      {text.slice(0, 1).toUpperCase()}
    </span>
  )
}

// The public addresses Nexus connects from (EGRESS_IPS on the server), for customers' firewall allowlists.
export function EgressNote() {
  const [ips, setIps] = useState<string[] | null>(null)
  useEffect(() => {
    fetch('/api/v1/meta/egress').then((r) => (r.ok ? r.json() : { ips: [] })).then((b: { ips?: string[] }) => setIps(b.ips ?? []), () => setIps([]))
  }, [])
  if (ips === null) return null
  if (!ips.length) return <span>고정 접속 주소는 아직 정해지지 않았어요. 정해지면 이 자리에 표시돼요.</span>
  return (
    <span>이 주소에서 접속해요. 방화벽 허용 목록에 넣어 주세요:{' '}
      {ips.map((ip) => <code key={ip} className="mr-1 inline-block rounded-md bg-grey-100 px-1.5 py-0.5 font-mono text-[13px] text-ink">{ip}</code>)}
    </span>
  )
}

// Copies text; says so for 1.6s (and to screen readers), or says it failed.
export function CopyButton({ text, size = 'md', label = '복사' }: { text: string; size?: keyof typeof SIZES; label?: string }) {
  const [state, setState] = useState<'idle' | 'ok' | 'fail'>('idle')
  useEffect(() => {
    if (state === 'idle') return
    const t = setTimeout(() => setState('idle'), 1600)
    return () => clearTimeout(t)
  }, [state])
  const msg = state === 'ok' ? '복사했어요' : state === 'fail' ? '복사하지 못했어요' : ''
  return (
    <>
      <button type="button" className={btn('grey', size)} onClick={() => navigator.clipboard.writeText(text).then(() => setState('ok'), () => setState('fail'))}>
        {state === 'ok' ? '복사됨' : state === 'fail' ? '복사 실패' : label}
      </button>
      <span role="status" className="sr-only">{msg}</span>
    </>
  )
}
