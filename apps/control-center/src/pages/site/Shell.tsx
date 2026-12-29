import { Children, useEffect, useRef, useState, type CSSProperties, type MouseEvent, type ReactNode } from 'react'
import { BrandMark } from '../../lib/brandmark'
import { Icon, Wordmark, type IconName } from '../../lib/icons'
import { reducedMotion, setMotion, useDeviceReduces, useReducedMotion } from '../../lib/motion'
import { navigate } from '../../lib/nav'
import { btn, Chip, skip } from '../../lib/ui'
import { LINKS, PRODUCTS, type Service } from './data'
import { CONTACT_HREF, OPERATOR, OPERATOR_DRAFT, STATUS_HREF } from '../../lib/operator'

export type SiteProps = { signedIn: boolean; onStart: () => void; onLogin: () => void }

/** In-site link: a real href (new tab, copy link still work), client-side navigation on a plain click. */
export function Link({ to, className, children, onNavigate }: { to: string; className?: string; children: ReactNode; onNavigate?: () => void }) {
  const go = (e: MouseEvent) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
    e.preventDefault()
    onNavigate?.()
    navigate(to)
  }
  return <a href={to} onClick={go} className={className} aria-current={window.location.pathname === to ? 'page' : undefined}>{children}</a>
}

export function SiteShell({ title, children, ...nav }: SiteProps & { title?: string; children: ReactNode }) {
  useEffect(() => { document.title = title ? `${title} — Nexus` : 'Nexus — 데이터를 연결하고, 정리하고, API로' }, [title])
  // Scroll reveal: mark blocks as they enter; until JS runs, everything is simply visible.
  useEffect(() => {
    const root = document.documentElement
    root.classList.add('reveal-ready')
    const io = new IntersectionObserver((entries) => entries.forEach((e) => {
      if (!e.isIntersecting) return
      // cards further along a swipe row are off to the side: they arrive with the first one, so the next card shows its edge
      const row = e.target.closest('.snap-row')
      for (const el of row ? row.querySelectorAll('[data-reveal]') : [e.target]) { el.setAttribute('data-in', ''); io.unobserve(el) }
    }), { threshold: 0.15, rootMargin: '0px 0px -8% 0px' })
    document.querySelectorAll('[data-reveal]').forEach((el) => io.observe(el))
    return () => { io.disconnect(); root.classList.remove('reveal-ready') }
  }, [])
  const cta = nav.signedIn ? '콘솔로 가기' : '무료로 시작하기'
  return (
    <div className="min-h-screen bg-white">
      <a href="#main" className={skip}>본문으로 건너뛰기</a>
      <Header {...nav} cta={cta} />
      <main id="main" tabIndex={-1} className="outline-none">{children}</main>
      <Footer {...nav} cta={cta} />
      <MotionSwitch />
    </div>
  )
}

/** Only for devices that ask for less motion: says why the page is still, and lets the visitor turn motion on here. */
function MotionSwitch() {
  const device = useDeviceReduces()
  const on = !useReducedMotion()
  if (!device) return null
  return (
    <button type="button" aria-pressed={on} onClick={() => setMotion(!on)} title="기기 설정에 따라 움직임을 줄였어요. 이 브라우저에서만 바꿀 수 있어요."
      className="fixed bottom-[calc(16px+env(safe-area-inset-bottom))] left-4 z-20 inline-flex h-11 items-center gap-2 rounded-full bg-white px-4 text-[14px] font-semibold text-ink shadow-[0_2px_4px_rgb(0_23_51/0.06),0_8px_24px_rgb(0_23_51/0.14)] ring-1 ring-grey-200">
      <Icon name={on ? 'pause' : 'play'} className="size-4 text-primary" />{on ? '움직임 끄기' : '움직임 켜기'}
    </button>
  )
}

