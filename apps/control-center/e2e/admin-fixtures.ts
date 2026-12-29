import type { Page, Route } from '@playwright/test'

// MOCK answers for the operator console (/admin): shapes follow udcp/platform_admin.py and udcp/moderation.py.
// They let every screen state be shown without an operator account; they prove nothing about the API itself.
const NOW = Date.now()
const iso = (hours: number) => new Date(NOW - hours * 3_600_000).toISOString()
const day = (n: number) => iso(24 * n).slice(0, 10)
export const SUB = 'google:109876543210987654321', TID = '3f616fde-eba9-4c11-9d6e-000000000001', JID = '9ab70a8e-a736-4c11-9d6e-000000000002'
const LONG = 'a.very.long.operator.supplied.address.for.testing@subdomain.example-company.co.kr'
const paged = (items: unknown[], extra = {}) => ({ items, total: items.length, page: 1, size: 50, capped: false, ...extra })
const range = <T,>(n: number, f: (i: number) => T) => Array.from({ length: n }, (_, i) => f(i))
const kinds = ['dataset.ingest', 'pipeline.run', 'connection.catalog']
const states = ['FAILED', 'RUNNING', 'COMPLETED', 'QUEUED', 'TIMEOUT']
const job = (i: number) => ({
  id: i ? JID.slice(0, -2) + (10 + i) : JID, tenant_id: TID, slug: i % 2 ? 'cdp_product_test' : 'zz_test_3f616fdeeba9', kind: kinds[i % 3], state: states[i % 5], attempt: 3, max_attempts: 3,
  error_code: i % 5 === 0 ? 'NET.TIMEOUT' : null, error_ko: i % 5 === 0 ? '외부 서비스가 제때 응답하지 않았어요. 잠시 뒤 다시 시도해 주세요.' : null, created_at: iso(i + 2), updated_at: iso(i + 1),
})

export const ALERTS = [
  { kind: 'meter', counter: 'mail', pct: 173.7 }, { kind: 'meter', counter: 'neon_storage_bytes', pct: 84.2 }, { kind: 'failed_spike', n: 12, avg: 1.4 }, { kind: 'valkey_down' },
  { kind: 'component_down', component: 'worker' }, { kind: 'migration_mismatch', head: '0040', latest: '0041' }, { kind: 'backup_stale', at: iso(40) },
  { kind: 'backup_stale', at: null }, { kind: 'mail_failed', n: 3 }, { kind: 'blocks_new', n: 2 },
]
const status = { status: 'DEGRADED', components: { api: 'UP', database: 'UP', cache: 'UP', storage: 'UP', worker: 'DOWN' }, at: iso(0) }

