import { expect, test, type Page } from '@playwright/test'

// Source cards of the chat against MOCK answers: no API, no database. Proves the screen only, not the API.
const TID = '3f616fde-eba9-4c11-9d6e-000000000001'
const field = (name: string, label: string, x = {}) => ({ name, label, at: 'path', required: true, pattern: null, options: null, help: '', value: '', raw: false, ...x })
const connect = (x: object) => ({ why: '', auth_type: 'none', signup_url: null, approval: null, key_label: null, note: null, docs_url: null, steps: [], needs_key: false, ...x })
const crawl = (name: string, host: string, path: string) => connect({
  preset: 'web_page', name, source_name: name, draft: { preset: 'web_page', name, auth_type: 'none', config: { endpoint: `https://${host}` } },
  form: { source: name, access: 'crawl', path: '{path}', page_param: '', note: '가져올 때마다 이 페이지의 가장 새 파일을 받아요.', guide: [], links: [], fields: [field('path', '가져올 경로', { raw: true, value: path })] } })
const item = (x: object) => ({ description: '', missing: [], preset: null, needs_key: false, signup_url: null, docs_url: null, page: 'https://www.data.go.kr/data/1/fileData.do', approval: null, samples: [], ...x })
const AIRPORT = '한국공항공사_공항 계류장 및 주차장 정보'
const APT = connect({
  preset: 'data_go_kr', name: '공공데이터포털', source_name: '공공데이터포털', needs_key: true, auth_type: 'api_key', key_label: '일반 인증키', connection_id: 'c1', signup_url: 'https://www.data.go.kr/data/15126468/openapi.do',
  form: { source: '아파트 매매 실거래가 상세 자료', access: 'api', path: '{service_path}?LAWD_CD={LAWD_CD}&DEAL_YMD={DEAL_YMD}', page_param: 'pageNo', note: '', guide: [], links: [], name_by: ['LAWD_CD', 'DEAL_YMD'], fields: [
    field('service_path', '서비스 경로', { raw: true, value: '/1613000/RTMS/get' }),
    field('LAWD_CD', '지역 (시·군·구)', { options: [['11140', '서울특별시 중구'], ['26110', '부산광역시 중구']], help: '한 번에 한 곳의 자료를 가져와요.' }),
    field('DEAL_YMD', '계약한 달', { raw: true, value: '202511', help: '202511처럼 여섯 자리로 적어요.' })] } })
const ITEMS = [
  item({ name: '공공데이터포털 · 아파트 매매 실거래가 상세 자료', kind: 'reuse', why: '아파트 매매 관련 자료예요 (제공 기관 안내로 확인)', connection_id: 'c1', connect: APT, missing: ['한 번에 한 시·군·구의 한 달치만 가져와요. 어느 곳인지 골라 주세요'] }),
  item({ name: AIRPORT, kind: 'import', why: '공항 주차장 관련 자료예요 (원문 페이지에서 확인)', connect: crawl(AIRPORT, 'www.data.go.kr', '/data/15002686/fileData.do'),
    description: '담긴 항목: 공항별, 계류장면적(미터제곱), 동시주기능력(대), 주차장면적(미터제곱), 동시주차능력(대) · CSV 파일 · 업데이트 연간 · 최근 수정 2026-07-17 · 이용 조건: 이용허락범위 제한 없음' }),
  item({ name: '경기도_버스정류소 현황', kind: 'link', why: '버스정류소 관련 자료예요 (추정)', missing: ['파일을 제공 기관의 사이트에서 따로 나눠 줘요. 공식 페이지에서 내려받아 대화창의 + 버튼으로 올리면 바로 쓸 수 있어요'] }),
]
const CHAT = { id: 'c1', title: '데이터 찾기', updated_at: '2026-12-30T01:00:00Z' }
const DATA: Record<string, unknown> = {
  '/auth/session': { authenticated: true, sub: 'google:1', name: '김하늘', email: 'member@example.com' },
  '/me': { sub: 'google:1', email: 'member@example.com', legal_updated: false, legal_version: '2026-12-30', memberships: [{ tenant_id: TID, slug: 'sky', name: '하늘상점', role: 'owner', state: 'ACTIVE' }] },
  '/tenants/current': { id: TID, slug: 'sky', name: '하늘상점', state: 'ACTIVE', role: 'owner' },
  '/connections': [], '/datasets': [], '/assistant/keys': [],
  '/assistant/models': { default: 'free:auto', free: { model: 'free:auto', left: 42, quota: 50 }, credits: 0, providers: [{ id: 'free', name: '무료 AI', configured: true, source: 'operator', byok: false, key_env: '', models: ['auto'], failed: false, prices: {} }] },
  '/assistant/conversations': [CHAT],
  '/assistant/conversations/c1': { ...CHAT, messages: [{ role: 'user', text: '중구 아파트 매매가랑 공항 주차장' }, { role: 'assistant', text: '찾은 데이터예요.', proposals: [{ id: 'p1', type: 'sources', title: '데이터 출처', input: { items: ITEMS } }] }] },
}

