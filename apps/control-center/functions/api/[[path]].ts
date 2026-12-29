// Same-origin API proxy (ADR-0016 §1): /api/* on Pages -> Render. Only this path runs a Function (public/_routes.json).
// Cookies (__Host-udcp_sid), CSRF headers and Set-Cookie pass through untouched: the API already sets Secure, Path=/ and no Domain.
import catalog from '../../../../packages/shared/errors/catalog.json'

type Env = { RENDER_ORIGIN: string; ORIGIN_SECRET: string }
type Ctx = { request: Request; env: Env }

const MAX_BODY = 2 * 1024 * 1024 // was Caddy request_body 2MB
const HEADERS_TIMEOUT_MS = 90_000 // Render free wakes in about a minute; the body stream is not timed
const HIDDEN = /^\/api\/v1\/(docs|redoc|openapi\.json)/ // API docs stay off the public site
// _headers does not apply to Function responses (incl. problem/404), so the API path gets its own
const SECURITY: Record<string, string> = {
  'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY',
  'Strict-Transport-Security': 'max-age=31536000; includeSubDomains',
  'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'", 'Referrer-Policy': 'strict-origin-when-cross-origin',
}
function secure(r: Response): Response {
  for (const [k, v] of Object.entries(SECURITY)) r.headers.set(k, v)
  return r
}

type Code = keyof typeof catalog
function problem(code: Code): Response {
  const e = catalog[code]
  const trace = crypto.randomUUID()
  return Response.json({
    type: `https://udcp.local/errors/${code}`, title: e.ko, status: e.status, instance: trace,
    error_code: code, error_category: code.split('.')[0], error_message: e.ko, technical_detail: null,
    retryable: e.retryable, retry_count: 0, recovery_action: e.recovery_action, trace_id: trace,
    occurred_at: new Date().toISOString(),
  }, { status: e.status, headers: { ...SECURITY, 'Content-Type': 'application/problem+json' } })
}

export async function onRequest({ request, env }: Ctx): Promise<Response> {
  const url = new URL(request.url)
  // '//host' after normalisation would make new URL(path, origin) leave the origin and carry ORIGIN_SECRET away
  if (!url.pathname.startsWith('/api/') || url.pathname.startsWith('//') || HIDDEN.test(url.pathname)) {
    return secure(new Response('Not Found', { status: 404 }))
  }
  const target = new URL(env.RENDER_ORIGIN)
  if (target.protocol !== 'https:') return problem('NET.CONNECT_REFUSED') // never send the secret in clear text
  target.pathname = url.pathname // host stays RENDER_ORIGIN's whatever the path holds
  target.search = url.search
  // shortcut: checks Content-Length only; a chunked body without it is left to the API's own limits
  if (Number(request.headers.get('Content-Length') ?? 0) > MAX_BODY) return problem('FILE.TOO_LARGE')

  const headers = new Headers(request.headers)
  headers.delete('X-Origin-Auth') // a client may not forge either header
  headers.delete('X-Client-IP')
  headers.set('X-Origin-Auth', env.ORIGIN_SECRET)
  const ip = request.headers.get('CF-Connecting-IP')
  if (ip) headers.set('X-Client-IP', ip)

  const ctl = new AbortController()
  const timer = setTimeout(() => ctl.abort(), HEADERS_TIMEOUT_MS)
  let res: Response
  try {
    res = await fetch(target, {
      method: request.method, headers, body: request.body, redirect: 'manual', signal: ctl.signal, // 302 + Set-Cookie of login go back as-is
    })
  } catch {
    // a timed-out POST may already have run upstream: report it as a timeout, not a retryable refusal
    return problem(ctl.signal.aborted ? 'TIMEOUT.READ' : 'NET.CONNECT_REFUSED')
  } finally {
    clearTimeout(timer)
  }
  return secure(new Response(res.body, res)) // streams the body; keeps every Set-Cookie
}
