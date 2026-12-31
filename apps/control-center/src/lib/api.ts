import { awake, CSRF, SIGNED_OUT } from './auth'
import { BLOCKED_MESSAGE } from './operator'

// Common error model (docs/architecture/05): operators see error_message (Korean) and the trace id.
export type Problem = { error_code: string; error_message: string; recovery_action: string; trace_id: string }
export class ApiError extends Error {
  readonly problem: Problem
  constructor(problem: Problem) {
    super(problem.error_message)
    this.problem = problem
  }
}

export type Membership = { tenant_id: string; slug: string; name: string; role: Role; state?: 'ACTIVE' | 'DELETION_SCHEDULED' | 'SUSPENDED'; delete_after?: string | null }
export type Role = 'owner' | 'admin' | 'editor' | 'viewer'
export type Me = { sub: string; email: string | null; memberships: Membership[]; consent_required?: boolean; legal_updated?: boolean; legal_version?: string; platform_admin?: boolean }
export type Member = { user_sub: string; email: string | null; role: Role; created_at: string }
export type Invitation = { id: string; email: string; role: Role; created_at: string; expires_at: string }
export type AuditEvent = {
  seq: number; occurred_at: string; actor_sub: string | null; action: string
  target_type: string | null; target_id: string | null; detail: Record<string, unknown>
}
export type ConnState = 'NOT_CONFIGURED' | 'CONFIGURED' | 'CONNECTED' | 'DEGRADED' | 'AUTH_FAILED' | 'CONNECTION_FAILED'
  | 'TIMEOUT' | 'RATE_LIMITED' | 'PERMISSION_DENIED' | 'DISABLED'
export type TestResult = { result: ConnState; error_code: string | null; http_status: number | null; latency_ms: number; at: string; superseded?: boolean; ssh_fingerprint?: string }
export type Connection = {
  id: string; preset: string; name: string; auth_type: AuthType; config: Record<string, unknown>; state: ConnState
  last_test: TestResult | null; secret_hint: string | null; secret_version: number | null; secret_expires_at: string | null; created_at: string
}
export type AuthType = 'api_key' | 'bearer' | 'basic' | 'oauth2' | 'none'
export type Preset = {
  key: string; name: string; category: string; auth: AuthType[]; key_label: string; key_placeholder: string
  docs_url: string | null; custom: boolean; endpoint_only?: boolean; kind: 'http' | 'postgres' | 'mysql' | 's3' | 'redis' | 'clickhouse' | 'mongodb' | 'sqlserver' | 'oracle' | 'webhook' | 'webhook_out' | 'sample'; user_label?: string | null
  defaults?: { port?: number; sslmode?: string; endpoint?: string | null; region?: string; srv?: boolean } | null
  hints?: { host?: string; user?: string; endpoint?: string } | null; note?: string | null
  signup_url?: string | null; approval?: string | null; description?: string | null
  samples?: { title: string; path: string; records_path: string; page_param: string | null; notes: string | null }[]  // ready-made requests
  dataset: 'query' | 'path' | null  // how it becomes a dataset, decided by the server; null: only its list can be seen
}
export type AuditPage = { chain_intact: boolean | null; first_broken_seq: number | null; events: AuditEvent[]; next_before_seq?: number | null }

export async function api<T>(path: string, init: RequestInit & { tenant?: string; poll?: boolean } = {}): Promise<T> {
  const headers = new Headers(init.headers)
  headers.set('X-CSRF', CSRF['X-CSRF'])
  // Automatic refreshes say so: the API then does not count them as activity for the 30-minute idle sign-out.
  if (init.poll) headers.set('X-Poll', '1')
  if (init.tenant) headers.set('X-Tenant-Id', init.tenant)
  if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')  // file parts send octet-stream
  const r = await reach(`/api/v1${path}`, { ...init, headers })
  if (r.status === 204) return undefined as T
  const NOT_JSON = Symbol()
  const body = await r.json().catch(() => NOT_JSON)
  if (!r.ok || body === NOT_JSON) fail(r, body === NOT_JSON ? null : body) // a 200 HTML page (a proxy's) fails too
  return body as T
}

let traceSeen = ''
// The trace id of the last failed call, for the console help dialog (M6). Not a secret: it is shown on every error box.
export const lastTrace = () => traceSeen

function fail(r: Response, body: { error_code?: string; trace_id?: string } | null): never {
  traceSeen = body?.trace_id || r.headers.get('x-trace-id') || traceSeen
  if (body?.error_code === 'AUTH.UNAUTHENTICATED') window.dispatchEvent(new Event(SIGNED_OUT))
  if (body?.error_code === 'AUTH.ACCOUNT_BLOCKED') (body as Problem).error_message = BLOCKED_MESSAGE
  throw body?.error_code ? new ApiError(body as Problem) : unreachable(r.headers.get('x-trace-id') ?? '')
}

