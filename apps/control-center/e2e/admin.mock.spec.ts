import { expect, test, type Page } from '@playwright/test'
import { ALERTS, DATA, JID, mockAdmin, problem, SUB, TID } from './admin-fixtures'

// Operator console screens against MOCK answers (admin-fixtures.ts): no API, no database.
test.use({ timezoneId: 'America/New_York' })  // times must read in KST wherever the browser is
const MEMBER = `/admin/members/${encodeURIComponent(SUB)}`
const PAGES = ['/admin', '/admin/usage', '/admin/system', '/admin/mail', '/admin/signup', '/admin/members', MEMBER, '/admin/blocks', '/admin/workspaces', `/admin/workspaces/${TID}`,
  '/admin/jobs', `/admin/jobs/${JID}`, '/admin/audit', '/admin/operator-log', '/admin/nope']
const wide = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
const ready = (page: Page) => expect(page.getByRole('status', { name: '불러오는 중이에요' })).toHaveCount(0)
const member = (patch: object) => ({ [`/admin/members/${encodeURIComponent(SUB)}`]: { ...DATA[`/admin/members/${encodeURIComponent(SUB)}`] as object, ...patch } })

for (const width of [1440, 360]) {
  test(`every page renders at ${width} without errors or sideways scroll`, async ({ page }) => {
    test.slow()  // opens every page in one go
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
    await page.setViewportSize({ width, height: 900 })
    await mockAdmin(page)
    for (const p of PAGES) {
      await page.goto(p)
      await expect(page.locator('main h1').or(page.getByText('없는 화면이에요')).first()).toBeAttached()
      await ready(page)
      expect(await page.locator('main [role=alert]').count(), p).toBe(0)
      expect(await wide(page), p).toBeLessThanOrEqual(0)
    }
    expect(errors).toEqual([])
  })
}

test('old addresses open the right tab, and the menu shows where', async ({ page }) => {
  await mockAdmin(page)
  for (const [to, tab, menu] of [['/admin/blocks', '차단 목록', '회원'], ['/admin/mail', '메일', '시스템 상태'], ['/admin/members', '회원 목록', '회원'], ['/admin/system', '상태', '시스템 상태']]) {
    await page.goto(to)
    await expect(page.getByRole('tab', { name: tab, exact: true })).toHaveAttribute('aria-selected', 'true')
    await expect(page.locator('aside a[aria-current=page]')).toHaveText(menu)
  }
  await expect(page.locator('aside nav a')).toHaveCount(8)
  await page.getByRole('link', { name: '가입 관리' }).click()
  await expect(page).toHaveURL(/\/admin\/signup$/)
  await expect(page.locator('aside a[aria-current=page]')).toHaveText('시스템 상태')
})

test('tabs move with the arrow keys, keep focus and make history', async ({ page }) => {
  await mockAdmin(page)
  await page.goto('/admin/members?q=kim')
  await page.getByRole('tab', { name: '회원 목록' }).focus()
  await page.keyboard.press('ArrowRight')
  await expect(page).toHaveURL(/\/admin\/blocks$/)
  await expect(page.getByRole('tab', { name: '차단 목록' })).toBeFocused()
  await page.goBack()
  await expect(page.getByRole('searchbox').or(page.getByLabel('이메일 또는 계정 ID'))).toHaveValue('kim')
})

test('every alert kind says something and links to its page', async ({ page }) => {
  await mockAdmin(page)
  await page.goto('/admin')
  const items = page.locator('section', { hasText: `알림 ${ALERTS.length}건` }).locator('li')
  await expect(items).toHaveCount(ALERTS.length)
  const to = await items.locator('a').evaluateAll((as) => as.map((a) => a.getAttribute('href')))
  expect(to).toEqual(['/admin/mail', '/admin/system', '/admin/jobs?group=failed', '/admin/system', '/admin/system', '/admin/system', '/admin/system', '/admin/system', '/admin/mail', '/admin/blocks'])
  await expect(items.nth(4)).toContainText('백그라운드 작업')
  await expect(page.getByRole('link', { name: '7일 신규' })).toHaveAttribute('href', /since=\d{4}-\d\d-\d\d$/)
  await expect(page.getByText('173.7%').last()).toBeVisible()
})

