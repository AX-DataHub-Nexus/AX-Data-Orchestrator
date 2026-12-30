import { expect, test, type Page } from '@playwright/test'
import { APT, asked, CID, type Call, DATASET, DID, done, FX, LINK, mock, oops, REPLY, say, sources, streamed } from './assistant-fixtures'

// The agent screen, one-press sources and ready-made requests against MOCK answers (assistant-fixtures.ts): no API, no
// model, no database. Proves what the screen shows and sends, not that the API or an outside source answers.
const SHOTS = process.env.SHOTS  // a folder: also keep pictures to look at
const composer = (page: Page) => page.getByLabel('메시지', { exact: true })
const shot = async (page: Page, name: string) => { if (SHOTS) { await page.waitForTimeout(600); await page.screenshot({ path: `${SHOTS}/${page.viewportSize()!.width}-${name}.png` }) } }
const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
const posts = (calls: Call[], path: string) => calls.filter((c) => c.method === 'POST' && c.path === path)
let errors: string[]
test.beforeEach(({ page }) => { errors = []; page.on('pageerror', (e) => errors.push(e.message)) })
test.afterEach(() => expect(errors).toEqual([]))

async function chat(page: Page, answers = {}, width = 1440, height = 900) {
  await page.setViewportSize({ width, height })
  const calls = await mock(page, answers)
  await streamed(page)
  await page.goto('/app/w/sky/assistant')
  await expect(composer(page)).toBeEnabled()
  return calls
}
const send = async (page: Page, text: string) => { await composer(page).fill(text); await page.keyboard.press('Enter') }

for (const [w, h] of [[1440, 900], [360, 740]]) {
  test(`a source without a key is one press, from question to first rows (${w}px)`, async ({ page }) => {
    const calls = await chat(page, {}, w, h)
    await expect(page.getByRole('button', { name: /환율 받아 보기/ })).toBeVisible()
    await shot(page, '1first')
    await send(page, '올해 원달러 환율 가져와 줘')
    await say(page, 'status', { text: '공개 데이터 목록에서 찾고 있어요' })
    await expect(page.getByText('공개 데이터 목록에서 찾고 있어요')).toBeVisible()
    // the server waiting for a per-minute limit is progress, not a failure
    await say(page, 'status', { text: '무료 AI가 잠시 붐벼서 기다리고 있어요' })
    await expect(page.getByText('무료 AI가 잠시 붐벼서 기다리고 있어요')).toBeVisible()
    await expect(page.getByRole('alert')).toHaveCount(0)
    await shot(page, '2progress')
    await say(page, 'done', done(REPLY, [sources(FX, APT, LINK)]))
    const press = page.getByRole('button', { name: '바로 가져오기' })
    await expect(press).toBeInViewport({ ratio: 1 })  // nobody has to scroll to find it
    await expect(page.locator('input[type=password]')).toHaveCount(0)
    await shot(page, '3cards')
    await press.click()
    await expect(page.getByText('1,089행')).toBeVisible()
    await expect(page.getByRole('cell', { name: '2026-01-01' })).toBeVisible()
    for (const n of ['데이터 보기', '매일 새로 가져오기', '깔끔하게 정리하기', 'API로 쓰기']) await expect(page.getByRole('button', { name: n })).toBeVisible()
    expect(posts(calls, '/connections')).toHaveLength(1)
    expect(posts(calls, '/connections')[0].body).not.toHaveProperty('secret')
    expect(posts(calls, `/connections/${CID}/test`)).toHaveLength(1)
    expect(posts(calls, '/datasets').map((c) => c.body!.proposal_id)).toEqual([FX.id])
    await page.getByText('1,089행').scrollIntoViewIfNeeded()
    await shot(page, '4imported')
    expect(await sideways(page)).toBe(0)
  })

  test(`a source with a key asks for the key and what only the person knows (${w}px)`, async ({ page }) => {
    const calls = await chat(page, { [`POST /connections/${CID}/test`]: { result: 'AUTH_FAILED', error_code: 'AUTH.API_KEY_INVALID', http_status: 401, latency_ms: 90, at: '2026-12-30T01:00:00Z' } }, w, h)
    await send(page, '강남구 아파트 실거래가')
    await say(page, 'done', done('공공데이터포털에 있어요.', [sources(APT)]))
    const key = page.getByLabel('일반 인증키 (Decoding)')
    await expect(key).toBeVisible()
    await expect(page.locator('input:visible, select:visible')).toHaveCount(2)  // the region and the key: the rest is folded
    await page.getByRole('button', { name: '연결하고 가져오기' }).click()
    expect(posts(calls, '/connections')).toHaveLength(0)  // nothing is sent half filled
    await page.getByLabel(/지역/).selectOption('11680')
    await key.fill('mock-not-a-real-value')
    await shot(page, '5keyed')
    await page.getByRole('button', { name: '연결하고 가져오기' }).click()
    await expect(page.getByRole('alert')).toBeVisible()
    await expect(page.getByRole('button', { name: '다시 시험하기' })).toBeVisible()
    expect(posts(calls, '/datasets')).toHaveLength(0)
    expect(await sideways(page)).toBe(0)
  })

  test(`stop, ask again, edit, and a failure with its next step (${w}px)`, async ({ page }) => {
    await chat(page, {}, w, h)
    await send(page, '첫 질문이에요')
    await say(page, 'delta', { text: '절반까지 쓴 답' })
    await composer(page).fill('쓰던 글')
    await page.getByRole('button', { name: '답 멈추기' }).click()
    await expect(page.getByText('답을 멈췄어요.')).toBeVisible()
    await expect(page.getByText('절반까지 쓴 답')).toBeVisible()
    await expect(composer(page)).toHaveValue('쓰던 글')  // stopping neither sends nor loses it
    expect(await asked(page)).toHaveLength(1)
    await shot(page, '6stopped')
    await page.getByRole('button', { name: '다시 묻기' }).click()
    await expect.poll(async () => (await asked(page)).map((a) => a.message)).toEqual(['첫 질문이에요', '첫 질문이에요'])
    await say(page, 'error', { error_code: 'AI.PROVIDER_UNAVAILABLE', error_message: 'AI 서비스에 잠시 연결할 수 없습니다.', recovery_action: 'X', trace_id: 'mocktrace' })
    await expect(page.getByRole('alert')).toContainText('잠시 연결할 수 없습니다')
    await expect(page.getByText('첫 질문이에요')).toHaveCount(1)  // the question stays, once
    await shot(page, '7error')
    await page.getByRole('button', { name: '다시 시도' }).click()
    await say(page, 'done', done('이제 됐어요.'))
    await expect(page.getByRole('alert')).toHaveCount(0)
    await page.getByRole('button', { name: '질문 고치기' }).click()
    await expect(composer(page)).toHaveValue('첫 질문이에요')
    await expect(composer(page)).toBeFocused()
    await send(page, '고친 질문')
    await say(page, 'error', { error_code: 'AI.CONVERSATION_CLOSED', error_message: '이 대화는 종료됐어요.', recovery_action: 'NONE', trace_id: 'mocktrace' })
    await expect(page.getByRole('button', { name: '다시 시도' })).toHaveCount(0)  // trying again cannot help here
    await page.getByRole('button', { name: '새 대화 시작' }).click()
    await expect(page.getByRole('heading', { name: '어떤 데이터가 필요하세요?' })).toBeVisible()
    expect(await sideways(page)).toBe(0)
  })
}