const unreachable = (trace_id = '') => new ApiError({
  error_code: 'NET.UNREACHABLE', recovery_action: 'RETRY_BACKOFF', trace_id,
  error_message: navigator.onLine ? '서버에 연결하지 못했어요. 서버가 쉬고 있었다면 깨어나는 데 1분쯤 걸려요. 잠시 후 다시 시도해 주세요.'
    : '인터넷 연결이 끊겼어요. 연결을 확인하고 다시 시도해 주세요.',
})
// fetch and the stream reader reject with a bare TypeError when the network drops; stopping on purpose stays as it is
function lost(e: unknown): never { throw e instanceof TypeError ? unreachable() : e }
const reach = (url: string, init: RequestInit) => awake(url, init).catch(lost)

// Server-sent events over a POST (EventSource can only GET): on() gets each event; resolves with the `done` body.
export async function stream<T>(path: string, tenant: string, body: unknown, on: (event: string, data: { text?: string }) => void, signal?: AbortSignal): Promise<T> {
  const r = await reach(`/api/v1${path}`, { method: 'POST', body: JSON.stringify(body), signal,
    headers: { ...CSRF, 'X-Tenant-Id': tenant, 'Content-Type': 'application/json' } })
  if (!r.ok || !r.body) fail(r, await r.json().catch(() => null))
  const reader = r.body.pipeThrough(new TextDecoderStream()).getReader()
  let buf = ''
  for (;;) {
    const { value, done } = await reader.read().catch(lost)
    if (done) break
    buf += value
    for (let i = buf.indexOf('\n\n'); i >= 0; i = buf.indexOf('\n\n')) {
      const chunk = buf.slice(0, i)
      buf = buf.slice(i + 2)
      const event = /^event: (.*)$/m.exec(chunk)?.[1]
      const data = JSON.parse(/^data: (.*)$/m.exec(chunk)?.[1] ?? 'null')
      if (event === 'done') return data as T
      if (event === 'error') fail(r, data)
      if (event) on(event, data)
    }
  }
  fail(r, null)  // the stream ended without done: treat as a dropped connection
}

// Data assistant flow (docs/architecture/12): need (brief) → research → dataset → result and suggestions.
export type Workspace = { id: string; slug: string; name: string; state: string; role: Role }
export type Coverage = { matched: string[]; missing: string[]; score: number | null }
export type FieldSpec = { name: string; type?: string; null_rate?: number; distinct?: number; pii?: string | null; format?: string | null }
export type Operation = {
  path: string; summary: string; params: { name: string; in: string; required: boolean }[]; records_path: string | null
  fields: FieldSpec[]; pagination: string[]; ready: boolean; coverage?: Coverage
}
export type Research = {
  title: string; version: string; description: string; base_url: string | null; source_url: string
  auth: { schemes: { auth_type: string; supported: boolean; note?: string }[] }; operations: Operation[]; operation_count: number; best_for_brief?: string | null
  connection_draft: { preset: string; name: string; auth_type: AuthType; config: Record<string, unknown> } | null
}
export type Suggestion = { level: 'info' | 'warn'; code: string; message: string; field: string | null }
export type DatasetRun = {
  id: string; state: string; attempt: number; max_attempts: number; created_at: string; updated_at: string
  rows: number | null; unchanged: boolean; truncated: boolean; error_code: string | null; error_message: string | null; cancellable: boolean
}
export type DatasetSummary = {
  id: string; name: string; connection_id: string | null; brief_id: string | null; source: { path?: string; records_path?: string; sql?: string; pipeline_id?: string; upload?: { filename: string } }
  created_at: string; version_id: string | null; row_count: number | null; version_at: string | null
  job_state: string | null; job_error: string | null; job_error_message: string | null; warnings: number
  sync_every_hours: 1 | 6 | 24 | null; next_sync_at: string | null
}
export type Dataset = DatasetSummary & {
  latest: { id: string; row_count: number; fields: FieldSpec[]; profile: Record<string, unknown>; suggestions: Suggestion[]; created_at: string; truncated: boolean | null } | null
  versions: { id: string; row_count: number; created_at: string }[]
}
export type Proposal = { id: string; type: 'brief' | 'dataset' | 'sql' | 'connection' | 'sources' | 'choices' | 'pipeline'; input: Record<string, unknown> }
export type SqlResult = { ok: boolean; status?: string; rowcount?: number; columns?: string[]; rows?: Record<string, unknown>[]; error_code: string | null }
export type ChatTurn = { role: 'user' | 'assistant'; text: string }
export type ChatReply = { reply: string; proposals: Proposal[]; tools_used: string[]; model: string; conversation_id: string }
export type Conversation = { id: string; title: string; updated_at: string }
export type ApiToken = { id: string; name: string; role: 'editor' | 'viewer'; scopes: string[] | null; prefix: string; created_at: string; expires_at: string; last_used_at: string | null; revoked_at: string | null }
// results: proposal or source id -> the dataset or pipeline made from it (null: deleted since). expired: its cards are a day old and gone
export type ConversationDetail = Conversation & { messages: (ChatTurn & { proposals: Proposal[] | null; expired?: boolean })[]; results?: Record<string, string | null> }
export type AiModels = {
  default: string; free: { model: string; left: number; quota: number }; credits: number
  providers: { id: string; name: string; configured: boolean; source: 'workspace' | 'operator' | null; byok: boolean; key_env: string; models: string[]; failed: boolean; prices: Record<string, number | null> }[]
}
export type AiKey = { provider: string; name: string; set: boolean; hint: string | null; updated_at: string | null }

