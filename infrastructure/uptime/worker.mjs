// Uptime probe (ADR-0016 §3). GitHub runs our */5 schedule only every few hours, so a Cloudflare cron asks livez every
// 5 minutes (it also keeps Render awake; livez never touches Neon). When livez fails twice it starts the repo's `uptime`
// workflow, which checks again and, when that fails too, makes GitHub mail the owner of the token.
const REPO = 'https://api.github.com/repos/AX-DataHub-Nexus/AX-Data-Orchestrator/actions/workflows/uptime.yml'
const AGAIN = 6 * 3600_000 // still down: one mail per 6 hours

async function up(url) {
  try {
    const r = await fetch(url, { signal: AbortSignal.timeout(60_000) })
    return r.status === 200 && (await r.json()).status === 'UP'
  } catch {
    return false
  }
}

async function github(env, path, init) {
  const r = await fetch(REPO + path, {
    ...init, signal: AbortSignal.timeout(20_000),
    headers: { authorization: `Bearer ${env.GITHUB_TOKEN}`, accept: 'application/vnd.github+json', 'user-agent': 'uptime-probe' },
  })
  if (!r.ok) throw new Error(`github HTTP ${r.status}`) // shows as a failed cron run; tried again on the next one
  return r
}

export async function check(env, wait = (ms) => new Promise((done) => setTimeout(done, ms))) {
  if (await up(env.PROBE_URL)) return
  await wait(20_000) // a restart or a deploy is not an outage
  if (await up(env.PROBE_URL)) return
  const [last] = (await (await github(env, '/runs?per_page=1')).json()).workflow_runs
  const told = last && (last.status !== 'completed' || last.conclusion === 'failure') && Date.now() - Date.parse(last.created_at) < AGAIN
  if (!told) await github(env, '/dispatches', { method: 'POST', body: JSON.stringify({ ref: 'main' }) })
}

export default { scheduled: (_controller, env) => check(env) }
