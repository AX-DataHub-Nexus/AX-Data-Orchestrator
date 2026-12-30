import { Suspense, useEffect, useRef, useState } from 'react'
import { page } from './lib/lazy'
import { currentUser, SIGNED_OUT, type SignedIn } from './lib/auth'
import { navigate, usePath } from './lib/nav'
import { ErrorBox } from './lib/ui'
import { Splash } from './components/Splash'
import { INVITE_KEY } from './pages/AcceptInvite'

const Console = page(() => import('./pages/Console').then((m) => m.Console))
const Admin = page(() => import('./pages/Admin').then((m) => m.Admin))
const Landing = page(() => import('./pages/Landing').then((m) => m.Landing))
const booting = window.location.pathname.startsWith('/app')
if (booting) void import('./pages/Console')  // fetch the console chunk while the session check runs, not after it
// Mounts in the same Suspense boundary as the page, so it runs only once the page chunk has rendered.
function Ready({ on }: { on: (v: boolean) => void }) { useEffect(() => on(true), [on]); return null }
const wait = <main className="grid min-h-screen place-items-center"><p role="status" className="text-[15px] text-sub">잠시만 기다려 주세요…</p></main>

export default function App() {
  const path = usePath()
  const [user, setUser] = useState<SignedIn | null | undefined>(undefined)
  const [error, setError] = useState<unknown>(null)
  const [ready, setReady] = useState(false)
  const readyNow = useRef(false)
  useEffect(() => { readyNow.current = ready }, [ready])
  // Branded splash: console boot only, and only when it takes longer than 300ms. The public site never waits for it.
  const [splash, setSplash] = useState(false)
  useEffect(() => {
    if (!booting) return
    const t = setTimeout(() => { if (!readyNow.current) setSplash(true) }, 300)
    return () => clearTimeout(t)
  }, [])

  useEffect(() => {
    if (window.location.pathname === '/invite') {
      // Token is in the fragment (never sent to servers); keep it only until login completes.
      const token = new URLSearchParams(window.location.hash.slice(1)).get('token')
      if (token) sessionStorage.setItem(INVITE_KEY, token)
      navigate('/app', true)
    }
    if (window.location.pathname === '/callback') navigate('/app', true) // old SPA callback links: the API finishes login now
    currentUser().then(setUser, setError) // not known is not signed out: the console says so instead of asking for a login
    const onGone = () => setUser(null) // the API said the session ended: back to the login page
    window.addEventListener(SIGNED_OUT, onGone)
    return () => window.removeEventListener(SIGNED_OUT, onGone)
  }, [])

  const admin = path === '/admin' || path.startsWith('/admin/')
  const inApp = path.startsWith('/app') || admin
  // Signed out in the console: our own Google-only login page, which comes back here afterwards.
  useEffect(() => { if (inApp && user === null) navigate(`/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`, true) }, [inApp, user])

  // The public site renders at once; only its header CTA changes once the session is known (unknown counts as signed out).
  if (!inApp) {
    return (
      <Suspense fallback={null}>
        <Landing signedIn={!!user} onStart={() => navigate(user === null ? '/signup' : '/app')} onLogin={() => navigate('/login')} />
        {error && (path === '/login' || path === '/signup') ? <div className="fixed bottom-6 left-1/2 w-[min(420px,calc(100vw-32px))] -translate-x-1/2"><ErrorBox error={error} /></div> : null}
      </Suspense>
    )
  }
  const overlay = splash ? <Splash session={user !== undefined} done={ready} /> : null
  if (user === undefined && error) return (
    <main className="mx-auto grid min-h-screen max-w-[480px] place-items-center px-4"><ErrorBox error={error} onRetry={() => window.location.reload()} /></main>
  )
  if (!user) return overlay ?? wait
  if (admin) return <Suspense fallback={wait}><Admin /></Suspense>
  return <><Suspense fallback={overlay ? null : wait}><Ready on={setReady} /><Console path={path} /></Suspense>{overlay}</>
}