export async function download(path: string, tenant: string | null, filename: string) {
  const r = await reach(`/api/v1${path}`, { headers: tenant ? { 'X-Tenant-Id': tenant } : {} })
  if (!r.ok) {
    fail(r, await r.json().catch(() => null)) // same handling as api(): a lost session signs the console out
  }
  const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(await r.blob()), download: filename })
  a.click()
  URL.revokeObjectURL(a.href)
}
// Data browser (docs/architecture/12 §browse). Names come from the source: show as text only.
export type ForeignKey = { cols: string[]; ref: string; ref_cols: string[]; on_delete: string }
export type Purpose = { key: string; label: string; about: string; why: string; traits: string[] }
export type CatalogItem = {
  name: string; type: 'table' | 'view' | 'collection' | 'key' | 'folder' | 'object' | 'endpoint'; rows: number | null; size?: number | null
  note?: string; columns: { name: string; type: string }[]; pk?: string[]; fks?: ForeignKey[]; indexes?: string[][]
  refs_in?: { from: string; cols: string[]; ref_cols: string[]; on_delete: string }[]; purpose?: Purpose
}
export type Recommendation = {
  id: string; category: 'optimize' | 'advance' | 'tuning' | 'security'; severity: 'high' | 'medium' | 'low'; title: string; detail: string
  target: string; sql: string | null; rollback: string | null; applicable: boolean; risk: string; blocked?: 'OWNER_REQUIRED'
}
export type CatalogGroup = { name: string; count?: number; items: CatalogItem[] }
export type Catalog = { connection_id: string; kind: Preset['kind']; at: string | null; groups: CatalogGroup[]; truncated: boolean }

// Credits (ADR-0014). 1 credit = 1 KRW. mock = development top-up that never reached a payment company.
export type CreditPack = { amount: number; credits: number }
export type Topup = { order_id: string; amount: number; credits: number; state: 'DONE' | 'FAILED'; provider: string; mock: boolean; failure_code: string | null; receipt_url: string | null; created_at: string }
export type Billing = {
  credits: number; packs: CreditPack[]; prices: { model: string; credits: number }[]
  free: { month: string; used: number; quota: number }; tokens: { input: number; output: number }
  topups: Topup[]; ledger: { delta: number; reason: 'topup' | 'ai_message' | 'grant' | 'refund'; ref: string | null; created_at: string }[]
  checkout: { provider: 'toss' | 'mock' | null; client_key: string | null }
  billing_enabled?: boolean // paid top-ups on; missing means off (free beta)
}
export type TopupStart = {
  order_id: string; amount: number; credits: number; provider: 'toss' | 'mock'; mock: boolean; order_name: string
  client_key: string | null; customer_key: string; success_url: string; fail_url: string
}
export type Device = {
  os: string | null; os_version: string | null; device: string | null; mobile: boolean; current: boolean; last_access: number | null
  sessions: { id: string; browser: string | null; ip: string | null; started: number | null; last_access: number | null; expires: number | null; current: boolean; apps: string[] }[]
}

/** The curl line shown to people for reading a dataset with an API token (a placeholder, never a real token). */
export const curlExample = (tenant: string, url: string) =>
  `curl -H "Authorization: Bearer <API 토큰>" \\\n  -H "X-Tenant-Id: ${tenant}" \\\n  "${url}"`

/** The error's code when it came from the API (the common model), else null. */
export const errorCode = (error: unknown) => error instanceof ApiError ? error.problem.error_code : null
