// BFF session (ADR-0010): the API keeps the tokens; the browser only has an HttpOnly cookie it cannot read.
// Google SSO only (ADR-0015 §3): the API's /auth/login goes straight to Google and checks the result itself.
export type SignedIn = { sub: string; email: string | null; name: string | null }

export const CSRF = { 'X-CSRF': '1' } // cookie-authenticated writes must carry it (the API refuses them otherwise)
export const SIGNED_OUT = 'udcp:signedout' // window event: the session ended (expired, logged out elsewhere)

// The free server sleeps and takes up to a minute to wake; its host then answers 502-504 with a page that is not ours
// (not JSON). A read waits for it; a write is never sent twice.
const WAKE_MS = 60_000
export async function awake(url: string, init: RequestInit = {}): Promise<Response> {
  for (const end = Date.now() + WAKE_MS; ;) {
    const r = await fetch(url, init)
    const asleep = [502, 503, 504].includes(r.status) && !r.headers.get('content-type')?.includes('json')
    if (!asleep || (init.method ?? 'GET') !== 'GET' || Date.now() >= end) return r
    await new Promise((done) => setTimeout(done, 3000))
  }
}

export async function currentUser(): Promise<SignedIn | null> {
  const r = await awake('/api/v1/auth/session', { cache: 'no-store' })
  if (!r.ok) throw new Error('세션을 확인하지 못했어요.')
  const b = await r.json()
  return b.authenticated ? { sub: b.sub, email: b.email ?? null, name: b.name ?? null } : null
}

// Development only: the API offers /auth/dev-login (dev@nexus.local) while Google is not configured; 404 otherwise.
async function devSignin(): Promise<boolean> {
  if (!import.meta.env.DEV) return false
  const r = await fetch('/api/v1/auth/dev-login', { method: 'POST', headers: CSRF })
  return r.ok
}

const go = (next: string) => window.location.assign(`/api/v1/auth/login?${new URLSearchParams({ next })}`)

// next is the page to return to after login (the API accepts same-site paths only).
export const login = async (next = '/app') => {
  if (await devSignin()) { window.location.assign(next); return }
  go(next)
}
export const logout = async () => {
  // The server must end the session first; on failure the cookie stays, so the user can try again.
  const r = await fetch('/api/v1/auth/logout', { method: 'POST', headers: CSRF }).catch(() => null)
  if (!r?.ok) { window.alert('로그아웃하지 못했어요. 잠시 후 다시 시도해 주세요.'); return }
  window.location.assign('/')
}
// Account deletion: DELETE /me already removed the memberships and ended every session; the Google account is the user's.
export const deleteAccount = async () => window.location.assign('/')
