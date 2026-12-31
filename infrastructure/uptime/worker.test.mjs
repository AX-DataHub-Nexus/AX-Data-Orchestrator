import assert from 'node:assert/strict'
import test from 'node:test'
import { check } from './worker.mjs'

test('one alert per outage, none while up or already told, an error when GitHub refuses', async () => {
  let up = true, github = 200, runs = [], started = 0
  globalThis.fetch = async (url, init) => {
    if (url === 'https://x/livez') return up ? Response.json({ status: 'UP' }) : new Response('<html>', { status: 200 })
    if (github !== 200) return new Response('{}', { status: github })
    if (init.method !== 'POST') return Response.json({ workflow_runs: runs })
    started++
    runs = [{ status: 'completed', conclusion: 'failure', created_at: new Date().toISOString() }]
    return new Response(null, { status: 204 })
  }
  const run = () => check({ PROBE_URL: 'https://x/livez', GITHUB_TOKEN: 't' }, async () => {})
  await run()
  assert.equal(started, 0)
  up = false
  github = 401
  await assert.rejects(run(), /github HTTP 401/)
  github = 200
  await run()
  await run()
  assert.equal(started, 1)
  runs[0].created_at = new Date(Date.now() - 7 * 3600_000).toISOString() // still down 7 hours later
  await run()
  assert.equal(started, 2)
})