test('no alert is not called healthy, and an unguarded counter is not measured', async ({ page }) => {
  const o = DATA['/admin/overview'] as { free_tier: object }
  await mockAdmin(page, { '/admin/overview': { ...o, alerts: [], free_tier: { ...o.free_tier, guard_on: false } } })
  await page.goto('/admin')
  await expect(page.getByText('감지된 알림이 없어요')).toBeVisible()
  await expect(page.getByText('정상')).toHaveCount(0)
  await expect(page.getByText('측정 안 함')).toHaveCount(3)
})

test('unknown sign-in state is shown as unknown', async ({ page }) => {
  await mockAdmin(page, member({ sign_in: 'unknown', sessions: null }))
  await page.goto(MEMBER)
  await expect(page.locator('dt', { hasText: /^로그인$/ }).locator('+ dd')).toContainText('알 수 없음')
  await expect(page.getByText('로그인할 수 있어요')).toHaveCount(0)
  await page.unrouteAll()
  await mockAdmin(page, member({ sign_in: 'blocked', block: { id: 9, reason: 'operator.manual', created_at: '2026-12-29T15:30:00Z', by_email: 'member0@example.com' } }))
  await page.reload()
  await expect(page.getByText('다른 계정이 제한돼서 함께 막혔어요')).toBeVisible()
})

test('block: warned before, reason required, leftovers shown after', async ({ page }) => {
  let blocked = false
  const calls = await mockAdmin(page, {}, (route, c) => {
    if (c.method === 'POST' && c.path.endsWith('/block')) { blocked = true; return route.fulfill({ json: { blocked: true, cleanup_failed: 1, sessions_ended: false } }) }
    if (blocked && c.path.startsWith('/admin/members/')) return route.fulfill({ json: { ...DATA[c.path] as object, sign_in: 'blocked', block: { id: 9, reason: 'operator.manual', created_at: new Date().toISOString(), by_email: null } } })
  })
  await page.goto(MEMBER)
  const open = page.getByRole('button', { name: '이용 제한', exact: true })
  await open.focus()
  await page.keyboard.press('Enter')
  const d = page.getByRole('dialog', { name: /이용 제한/ })
  await expect(d).toContainText('같은 이메일')
  await expect(d).toContainText('API 토큰, 열린 대화, 기다리던 작업은 제한을 풀어도 돌아오지 않아요')
  await expect(d.getByRole('link', { name: 'cdp_product_test' })).toHaveAttribute('href', `/admin/workspaces/${TID}`)
  await expect(d.getByRole('button', { name: '이용 제한' })).toBeDisabled()
  expect(await d.evaluate((el) => el.contains(document.activeElement))).toBe(true)
  await page.keyboard.press('Escape')
  await expect(d).toBeHidden()
  await expect(open).toBeFocused()
  await open.click()
  await d.getByLabel('사유').fill('스팸 신고')
  await page.keyboard.press('Enter')
  await expect(page.getByText('정리하지 못한 것이 있어요')).toBeVisible()
  await expect(page.getByText('워크스페이스 1곳에서')).toBeVisible()
  await expect(page.getByRole('button', { name: '이용 제한 해제' })).toBeVisible()
  await expect(page.locator('#main')).toBeFocused()
  expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ reason: '스팸 신고' })
  expect(calls.some((c) => c.path === '/admin/account-blocks')).toBe(false)
})

test('suspend says what goes on; a failure stays in the dialog, once', async ({ page }) => {
  await mockAdmin(page, {}, (route, c) => c.method === 'POST' ? problem(route, 409, 'STATE.INVALID_TRANSITION', '지금 상태에서는 할 수 없어요.') : undefined)
  await page.goto(`/admin/workspaces/${TID}`)
  await page.getByRole('button', { name: '정지' }).click()
  const d = page.getByRole('dialog', { name: /정지/ })
  await expect(d).toContainText('이미 실행 중인 작업은 끝까지 돌고, 기다리는 작업은 다시 열면 실행돼요')
  await d.getByLabel('사유').fill('점검')
  await d.getByRole('button', { name: '정지' }).click()
  await expect(page.getByText('지금 상태에서는 할 수 없어요.')).toHaveCount(1)
  await expect(page.getByRole('alert').filter({ hasText: /\S/ })).toHaveCount(1)
})

test('job cancel buttons cannot be mixed up', async ({ page }) => {
  await mockAdmin(page)
  await page.goto(`/admin/jobs/${JID}`)
  await page.getByRole('button', { name: '작업 취소' }).click()
  const d = page.getByRole('dialog')
  await expect(d.locator('button', { hasText: /\S/ })).toHaveText(['닫기', '작업 취소'])
})