/** A list that stays a grid from md up and becomes a swipe row on phones, with its place in the row and 44px step buttons. */
export function SnapRow({ as: List = 'ul', label, className, children }: { as?: 'ul' | 'ol' | 'dl'; label: string; className: string; children: ReactNode }) {
  const list = useRef<HTMLElement>(null)
  const [at, setAt] = useState(0)
  const count = Children.count(children)
  const items = () => [...list.current!.children] as HTMLElement[]
  const start = (el: HTMLElement) => el.offsetLeft - items()[0].offsetLeft
  const track = () => {
    const { scrollLeft, scrollWidth, clientWidth } = list.current!
    const near = items().map((el) => Math.abs(start(el) - scrollLeft))
    setAt(scrollLeft >= scrollWidth - clientWidth - 2 && scrollLeft > 0 ? count - 1 : near.indexOf(Math.min(...near)))
  }
  const go = (n: number) => list.current!.scrollTo({ left: start(items()[n]), behavior: reducedMotion() ? 'auto' : 'smooth' })
  const step = 'grid size-11 place-items-center rounded-full bg-white text-ink ring-1 ring-grey-200 disabled:text-grey-300'
  return (
    <div role="group" aria-label={label} className="min-w-0">
      <List ref={list as never} onScroll={track} className={`snap-row ${className}`}>{children}</List>
      <div className="mt-6 flex items-center justify-between md:hidden">
        <p className="text-[14px] text-sub tabular-nums"><b className="font-semibold text-ink">{at + 1}</b> / {count}<span className="ml-2.5">옆으로 넘겨 보세요</span></p>
        <div className="flex gap-2">
          <button type="button" aria-label={`${label}: 이전`} disabled={at === 0} className={step} onClick={() => go(at - 1)}><Icon name="arrow" className="size-5 rotate-180" /></button>
          <button type="button" aria-label={`${label}: 다음`} disabled={at === count - 1} className={step} onClick={() => go(at + 1)}><Icon name="arrow" className="size-5" /></button>
        </div>
      </div>
    </div>
  )
}

type NavProps = SiteProps & { cta: string }

const navLink = 'rounded-[10px] px-3.5 py-2 text-[15px] font-medium text-body transition-colors hover:bg-grey-100 hover:text-ink aria-[current=page]:font-semibold aria-[current=page]:text-ink'

function Header({ signedIn, cta, onStart, onLogin }: NavProps) {
  const [mobile, setMobile] = useState(false)
  const toggle = useRef<HTMLButtonElement>(null)
  const close = () => setMobile(false)
  useEffect(() => {
    if (!mobile) return
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') { setMobile(false); toggle.current?.focus() } }
    document.addEventListener('keydown', esc)
    return () => document.removeEventListener('keydown', esc)
  }, [mobile])
  return (
    <header className="sticky top-0 z-30 border-b border-grey-100 bg-white/90 backdrop-blur-md">
      <nav aria-label="주요 메뉴" className="mx-auto flex h-16 max-w-[1200px] items-center justify-between gap-4 px-6">
        <Link to="/" className="-m-1 rounded-lg p-1"><Wordmark className="h-8 w-auto" /></Link>
        <div className="hidden flex-1 items-center gap-1 pl-6 md:flex">
          <ServiceMenu />
          {LINKS.map(([to, t]) => <Link key={to} to={to} className={navLink}>{t}</Link>)}
        </div>
        <div className="flex items-center gap-2">
          {!signedIn && <button className={`${btn('grey', 'sm')} max-md:hidden`} onClick={onLogin}>로그인</button>}
          <button className={`${btn('primary', 'sm')} max-[380px]:hidden`} onClick={onStart}>{cta}</button>
          <button ref={toggle} className="grid size-10 place-items-center rounded-[10px] text-ink hover:bg-grey-100 md:hidden" aria-expanded={mobile}
            aria-controls="mobile-menu" aria-label={mobile ? '메뉴 닫기' : '메뉴 열기'} onClick={() => setMobile((m) => !m)}>
            <Icon name={mobile ? 'x' : 'menu'} className="size-5" />
          </button>
        </div>
      </nav>
      {mobile && (
        <div id="mobile-menu" className="max-h-[calc(100svh-64px)] overflow-y-auto border-t border-grey-100 bg-white px-4 pb-6 pt-3 md:hidden">
          <p className="px-3 pb-1 pt-2 text-[13px] font-semibold text-sub">서비스</p>
          <ProductLinks onNavigate={close} />
          <div className="mt-2 grid border-t border-grey-100 pt-2">
            {LINKS.map(([to, t]) => <Link key={to} to={to} onNavigate={close} className={`${navLink} py-3`}>{t}</Link>)}
          </div>
          <div className="mt-3 grid gap-2">
            <button className={`${btn('primary', 'md')} w-full`} onClick={onStart}>{cta}</button>
            {!signedIn && <button className={`${btn('grey', 'md')} w-full`} onClick={onLogin}>로그인</button>}
          </div>
        </div>
      )}
    </header>
  )
}