test('an import that failed is tried again without a second connection', async ({ page }) => {
  let n = 0
  const calls = await chat(page, { [`POST /connections/${CID}/test`]: () => ++n === 1 ? { result: 'TIMEOUT', error_code: 'NET.TIMEOUT', http_status: null, latency_ms: 9000, at: '2026-12-30T01:00:00Z' } : { result: 'CONNECTED', error_code: null, http_status: 200, latency_ms: 90, at: '2026-12-30T01:00:00Z' } })
  await send(page, '환율')
  await say(page, 'done', done(REPLY, [sources(FX)]))
  await page.getByRole('button', { name: '바로 가져오기' }).click()
  await expect(page.getByRole('alert')).toBeVisible()
  await expect(page.getByRole('alert')).not.toContainText('키')  // there is no key to blame
  await page.getByRole('button', { name: '다시 시도' }).click()
  await expect(page.getByText('1,089행')).toBeVisible()
  expect(posts(calls, '/connections')).toHaveLength(1)
})

test('one press keeps names unique, and asks for a name only when the server refuses it', async ({ page }) => {
  let n = 0
  const calls = await chat(page, { 'GET /datasets': [{ ...DATASET, id: 'other', connection_id: 'other', name: '환율 (Frankfurter) · 기간별 환율' }],
    'POST /datasets': () => ++n === 1 ? oops('CONFLICT.ALREADY_EXISTS', '이미 있습니다.', 409) : { id: DID, job_id: 'j1' } })
  await send(page, '환율')
  await say(page, 'done', done(REPLY, [sources(FX)]))
  await expect(page.getByLabel('데이터 이름')).toBeHidden()
  await page.getByRole('button', { name: '바로 가져오기' }).click()
  await expect(page.getByText('같은 이름의 데이터가 이미 있어요. 다른 이름으로 바꿔 주세요.')).toBeVisible()
  await page.getByLabel('데이터 이름').fill('올해 환율')
  await page.getByRole('button', { name: '바로 가져오기' }).click()
  await expect(page.getByText('1,089행')).toBeVisible()
  expect(posts(calls, '/datasets').map((c) => c.body!.name)).toEqual(['환율 (Frankfurter) · 기간별 환율 (2)', '올해 환율'])
})

