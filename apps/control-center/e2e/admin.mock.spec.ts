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
  await expect(page.getByRole('searchbox').or(page.getByLabel('이메일 일부 또는 계정 ID 전체'))).toHaveValue('kim')
})

test('every alert kind says something and links to its page', async ({ page }) => {
  await mockAdmin(page)
  await page.goto('/admin')
  const items = page.locator('section', { hasText: `알림 ${ALERTS.length}건` }).locator('li')
  await expect(items).toHaveCount(ALERTS.length)
  const to = await items.locator('a').evaluateAll((as) => as.map((a) => a.getAttribute('href')))
  expect(to).toEqual(['/admin/mail', '/admin/system', '/admin/jobs?group=failed', '/admin/system', '/admin/system', '/admin/system', '/admin/system', '/admin/system', '/admin/mail', '/admin/blocks'])
  await expect(items.nth(4)).toContainText('백그라운드 작업')
  await expect(page.getByRole('link', { name: '최근 7일 가입' })).toHaveAttribute('href', /since=\d{4}-\d\d-\d\d$/)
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
  await expect(page.getByText('2026-12-30 00:30')).toBeVisible()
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

test('addresses nobody has: said plainly, never a blank page', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  await mockAdmin(page, {}, (route, c) => c.path === '/admin/workspaces/not-an-id' || c.query.get('sort') === 'nope' ? problem(route, 422, 'VAL.INVALID_INPUT', '입력값을 확인해 주세요.') : undefined)
  await page.goto('/admin/members')
  await page.evaluate(() => { history.pushState(null, '', '/admin/members/%E0'); dispatchEvent(new PopStateEvent('popstate')) })  // the dev server itself refuses it
  await expect(page.getByText('없는 화면이에요')).toBeVisible()
  for (const p of ['/admin/members/google:gone', '/admin/workspaces/not-an-id', '/admin/jobs/gone']) {
    await page.goto(p)
    await expect(page.getByText('찾을 수 없어요', { exact: true })).toBeVisible()
    await expect(page.getByRole('button', { name: '다시 시도' })).toHaveCount(0)
  }
  await page.getByRole('button', { name: '목록으로' }).click()
  await expect(page).toHaveURL(/\/admin\/jobs$/)
  await page.goto('/admin/workspaces?sort=nope')
  await page.getByRole('button', { name: '필터 지우기' }).click()
  await expect(page.getByRole('link', { name: 'zz_test_3f616fdeeba0' })).toBeVisible()
  expect(errors).toEqual([])
})

test('an answer of another version shows a way out, and the menu still works', async ({ page }) => {
  await mockAdmin(page, { '/admin/overview': { alerts: [] } })
  await page.goto('/admin')
  await expect(page.getByText('화면을 그리지 못했어요')).toBeVisible()
  await page.locator('aside').getByRole('link', { name: '작업' }).click()
  await expect(page.getByRole('link', { name: 'dataset.ingest' }).first()).toBeVisible()
})

test('a failed refresh keeps the rows and says how old they are', async ({ page }) => {
  let down = false
  await mockAdmin(page, {}, (route, c) => down && c.path.startsWith('/admin/') ? problem(route, 503, 'AUTH.PROVIDER_UNAVAILABLE', '잠시 뒤 다시 시도해 주세요.') : undefined)
  for (const [p, seen] of [['/admin/jobs', 'dataset.ingest'], ['/admin', '누적 가입']]) {
    down = false
    await page.goto(p)
    await expect(page.locator('main').getByText(seen).first()).toBeVisible()
    down = true
    await page.getByRole('button', { name: '새로 고침' }).click()
    await expect(page.getByText(/새로 읽지 못해서 \d{4}-\d\d-\d\d \d\d:\d\d에 읽은 내용/)).toBeVisible()
    await expect(page.locator('main').getByText(seen).first()).toBeVisible()
    down = false
    await page.getByRole('button', { name: '다시 시도' }).click()
    await expect(page.getByText('새로 읽지 못해서')).toHaveCount(0)
  }
})

test('a slow answer says why it may be slow', async ({ page }) => {
  await page.clock.install()
  await mockAdmin(page, {}, (_, c) => c.path === '/admin/jobs' ? new Promise<void>(() => {}) : undefined)
  await page.goto('/admin/jobs')
  await expect(page.getByRole('status', { name: '불러오는 중이에요' })).toBeVisible()
  await expect(page.getByText('응답이 늦어지고 있어요')).toHaveCount(0)
  await page.clock.fastForward(7000)
  await expect(page.getByText('응답이 늦어지고 있어요')).toBeVisible()
})

test('another tab was first: the refusal stays in the dialog and the page behind catches up', async ({ page }) => {
  let taken = false
  await mockAdmin(page, {}, (route, c) => {
    if (c.method === 'POST') { taken = true; return problem(route, 409, 'STATE.INVALID_TRANSITION', '지금 상태에서는 할 수 없어요.') }
    if (taken && c.path === `/admin/jobs/${JID}`) return route.fulfill({ json: { ...DATA[c.path] as object, state: 'RUNNING', cancellable: false } })
  })
  await page.goto(`/admin/jobs/${JID}`)
  await page.getByRole('button', { name: '작업 취소' }).click()
  const d = page.getByRole('dialog')
  await d.getByLabel('사유').fill('중복')
  await d.getByRole('button', { name: '작업 취소' }).click()
  await expect(d.getByText('지금 상태에서는 할 수 없어요.')).toBeVisible()
  await expect(d.getByText('서버가 처리했는지 알 수 없어요')).toHaveCount(0)
  await d.getByRole('button', { name: '닫기' }).last().click()
  await expect(page.locator('main').getByText('실행 중', { exact: true })).toBeVisible()
  await expect(page.locator('main').getByRole('button', { name: '작업 취소' })).toHaveCount(0)
})

test('no answer to an action: says it may have been done', async ({ page }) => {
  await mockAdmin(page, {}, (route, c) => c.method === 'POST' ? route.abort() : undefined)
  await page.goto(`/admin/workspaces/${TID}`)
  await page.getByRole('button', { name: '정지' }).click()
  const d = page.getByRole('dialog')
  await d.getByLabel('사유').fill('점검')
  await page.keyboard.press('Enter')
  await expect(d.getByText('서버가 처리했는지 알 수 없어요')).toBeVisible()
})

test('one action for a double press, and a late answer never closes the next dialog', async ({ page }) => {
  let answer: (() => void) | null = null
  const calls = await mockAdmin(page, {}, (route, c) => c.method === 'POST' ? new Promise<void>((r) => { answer = r }).then(() => route.fulfill({ json: { state: 'SUSPENDED' } })) : undefined)
  await page.goto('/admin/workspaces')
  await page.getByRole('button', { name: '정지' }).first().click()
  const d = page.getByRole('dialog')
  await d.getByLabel('사유').fill('첫 번째')
  await page.locator('#reason-form').evaluate((f: HTMLFormElement) => { f.requestSubmit(); f.requestSubmit() })
  await expect(d.getByRole('button', { name: '처리 중…' })).toBeDisabled()
  await expect.poll(() => answer !== null).toBe(true)
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '정지' }).nth(1).click()
  await d.getByLabel('사유').fill('두 번째')
  answer!()
  await expect(page.getByText('워크스페이스를 정지했어요')).toBeVisible()
  await expect(d.getByLabel('사유')).toHaveValue('두 번째')
  expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1)
})

