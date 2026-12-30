import type { Page } from '@playwright/test'

// MOCK answers for the agent screen: shapes follow udcp/assistant.py, connections.py and datasets.py. They show every
// state of the screen without an API or a model; they prove nothing about the API itself.
export const TID = '3f616fde-eba9-4c11-9d6e-000000000001'
export const DID = '9ab70a8e-a736-4c11-9d6e-0000000000d1', CID = '9ab70a8e-a736-4c11-9d6e-0000000000c1'
const field = (name: string, label: string, value: string, extra = {}) => ({ name, label, at: 'path', required: true, pattern: null, options: null, help: '', value, raw: true, ...extra })
const pathForm = (source: string, path: string) => ({ source, access: 'api', path: '{path}', page_param: '', note: '', guide: [], links: [],
  fields: [field('path', '가져올 경로', path), field('records_path', '목록 위치', '', { at: 'meta', required: false })] })
const connect = (x = {}) => ({ why: '', auth_type: 'none', signup_url: null, approval: null, key_label: null, user_label: null, key_placeholder: null, note: null, steps: [], docs_url: null, connection_id: null, ...x })

export const FX = { id: 'a'.repeat(32), name: '환율 (Frankfurter) · 기간별 환율', description: '중앙은행 공시 환율', kind: 'import', why: '날짜, 환율 항목이 있어요 · 기간을 지정할 수 있어요 (실제로 불러서 확인)',
  missing: ['처음에는 예시(1달러 기준 원·엔·유로, 2026년부터)로 가져와요'], preset: 'frankfurter', needs_key: false, signup_url: null, docs_url: 'https://frankfurter.dev/', page: null, approval: '즉시', connection_id: null, dataset_id: null,
  connect: connect({ preset: 'frankfurter', name: '환율 (Frankfurter)', source_name: '환율 (Frankfurter)', needs_key: false, form: pathForm('기간별 환율', '/rates?from=2026-01-01&to={yesterday_iso}&base=USD&quotes=KRW,JPY,EUR') }) }
export const APT = { id: 'b'.repeat(32), name: '공공데이터포털 · 아파트 매매 실거래가', description: '국토교통부', kind: 'key', why: '거래금액 항목이 있어요 (기관 안내 기준)', missing: ['한 번에 한 시·군·구의 한 달치만 가져와요. 어느 곳인지 골라 주세요'], preset: 'data_go_kr', needs_key: true,
  signup_url: 'https://www.data.go.kr/data/15126469/openapi.do', docs_url: null, page: null, approval: '자동승인', cost: '무료', connection_id: null, dataset_id: null,
  connect: connect({ preset: 'data_go_kr', name: '공공데이터포털', source_name: '공공데이터포털', needs_key: true, auth_type: 'api_key', signup_url: 'https://www.data.go.kr/data/15126469/openapi.do', key_label: '일반 인증키 (Decoding)',
    steps: ["아래 신청 페이지를 열고 공공데이터포털에 로그인해요.", "'활용신청'을 누르고 쓰는 목적을 적어 신청해요.", "승인되면 마이페이지에서 '일반 인증키 (Decoding)'를 복사해요.", '아래 칸에 붙여 넣어요.'],
    form: { ...pathForm('아파트 매매 실거래가', ''), path: '{service_path}?LAWD_CD={LAWD_CD}', fields: [field('service_path', '서비스 경로', '/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade'),
      field('LAWD_CD', '지역 (시·군·구)', '', { options: [['11680', '서울특별시 강남구'], ['11650', '서울특별시 서초구']], help: '한 번에 한 곳의 자료를 가져와요.' }), field('records_path', '목록 위치', '', { at: 'meta', required: false })] } }) }
export const LINK = { id: 'c'.repeat(32), name: '한국은행 환율 통계표', description: '', kind: 'link', why: '환율 관련 자료예요 (추정: 제목과 소개만 확인)', missing: ['바로 가져오는 방법은 이 페이지에서 확인하지 못했어요'], preset: null, needs_key: null, signup_url: null, docs_url: 'https://ecos.bok.or.kr/', page: 'https://ecos.bok.or.kr/', approval: null, connection_id: null, dataset_id: null, connect: null }
export const sources = (...items: unknown[]) => ({ id: 'f'.repeat(32), type: 'sources', input: { query: '환율', understood: '원달러 환율 · 2026년 · 날짜, 환율', items, searched: { queries: ['환율', '원달러 환율'], places: ['이 워크스페이스의 데이터', '공개 데이터 목록', '공공데이터포털'], pages: 2, partial: false } } })
export const REPLY = '환율 (Frankfurter)를 권해요. 중앙은행이 공시한 값이고 **키 없이** 바로 받을 수 있어요.\n\n위 카드의 버튼을 누르면 2026년 원달러 환율이 표로 들어와요. 다른 통화가 필요하면 말해 주세요.'

