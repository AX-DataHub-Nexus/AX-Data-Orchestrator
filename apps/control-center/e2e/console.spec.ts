import { expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'

// Real console, real API, real session: no mocks. Each test leaves its objects in the throwaway workspace.

test('first visit shows the tour once', async ({ page }) => {
  await page.addInitScript(() => { if (!sessionStorage.getItem('e2e')) { localStorage.removeItem('udcp.tutorial.v2'); sessionStorage.setItem('e2e', '1') } })
  await page.goto('/app')
  await page.getByRole('dialog', { name: 'Nexus는 이렇게 나뉘어 있어요' }).getByRole('button', { name: '건너뛰기' }).click()
  await page.reload()
  await expect(page.getByRole('dialog', { name: 'Nexus는 이렇게 나뉘어 있어요' })).toHaveCount(0)
})

// Old /app/<page> links (the other tests use them) open the workspace in the address; an unknown one never falls back.
test('workspace is in the address', async ({ page }) => {
  await page.goto('/app/sources?from=e2e')
  await expect(page).toHaveURL(/\/app\/w\/zz_test_e2e_[0-9a-f]+\/sources\?from=e2e$/)
  await page.goto('/app/w/zz_no_such_workspace/data')
  await expect(page.getByText('워크스페이스를 찾을 수 없거나 접근 권한이 없어요')).toBeVisible()
})

test('example data connects', async ({ page }) => {
  await page.goto('/app/sources')
  await page.getByRole('button', { name: '첫 데이터 연결하기' }).click()
  await page.getByRole('button', { name: /예시 데이터/ }).click()
  await page.getByRole('button', { name: '저장하고 연결 확인' }).click()
  await expect(page.getByText('연결됨').first()).toBeVisible()
})

test('webhook shows its receiving address', async ({ page }) => {
  await page.goto('/app/sources')
  await page.getByRole('button', { name: '데이터 연결', exact: true }).click()
  await page.getByRole('button', { name: '웹훅 (받기)' }).click()
  await page.getByLabel(/서명 비밀값/).fill('e2e-signing-secret-0123456789')
  await page.getByRole('button', { name: '저장하고 연결 확인' }).click()
  await expect(page.getByText('받는 주소')).toBeVisible()  // the new connection opens on its own
  await expect(page.getByText('아직 받은 이벤트가 없어요', { exact: false }).first()).toBeVisible()
  await expect(page.locator('code', { hasText: '/api/v1/hooks/' })).toBeVisible()
})

test('API token is shown once and can be revoked', async ({ page }) => {
  await page.goto('/app/billing')
  await page.getByRole('tab', { name: 'API 토큰' }).click()
  await page.getByRole('button', { name: '토큰 만들기' }).first().click()
  await page.getByPlaceholder('예: 매일 밤 적재 스크립트').fill('e2e')
  await page.getByRole('combobox', { name: '유효 기간' }).click()  // the list escapes the dialog's scroller
  const opts = page.getByRole('listbox')
  await expect(opts).toBeVisible()
  await expect(opts.getByRole('option').last()).toBeInViewport()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toBeVisible()  // Esc closes the list, not the dialog
  await page.getByRole('button', { name: '만들기', exact: true }).click()
  await expect(page.locator('code', { hasText: /^nx_/ })).toBeVisible()
  await page.getByRole('button', { name: '다 했어요' }).click()
  await expect(page.getByText('e2e', { exact: true })).toBeVisible()
  page.once('dialog', d => d.accept())  // revoking asks first
  await page.getByRole('button', { name: '폐기' }).click()
  await expect(page.getByText('API 토큰이 없어요')).toBeVisible()
})

test('past conversations open empty for a new member', async ({ page }) => {
  await page.goto('/app/assistant')
  await page.getByRole('button', { name: '지난 대화' }).click()
  await expect(page.getByText('저장된 대화가 없어요')).toBeVisible()
})

test('public status page reports every part', async ({ page }) => {
  await page.goto('/status')
  await expect(page.getByRole('status')).toHaveText('모든 서비스가 정상이에요.')
  await expect(page.getByText('정상', { exact: true })).toHaveCount(5)
})

test('a Postgres table imports as a dataset', async ({ page }) => {
  // the local DB itself, read as the read-only role; run with .env sourced and UDCP_EGRESS_ALLOWLIST=127.0.0.1:$PG_PORT on the API
  test.skip(!process.env.PG_READER_PASSWORD || !process.env.PG_PORT, 'SKIPPED: PG_READER_PASSWORD/PG_PORT not in the environment')
  const r = await page.request.post('/api/v1/connections', {
    headers: { 'X-CSRF': '1', 'X-Tenant-Id': readFileSync('e2e/.tenant', 'utf8').trim() },
    data: { preset: 'postgresql', name: 'E2E Postgres', config: { host: '127.0.0.1', port: Number(process.env.PG_PORT), database: 'udcp', sslmode: 'disable' },
      secret: { username: 'udcp_reader', password: process.env.PG_READER_PASSWORD } } })
  expect(r.ok()).toBeTruthy()
  await page.goto('/app/data')
  await page.getByRole('button', { name: /E2E Postgres/ }).click()
  await page.getByRole('button', { name: '새로 읽기' }).click()
  await page.getByRole('button', { name: /demo_sales/ }).first().click()
  await page.getByRole('button', { name: '데이터셋으로 가져오기' }).click()
  await expect(page.getByText('가져오기를 시작했어요')).toBeVisible()
  await expect(async () => {
    await page.reload()
    await page.getByRole('tab', { name: /가져온 데이터/ }).click()
    await expect(page.getByText(/SQL 조회 · \d+행/)).toBeVisible({ timeout: 2000 })
  }).toPass({ timeout: 25_000 })
  await page.getByText(/SQL 조회 · \d+행/).click()
  await expect(page.getByText('실행 이력')).toBeVisible()
  const chart = page.getByRole('img', { name: /별 / })  // the dataset chart draws from the imported rows
  await expect(chart).toBeVisible()
  await chart.screenshot({ path: 'test-results/dataset-chart.png' })
  await expect(page.getByRole('listitem').filter({ hasText: /\d+행$/, hasNot: page.getByRole('button') }).getByText('완료')).toBeVisible()  // a run row, not the dataset row around it
  page.once('dialog', (d) => void d.accept())
  await page.getByRole('button', { name: '데이터셋 삭제' }).click()
  await expect(page.getByText(/SQL 조회 · \d+행/)).toHaveCount(0)
})

test('a recipe link opens as an unsaved pipeline', async ({ page }) => {
  const graph = { nodes: [{ id: 'sql_a', type: 'source.sql', config: { sql: 'select 1 as n' }, position: { x: 40, y: 40 } },
    { id: 'out_a', type: 'output', config: {}, position: { x: 280, y: 40 } }], edges: [{ source: 'sql_a', target: 'out_a', targetHandle: null }] }
  const enc = Buffer.from(JSON.stringify({ name: '받은 레시피', graph })).toString('base64url')
  await page.goto(`/app/pipelines#recipe=${enc}`)
  await expect(page.getByText('링크로 받은 레시피를 열었어요', { exact: false })).toBeVisible()
  await expect(page.getByLabel('파이프라인 이름')).toHaveValue('받은 레시피')
  await expect(page.getByRole('button', { name: '저장', exact: true })).toBeEnabled()
  expect(page.url()).not.toContain('#recipe=')  // dropped from the address bar
  page.once('dialog', (d) => void d.accept())  // the opened recipe is unsaved
  await page.goto('/app/pipelines#recipe=not-json')
  await expect(page.getByText('레시피 링크를 읽지 못했어요')).toBeVisible()
})
