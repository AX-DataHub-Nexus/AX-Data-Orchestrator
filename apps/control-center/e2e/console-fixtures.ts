import type { Page } from '@playwright/test'

// MOCK answers for the console screens outside the chat and the ontology: shapes follow udcp/{connections,datasets,
// pipelines,audit,members,billing,tenants}.py. Long names, zero, huge numbers and failures are on purpose. No API is used.
export const TID = '3f616fde-eba9-4c11-9d6e-000000000001'
const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString()
const conn = (id: string, preset: string, name: string, state: string, x = {}) => ({ id, preset, name, auth_type: 'api_key', config: { endpoint: 'https://api.example.com' }, state,
  last_test: { result: state, error_code: null, http_status: 200, latency_ms: 84, at: ago(14) }, secret_hint: '****4f2a', secret_version: 1, secret_expires_at: null, created_at: ago(9000), ...x })
const set = (id: string, name: string, x = {}) => ({ id, name, connection_id: 'c1', brief_id: null, source: { sql: 'select 1' }, created_at: ago(9000), version_id: `v-${id}`, row_count: 1200,
  version_at: ago(42), job_state: 'COMPLETED', job_error: null, job_error_message: null, warnings: 0, sync_every_hours: 24, next_sync_at: ago(-600), ...x })
const preset = (key: string, name: string, kind: string, category: string, dataset: string | null) => ({ key, name, category, auth: ['api_key'], key_label: '키', key_placeholder: '', docs_url: null, custom: false, kind, dataset })
export const LONG = '2026년 전국 매장 주문 결제 배송 반품 통합 원장 (본사 정산 대사용, 매일 새벽 새로 가져오는 아주 긴 이름)'

const graph = (id: string, label: string, second?: [string, string]) => ({
  nodes: [
    { id: 's1', type: 'source.dataset', config: { dataset_id: id, label }, position: { x: 40, y: 40 } },
    ...(second ? [{ id: 's2', type: 'source.dataset', config: { dataset_id: second[0], label: second[1] }, position: { x: 40, y: 200 } },
      { id: 'j', type: 'join', config: { left_key: 'customer_id', right_key: 'id' }, position: { x: 320, y: 100 } }] : []),
    { id: 'g', type: 'aggregate', config: { group_by: ['월'] }, position: { x: second ? 600 : 320, y: 100 } },
    { id: 'o', type: 'output', config: {}, position: { x: second ? 880 : 600, y: 100 } }],
  edges: second ? [{ source: 's1', target: 'j', targetHandle: 'left' }, { source: 's2', target: 'j', targetHandle: 'right' }, { source: 'j', target: 'g' }, { source: 'g', target: 'o' }]
    : [{ source: 's1', target: 'g' }, { source: 'g', target: 'o' }] })
const FIELDS = [{ name: '월', type: 'string', null_rate: 0, distinct: 12 }, { name: '매출', type: 'number', null_rate: 0, distinct: 12 }, { name: '주문수', type: 'integer', null_rate: 0.02, distinct: 12 }]
const ROWS = Array.from({ length: 12 }, (_, i) => ({ 월: `2026-${String(i + 1).padStart(2, '0')}`, 매출: 1234567890 + i * 7654321, 주문수: i === 3 ? null : 12 + i * 431 }))