function ServiceMenu() {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!open) return
    const outside = (e: PointerEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') { setOpen(false); button.current?.focus() } }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', esc) }
  }, [open])
  const here = PRODUCTS.some((p) => p.to === window.location.pathname)
  return (
    <div ref={ref} className="relative" onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)}
      onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false) }}>
      <button ref={button} aria-expanded={open} aria-controls="service-menu" onClick={() => setOpen((o) => !o)}
        className={`flex items-center gap-1 ${navLink} aria-expanded:bg-grey-100 aria-expanded:text-ink ${here ? 'font-semibold text-ink' : ''}`}>
        서비스<Icon name="chevron" className={`size-4 transition-transform duration-200 ${open ? '-rotate-90' : 'rotate-90'}`} />
      </button>
      <div id="service-menu" data-open={open || undefined} className="menu-panel absolute left-0 top-full pt-2">
        <div className="w-[380px] rounded-2xl bg-white p-2 shadow-[0_2px_4px_rgb(0_23_51/0.04),0_16px_40px_rgb(0_23_51/0.12)] ring-1 ring-grey-200">
          <ProductLinks onNavigate={() => setOpen(false)} />
        </div>
      </div>
    </div>
  )
}

function ProductLinks({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <ul className="grid gap-0.5">
      {PRODUCTS.map((p) => (
        <li key={p.to}>
          <Link to={p.to} onNavigate={onNavigate} className="flex items-start gap-3.5 rounded-xl p-3 transition-colors hover:bg-grey-50 aria-[current=page]:bg-grey-50">
            <span className={`grid size-10 shrink-0 place-items-center rounded-xl ${p.live ? 'bg-primary text-white' : 'bg-primary-weak text-primary'}`}><Icon name={p.icon} className="size-5" /></span>
            <span>
              <span className="flex items-center gap-2 text-[15px] font-semibold text-ink">{p.title}{!p.live && <span className="text-[13px] font-semibold text-sub">곧 열려요</span>}</span>
              <span className="mt-0.5 block text-[14px] text-sub">{p.desc}</span>
            </span>
          </Link>
        </li>
      ))}
    </ul>
  )
}

function Footer({ cta, signedIn, onStart, onLogin }: NavProps) {
  const col = 'text-[15px] text-body transition-colors hover:text-ink'
  return (
    <footer className="border-t border-grey-100 bg-grey-50">
      <div className="mx-auto grid max-w-[1200px] grid-cols-2 gap-x-6 gap-y-10 px-6 pb-12 pt-14 md:grid-cols-[1.6fr_1fr_1fr_1fr] md:gap-8 md:pt-16">
        <div className="max-md:col-span-2">
          <Link to="/" className="inline-block"><Wordmark className="h-8 w-auto" /></Link>
          <p className="mt-4 max-w-[17rem] text-[15px] leading-[1.7] text-sub">원하는 데이터를 말하면 어디서 받는지 찾아 연결하고, 믿을 수 있는 데이터셋으로 만들어요.</p>
        </div>
        <nav aria-label="서비스">
          <p className="text-[14px] font-semibold text-ink">서비스</p>
          <ul className="mt-4 grid gap-3">
            {PRODUCTS.map((p) => <li key={p.to}><Link to={p.to} className={col}>{p.title}</Link>{!p.live && <span className="ml-2 text-[13px] font-semibold text-sub">곧 열려요</span>}</li>)}
          </ul>
        </nav>
        <nav aria-label="알아보기">
          <p className="text-[14px] font-semibold text-ink">알아보기</p>
          <ul className="mt-4 grid gap-3">
            {LINKS.map(([to, t]) => <li key={to}><Link to={to} className={col}>{t}</Link></li>)}
          </ul>
        </nav>
        <div>
          <p className="text-[14px] font-semibold text-ink">시작하기</p>
          <ul className="mt-4 grid justify-items-start gap-3">
            <li><button className={col} onClick={onStart}>{cta}</button></li>
            {!signedIn && <li><button className={col} onClick={onLogin}>로그인</button></li>}
          </ul>
        </div>
      </div>
      <div className="mx-auto grid max-w-[1200px] gap-2 border-t border-grey-200 px-6 pt-6 text-[13px] text-sub">
        <nav aria-label="정책" className="flex flex-wrap gap-x-4 gap-y-1">
          <Link to="/terms" className="hover:text-ink">이용약관</Link>
          <Link to="/privacy" className="font-semibold text-body hover:text-ink">개인정보처리방침</Link>
          <Link to="/refund" className="hover:text-ink">환불 정책</Link>
          <Link to={STATUS_HREF} className="hover:text-ink">서비스 상태</Link>
          <a href={CONTACT_HREF} className="hover:text-ink">문의</a>
        </nav>
        {!OPERATOR_DRAFT && <p className="break-words">{`운영자 ${OPERATOR.name} · 문의 ${OPERATOR.email} · 현재 무료 베타(유료 결제 없음)`}</p>}
      </div>
      <div className="mx-auto flex max-w-[1200px] flex-wrap items-center justify-between gap-3 px-6 py-6 text-[13px] text-sub">
        <span>© 2026 Nexus</span>
        <span className="flex items-center gap-1.5"><Icon name="lock" className="size-3.5" />연결에 쓴 키는 암호화해서 보관해요</span>
      </div>
    </footer>
  )
}