test('a reopened chat shows what its cards made, and says when they are gone', async ({ page }) => {
  const c = { id: 'c1', title: '환율', updated_at: '2026-12-30T01:00:00Z' }
  const calls = await chat(page, { 'GET /assistant/conversations': [c], 'GET /assistant/conversations/c1': { ...c, results: { [FX.id]: DID }, messages: [
    { role: 'user', text: '어제 질문' }, { role: 'assistant', text: '어제 답', proposals: null, expired: true },
    { role: 'user', text: '환율' }, { role: 'assistant', text: REPLY, proposals: [sources(FX)] }] } })
  await page.getByRole('button', { name: '지난 대화' }).click()
  const list = page.getByRole('dialog', { name: '지난 대화' })
  await list.getByRole('button', { name: '환율 지우기' }).click()
  await page.getByRole('dialog', { name: '이 대화를 지울까요?' }).getByRole('button', { name: '취소' }).click()
  expect(calls).toHaveLength(0)  // one stray press deletes nothing
  await list.getByRole('button', { name: '환율', exact: true }).click()
  await expect(page.getByText('1,089행')).toBeVisible()
  await expect(page.getByRole('button', { name: '바로 가져오기' })).toHaveCount(0)
  await expect(page.getByText('하루가 지나 이 답의 버튼은 닫혔어요.')).toBeVisible()
  await shot(page, '8reopened')
  await page.getByRole('button', { name: '다시 찾기' }).click()
  await expect.poll(async () => (await asked(page)).map((a) => a.message)).toEqual(['어제 질문'])
})

const preset = (key: string, name: string, auth: string[], x = {}) => ({ key, name, category: '공개 데이터', auth, key_label: 'API 키', key_placeholder: '', docs_url: 'https://example.com/docs', custom: false, endpoint_only: false, kind: 'http', dataset: 'path', samples: [], ...x })
const PRESETS = [preset('custom_rest', 'REST API', ['api_key', 'none'], { custom: true }), preset('frankfurter', '환율 (Frankfurter)', ['none'], { description: '중앙은행 공시 환율', samples: [{ title: '기간별 환율', path: '/rates?base=USD', records_path: '', page_param: null, notes: '1달러 기준' }] }),
  preset('dart', '금융감독원 DART', ['api_key'], { signup_url: 'https://opendart.fss.or.kr/' }), preset('web_page', '웹 페이지 (표 수집)', ['none'], { endpoint_only: true })]
const CONN = { id: CID, preset: 'frankfurter', name: '환율 (Frankfurter)', auth_type: 'none', config: {}, state: 'CONNECTED', last_test: null, secret_hint: null, secret_version: null, secret_expires_at: null, created_at: '2026-12-30T01:00:00Z' }
for (const [w, h] of [[1440, 900], [360, 740]]) {
  test(`sources page: no key is one press, a key is one field (${w}px)`, async ({ page }) => {
    await page.setViewportSize({ width: w, height: h })
    const calls = await mock(page, { 'GET /connection-presets': PRESETS })
    await page.goto('/app/w/sky/sources')
    await page.getByRole('button', { name: '첫 데이터 연결하기' }).click()
    const box = page.getByRole('dialog')
    await expect(box.getByRole('button', { name: /환율/ })).toBeVisible()
    await shot(page, '9directory')
    await box.getByRole('button', { name: /DART/ }).click()
    await expect(box.locator('input:visible')).toHaveCount(1)
    await shot(page, '10key')
    await box.getByRole('button', { name: '이전' }).click()
    await box.getByRole('button', { name: /웹 페이지/ }).click()
    await expect(box.locator('input:visible')).toHaveCount(1)
    await expect(box.getByText('키는 어디서 받나요?')).toHaveCount(0)
    await box.getByRole('button', { name: '이전' }).click()
    await box.getByRole('button', { name: /환율/ }).click()
    await expect(box).toHaveCount(0)
    expect(calls.map((c) => c.path)).toEqual(['/connections', `/connections/${CID}/test`])
    expect(await sideways(page)).toBe(0)
  })

  test(`data page: a public source offers its ready-made requests (${w}px)`, async ({ page }) => {
    await page.setViewportSize({ width: w, height: h })
    let made = false
    const calls = await mock(page, { 'GET /connection-presets': PRESETS, 'GET /connections': [CONN], 'GET /datasets': () => made ? [{ ...DATASET, name: '환율 (Frankfurter) · 기간별 환율 · 이름이 아주 길어도 옆으로 넘치지 않아요', warnings: 3 }] : [], 'POST /datasets': () => { made = true; return { id: DID, job_id: 'j1' } } })
    await page.goto(`/app/w/sky/data?connection=${CID}`)
    await expect(page.getByRole('button', { name: '기간별 환율 가져오기' })).toBeVisible()
    await expect(page.getByLabel('GET 경로')).toBeHidden()
    await shot(page, '11data')
    await page.getByRole('button', { name: '기간별 환율 가져오기' }).click()
    await expect(page.getByRole('button', { name: /기간별 환율.*1,089행/ })).toHaveAttribute('aria-expanded', 'true')
    await expect(page.getByRole('button', { name: /기간별 환율.*1,089행/ })).toBeInViewport()
    expect(posts(calls, '/datasets')[0].body).toMatchObject({ connection_id: CID, path: '/rates?base=USD' })
    expect(await sideways(page)).toBe(0)
  })
}