test('capped totals, default sort, Korean job errors', async ({ page }) => {
  await mockAdmin(page, { '/admin/members': { ...DATA['/admin/members'] as object, size: 12 }, '/admin/jobs/1': { ...DATA[`/admin/jobs/${JID}`] as object, created_at: '2026-12-29T15:30:00Z' } })
  await page.goto('/admin/members')
  await expect(page.getByText('총 10,000+개')).toBeVisible()
  await expect(page.getByText('1 / 834+')).toBeVisible()
  await expect(page.getByRole('button', { name: '다음' })).toBeEnabled()
  await expect(page.getByRole('columnheader', { name: '가입' })).toHaveAttribute('aria-sort', 'descending')
  await page.goto('/admin/jobs')
  await expect(page.getByText('외부 서비스가 제때').first()).toBeVisible()
  await page.goto('/admin/jobs/1')
  await expect(page.getByText('26. 12. 30. 오전 12:30')).toBeVisible()
})

test('back brings the filters back, and clearing them empties the inputs', async ({ page }) => {
  const calls = await mockAdmin(page, { '/admin/jobs': { items: [], total: 0, page: 1, size: 50, capped: false } })
  await page.goto('/admin/jobs?group=failed&kind=dataset.ingest')
  await expect(page.getByLabel('종류')).toHaveValue('dataset.ingest')
  await page.getByRole('link', { name: '회원' }).click()
  await page.goBack()
  await expect(page.getByLabel('종류')).toHaveValue('dataset.ingest')
  await expect(page.getByLabel('상태')).toHaveValue('failed')
  expect(calls.at(-1)?.query.get('group')).toBe('failed')
  await page.getByRole('button', { name: '필터 지우기' }).click()
  await expect(page.getByLabel('종류')).toHaveValue('')
})

test('my actions: reads are hidden unless asked for, in the address', async ({ page }) => {
  const calls = await mockAdmin(page)
  await page.goto('/admin/operator-log')
  await expect(page.getByText('회원 이용을 제한했어요')).toBeVisible()
  expect(calls.at(-1)?.query.get('acts_only')).toBe('true')
  await page.getByRole('tab', { name: '열람 포함' }).click()
  await expect(page).toHaveURL(/acts_only=false/)
  await expect.poll(() => calls.at(-1)?.query.get('acts_only')).toBe('false')
})

test('reload keeps the page; another member never shows the last one', async ({ page }) => {
  let hold: (() => void) | null = null
  const wait = () => new Promise<void>((r) => { hold = r })
  let slow = false
  await mockAdmin(page, {}, (route, c) => slow && c.path.startsWith('/admin/') ? wait().then(() => route.fulfill({ json: DATA[c.path] ?? DATA['/admin/overview'] })) : undefined)
  await page.goto('/admin')
  await expect(page.getByText('누적 가입')).toBeVisible()
  slow = true
  await page.getByRole('button', { name: '새로 고침' }).click()
  await expect(page.getByText('누적 가입')).toBeVisible()
  await expect(page.locator('main [aria-busy=true]')).toHaveCount(1)
  await expect.poll(() => hold !== null).toBe(true)
  hold!()
  await expect(page.locator('main [aria-busy=true]')).toHaveCount(0)
  slow = false
  await page.goto(`/admin/workspaces/${TID}`)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('테스트 팀')
  slow = true
  await page.locator('main').getByRole('link', { name: 'member0@example.com' }).click()
  await expect(page.getByText('테스트 팀')).toHaveCount(0)
  await expect(page.getByRole('status', { name: '불러오는 중이에요' })).toBeVisible()
})

test('phone drawer: closes on an outside tap and after choosing', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 })
  await mockAdmin(page)
  await page.goto('/admin')
  const d = page.getByRole('dialog', { name: '운영자 메뉴' })
  await page.getByRole('button', { name: '메뉴 열기' }).click()
  await expect(d).toBeVisible()
  await page.mouse.click(345, 400)
  await expect(d).toBeHidden()
  await expect(page.getByRole('button', { name: '메뉴 열기' })).toBeFocused()
  await page.getByRole('button', { name: '메뉴 열기' }).click()
  await d.getByRole('link', { name: '회원' }).click()
  await expect(d).toBeHidden()
  await expect(page).toHaveURL(/\/admin\/members$/)
})