test('a session that ends during an action leads to login and back to the same page', async ({ page }) => {
  await mockAdmin(page, {}, (route, c) => c.method === 'POST' ? problem(route, 401, 'AUTH.UNAUTHENTICATED', '다시 로그인해 주세요.') : undefined)
  await page.goto(`/admin/workspaces/${TID}`)
  await page.getByRole('button', { name: '정지' }).click()
  await page.getByRole('dialog').getByLabel('사유').fill('점검')
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(new RegExp(`/login\\?next=${encodeURIComponent(`/admin/workspaces/${TID}`)}`))
})

test('a half-typed year is not searched', async ({ page }) => {
  const calls = await mockAdmin(page)
  await page.goto('/admin/members')
  await ready(page)
  const input = page.getByLabel('가입일 부터'), asked = () => calls.filter((c) => c.path === '/admin/members').map((c) => c.query.get('since'))
  await input.evaluate((el: HTMLInputElement) => {
    const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    for (const v of ['0002-12-01', '0020-12-01', '0202-12-01', '2026-12-01']) { set.call(el, v); el.dispatchEvent(new Event('input', { bubbles: true })) }
  })
  await expect(page).toHaveURL(/since=2026-12-01/)
  await expect.poll(asked).toContain('2026-12-01')
  expect(asked().filter((s) => s?.startsWith('0'))).toEqual([])
  await page.goto('/admin/members?since=2026-12-20&until=2026-12-01')
  await expect(page.getByText('시작일이 종료일보다 늦어요.')).toBeVisible()
})

test('sorting and paging keep the keyboard where it was', async ({ page }) => {
  await mockAdmin(page, { '/admin/members': { ...DATA['/admin/members'] as object, size: 12 } })
  await page.goto('/admin/members')
  await page.getByRole('button', { name: '워크스페이스' }).focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/sort=workspaces/)
  await ready(page)
  await expect(page.getByRole('button', { name: '워크스페이스' })).toBeFocused()
  await page.getByRole('button', { name: '다음' }).focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/page=2/)
  await ready(page)
  await expect(page.getByRole('button', { name: '다음' })).toBeFocused()
})