export const ROWS = Array.from({ length: 5 }, (_, i) => ({ date: `2026-01-0${i + 1}`, base: 'USD', quote: ['EUR', 'JPY', 'KRW'][i % 3], rate: [0.85, 156.7, 1446.2][i % 3] }))
const fields = [['date', 'string', 'date'], ['base', 'string'], ['quote', 'string'], ['rate', 'number']].map(([name, type, format]) => ({ name, type, format, null_rate: 0, pii: null }))
export const DATASET = { id: DID, name: '환율 (Frankfurter) · 기간별 환율', connection_id: CID, brief_id: null, source: { path: '/rates' }, created_at: '2026-12-30T01:00:00Z', version_id: 'v1', version_at: '2026-12-30T01:00:05Z', row_count: 1089, job_state: 'COMPLETED', job_error: null, job_error_message: null,
  warnings: 0, sync_every_hours: null, next_sync_at: null, versions: [], latest: { id: 'v1', row_count: 1089, fields, profile: {}, suggestions: [{ level: 'info', code: 'CONSTANT', message: "'base' 열은 값이 하나뿐이에요.", field: 'base' }], created_at: '2026-12-30T01:00:05Z' } }

export type Call = { method: string; path: string; body: Record<string, unknown> | null }
type Reply = { status?: number; json: unknown }
export const oops = (error_code: string, error_message: string, status = 503): Reply => ({ status, json: { error_code, error_message, recovery_action: 'NONE', trace_id: 'mocktrace' } })

// answers: "METHOD /path" -> a body, a Reply made by oops(), or a function of the call. Returns the calls that change something.
export async function mock(page: Page, answers: Record<string, unknown> = {}) {
  const calls: Call[] = []
  const all: Record<string, unknown> = {
    'GET /auth/session': { authenticated: true, sub: 'google:1', name: '김하늘', email: 'member@example.com' },
    'GET /me': { sub: 'google:1', email: 'member@example.com', legal_updated: true, legal_version: '2026-12-30', memberships: [{ tenant_id: TID, slug: 'sky', name: '하늘상점', role: 'owner', state: 'ACTIVE' }] },
    'GET /tenants/current': { id: TID, slug: 'sky', name: '하늘상점', state: 'ACTIVE', role: 'owner' },
    'GET /connections': [], 'GET /datasets': [], 'GET /meta/limits': { upload_bytes: 20971520 },
    'GET /assistant/models': { default: 'free:auto', free: { model: 'free:auto', left: 42, quota: 50 }, credits: 0, providers: [{ id: 'free', name: '무료 AI', configured: true, source: 'operator', byok: false, key_env: '', models: ['auto'], failed: false, prices: {} }] },
    'GET /assistant/conversations': [],
    'POST /connections': (c: Call) => ({ id: CID, preset: c.body?.preset, name: c.body?.name, auth_type: c.body?.auth_type ?? 'none', config: {}, state: 'CONFIGURED', last_test: null, secret_hint: null, secret_version: null, secret_expires_at: null, created_at: '2026-12-30T01:00:00Z' }),
    [`POST /connections/${CID}/test`]: { result: 'CONNECTED', error_code: null, http_status: 200, latency_ms: 210, at: '2026-12-30T01:00:00Z' },
    'POST /datasets': { id: DID, job_id: 'j1' },
    [`GET /datasets/${DID}`]: DATASET,
    [`GET /datasets/${DID}/rows`]: { rows: ROWS, total: 1089, offset: 0, version_id: 'v1' },
    [`GET /datasets/${DID}/runs`]: [{ id: 'j1', state: 'COMPLETED', attempt: 1, max_attempts: 3, rows: 1089, unchanged: false, truncated: false }],
    [`PUT /datasets/${DID}/schedule`]: { ok: true },
    ...answers,
  }
  await page.route('**/api/v1/**', async (r) => {
    const q = r.request(), path = decodeURIComponent(new URL(q.url()).pathname.replace('/api/v1', ''))
    const call = { method: q.method(), path, body: q.postData()?.startsWith('{') ? q.postDataJSON() : null }
    if (q.method() !== 'GET') calls.push(call)
    let a = all[`${q.method()} ${path}`]
    if (typeof a === 'function') a = await a(call)
    if (a === undefined) a = oops('VAL.NOT_FOUND', '없어요', 404)
    return r.fulfill(a && typeof a === 'object' && 'json' in a ? a as Reply : { json: a })
  })
  return calls
}

// The answer stream, driven from the test: say(page, 'status' | 'delta' | 'done' | 'error', data). Playwright cannot
// fulfil a request piece by piece, so fetch itself is replaced for this one address.
export async function streamed(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as { asked: unknown[]; say: (e: string, d: unknown) => void }
    const real = window.fetch
    w.asked = []
    window.fetch = (url, init) => {
      if (!String(url).endsWith('/assistant/messages/stream')) return real(url, init)
      w.asked.push(JSON.parse(String(init?.body)))
      const body = new ReadableStream({ start(c) {
        w.say = (e, d) => { c.enqueue(new TextEncoder().encode(`event: ${e}\ndata: ${JSON.stringify(d)}\n\n`)); if (e === 'done' || e === 'error') c.close() }
        init?.signal?.addEventListener('abort', () => c.error(new DOMException('stopped', 'AbortError')))
      } })
      return Promise.resolve(new Response(body, { headers: { 'content-type': 'text/event-stream' } }))
    }
  })
}
type W = { asked: { message: string; conversation_id: string | null }[]; say?: (e: string, d: unknown) => void }
export const asked = (page: Page) => page.evaluate(() => (window as unknown as W).asked)
export async function say(page: Page, event: string, data: unknown) {
  await page.waitForFunction(() => !!(window as unknown as W).say)
  await page.evaluate(([e, d]) => (window as unknown as W).say!(e as string, d), [event, data] as const)
}
export const done = (reply: string, proposals: unknown[] = []) => ({ reply, proposals, tools_used: [], model: 'mock', conversation_id: 'c1' })
