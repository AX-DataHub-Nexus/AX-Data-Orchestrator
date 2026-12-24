// BFF session (ADR-0010): the API keeps the tokens; the browser only has an HttpOnly cookie it cannot read.
// Google SSO only (ADR-0008): the API's /auth/login sends kc_idp_hint=google, so Keycloak goes straight to Google.
export type SignedIn = { sub: string; email: string | null; name: string | null }

const AUTHORITY = import.meta.env.VITE_OIDC_AUTHORITY ?? 'http://127.0.0.1:18080/realms/udcp'
export const CSRF = { 'X-CSRF': '1' } // cookie-authenticated writes must carry it (the API refuses them otherwise)
export const SIGNED_OUT = 'udcp:signedout' // window event: the session ended (expired, logged out elsewhere)

export async function currentUser(): Promise<SignedIn | null> {
  const r = await fetch('/api/v1/auth/session', { cache: 'no-store' })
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

const go = (next: string, action?: string) =>
  window.location.assign(`/api/v1/auth/login?${new URLSearchParams({ next, ...(action ? { action } : {}) })}`)

// next is the page to return to after login (the API accepts same-site paths only).
export const login = async (next = '/app') => {
  if (await devSignin()) { window.location.assign(next); return }
  go(next)
}
export const logout = async () => {
  await fetch('/api/v1/auth/logout', { method: 'POST', headers: CSRF }).catch(() => undefined)
  window.location.assign('/')
}
// Account deletion, identity half: Keycloak asks the user to confirm and deletes the account (kc_action).
export const deleteAccount = async () => go('/', 'delete_account')
// Keycloak account console: the user can see and sign out their own devices and sessions.
export const accountUrl = `${AUTHORITY}/account`
