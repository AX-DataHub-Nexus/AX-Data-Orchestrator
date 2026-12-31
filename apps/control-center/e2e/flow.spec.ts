import { expect, test, type Page } from '@playwright/test'
import { readFileSync } from 'node:fs'

// The way of a person who is new here, from an empty workspace to a processed result. Real console, API and worker; the
// only MOCK is a request made to fail once, to see that the next try goes on from there.
test.describe.configure({ mode: 'serial' })
const slug = `zz_test_flow_${Date.now().toString(36)}`
const at = (page: Page, path: string) => page.goto(`/app/w/${slug}/${path}`)
const failOnce = async (page: Page, url: RegExp) => {
  let left = 1
  await page.route(url, (r) => r.request().method() === 'POST' && left-- > 0
    ? r.fulfill({ status: 503, json: { error_code: 'SYS.INTERNAL', error_message: 'MOCK 실패', trace_id: 'mock' } }) : r.fallback())
}
const posts = (page: Page, path: RegExp) => {
  const seen: string[] = []
  page.on('request', (r) => { if (r.method() === 'POST' && path.test(new URL(r.url()).pathname)) seen.push(r.url()) })
  return seen
}
const datasets = async (page: Page) => (await (await page.request.get('/api/v1/datasets', { headers: { 'X-Tenant-Id': tid } })).json()) as { id: string; name: string; source: { pipeline_id?: string } }[]
let tid = ''

test.beforeAll(async ({ browser }) => {
  const c = await browser.newContext()
  const r = await c.request.post('/api/v1/tenants', { headers: { 'X-CSRF': '1' }, data: { slug, name: '처음 쓰는 곳' } })
  expect(r.ok()).toBeTruthy()
  tid = (await r.json()).id
  await c.close()
})

test('a demo that stopped halfway goes on without a second connection', async ({ page }) => {
  const made = posts(page, /\/v1\/connections$/)
  await failOnce(page, /\/api\/v1\/datasets$/)
  await at(page, '')
  await page.getByRole('button', { name: '데모 데이터 만들기' }).click()
  await expect(page.getByText('MOCK 실패')).toBeVisible()
  await page.getByRole('button', { name: '데모 데이터 만들기' }).click()
  await expect(page).toHaveURL(/dataset=/)
  expect(made).toHaveLength(1)
  await expect(page.getByText(/200행/).first()).toBeVisible({ timeout: 20_000 })
})

test('the chart reads its rows only when it is opened', async ({ page }) => {
  const read: string[] = []
  page.on('request', (r) => { if (r.url().includes('limit=500')) read.push(r.url()) })
  await at(page, `data?dataset=${(await datasets(page))[0].id}`)
  await expect(page.getByText('실행 이력')).toBeVisible()
  await expect(page.getByRole('status').filter({ hasText: '전체 200행' })).toBeVisible()
  expect(read).toHaveLength(0)
  await page.getByText('차트로 보기').click()
  await expect(page.getByRole('group', { name: /별 .*차트/ })).toBeVisible()
  expect(read).toHaveLength(1)
})

test('a file goes up from the data page and is shown as a file', async ({ page }) => {
  await at(page, 'data')
  await page.getByRole('button', { name: '파일 올리기' }).click()
  const box = page.getByRole('dialog')
  await expect(box.getByText(/\d+MB까지 올릴 수 있어요/)).toBeVisible()
  await box.locator('input[type=file]').setInputFiles({ name: '지점.csv', mimeType: 'text/csv', buffer: Buffer.from('지점,매출\n강남,100\n서초,200\n') })
  await box.getByRole('button', { name: '올리고 분석하기' }).click()
  await expect(page.getByRole('button', { name: /올린 파일.*2행/ })).toBeVisible({ timeout: 20_000 })
  await expect(page.getByText('실행 이력')).toBeVisible()  // opened by the upload
  await expect(page.getByRole('button', { name: '새로 가져오기' })).toHaveCount(0)
  await expect(page.getByRole('combobox', { name: '자동 새로고침' })).toHaveCount(0)
})