export const DATA: Record<string, unknown> = {
  '/auth/session': { authenticated: true, sub: SUB, name: '운영자', email: 'operator@example.com' },
  '/me': { sub: SUB, email: 'operator@example.com', memberships: [], platform_admin: true },
  '/admin/overview': {
    kpis: { members: 1284, new_7d: 37, new_30d: 160, workspaces: 412, workspaces_active: 398, workspaces_used_7d: 95, failed_24h: 12, failed_prev_7d: 10 },
    signups_daily: range(30, (i) => ({ day: day(29 - i), n: (i * 7) % 11 })),
    jobs_24h: [{ kind: 'dataset.ingest', state: 'COMPLETED', n: 214 }, { kind: 'dataset.ingest', state: 'FAILED', n: 12 }, { kind: 'pipeline.run', state: 'RUNNING', n: 2 }],
    free_tier: { guard_on: true, usage: [{ counter: 'egress_bytes', used: 3.1e9, cap: 3.67e9 }, { counter: 'r2_class_a', used: 41_000, cap: 800_000 }, { counter: 'r2_class_b', used: 0, cap: 8_000_000 }, { counter: 'firecrawl_credits', used: 12, cap: 450 }, { counter: 'r2_storage_bytes', used: 1.2e9, cap: 8.6e9 }] },
    mail: { sent_today: 521, cap: 300, workspaces_at_optional_cap: 1 }, neon: { status: 'off', usage: [{ counter: 'neon_storage_bytes', used: 8.42e8, cap: 1e9 }] },
    status, alerts: ALERTS,
  },
  '/admin/members': paged(range(12, (i) => ({ user_sub: i ? `google:1098765432109876543${i + 10}` : SUB, email: i === 2 ? null : i === 1 ? LONG : `member${i}@example.com`, signed_up_at: iso(i * 30), workspaces: i % 4 })), { total: 10_000, capped: true }),
  [`/admin/members/${encodeURIComponent(SUB)}`]: {
    profile: { user_sub: SUB, email: 'member0@example.com', signed_up_at: iso(300), workspaces: 2 }, sessions: { count: 2, last_login: (NOW - 7.2e6) / 1000, last_seen: NOW / 1000 },
    workspaces: [{ tenant_id: TID, slug: 'cdp_product_test', name: '테스트 팀', state: 'ACTIVE', role: 'owner', joined_at: iso(299) }, { tenant_id: TID.replace(/1$/, '3'), slug: 'zz_test_long_workspace_slug_0001', name: '아주 긴 이름을 가진 두 번째 워크스페이스', state: 'SUSPENDED', role: 'viewer', joined_at: iso(200) }],
    consents: [{ doc: 'terms', version: '2026-12-30', accepted_at: iso(300) }, { doc: 'privacy', version: '2026-12-30', accepted_at: iso(300) }],
    audit: range(20, (i) => ({ tenant_id: TID, slug: 'cdp_product_test', seq: i, occurred_at: iso(i), action: i % 2 ? 'dataset.created' : 'connection.created', target_type: null, target_id: null })),
    block: null, sign_in: 'ok', sole_owner_of: [{ id: TID, slug: 'cdp_product_test' }],
  },
  '/admin/account-blocks': [
    { id: 7, user_sub: SUB, email: 'member0@example.com', reason: 'operator.manual', tenant_id: null, created_at: iso(3), lifted_at: null, lifted_by: null },
    { id: 6, user_sub: 'google:2', email: LONG, reason: 'security.exploit_extraction', tenant_id: TID, created_at: iso(90), lifted_at: iso(50), lifted_by: 'operator@example.com' }],
  '/admin/workspaces': paged(range(10, (i) => ({ id: TID, slug: `zz_test_3f616fdeeba${i}`, name: '테스트 팀', state: i === 1 ? 'SUSPENDED' : 'ACTIVE', created_at: iso(i * 50), owner_email: `owner${i}@example.com`, members: i + 1, bytes: i * 3e7 })).map((w, i) => ({ ...w, id: i ? w.id.slice(0, -2) + (10 + i) : w.id }))),
  [`/admin/workspaces/${TID}`]: {
    workspace: { id: TID, slug: 'cdp_product_test', name: '테스트 팀', state: 'ACTIVE', created_at: iso(300), owner_email: 'member0@example.com', members: 2, bytes: 5.4e7, delete_after: null, datasets: 4, connections: 3, pipelines: 1, jobs_30d: 122, failed_30d: 4, ai_messages: 80, ai_tokens: 120_000, credits: 1000 },
    members: [{ user_sub: SUB, email: 'member0@example.com', role: 'owner', joined_at: iso(300) }, { user_sub: 'google:3', email: LONG, role: 'editor', joined_at: iso(100) }],
    history: [{ from_state: 'SUSPENDED', to_state: 'ACTIVE', reason_code: null, reason_text: '확인 끝', actor_id: `operator:${SUB}`, created_at: iso(20) }], jobs: range(6, job),
  },
  '/admin/usage': paged(range(10, (i) => ({ id: TID.slice(0, -2) + (10 + i), slug: `workspace_${i}`, state: 'ACTIVE', bytes: i * 4e7, jobs: i * 11, ai_messages: i * 5, ai_tokens: i * 9000, egress_bytes: i * 1e7, r2_class_a: i * 40, r2_class_b: i * 90 })), { month: day(0).slice(0, 7) }),
  '/admin/jobs': paged(range(12, job), { total: 10_000, capped: true }),
  [`/admin/jobs/${JID}`]: { ...job(0), state: 'QUEUED', error_code: null, error_ko: null, trace_id: 'c90adb2773c90adb2773c90adb2773ff', next_attempt_at: iso(-1), cancellable: true, history: [{ from_state: 'RUNNING', to_state: 'RETRYING', reason_code: 'NET.TIMEOUT', actor_id: null, created_at: iso(2) }] },
  '/admin/mail': {
    cap: 300, days: range(14, (i) => ({ day: day(13 - i), n: i === 13 ? 521 : (i * 23) % 140, failed: i > 11 ? 3 : 0 })), today_by_kind: { invitation: 72, notice: 220 }, recent: range(20, (i) => ({ at: NOW / 1000 - i * 900, kind: i % 2 ? 'notice' : 'invitation', n: 1 })),
    summary: { sent_today: 521, cap: 300, workspaces_at_optional_cap: 1 }, failed_today: 3, last_failure: { at: iso(1), reason: 'brevo HTTP 401' },
  },
  '/admin/audit': paged(range(14, (i) => ({ id: i, tenant_id: TID, slug: 'cdp_product_test', seq: i, occurred_at: iso(i), actor_sub: i % 3 ? SUB : 'system:worker', action: i % 2 ? 'member.joined' : 'dataset.created', target_type: 'dataset', target_id: JID, detail: { name: '주문', rows: 1200 }, trace_id: 'c90adb2773c90adb2773' }))),
  '/admin/operator-log': paged([['member.blocked', 'user', SUB, { reason: '스팸 신고 확인' }], ['workspace.suspended', 'tenant', TID, { reason: '한도 남용' }], ['job.cancelled', 'job', JID, { reason: '중복 실행' }], ['block.listed', null, null, {}]]
    .map(([action, target_type, target_id, detail], i) => ({ id: i, at: iso(i), operator_sub: SUB, action, target_type, target_id, detail, trace_id: null }))),
  '/admin/system': {
    status, environment: 'production', api_version: '0.1.0', commit: 'eb2aa9a0123456789', migration_head: '0040', migration_latest: '0041', backups: { backup: iso(40), restore_check: null }, admins_configured: 1, signup_mode: 'open',
    ai: [{ id: 'groq', configured: true, resting_s: 0, last_error: null }, { id: 'cerebras', configured: true, resting_s: 41.7, last_error: { code: 429, at: iso(0.01) } }, { id: 'openrouter', configured: true, resting_s: 0, last_error: { code: 'timeout', at: iso(1) } }, ...['mistral', 'google', 'cohere', 'nvidia'].map((id) => ({ id, configured: false, resting_s: 0, last_error: null }))],
    db_tables: range(10, (i) => ({ name: ['audit.audit_events', 'platform.jobs', 'platform.outbox', 'platform.state_transitions'][i % 4] + (i > 3 ? `_${i}` : ''), bytes: 9e7 / (i + 1) })),
  },
  '/admin/signup': { mode: 'invite', env_allow: 1, allowlist: [{ entry: LONG, added_at: iso(9) }, { entry: '@example.com', added_at: iso(9) }], waitlist: paged([{ email: LONG, created_at: iso(5) }]) },
}

export type Call = { method: string; path: string; query: URLSearchParams; body: Record<string, unknown> | null }
type Answer = (route: Route, call: Call) => Promise<void> | undefined

/** Answers every /api call from DATA (later overridden by `data`); `on` may answer a call itself. Returns the calls made. */
export async function mockAdmin(page: Page, data: Record<string, unknown> = {}, on?: Answer): Promise<Call[]> {
  const calls: Call[] = []
  await page.route((u) => u.pathname.startsWith('/api/'), async (route) => {
    const url = new URL(route.request().url()), path = url.pathname.replace('/api/v1', '')
    const call = { method: route.request().method(), path, query: url.searchParams, body: route.request().postDataJSON() }
    calls.push(call)
    const own = on?.(route, call)
    if (own) return own
    const body = data[path] ?? DATA[path]
    return body !== undefined && call.method === 'GET' ? route.fulfill({ json: body }) : problem(route, 404, 'VAL.NOT_FOUND', '찾을 수 없어요.')
  })
  return calls
}
export const problem = (route: Route, status: number, error_code: string, error_message: string) =>
  route.fulfill({ status, json: { error_code, error_message, recovery_action: 'NONE', trace_id: 'mock-trace' } })