/** Top of every inner page: centred statement, open-or-not, next action, then the product in a window frame. */
export function PageHero({ title, lead, live = true, visual, onStart, signedIn }: { title: ReactNode; lead: string; live?: boolean; visual?: ReactNode; onStart: () => void; signedIn: boolean }) {
  return (
    <section className="relative overflow-hidden">
      <div aria-hidden="true" className="hero-wash pointer-events-none absolute inset-x-0 top-0 h-[640px]" />
      <div className="relative mx-auto max-w-[1200px] px-6 pt-20 text-center md:pt-28">
        {!live && <div data-reveal className="mb-6 flex justify-center"><Chip tone="blue">곧 열려요</Chip></div>}
        <h1 data-reveal className="mx-auto max-w-3xl text-[38px] font-bold leading-[1.18] tracking-[-0.04em] text-balance md:text-[60px]">{title}</h1>
        <p data-reveal style={{ '--i': 1 } as CSSProperties} className="mx-auto mt-6 max-w-[36rem] text-[17px] leading-[1.75] text-body md:text-[19px]">{lead}</p>
        <div data-reveal style={{ '--i': 2 } as CSSProperties} className="mt-10 flex flex-wrap justify-center gap-3">
          {live
            ? <button className={btn('primary', 'lg')} onClick={onStart}>{signedIn ? '콘솔로 가기' : '무료로 시작하기'}</button>
            : <Link to="/services/connect" className={btn('primary', 'lg')}>지금은 데이터 연결부터</Link>}
          <Link to="/integrations" className={btn('grey', 'lg')}>연결 서비스 보기</Link>
        </div>
      </div>
      {visual ? (
        <div className="relative mx-auto max-w-[820px] px-5 pb-24 pt-16 md:pb-32 md:pt-20">
          <figure data-reveal style={{ '--i': 3 } as CSSProperties} className="window rounded-[28px] bg-white p-2 ring-1 ring-grey-200/80">
            <figcaption className="flex items-center gap-1.5 px-4 pb-2.5 pt-2">
              <span className="size-2.5 rounded-full bg-grey-200" /><span className="size-2.5 rounded-full bg-grey-200" /><span className="size-2.5 rounded-full bg-grey-200" />
              <span className="ml-auto text-[13px] font-medium text-sub">예시 화면</span>
            </figcaption>
            <div className="canvas-dots rounded-[22px] bg-grey-50 px-5 py-8 md:px-12 md:py-12"><div className="mx-auto max-w-[520px]">{visual}</div></div>
          </figure>
        </div>
      ) : <div className="pb-20 md:pb-28" />}
    </section>
  )
}

