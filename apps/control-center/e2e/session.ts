import { execFileSync } from 'node:child_process'
import { writeFileSync } from 'node:fs'

// A real BFF session for a throwaway Keycloak user (apps/api-server/tests/e2e_session.py), stored as Playwright state.
export default function setup() {
  const out = execFileSync('bash', ['-c', 'set -a && . ../../.env && set +a && uv run python tests/e2e_session.py'],
    { cwd: '../api-server', encoding: 'utf8', stdio: ['ignore', 'pipe', 'inherit'] })
  const s = JSON.parse(out.trim().split('\n').pop()!) as { cookie: string; sid: string; user_id: string; tenant_id: string }
  const base = new URL(process.env.E2E_BASE_URL ?? 'http://127.0.0.1:5173')
  writeFileSync('e2e/.auth.json', JSON.stringify({
    cookies: [{ name: s.cookie, value: s.sid, domain: base.hostname, path: '/', expires: -1, httpOnly: true, secure: false, sameSite: 'Lax' }],
    // the first-visit tour is tested on its own (console.spec.ts); the other tests start past it
    origins: [{ origin: base.origin, localStorage: [{ name: 'udcp.tutorial.v2', value: 'done' }] }],
  }))
  writeFileSync('e2e/.user', s.user_id)
  writeFileSync('e2e/.tenant', s.tenant_id)
}
