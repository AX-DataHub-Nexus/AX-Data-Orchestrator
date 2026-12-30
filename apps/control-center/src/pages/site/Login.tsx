import { useEffect, useState } from 'react'
import { login } from '../../lib/auth'
import { GoogleG, Icon, Wordmark } from '../../lib/icons'
import { navigate } from '../../lib/nav'
import { BLOCKED_MESSAGE } from '../../lib/operator'
import { OPEN_DATA, TOTAL } from './data'
import { Link, type SiteProps } from './Shell'

// Sign-in is Google only (ADR-0008): one button signs in or up. /login and /signup differ only in what they say:
// a returning user is told "sign in", a new one what they get. next is only ever a console path.
const COPY = {
  login: { tab: '로그인', title: 'Nexus에 로그인', lead: '가입할 때 쓴 Google 계정으로 로그인해요.',
    points: ['처음이어도 같은 버튼으로 바로 가입돼요. 비밀번호는 만들지 않아요.', 'Nexus는 Google 계정의 이름, 이메일, 프로필 사진만 받아요.', '연결에 쓰는 키는 암호화해서 보관하고, 다시 보여 주지 않아요.'],
    other: ['처음이신가요?', '무료로 시작하기', '/signup'] },
  signup: { tab: '무료로 시작하기', title: 'Nexus 무료로 시작하기', lead: 'Google 계정 하나로 가입하고, 바로 워크스페이스를 만들어요.',
    points: ['무료 베타 기간이라 카드 등록 없이 시작해요. 연결, 데이터셋, 데이터 가공은 무료이고, AI는 매달 정해진 AI 사용 횟수 안에서 쓰거나 내 Gemini 키로 써요.', '연결에 쓰는 키는 암호화해서 보관하고, 다시 보여 주지 않아요.', '가입하면 홈에 시작하기 체크리스트가 보여요. 팀원은 메일로 초대하면 돼요.'],
    other: ['이미 계정이 있나요?', '로그인', '/login'] },
} as const

export function Login({ signedIn, signup = false }: SiteProps & { signup?: boolean }) {
  const c = COPY[signup ? 'signup' : 'login']
  const raw = new URLSearchParams(window.location.search).get('next') ?? ''
  const next = /^\/app(\/[\w/-]*)?$/.test(raw) ? raw : '/app'
  const blocked = new URLSearchParams(window.location.search).get('blocked') === '1' // the sign-in callback refused a blocked account (ADR-0018)
  const failed = new URLSearchParams(window.location.search).get('failed') === '1' // sign-in did not finish (main.problem)
  const [busy, setBusy] = useState(false)
  useEffect(() => { document.title = `${c.tab} — Nexus` }, [c.tab])
  // back from Google (bfcache): the button must not stay disabled
  useEffect(() => {
    const back = (e: PageTransitionEvent) => { if (e.persisted) setBusy(false) }
    window.addEventListener('pageshow', back)
    return () => window.removeEventListener('pageshow', back)
  }, [])
  useEffect(() => { if (signedIn) navigate(next, true) }, [signedIn, next])

  return (
    <main className="grid min-h-svh bg-white lg:grid-cols-[minmax(420px,44%)_1fr]">
      <aside className="relative hidden overflow-hidden brand-panel p-14 text-white lg:flex lg:flex-col">
        <img src="/brand/routes.svg" alt="" className="pointer-events-none absolute inset-0 size-full object-cover" />
        <Link to="/" className="relative w-fit rounded-lg focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-white" aria-label="Nexus 홈">
          <img src="/brand/nexus-logo-white.svg" alt="" className="h-10 w-auto" />
        </Link>
        <div className="relative mt-auto">
          <p className="text-[34px] font-bold leading-[1.32] tracking-[-0.035em]">연결하고, 정리하고,<br />팀의 API로 내보내요</p>
          <p className="mt-5 flex items-center gap-2 text-[15px] text-white"><Icon name="lock" className="size-4" />{TOTAL}가지 연결 · 공개 데이터 {OPEN_DATA.length}곳 · 키는 암호화해서 보관해요</p>
        </div>
      </aside>

      <section className="flex flex-col px-6 py-8 md:px-12">
        <div className="flex items-center justify-between">
          <Link to="/" className="rounded-lg lg:invisible" aria-label="Nexus 홈"><Wordmark className="h-8 w-auto" /></Link>
          <Link to="/" className="inline-flex h-10 items-center gap-1.5 rounded-xl px-3 text-[14px] font-semibold text-sub transition-colors hover:bg-grey-100 hover:text-ink">
            <Icon name="arrow" className="size-4 rotate-180" />홈으로
          </Link>
        </div>

        <div className="mx-auto my-auto w-full max-w-[400px] py-16">
          <h1 className="text-[32px] font-bold leading-[1.25] tracking-[-0.035em] md:text-[36px]">{c.title}</h1>
          <p className="mt-3 text-[17px] leading-[1.7] text-body">{c.lead}</p>
          {blocked && <p role="alert" className="mt-6 rounded-2xl bg-grey-50 p-4 text-[15px] leading-relaxed text-err">{BLOCKED_MESSAGE}</p>}
          {failed && <p role="alert" className="mt-6 rounded-2xl bg-grey-50 p-4 text-[15px] leading-relaxed text-err">로그인을 마치지 못했어요. 잠시 후 다시 시도해 주세요. 계속되면 이메일 인증을 마친 Google 계정인지 확인해 주세요.</p>}

          <button type="button" disabled={busy} onClick={() => { setBusy(true); void login(next).catch(() => setBusy(false)) }}
            className="mt-10 flex h-14 w-full items-center justify-center gap-3 rounded-2xl bg-white text-[17px] font-semibold text-ink ring-1 ring-grey-300 transition-[background-color,box-shadow] hover:bg-grey-50 hover:ring-grey-400 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary active:bg-grey-100 disabled:cursor-progress disabled:opacity-70">
            <GoogleG className="size-5" />
            {busy ? '로그인하는 중…' : 'Google로 계속하기'}
          </button>
          <p className="mt-3 text-[13px] leading-relaxed text-sub">계속하면 <Link to="/terms" className="underline underline-offset-2 hover:text-ink">이용약관</Link>과 <Link to="/privacy" className="underline underline-offset-2 hover:text-ink">개인정보처리방침</Link>에 동의하게 돼요.</p>
          {import.meta.env.DEV && <p className="mt-3 text-[13px] leading-relaxed text-sub">개발 서버에 Google 키가 없으면 개발용 계정(dev@nexus.local)으로 바로 로그인돼요.</p>}

          <div className="mt-10 grid gap-3 border-t border-grey-200 pt-6 text-[14px] leading-[1.7] text-sub">
            {c.points.map((t) => <p key={t} className="flex gap-2"><Icon name="check" className="mt-1 size-4 shrink-0 text-primary" />{t}</p>)}
          </div>
          <p className="mt-8 text-[15px] text-sub">{c.other[0]} <Link to={c.other[2] + window.location.search} className="font-semibold text-primary-text hover:underline">{c.other[1]}</Link></p>
        </div>
      </section>
    </main>
  )
}