test('processing keeps the dataset, and storing the result again refreshes the same one', async ({ page }) => {
  const from = (await datasets(page)).find((d) => d.name.startsWith('가상 주문'))!
  await at(page, `pipelines?dataset=${from.id}`)
  await expect(page.getByLabel('파이프라인 이름')).toHaveValue(`${from.name} 가공`)
  // no AI here: the block between the data and the result is taken out again
  await page.getByRole('button', { name: '블록 삭제' }).click()
  await page.locator('.react-flow__node').filter({ hasText: '최종 결과' }).click()
  await page.getByRole('combobox', { name: '입력 블록' }).click()
  await page.getByRole('option', { name: '자동 정리' }).click()
  const store = async (label: string) => { await page.getByText('내보내기', { exact: true }).click(); await page.getByRole('button', { name: label }).click() }
  await store('데이터셋으로 저장')
  await expect(page.getByText('결과를 데이터셋으로 만들고 있어요.')).toBeVisible()
  const [result] = (await datasets(page)).filter((d) => d.source.pipeline_id)
  await expect.poll(async () => (await (await page.request.get(`/api/v1/datasets/${result.id}`, { headers: { 'X-Tenant-Id': tid } })).json()).latest?.row_count, { timeout: 20_000 }).toBe(200)
  await at(page, `pipelines?id=${result.source.pipeline_id}`)
  await expect(page.getByLabel('파이프라인 이름')).toHaveValue(`${from.name} 가공`)
  await store('결과 데이터셋 다시 만들기')
  await expect(page.getByText('이미 만든 결과 데이터셋을 새로 채우고 있어요.')).toBeVisible()
  expect((await datasets(page)).filter((d) => d.source.pipeline_id)).toHaveLength(1)
  await page.getByLabel('더 보기').click()
  await page.getByRole('button', { name: '파이프라인 삭제' }).click()
  await expect(page.getByRole('dialog')).toContainText(`'${result.name}' 데이터셋은 남지만`)
  await page.getByRole('dialog').getByRole('button', { name: '취소' }).click()
  await page.getByRole('button', { name: '데이터셋 보기' }).click()
  await expect(page).toHaveURL(new RegExp(`dataset=${result.id}`))
})

test('kinds say what they can become; a failed check is tried again without a second connection', async ({ page }) => {
  const made = posts(page, /\/v1\/connections$/)
  await failOnce(page, /\/connections\/[^/]+\/test$/)
  await at(page, 'sources')
  await page.getByRole('button', { name: '데이터 연결', exact: true }).click()
  const box = page.getByRole('dialog')
  await box.getByLabel('서비스 찾기').fill('mysql')
  await expect(box.getByRole('button', { name: /^MySQL.*데이터셋 가능/ })).toBeVisible()
  await box.getByLabel('서비스 찾기').fill('redis')
  await expect(box.getByRole('button', { name: /Redis.*목록만/ }).first()).toBeVisible()
  await box.getByLabel('서비스 찾기').fill('예시')
  await box.getByRole('button', { name: /예시 데이터/ }).click()  // no key: this one press connects it
  await expect(box.getByText('연결은 저장했어요', { exact: false })).toBeVisible()
  await box.getByRole('button', { name: '다시 확인' }).click()
  await expect(box).toHaveCount(0)
  expect(made.length).toBeLessThanOrEqual(1)  // none when the demo above already connected it: that one is used again
  await page.getByRole('button', { name: '데이터 보기' }).click()  // a fresh connection opens on its own
  await expect(page).toHaveURL(/data\?connection=/)
  await expect(page.getByRole('tab', { name: /내 데이터셋/ })).toHaveAttribute('aria-selected', 'true')
})

test('changing an address warns first, drops the key and asks for it again; a new name keeps it', async ({ page }) => {
  const headers = { 'X-CSRF': '1', 'X-Tenant-Id': tid }
  const r = await page.request.post('/api/v1/connections', { headers, data: { preset: 'custom_rest', name: '사내 API', auth_type: 'bearer',
    config: { endpoint: 'https://api.example.com', test_path: '/ping' }, secret: { value: 'zz-e2e-not-a-real-token' } } })
  expect(r.ok()).toBeTruthy()
  const { id } = await r.json()
  const now = async () => ((await (await page.request.get('/api/v1/connections', { headers })).json()) as { id: string; name: string; state: string; config: Record<string, unknown> }[]).find((c) => c.id === id)!
  await at(page, 'sources')
  await page.getByRole('button', { name: /사내 API/ }).click()
  await page.getByRole('button', { name: '정보 고치기' }).click()
  const box = page.getByRole('dialog', { name: '연결 정보 고치기' })
  await box.getByLabel('이름').fill('사내 주문 API')
  await box.getByRole('button', { name: '저장하기' }).click()
  await expect(box).toHaveCount(0)
  expect(await now()).toMatchObject({ name: '사내 주문 API', state: 'CONFIGURED' })
  await page.getByRole('button', { name: '정보 고치기' }).click()
  await expect(box.getByText('이름만 바꾸면 키는 그대로예요', { exact: false })).toBeVisible()
  await box.getByLabel('주소').fill('https://api2.example.com')
  await expect(box.getByText('저장하면 지금 키를 바로 파기해요', { exact: false })).toBeVisible()
  await box.getByRole('button', { name: '저장하기' }).click()
  await expect(page.getByRole('dialog', { name: '새 키로 바꿀까요?' })).toBeVisible()
  expect(await now()).toMatchObject({ state: 'NOT_CONFIGURED', config: { endpoint: 'https://api2.example.com', test_path: '/ping' } })
})

test('the activity log names the person', async ({ page }) => {
  const me = await (await page.request.get('/api/v1/me')).json()
  expect(readFileSync('e2e/.user', 'utf8').trim()).toBe(me.sub)
  await at(page, 'audit')
  await expect(page.getByText(me.email).first()).toBeVisible()
})
