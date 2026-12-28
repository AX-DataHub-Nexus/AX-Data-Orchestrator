import { lazy, Suspense, useEffect, useState, type ComponentType } from 'react'
import { currentUser, SIGNED_OUT, type SignedIn } from './lib/auth'
import { navigate, usePath } from './lib/nav'
import { ErrorBox } from './lib/ui'
import { Splash } from './components/Splash'
import { INVITE_KEY } from './pages/AcceptInvite'

// The site and the console load as separate chunks. A chunk missing after a deploy reloads the page once.
function page<P extends object>(load: () => Promise<ComponentType<P>>) {
  return lazy(() => load().then((c) => { sessionStorage.removeItem('udcp.chunk-reload'); return { default: c } }, (err) => {
    if (sessionStorage.getItem('udcp.chunk-reload')) throw err
    sessionStorage.setItem('udcp.chunk-reload', '1')
    window.location.reload()
    return new Promise<never>(() => {})
  }))
}
const Console = page(() => import('./pages/Console').then((m) => m.Console))
const Landing = page(() => import('./pages/Landing').then((m) => m.Landing))
const SPLASH_KEY = 'udcp.splash'
// Mounts in the same Suspense boundary as the page, so it runs only once the page chunk has rendered.
function Ready({ on }: { on: (v: boolean) => void }) { useEffect(() => on(true), [on]); return null }
const wait = <p role="status" className="grid min-h-screen place-items-center text-[15px] text-sub">잠시만 기다려 주세요…</p>

export default function App() {
  const path = usePath()
  const [user, setUser] = useState<SignedIn | null | undefined>(undefined)
  const [error, setError] = useState<unknown>(null)
  const [ready, setReady] = useState(false)
  // Branded splash: every console boot, but the public site only on its first load in a session.
  const [splash] = useState(() => window.location.pathname.startsWith('/app') || !sessionStorage.getItem(SPLASH_KEY))
  useEffect(() => { if (splash) sessionStorage.setItem(SPLASH_KEY, '1') }, [splash])

  useEffect(() => {
    if (window.location.pathname === '/invite') {
      // Token is in the fragment (never sent to servers); keep it only until login completes.
      const token = new URLSearchParams(window.location.hash.slice(1)).get('token')
      if (token) sessionStorage.setItem(INVITE_KEY, token)
      navigate('/app', true)
    }
    if (window.location.pathname === '/callback') navigate('/app', true) // old SPA callback links: the API finishes login now
    currentUser().then(setUser, (err) => { setError(err); setUser(null) })
    const onGone = () => setUser(null) // the API said the session ended: back to the login page
    window.addEventListener(SIGNED_OUT, onGone)
    return () => window.removeEventListener(SIGNED_OUT, onGone)
  }, [])

  const inApp = path.startsWith('/app')
  // Signed out in the console: our own Google-only login page, which comes back here afterwards.
  useEffect(() => { if (inApp && user === null) navigate(`/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`, true) }, [inApp, user])

  const overlay = splash ? <Splash session={user !== undefined} done={ready} /> : null
  const fallback = splash && !ready ? null : wait
  if (user === undefined || (inApp && !user)) return overlay ?? wait
  if (!inApp) {
    return (<>
      <Suspense fallback={fallback}>
        <Ready on={setReady} />
        <Landing signedIn={!!user} onStart={() => navigate(user ? '/app' : '/signup')} onLogin={() => navigate('/login')} />
        {error ? <div className="fixed bottom-6 left-1/2 w-[min(420px,calc(100vw-32px))] -translate-x-1/2"><ErrorBox error={error} /></div> : null}
      </Suspense>
      {overlay}
    </>)
  }
  return <><Suspense fallback={fallback}><Ready on={setReady} /><Console path={path} /></Suspense>{overlay}</>
}
