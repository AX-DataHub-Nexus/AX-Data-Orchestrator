import { execFileSync } from 'node:child_process'
import { readFileSync, rmSync } from 'node:fs'

export default function teardown() {
  const id = readFileSync('e2e/.user', 'utf8').trim()
  // the throwaway identity's account id (apps/api-server/tests/idp.py User)
  if (!/^google:zz-test-[0-9a-f]{32}$/.test(id)) throw new Error('unexpected user id')
  execFileSync('bash', ['-c', `set -a && . ../../.env && set +a && uv run python tests/e2e_session.py delete ${id}`],
    { cwd: '../api-server', stdio: 'inherit' })
  rmSync('e2e/.auth.json', { force: true }); rmSync('e2e/.user', { force: true }); rmSync('e2e/.tenant', { force: true })
}