async function open(page: Page, width: number, height: number) {
  const made: Record<string, string>[] = []
  await page.setViewportSize({ width, height })
  await page.route('**/api/v1/**', (r) => {
    const path = new URL(r.request().url()).pathname.replace('/api/v1', ''), post = r.request().method() === 'POST'
    if (post && path === '/datasets') {
      const body = r.request().postDataJSON()
      const taken = made.some((m) => m.name === body.name) || body.name.startsWith('부산광역시 중구 2025년 11월 · ')
      made.push(body)
      return taken ? r.fulfill({ status: 409, json: { error_code: 'CONFLICT.ALREADY_EXISTS', error_message: '이미 있습니다.', recovery_action: 'FIX_INPUT', trace_id: 't' } }) : r.fulfill({ status: 201, json: { id: 'd1' } })
    }
    if (post && path === '/connections') return r.fulfill({ status: 201, json: { id: 'c9' } })
    if (post && path.endsWith('/test')) return r.fulfill({ json: { result: 'CONNECTED', error_code: null, http_status: 200, latency_ms: 5, at: '' } })
    return path in DATA ? r.fulfill({ json: DATA[path] }) : r.fulfill({ status: 404, json: { error_code: 'VAL.NOT_FOUND', error_message: '없어요', recovery_action: 'NONE', trace_id: 't' } })
  })
  await page.goto('/app/w/sky/assistant')
  await page.getByRole('button', { name: '지난 대화', exact: true }).first().click()
  await page.getByRole('button', { name: CHAT.title, exact: true }).first().click()
  await expect(page.getByRole('region', { name: '데이터 출처' })).toBeVisible()
  return made
}

for (const [width, height] of [[1440, 900], [360, 740]]) {
  test(`MOCK source cards at ${width}px: region, name, files`, async ({ page }) => {
    const made = await open(page, width, height)
    const cards = page.getByRole('region', { name: '데이터 출처' }).getByRole('listitem')
    const shot = async (n: string) => { if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/${n}-${width}.png` }) }
    const apt = cards.filter({ hasText: '아파트 매매' }).first(), air = cards.filter({ hasText: AIRPORT }).first()
    const name = apt.getByLabel('데이터 이름')
    await expect(name).toHaveValue('2025년 11월 · 공공데이터포털 · 아파트 매매 실거래가 상세 자료')
    await apt.getByRole('button', { name: '기존 연결로 가져오기' }).click()  // no region chosen: nothing is sent
    await expect(apt.getByText('지역 (시·군·구)을(를) 입력해 주세요.')).toBeVisible()
    await apt.scrollIntoViewIfNeeded(); await shot('region')
    await apt.getByLabel('지역 (시·군·구)').selectOption('26110')
    await expect(name).toHaveValue(/^부산광역시 중구 2025년 11월 · /)
    await apt.getByRole('button', { name: '기존 연결로 가져오기' }).click()
    await expect(apt.getByText('같은 이름의 데이터가 이미 있어요. 다른 이름으로 바꿔 주세요.')).toBeVisible()
    await apt.getByRole('button', { name: '기존 연결로 가져오기' }).scrollIntoViewIfNeeded(); await shot('taken')
    await name.fill('중구 11월')
    await apt.getByRole('button', { name: '기존 연결로 가져오기' }).click()
    await expect.poll(() => made.map((m) => m.name)).toEqual(['부산광역시 중구 2025년 11월 · 공공데이터포털 · 아파트 매매 실거래가 상세 자료', '중구 11월'])
    await expect(air.getByText(/담긴 항목: 공항별/)).toBeVisible()
    await expect(air.getByLabel('데이터 이름')).toBeHidden()  // one button; the name is under 자세히
    await air.scrollIntoViewIfNeeded(); await shot('file')
    await cards.last().scrollIntoViewIfNeeded(); await shot('link')
    await expect(cards.last().getByRole('button', { name: /가져오기/ })).toHaveCount(0)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0)
    await air.getByRole('button', { name: '바로 가져오기' }).click()
    await expect.poll(() => made.at(-1)).toMatchObject({ connection_id: 'c9', name: AIRPORT, path: '/data/15002686/fileData.do', records_path: '' })
  })
}
