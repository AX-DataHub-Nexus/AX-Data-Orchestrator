import { expect, test } from '@playwright/test'
import { DATASET, DID, mock } from './assistant-fixtures'

// Failures the screen used to hide or get stuck on, against MOCK answers (no API, no database).
const PIPE = (id: string, name: string) => ({ id, name, row_version: 1, updated_at: '2026-12-30T01:00:00Z', graph: { nodes: [{ id: 'o', type: 'output', config: {}, position: { x: 40, y: 40 } }], edges: [] } })

test('nothing else can be opened or edited while a pipeline is being saved', async ({ page }) => {
  let release = () => {}
  const held = new Promise<void>((r) => { release = r })
  await mock(page, {
    'GET /pipelines': { items: [PIPE('p1', '첫째'), PIPE('p2', '둘째')] },
    'PUT /pipelines/p1': async () => { await held; return PIPE('p1', '첫째 고침') },
  })
  await page.goto('/app/w/sky/pipelines')
  await page.getByRole('button', { name: /첫째/ }).click()
  const name = page.getByLabel('파이프라인 이름')
  await name.fill('첫째 고침')
  await page.getByRole('button', { name: '저장', exact: true }).click()
  await expect(page.getByRole('button', { name: '새로 만들기' })).toBeDisabled()
  await expect(name).toBeDisabled()
  await expect(page.getByLabel('저장된 파이프라인')).toBeDisabled()
  await expect(page.locator('[inert]').getByRole('complementary', { name: '블록', exact: true, includeHidden: true })).toHaveCount(1)
  release()
  await expect(page.getByRole('button', { name: '새로 만들기' })).toBeEnabled()
  await expect(page.getByRole('button', { name: '저장됨' })).toBeVisible()
})

test('one failed model check does not lock the chat, and a first failure can be retried', async ({ page }) => {
  await mock(page)
  let n = 0
  await page.route('**/api/v1/assistant/models', (r) => ++n === 1 || n === 3 ? r.abort('connectionfailed') : r.fallback())
  await page.goto('/app/w/sky/assistant')
  await expect(page.getByRole('alert')).toContainText('서버에 연결하지 못했어요')
  await page.getByRole('button', { name: '다시 시도' }).click()
  const box = page.getByLabel('메시지', { exact: true })
  await expect(box).toBeEnabled()
  await expect(page.getByRole('alert')).toHaveCount(0)
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))  // asked again, and this one drops
  await expect.poll(() => n).toBe(3)
  await expect(box).toBeEnabled()
})

test('a missed poll does not freeze the import card', async ({ page }) => {
  await mock(page, { 'POST /datasets/upload': { id: DID, job_id: 'j1' } })
  let n = 0
  await page.route(`**/api/v1/datasets/${DID}`, (r) => ++n < 3 ? r.abort('connectionfailed') : r.fulfill({ json: { ...DATASET, latest: { ...DATASET.latest, truncated: true } } }))
  await page.goto('/app/w/sky/assistant')
  await page.getByRole('button', { name: '파일 올리기' }).click()
  await page.getByLabel(/^파일 \(/).setInputFiles({ name: 'a.csv', mimeType: 'text/csv', buffer: Buffer.from('a\n1\n') })
  await page.getByRole('button', { name: '올리고 분석하기' }).click()
  await expect(page.getByText('원본의 일부만 가져왔어요')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('alert')).toHaveCount(0)
})
