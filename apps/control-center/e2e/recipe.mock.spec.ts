import { expect, test, type Page } from '@playwright/test'
import { mock } from './console-fixtures'

// MOCK: the API answers come from console-fixtures.ts.
const PAGE = '/app/w/sky/pipelines'
const node = (id: string, type: string, config: object) => ({ id, type, config, position: { x: 0, y: 0 } })
const graph = { nodes: [node('s', 'source.sql', { connection_id: 'c1', sql: "select * from people where phone = '010-1234-5678'" }),
  node('f', 'filter', { column: 'name', op: 'eq', value: '김하나' }), node('a', 'ai', { instruction: '김하나만 남겨 줘', plan: { steps: [] } }), node('o', 'output', {})],
edges: [{ source: 's', target: 'f' }, { source: 'f', target: 'a' }, { source: 'a', target: 'o' }] }
const link = (g: object) => '#recipe=' + Buffer.from(JSON.stringify({ name: '받은 레시피', graph: g })).toString('base64url')

async function open(page: Page, hash: string) {
  const runs: string[] = []
  await mock(page)
  page.on('request', (r) => { if (r.url().endsWith('/pipelines/run')) runs.push(r.url()) })
  await page.goto(PAGE + hash)
  return runs
}

for (const width of [1440, 360]) {
  test(`a received recipe shows its SQL and asks before the first run (${width}px)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const runs = await open(page, link(graph))
    await expect(page.getByText('링크에서 온 내용이에요')).toBeVisible()
    const shown = page.getByRole('list', { name: '블록에 쓴 내용' })
    await expect(shown).toContainText("phone = '010-1234-5678'")
    await expect(shown).toContainText('김하나만 남겨 줘')
    expect(runs).toEqual([])
    const run = page.getByRole('button', { name: '실행', exact: true })
    await run.first().click()
    const ask = page.getByRole('dialog', { name: '링크에서 온 레시피를 실행할까요?' })
    await ask.getByRole('button', { name: '취소' }).click()
    expect(runs).toEqual([])
    await run.first().click()
    await ask.getByRole('button', { name: '실행' }).click()
    await expect.poll(() => runs.length).toBe(1)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  })
}

test('copying asks first when the blocks hold typed values, and can leave them out', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await open(page, link(graph))
  const copy = async (choice: string) => {
    await page.getByText('내보내기', { exact: true }).click()
    await page.getByText('레시피 링크 복사').click()
    const d = page.getByRole('dialog', { name: '직접 쓴 내용도 링크에 담겨요' })
    await expect(d).toContainText('010-1234-5678')
    await d.getByRole('button', { name: choice }).click()
    await expect(page.getByText('레시피 링크를 복사했어요')).toBeVisible()
    await expect(d).toBeHidden()
    const text = await page.evaluate(() => navigator.clipboard.readText())
    return Buffer.from(text.split('#recipe=')[1], 'base64url').toString()
  }
  const blank = await copy('값을 비우고 복사')
  expect(blank).not.toMatch(/김하나|010-1234/)
  expect(Object.keys(JSON.parse(blank).graph)).toEqual(['nodes', 'edges'])
  await page.evaluate(() => navigator.clipboard.writeText('#recipe='))
  await copy('그대로 복사')
  await expect.poll(async () => Buffer.from((await page.evaluate(() => navigator.clipboard.readText())).split('#recipe=')[1], 'base64url').toString()).toContain('김하나')
})

for (const [why, hash] of [['too long', link({ nodes: [node('s', 'source.sql', { sql: 'x'.repeat(20_000) })], edges: [] })],
  ['too many blocks', link({ nodes: Array.from({ length: 51 }, (_, i) => node(`l${i}`, 'limit', {})), edges: [] })],
  ['an unknown block', link({ nodes: [node('x', 'constructor', {})], edges: [] })]]) {
  test(`a recipe link with ${why} is not opened`, async ({ page }) => {
    await open(page, hash)
    await expect(page.getByText('레시피 링크를 읽지 못했어요')).toBeVisible()
  })
}