test('on a phone every column of a row is on the screen', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 })
  await mockAdmin(page)
  for (const p of ['/admin/members', '/admin/blocks', '/admin/workspaces', '/admin/usage', '/admin/jobs', '/admin/audit', '/admin/operator-log', '/admin/signup']) {
    await page.goto(p)
    await expect(page.getByRole('cell').first()).toBeVisible()
    const out = await page.getByRole('cell').evaluateAll((cells) => cells.filter((c) => { const r = c.getBoundingClientRect(); return r.width && (r.right > innerWidth || c.scrollWidth > c.clientWidth + 1) }).length)
    expect(out, p).toBe(0)
  }
  await page.goto('/admin/workspaces')
  await page.getByRole('button', { name: '정지', exact: true }).first().click()
  await expect(page.getByRole('dialog')).toBeVisible()
})

test('the back button closes the phone drawer', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 })
  await mockAdmin(page)
  await page.goto('/admin')
  await page.getByRole('link', { name: '누적 가입' }).click()
  await page.getByRole('button', { name: '메뉴 열기' }).click()
  await expect(page.getByRole('dialog', { name: '운영자 메뉴' })).toBeVisible()
  await page.goBack()
  await expect(page.getByRole('dialog', { name: '운영자 메뉴' })).toBeHidden()
  await expect(page).toHaveURL(/\/admin$/)
})

test('own account has no lock-out buttons; a command-line block is explained', async ({ page }) => {
  await mockAdmin(page, member({ self: true }))
  await page.goto(MEMBER)
  await expect(page.getByText('내 계정')).toBeVisible()
  await expect(page.getByRole('button', { name: '이용 제한' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '세션 강제 종료' })).toHaveCount(0)
  await page.unrouteAll()
  await mockAdmin(page, member({ sign_in: 'blocked', block: null }))
  await page.reload()
  await expect(page.getByText('운영자 명령(CLI)으로 로그인이 막혀 있어요')).toBeVisible()
})

for (const width of [1440, 360]) {
  test(`extreme values fit at ${width}`, async ({ page }) => {
    test.slow()
    const long = 'W'.repeat(120), big = 123_456_789_012, o = DATA['/admin/overview'] as { kpis: Record<string, number> }, w = DATA[`/admin/workspaces/${TID}`] as { workspace: object; history: object[] }
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.setViewportSize({ width, height: 900 })
    await mockAdmin(page, {
      '/admin/overview': { ...o, kpis: Object.fromEntries(Object.keys(o.kpis).map((k) => [k, big])), signups_daily: [], jobs_24h: [], mail: null },
      '/admin/workspaces': { items: [{ id: TID, slug: 'w'.repeat(40), name: long, state: 'DELETION_SCHEDULED', created_at: '2026-12-30T00:00:00Z', owner_email: `${long}@example.com`, members: big, bytes: 2 ** 50 }], total: big, page: 1, size: 50 },
      [`/admin/workspaces/${TID}`]: { ...w, workspace: { ...w.workspace, name: long, members: big, ai_tokens: big }, members: [], jobs: [], history: [{ ...w.history[0], reason_text: long.repeat(4) }] },
      '/admin/operator-log': { items: [{ id: 1, at: '2026-12-30T00:00:00Z', operator_sub: SUB, action: 'member.blocked', target_type: 'user', target_id: `google:${long}`, detail: { reason: long.repeat(4) }, trace_id: null }], total: 1, page: 1, size: 50 },
      ...member({ workspaces: [], consents: [], audit: [], sole_owner_of: [], profile: { user_sub: `google:${long}`, email: null, signed_up_at: '2026-12-30T00:00:00Z', workspaces: 0 } }),
    })
    for (const p of ['/admin', '/admin/workspaces', `/admin/workspaces/${TID}`, '/admin/operator-log', MEMBER]) {
      await page.goto(p)
      await expect(page.locator('main h1')).toBeAttached()
      await ready(page)
      expect(await wide(page), p).toBeLessThanOrEqual(0)
      const cut = await page.locator('main dd, main li, main td').evaluateAll((els) => els.filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline').map((e) => e.textContent?.slice(0, 40)))
      expect(cut, p).toEqual([])
      if (width === 1440) expect(Math.max(0, ...await page.locator('main tbody tr').evaluateAll((rows) => rows.map((r) => r.clientHeight))), p).toBeLessThan(600)  // no column squeezed to a letter a line
      if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/x-${p.split('/')[2] ?? 'dash'}${p.split('/')[3] ? 'd' : ''}-${width}.png`, fullPage: true })
    }
  })
}
