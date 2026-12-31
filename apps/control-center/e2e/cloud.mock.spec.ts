import { expect, test } from '@playwright/test'
import { DATA, mock, TID } from './console-fixtures'

// MOCK: every API answer comes from console-fixtures.ts, so these check the screens, not the server.
const W = '/app/w/sky'
const EMPTY = { '/connections': { items: [] }, '/datasets': { items: [] }, '/pipelines': { items: [] } }
const me = DATA['/me'] as { memberships: object[] }
const VIEWER = { '/me': { ...me, memberships: [{ ...me.memberships[0], role: 'viewer' }] }, '/tenants/current': { ...(DATA['/tenants/current'] as object), id: TID, role: 'viewer' } }

test('home shows what needs attention and the path the data takes', async ({ page }) => {
  await mock(page)
  await page.goto(W)
  await expect(page.getByRole('heading', { name: /확인할 것/ })).toBeVisible()
  await expect(page.getByRole('heading', { name: '데이터 흐름' })).toBeVisible()
  await expect(page.getByText('1,284,302행').first()).toBeVisible()
})

test('home never shows a failed list as an empty one', async ({ page }) => {
  await mock(page, { '/datasets': 'fail' })
  await page.goto(W)
  await expect(page.getByRole('button', { name: /다시/ }).first()).toBeVisible()
  await expect(page.getByText(/데이터 0/)).toHaveCount(0)
})

test('a dataset shows where it came from', async ({ page }) => {
  await mock(page)
  await page.goto(`${W}/data?dataset=d4`)
  await expect(page.getByText('가져온 곳')).toBeVisible()
  await expect(page.getByText('쓰는 곳', { exact: true })).toBeVisible()
  await expect(page.getByText('실행 이력')).toBeVisible()
})

test('a saved pipeline opens from the list and lists its steps', async ({ page }) => {
  await mock(page, { '/pipelines/p1': (DATA['/pipelines'] as { items: unknown[] }).items[0] })
  await page.goto(`${W}/pipelines`)
  await page.getByRole('region', { name: /저장한 파이프라인/ }).getByRole('button', { name: /월별 매출 정리/ }).click()
  await expect(page.getByRole('heading', { name: '데이터가 지나는 순서' })).toBeVisible()
})

for (const [name, over] of [['full', {}], ['empty', EMPTY], ['viewer', VIEWER], ['failed', { '/connections': 'fail', '/datasets': 'fail', '/pipelines': 'fail', '/members': 'fail', '/audit': 'fail' }]] as const)
  test(`no console screen scrolls sideways at 360px (${name})`, async ({ page }) => {
    test.setTimeout(90_000)
    await page.setViewportSize({ width: 360, height: 740 })
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await mock(page, over)
    for (const p of ['', '/sources', '/data', '/data?dataset=d4', '/pipelines', '/api-docs', '/members', '/audit', '/billing', '/security']) {
      await page.goto(W + p)
      await expect(page.getByRole('main')).toBeVisible()
      await page.waitForTimeout(400)
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), `${p} overflows`).toBeLessThanOrEqual(0)
    }
    expect(errors).toEqual([])
  })