export const DATA: Record<string, unknown> = {
  '/auth/session': { authenticated: true, sub: 'google:1', name: '김하늘', email: 'member@example.com' },
  '/me': { sub: 'google:1', email: 'member@example.com', legal_updated: false, legal_version: '2026-12-30', memberships: [
    { tenant_id: TID, slug: 'sky', name: '하늘상점', role: 'owner', state: 'ACTIVE' }, { tenant_id: TID.replace(/1$/, '2'), slug: 'sea', name: '바다상점', role: 'viewer', state: 'ACTIVE' }] },
  '/tenants/current': { id: TID, slug: 'sky', name: '하늘상점', state: 'ACTIVE', role: 'owner' },
  '/connection-presets': [preset('postgres', 'PostgreSQL', 'postgres', '데이터베이스', 'query'), preset('stripe', 'Stripe', 'http', 'API', 'path'), preset('s3', 'Amazon S3', 's3', '파일 저장소', null), preset('webhook_out', '웹훅 (보내기)', 'webhook_out', '알림', null)],
  '/connections': [
    conn('c1', 'postgres', '운영 주문 DB', 'CONNECTED'),
    conn('c2', 'stripe', '결제 (Stripe)', 'AUTH_FAILED', { last_test: { result: 'AUTH_FAILED', error_code: null, http_status: 401, latency_ms: 120, at: ago(180) } }),
    conn('c3', 's3', LONG, 'CONNECTED', { secret_expires_at: ago(-60 * 24 * 6) }),
    conn('c4', 'webhook_out', '팀 알림', 'NOT_CONFIGURED', { last_test: null, secret_hint: null })],
  '/datasets': [
    set('d1', '주문', { row_count: 1284302, warnings: 2 }),
    set('d2', '고객', { row_count: 48211, version_at: ago(60 * 24 * 12), sync_every_hours: 24 }),
    set('d3', 'Stripe 결제 내역', { connection_id: 'c2', source: { path: '/v1/charges' }, job_state: 'FAILED', job_error: 'AUTH.INVALID', job_error_message: '키가 맞지 않아 가져오지 못했어요.', version_at: ago(60 * 30) }),
    set('d4', '월별 매출', { connection_id: null, source: { pipeline_id: 'p1' }, row_count: 12, version_at: ago(38), sync_every_hours: null }),
    set('d5', LONG, { connection_id: null, source: { upload: { filename: 'ledger.xlsx' } }, row_count: 987654321012, sync_every_hours: null, job_state: 'RUNNING' }),
    set('d6', '빈 표', { row_count: 0, sync_every_hours: null }),
    set('d7', '환불 요청', { version_id: null, row_count: null, version_at: null, job_state: 'PENDING', sync_every_hours: null })],
  '/datasets/d4': { ...set('d4', '월별 매출', { connection_id: null, source: { pipeline_id: 'p1' }, row_count: 12, version_at: ago(38), sync_every_hours: null }),
    latest: { id: 'v-d4', row_count: 12, fields: FIELDS, profile: {}, created_at: ago(38), suggestions: [{ level: 'warn', code: 'MOSTLY_EMPTY', message: "'주문수' 열에 빈 값이 있어요.", field: '주문수' }, { level: 'info', code: 'DATE', message: "'월'로 기간별 추이를 볼 수 있어요.", field: '월' }] },
    versions: [{ id: 'v-d4', row_count: 12, created_at: ago(38) }, { id: 'v0', row_count: 11, created_at: ago(1500) }] },
  '/datasets/d4/rows': { rows: ROWS, total: 12 },
  '/datasets/d4/runs': [
    { id: 'r1', state: 'COMPLETED', attempt: 1, max_attempts: 5, created_at: ago(38), updated_at: ago(37), rows: 12, unchanged: false, truncated: false, error_code: null, error_message: null, cancellable: false },
    { id: 'r2', state: 'FAILED', attempt: 5, max_attempts: 5, created_at: ago(1500), updated_at: ago(1490), rows: null, unchanged: false, truncated: false, error_code: 'NET.TIMEOUT', error_message: '원본이 응답하지 않았어요.', cancellable: false }],
  '/pipelines': { items: [
    { id: 'p1', name: '월별 매출 정리', graph: graph('d1', '주문', ['d2', '고객']), updated_at: ago(50), row_version: 3 },
    { id: 'p2', name: '결제 대사', graph: graph('d3', 'Stripe 결제 내역'), updated_at: ago(5000), row_version: 1 }] },
  '/pipelines/run': { target: 'o', nodes: { s1: { state: 'ok', rows: 1284302 }, s2: { state: 'ok', rows: 48211 }, j: { state: 'ok', rows: 1280117, truncated: true }, g: { state: 'ok', rows: 12 }, o: { state: 'ok', rows: 12 } }, result: { columns: ['월', '매출', '주문수'], rows: ROWS, total: 12 } },
  '/connections/c1/catalog': { connection_id: 'c1', kind: 'postgres', at: ago(120), truncated: false, groups: [{ name: 'public', items: [
    { name: 'orders', type: 'table', rows: 1284302, columns: [{ name: 'id', type: 'uuid' }, { name: 'amount', type: 'numeric' }, { name: 'customer_id', type: 'uuid' }], pk: ['id'], fks: [{ cols: ['customer_id'], ref: 'public.customers', ref_cols: ['id'], on_delete: 'NO ACTION' }], purpose: { key: 'order', label: '주문', about: '주문과 금액을 담은 표예요.', why: '열 이름', traits: [] } },
    { name: 'customers', type: 'table', rows: 48211, columns: [{ name: 'id', type: 'uuid' }, { name: 'email', type: 'text' }], pk: ['id'], purpose: { key: 'user', label: '고객', about: '고객 정보를 담은 표예요.', why: '열 이름', traits: ['개인정보 가능'] } },
    { name: 'daily_sales_view', type: 'view', rows: null, columns: [{ name: 'day', type: 'date' }] }] }] },
  '/members': [{ user_sub: 'google:1', email: 'member@example.com', role: 'owner', created_at: ago(90000) }, { user_sub: 'google:2', email: 'a-very-long-address-for-the-finance-team@subsidiary.example.com', role: 'editor', created_at: ago(40000) }],
  '/invitations': [{ id: 'i1', email: 'new@example.com', role: 'viewer', created_at: ago(60), expires_at: ago(-9000) }],
  '/audit-events': { chain_intact: true, first_broken_seq: null, next_before_seq: null, events: [
    { seq: 9, occurred_at: ago(38), actor_sub: 'system:worker', action: 'dataset.ingested', target_type: 'dataset', target_id: 'd4', detail: { name: '월별 매출' } },
    { seq: 8, occurred_at: ago(50), actor_sub: 'google:1', action: 'pipeline.updated', target_type: 'pipeline', target_id: 'p1', detail: { name: '월별 매출 정리' } },
    { seq: 7, occurred_at: ago(180), actor_sub: 'google:1', action: 'secret.rotated', target_type: 'connection', target_id: 'c2', detail: { version: 2 } },
    { seq: 6, occurred_at: ago(1700), actor_sub: 'google:2', action: 'connection.created', target_type: 'connection', target_id: 'c1', detail: { name: '운영 주문 DB', preset: 'postgres' } }] },
  '/api-tokens': [{ id: 't1', name: '사내 대시보드', role: 'viewer', scopes: ['datasets'], prefix: 'nx_ab12', created_at: ago(9000), expires_at: ago(-90000), last_used_at: ago(12), revoked_at: null }],
  '/billing': { credits: 0, packs: [], prices: [], free: { month: '2026-12', used: 8, quota: 50 }, tokens: { input: 0, output: 0 }, topups: [], ledger: [], checkout: { provider: null, client_key: null }, billing_enabled: false },
  '/me/devices': [{ os: 'Mac OS X', os_version: '15.1', device: 'Mac', mobile: false, current: true, last_access: Date.now() / 1000, sessions: [{ id: 's1', browser: 'Chrome/143', ip: '203.0.113.7', started: Date.now() / 1000 - 3600, last_access: Date.now() / 1000, expires: Date.now() / 1000 + 36000, current: true, apps: [] }] }],
  '/me/notifications': { job_failures: true },
  '/assistant/models': { default: 'free:auto', free: { model: 'free:auto', left: 42, quota: 50 }, credits: 0, providers: [{ id: 'free', name: '무료 AI', configured: true, source: 'operator', byok: false, key_env: '', models: ['auto'], failed: false, prices: {} }] },
  '/assistant/conversations': [], '/assistant/keys': [], '/meta/egress': { ips: [] },
  '/status': { status: 'UP', at: ago(0), components: { api: 'UP', database: 'UP', cache: 'UP', storage: 'UP', worker: 'UP' } },
}

const FAIL = { error_code: 'SYS.UNAVAILABLE', error_message: '지금은 불러올 수 없어요. 잠시 후 다시 시도해 주세요.', recovery_action: 'RETRY_BACKOFF', trace_id: 'mock-trace-0001' }
/** over: answers that replace DATA for one test; the string 'fail' answers 503, 'wait' never answers. */
export async function mock(page: Page, over: Record<string, unknown> = {}) {
  const answers = { ...DATA, ...over }
  await page.route('**/api/v1/**', (r) => {
    const path = new URL(r.request().url()).pathname.replace('/api/v1', '')
    if (answers[path] === 'wait') return
    if (answers[path] === 'fail') return r.fulfill({ status: 503, json: FAIL })
    return path in answers ? r.fulfill({ json: answers[path] }) : r.fulfill({ status: 404, json: { ...FAIL, error_code: 'VAL.NOT_FOUND', error_message: '없어요' } })
  })
}
