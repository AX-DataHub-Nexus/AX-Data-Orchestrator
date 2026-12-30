import { expect, test, type Page } from '@playwright/test'

// Phone layout of the console against MOCK answers: no API, no database. Proves layout only, not the API.
const TID = '3f616fde-eba9-4c11-9d6e-000000000001'
const LONG = Array.from({ length: 30 }, (_, i) => `${i + 1}번째 줄이에요. 주문 데이터를 정리했어요.`).join('\n\n')
const CHAT = { id: 'c1', title: '월별 매출 정리', updated_at: '2026-12-29T01:00:00Z' }
const DATA: Record<string, unknown> = {
  '/auth/session': { authenticated: true, sub: 'google:1', name: '김하늘', email: 'member@example.com' },
  '/me': { sub: 'google:1', email: 'member@example.com', legal_updated: true, legal_version: '2026-12-30', memberships: [
    { tenant_id: TID, slug: 'sky', name: '하늘상점', role: 'owner', state: 'ACTIVE' }, { tenant_id: TID.replace(/1$/, '2'), slug: 'sea', name: '바다상점', role: 'viewer', state: 'ACTIVE' }] },
  '/tenants/current': { id: TID, slug: 'sky', name: '하늘상점', state: 'ACTIVE', role: 'owner' },
  '/connections': [],
  '/assistant/models': { default: 'free:auto', free: { model: 'free:auto', left: 42, quota: 50 }, credits: 0, providers: [
    { id: 'free', name: '무료 AI', configured: true, source: 'operator', byok: false, key_env: '', models: ['auto'], failed: false, prices: {} }] },
  '/assistant/conversations': [CHAT],
  '/assistant/conversations/c1': { ...CHAT, messages: [{ role: 'user', text: '월별 매출을 정리해 줘' }, { role: 'assistant', text: LONG }] },
  '/assistant/keys': [{ provider: 'gemini', name: 'Google Gemini', set: false, hint: null, updated_at: null }],
}
async function mock(page: Page) {
  await page.route('**/api/v1/**', (r) => {
    const path = new URL(r.request().url()).pathname.replace('/api/v1', '')
    return path in DATA ? r.fulfill({ json: DATA[path] }) : r.fulfill({ status: 404, json: { error_code: 'VAL.NOT_FOUND', message_ko: '없어요', trace_id: 't' } })
  })
}
const ask = (page: Page) => page.getByLabel('메시지', { exact: true })
const bottom = async (page: Page, name: string) => { const b = (await page.getByRole('button', { name, exact: true }).boundingBox())!; return b.y + b.height }

for (const [width, height] of [[360, 640], [412, 839]]) {
  test(`the composer and chat tools stay at the bottom at ${width}x${height}`, async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.setViewportSize({ width, height })
    await mock(page)
    await page.goto('/app/w/sky/assistant')
    await expect(ask(page)).toBeEnabled()
    const docked = async () => {
      expect(await page.evaluate(() => [document.documentElement.scrollHeight - innerHeight, document.documentElement.scrollWidth - innerWidth])).toEqual([0, 0])
      for (const n of ['새 대화', '지난 대화', 'AI 키']) expect(height - await bottom(page, n), n).toBeLessThanOrEqual(1)
      await expect(ask(page)).toBeInViewport({ ratio: 1 })
    }
    await docked()  // with both notices on screen
    await page.getByRole('button', { name: '지난 대화', exact: true }).click()
    const sheet = page.getByRole('dialog', { name: '지난 대화' })
    await expect.poll(async () => { const b = (await sheet.boundingBox())!; return [b.x, b.width, Math.round(b.y + b.height)] }).toEqual([0, width, height])
    await sheet.getByRole('button', { name: CHAT.title, exact: true }).click()
    await expect(page.getByText('30번째 줄이에요.')).toBeInViewport()
    await docked()
    await page.getByRole('button', { name: 'AI 키', exact: true }).click()
    await expect(page.getByRole('dialog', { name: 'AI 키 연결' }).getByLabel('Google Gemini 키')).toBeVisible()
    expect(errors).toEqual([])
  })
}

test('the hamburger menu opens every page, traps focus and closes itself', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await mock(page)
  await page.goto('/app/w/sky/assistant')
  const open = page.getByRole('button', { name: '메뉴 열기' })
  const menu = page.getByRole('dialog', { name: '메뉴', exact: true })
  await open.click()
  await expect(menu.getByRole('link', { name: /에이전트/ })).toHaveAttribute('aria-current', 'page')
  await expect(menu.getByRole('link', { name: '활동 기록' })).toBeInViewport({ ratio: 1 })  // the whole menu fits a common phone
  await expect(menu.getByRole('link')).toHaveCount(12)  // home mark, 9 pages, 2 account pages
  await page.keyboard.press('Escape')
  await expect(menu).toBeHidden()
  await expect(open).toBeFocused()
  await open.click()
  await page.mouse.click(380, 400)
  await expect(menu).toBeHidden()
  await open.click()
  await menu.getByRole('link', { name: /보안/ }).click()
  await expect(page).toHaveURL(/\/app\/w\/sky\/security$/)
  await expect(menu).toBeHidden()
  await open.click()
  await menu.getByRole('combobox', { name: '워크스페이스' }).click()
  await menu.getByRole('option', { name: /바다상점/ }).click()
  await expect(page).toHaveURL(/\/app\/w\/sea/)
  await expect(menu).toBeHidden()
  await open.click()
  await menu.getByRole('button', { name: /도움말/ }).click()
  await expect(page.getByRole('dialog', { name: '도움말 · 문의' })).toBeVisible()
})

test('desktop keeps the sidebar and the buttons in the chat header', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await mock(page)
  await page.goto('/app/w/sky/assistant')
  await expect(ask(page)).toBeInViewport({ ratio: 1 })
  await expect(page.getByRole('button', { name: '메뉴 열기' })).toBeHidden()
  await expect(page.locator('aside').getByRole('link', { name: /에이전트/ })).toBeVisible()
  await expect(page.getByRole('button', { name: '지난 대화' })).toHaveCount(1)
  expect(await page.evaluate(() => document.documentElement.scrollHeight - innerHeight)).toBe(0)
})
