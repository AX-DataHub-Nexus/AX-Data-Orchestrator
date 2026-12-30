import { expect, test, type Page } from '@playwright/test'

// What the console says when the API sleeps, the network drops or a page breaks. MOCK answers: no API, no database.
const TID = '3f616fde-eba9-4c11-9d6e-000000000001'
const OK: Record<string, unknown> = {
  '/auth/session': { authenticated: true, sub: 'google:1', name: '김하늘', email: 'member@example.com' },
  '/me': { sub: 'google:1', email: 'member@example.com', legal_updated: false, legal_version: '2026-12-30', memberships: [{ tenant_id: TID, slug: 'sky', name: '하늘상점', role: 'owner', state: 'ACTIVE' }] },
  '/tenants/current': { id: TID, slug: 'sky', name: '하늘상점', state: 'ACTIVE', role: 'owner' },
}
const asleep = { status: 503, contentType: 'text/html', body: '<h1>Service Unavailable</h1>' }

async function mock(page: Page, over: (path: string, n: number, method: string) => object | 'drop' | undefined) {
  const n: Record<string, number> = {}
  await page.addInitScript(() => localStorage.setItem('udcp.tutorial', 'done'))
  await page.route('**/api/v1/**', (r) => {
    const path = new URL(r.request().url()).pathname.replace('/api/v1', '')
    const x = over(path, n[path] = (n[path] ?? 0) + 1, r.request().method())
    return x === 'drop' ? r.abort('connectionfailed') : r.fulfill(x ?? { json: OK[path] ?? [] })
  })
  return n
}

test('a sleeping server is waited for, and the signed-in person is not sent to the login page', async ({ page }) => {
  const n = await mock(page, (path, i) => i === 1 && (path === '/auth/session' || path === '/connections') ? asleep : undefined)
  await page.goto('/app/sources')
  await expect(page.getByRole('main').getByRole('heading', { level: 1 })).toBeVisible({ timeout: 15_000 })
  await expect.poll(() => n['/connections'], { timeout: 10_000 }).toBeGreaterThan(1)
  expect(new URL(page.url()).pathname).toBe('/app/w/sky/sources')
  await expect(page.getByRole('alert')).toHaveCount(0)
})

test('an unknown session is an error with a retry, not a sign-out', async ({ page }) => {
  await mock(page, (path) => path === '/auth/session' ? 'drop' : undefined)
  await page.goto('/app')
  await expect(page.getByRole('alert')).toBeVisible()
  await expect(page.getByRole('button', { name: '다시 시도' })).toBeVisible()
  expect(new URL(page.url()).pathname).toBe('/app')
})

test('a dropped connection says what to do', async ({ page }) => {
  await mock(page, (path) => path === '/connections' ? 'drop' : undefined)
  await page.goto('/app/sources')
  await expect(page.getByRole('alert').first()).toContainText('서버에 연결하지 못했어요')
})

test('a failed sign-in is explained on the login page', async ({ page }) => {
  await mock(page, (path) => path === '/auth/session' ? { json: { authenticated: false } } : undefined)
  await page.goto('/login?failed=1')
  await expect(page.getByRole('alert')).toContainText('로그인을 마치지 못했어요')
})