/** Facts as an editorial split: the claim stays pinned on the left while the ruled list of proofs scrolls past. */
export function Features({ title, label, lead, items, grey = false }: { title: ReactNode; label: string; lead?: string; items: [IconName, string, ReactNode][]; grey?: boolean }) {
  return (
    <section className={grey ? 'bg-grey-50' : undefined}>
      <div className="mx-auto grid max-w-[1200px] gap-12 px-6 py-16 md:grid-cols-[5fr_7fr] md:gap-16 md:py-32">
        <div><div className="md:sticky md:top-28">
          <h2 data-reveal className="text-[30px] font-bold leading-[1.25] tracking-[-0.03em] text-balance md:text-[42px]">{title}</h2>
          {lead && <p data-reveal style={{ '--i': 1 } as CSSProperties} className="mt-5 max-w-md text-[17px] leading-[1.75] text-body">{lead}</p>}
        </div></div>
        <SnapRow as="dl" label={label} className="md:block md:border-b md:border-grey-200">
          {items.map(([i, t, d], n) => (
            <div key={t} data-reveal style={{ '--i': n % 3 } as CSSProperties} className="grid gap-x-5 border-t border-grey-200 pt-6 max-md:content-start md:grid-cols-[auto_1fr] md:gap-x-7 md:py-10">
              <span className={`grid size-11 place-items-center rounded-xl text-primary ${grey ? 'bg-white ring-1 ring-grey-200' : 'bg-primary-weak'}`}><Icon name={i} className="size-[22px]" /></span>
              <div className="max-md:mt-3">
                <dt className="pt-2 text-[19px] font-bold tracking-[-0.02em] md:text-[21px]">{t}</dt>
                <dd className="mt-2.5 max-w-[34rem] text-[16px] leading-[1.75] text-body">{d}</dd>
              </div>
            </div>
          ))}
        </SnapRow>
      </div>
    </section>
  )
}

/** Three ordered beats with the rule that fills as each arrives. */
export function Steps({ title, items }: { title: string; items: string[][] }) {
  return (
    <section className="mx-auto max-w-[1200px] px-6 py-16 md:py-32">
      <h2 data-reveal className="text-[30px] font-bold leading-[1.25] tracking-[-0.03em] md:text-[42px]">{title}</h2>
      <SnapRow as="ol" label={title} className="mt-10 grid md:mt-16 md:grid-cols-3 md:gap-12">
        {items.map(([t, d], i) => (
          <li key={t} data-reveal style={{ '--i': i } as CSSProperties} className="relative border-t-2 border-grey-200 pt-6">
            <span className="step-rule -top-0.5" />
            <h3 className="text-[21px] font-bold tracking-[-0.02em]">{t}</h3>
            <p className="mt-3 text-[16px] leading-[1.75] text-body">{d}</p>
          </li>
        ))}
      </SnapRow>
    </section>
  )
}

/** wrap: in a grid, where a long name takes two lines instead of being cut; else one line in the marquee. */
export function ServiceTile({ s: [name, how, icon, beta], wrap = false }: { s: Service; wrap?: boolean }) {
  return (
    <li className={`flex shrink-0 items-center gap-3 rounded-2xl bg-white ring-1 ring-grey-200 ${wrap ? 'min-h-16 px-3 py-2.5 max-md:gap-2.5' : 'h-16 pl-3 pr-5'}`}>
      {icon === 'code'
        ? <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-primary-weak text-primary"><Icon name={icon} className="size-5" /></span>
        : <BrandMark name={name} />}
      <span className="min-w-0 leading-tight"><span className={`flex items-center gap-2 font-semibold text-ink ${wrap ? 'flex-wrap text-[14px] md:text-[15px]' : 'text-[15px]'}`}><span className={wrap ? 'break-words' : 'truncate'}>{name}</span>{beta && <Chip>베타</Chip>}</span><span className="text-[13px] text-sub">{how}</span></span>
    </li>
  )
}

export function CtaBand({ onStart, signedIn, title = '지금 워크스페이스를 만들어 보세요' }: { onStart: () => void; signedIn: boolean; title?: string }) {
  return (
    <section className="mx-auto max-w-[1200px] px-5 pb-20 md:px-6 md:pb-32 [.bg-grey-50+&]:pt-16 md:[.bg-grey-50+&]:pt-24">
      <div data-reveal className="brand-panel relative overflow-hidden rounded-[32px] px-6 py-16 text-center md:py-20">
        <h2 className="relative mx-auto max-w-2xl text-[30px] font-bold leading-tight tracking-[-0.03em] text-white text-balance md:text-[42px]">{title}</h2>
        <p className="relative mt-4 text-[17px] text-white">팀원은 메일로 초대하면 돼요.</p>
        <button className="relative mt-10 inline-flex h-14 items-center rounded-2xl bg-white px-7 text-[17px] font-semibold text-primary-text transition-[background-color,transform] duration-150 hover:bg-primary-weak active:scale-[0.98]" onClick={onStart}>{signedIn ? '콘솔로 가기' : '무료로 시작하기'}</button>
      </div>
    </section>
  )
}
