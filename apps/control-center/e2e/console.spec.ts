import { devices, expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'

// Real console, real API, real session: no mocks. Each test leaves its objects in the throwaway workspace.

// The tour opens only from the home page's 'Nexus 둘러보기' (Console.tsx), never on its own.
test('tour opens on request only', async ({ page }) => {
  await page.goto('/app')
  const tour = page.getByRole('dialog', { name: 'Nexus는 이렇게 나뉘어 있어요' })
  await page.getByRole('button', { name: 'Nexus 둘러보기' }).click()
  await tour.getByRole('button', { name: '건너뛰기' }).click()
  await expect(tour).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('button', { name: 'Nexus 둘러보기' })).toBeVisible()
  await expect(tour).toHaveCount(0)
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
  await page.getByRole('button', { name: /예시 데이터/ }).click()  // no key: this one press connects it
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
  await page.goto('/app/api-docs#tokens')  // tokens live on the API page now, not a billing tab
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
  await page.getByRole('button', { name: '폐기: e2e' }).click()
  await page.getByRole('dialog').getByRole('button', { name: '폐기', exact: true }).click()  // revoking asks first (in-page dialog)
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

// Phones: the home flow animates (it used to be a static copy below md) and a tap does not leave the marquee paused
// (a tap sets a sticky :hover). Reduced motion still means no motion.
const { defaultBrowserType: _engine, ...phone } = devices['Pixel 7']
test.describe('home page motion on a phone', () => {
  test.use(phone)
  const marquee = (page: import('@playwright/test').Page) => page.locator('.marquee-track').first().evaluate((t) => t.getAnimations()[0]?.playState ?? 'none')
  test('flow and marquee keep moving', async ({ page }) => {
    await page.goto('/')
    const dot = page.locator('.join-dot').first()
    await dot.evaluate((d) => d.scrollIntoView({ block: 'center' }))  // scrollIntoViewIfNeeded waits for a dot that never rests
    const y = () => dot.evaluate((d) => getComputedStyle(d).transform)
    await expect.poll(async () => { const a = await y(); await page.waitForTimeout(150); return a !== await y() }).toBe(true)
    await page.locator('.marquee').first().tap({ position: { x: 60, y: 10 } })
    expect(await marquee(page)).toBe('running')
  })
  test('reduced motion stays still', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.goto('/')
    await expect(page.locator('.join-dot').first()).toBeHidden()
    expect(await marquee(page)).toBe('none')
    // the visitor can turn it on here, and the choice survives a reload
    await page.getByRole('button', { name: '움직임 켜기' }).click()
    expect(await marquee(page)).toBe('running')
    await page.reload()
    await expect(page.getByRole('button', { name: '움직임 끄기' })).toHaveAttribute('aria-pressed', 'true')
    expect(await marquee(page)).toBe('running')
    await page.getByRole('button', { name: '움직임 끄기' }).click()
    expect(await marquee(page)).toBe('none')
  })
  test('the film loads only in view, and only on request under reduced motion', async ({ page }) => {
    const film = page.locator('#film video')
    const src = () => film.evaluate((v: HTMLVideoElement) => v.src)
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.goto('/')
    await film.scrollIntoViewIfNeeded()
    await page.waitForTimeout(800)
    expect(await src()).toBe('')
    await page.getByRole('button', { name: '영상 재생' }).click()
    await expect.poll(src).toMatch(/^blob:/)
    await page.emulateMedia({ reducedMotion: 'no-preference' })
    await page.reload()
    await page.waitForTimeout(800)
    expect(await src()).toBe('')
    await film.scrollIntoViewIfNeeded()
    await expect.poll(src).toMatch(/^blob:/)
  })
  test('swipe rows step to the end without moving the page sideways', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 760 })
    await page.goto('/')
    const row = page.getByRole('group', { name: '데이터셋까지 다섯 단계' })
    const next = row.getByRole('button', { name: /다음/ })
    for (let n = 2; n <= 5; n++) { await next.click(); await expect(row.getByText(`${n} / 5`)).toBeVisible() }
    await expect(next).toBeDisabled()
    expect(await page.evaluate(() => { window.scrollTo(200, 0); return window.scrollX })).toBe(0)
  })
})

test('a Postgres table imports as a dataset', async ({ page }) => {
  // the local DB itself, read as the read-only role; run with .env sourced and UDCP_EGRESS_ALLOWLIST=127.0.0.1:$PG_PORT on the API
  test.skip(!process.env.PG_READER_PASSWORD || !process.env.PG_PORT, 'SKIPPED: PG_READER_PASSWORD/PG_PORT not in the environment')
  const headers = { 'X-CSRF': '1', 'X-Tenant-Id': readFileSync('e2e/.tenant', 'utf8').trim() }
  const r = await page.request.post('/api/v1/connections', {
    headers,
    data: { preset: 'postgresql', name: 'E2E Postgres', config: { host: '127.0.0.1', port: Number(process.env.PG_PORT), database: 'udcp', sslmode: 'disable' },
      secret: { username: 'udcp_reader', password: process.env.PG_READER_PASSWORD } } })
  expect(r.ok()).toBeTruthy()
  // a shared stack started without the allowlist refuses the private address by design: that is a setup gap, not a failure
  const probe = await (await page.request.post(`/api/v1/connections/${(await r.json()).id}/test`, { headers })).json()
  test.skip(probe.error_code === 'NET.EGRESS_BLOCKED', 'SKIPPED: the API runs without UDCP_EGRESS_ALLOWLIST=127.0.0.1:$PG_PORT')
  expect(probe.result).toBe('CONNECTED')
  await page.goto('/app/data')
  await page.getByRole('button', { name: /E2E Postgres/ }).click()
  await page.getByRole('button', { name: '새로 읽기' }).click()
  await page.getByRole('button', { name: /demo_sales/ }).first().click()
  await page.getByRole('button', { name: '데이터셋으로 가져오기' }).click()
  await expect(page.getByText('가져오기를 시작했어요')).toBeVisible()
  await expect(async () => {
    await page.reload()
    await page.getByRole('tab', { name: /내 데이터셋/ }).click()
    await expect(page.getByRole('button', { name: /SQL 조회.*\d+행/ })).toBeVisible({ timeout: 2000 })
  }).toPass({ timeout: 25_000 })
  await page.getByRole('button', { name: /SQL 조회.*\d+행/ }).click()
  await expect(page.getByText('실행 이력')).toBeVisible()
  await page.getByText('차트로 보기').click()  // the 500 chart rows load when it is opened
  const chart = page.getByRole('group', { name: /별 .*차트/ })  // the dataset chart draws from the imported rows
  await expect(chart).toBeVisible()
  await chart.screenshot({ path: 'test-results/dataset-chart.png' })
  await expect(page.getByRole('listitem').filter({ hasText: /\d+행$/, hasNot: page.getByRole('button') }).getByText('완료')).toBeVisible()  // a run row, not the dataset row around it
  await page.getByRole('button', { name: '데이터셋 삭제' }).click()
  await page.getByRole('dialog').getByRole('button', { name: '삭제', exact: true }).click()
  await expect(page.getByRole('button', { name: /SQL 조회.*\d+행/ })).toHaveCount(0)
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
