import type { Page, Route } from '@playwright/test'
import { problem } from './admin-fixtures'

// MOCK answers for the ontology screens: shapes follow udcp/ontology.py. A small in-memory draft lets the whole flow be
// clicked through; it proves the screens only, never the API, the extraction or the checks.
const TID = '3f616fde-eba9-4c11-9d6e-000000000001'
const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const ago = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString()
type Json = Record<string, any>  // eslint-disable-line @typescript-eslint/no-explicit-any

const prop = (n: number, api_name: string, label: string, source_column: string | null, type = 'string', more: Json = {}) =>
  ({ id: id(n), api_name, label, description: '', source_column, type, unit: '', pii: false, derived: null, ...more })
const rule = (n: number, label: string, property: string, more: Json = {}) =>
  ({ id: id(n), label, severity: 'info', kind: 'required', property, min: null, max: null, values: null, op: null, other: null, ...more })

export const CUSTOMER = {
  id: id(1), api_name: 'customer', label: '고객', description: '물건을 산 사람이에요.', dataset_id: id(101), key: ['고객번호'], title_property: 'name',
  properties: [prop(11, 'id', '고객번호', '고객번호'), prop(12, 'name', '이름', '이름', 'string', { pii: true }), prop(13, 'grade', '등급', '등급', 'enum')],
  rules: [rule(14, '이름: 비어 있지 않음', 'name'), rule(15, '등급: 정해진 값 3가지 중 하나', 'grade', { kind: 'allowed', values: ['일반', '우수', '최우수'] })],
}
export const ORDER = {
  id: id(2), api_name: 'order', label: '주문', description: '', dataset_id: id(102), key: ['주문번호'], title_property: null,
  properties: [prop(21, 'id', '주문번호', '주문번호'), prop(22, 'customer_id', '고객번호', '고객번호'), prop(23, 'amount', '금액', 'amount', 'integer', { unit: '원' }), prop(24, 'ordered_at', '주문일', '주문일', 'date')], rules: [],
}
export const HISTORY = {
  id: id(3), api_name: 'visit_log_with_a_very_long_name', label: '홈페이지_방문기록_전체보관용_이름이_아주_긴_데이터셋', description: '', dataset_id: id(103), key: [], title_property: null,
  properties: Array.from({ length: 14 }, (_, i) => prop(30 + i, `column_${i}`, `방문 항목 ${i + 1}`, `visit_col_${i}`)), rules: [],
}
export const LINK = { id: id(4), api_name: 'order_customer', label: '주문한 고객', description: '', from_id: ORDER.id, to_id: CUSTOMER.id, on: [{ from_column: '고객번호', to_column: '고객번호' }], cardinality: 'N:1' }
const RULE = { object_type_id: ORDER.id, rule: rule(5, '금액은 0원보다 커요', 'amount', { kind: 'range', min: 1, severity: 'warn' }) }
const item = (n: number, kind: string, proposed: Json, evidence: Json) =>
  ({ id: id(n), kind, origin: evidence.by || kind === 'object' ? 'rule' : 'ai', state: 'PROPOSED', row_version: 1, proposed, final: null, evidence: { ai: false, ...evidence }, decided_by: null, updated_at: ago(1) })
const ITEMS = [
  item(201, 'object', CUSTOMER, { dataset: '고객 목록', rows: 1204, truncated: false, key_checked_rows: 1204, other_keys: [], ai: true }),
  item(202, 'object', ORDER, { dataset: '주문 내역', rows: 48210, truncated: null, key_checked_rows: 48210, other_keys: [] }),
  item(203, 'object', HISTORY, { dataset: '방문 기록', rows: 900, truncated: true, key_checked_rows: 0, other_keys: [], not_object: '접속 기록이라서 하나씩 세는 대상이 아니에요.' }),
  item(204, 'link', LINK, { by: 'name', rows: 48210, matched: 48209, inclusion: 1, verified: false }),
  item(205, 'rule', RULE, { rows: 48210, broken: 3, truncated: null, ai: true }),
]
export const SETS = [['고객 목록', 1204], ['주문 내역', 48210], ['방문 기록', 900], ['로그 전체', 250_000], ['빈 표', null]].map(([name, rows], i) => ({
  id: id(101 + i), name, connection_id: null, brief_id: null, source: { upload: { filename: 'a.csv' } }, created_at: ago(50), version_id: rows ? id(301 + i) : null, row_count: rows, version_at: rows ? ago(5) : null,
  job_state: rows ? 'COMPLETED' : null, job_error: null, job_error_message: null, warnings: 0, sync_every_hours: null, next_sync_at: null }))

const version = (definition: Json, version_no = 1) => ({ id: id(400 + version_no), version_no, state: 'PUBLISHED', object_types: definition.object_types.length, link_types: definition.link_types.length,
  created_by: 'google:1', created_at: ago(30), published_by: 'google:1', published_at: ago(3) })
const binding = (o: Json, row_count: number, more: Json = {}) => ({ object_type_id: o.id, dataset_id: o.dataset_id, dataset_version_id: id(300), row_count, data_at: ago(5), truncated: false, newer_data: false, error_code: null, error_message: null, checked_at: ago(4), status: 'ok', issues: [], quality: null, ...more })
export const DEFINITION = { object_types: [CUSTOMER, ORDER], link_types: [LINK] }
export const PUBLISHED = { limits: { dataset_rows: 50_000, dataset_cells: 400_000, extracts_per_day: 3, checks_per_day: 60, ai_calls: 4 }, version: version(DEFINITION), definition: DEFINITION, bindings: [binding(CUSTOMER, 1204), binding(ORDER, 48210, { truncated: true, newer_data: true, error_code: 'DATA.DUPLICATE', error_message: '같은 키를 가진 데이터가 중복됩니다.', status: 'refused',
  issues: [{ code: 'DATA.DUPLICATE', message: '주문번호: 같은 값을 쓰는 행이 12개 있어요', count: 12 }],
  quality: { checked_at: ago(4), issues: [{ code: 'RULE', message: '금액은 0원보다 커요: 3개가 맞지 않아요', count: 3, rule_id: id(5) }], links: [{ link_id: LINK.id, rows: 48210, matched: 48200, verified: true }] } })] }
const LIMITS = { dataset_rows: 50_000, dataset_cells: 400_000, extracts_per_day: 3, checks_per_day: 60, ai_calls: 4 }
const OLD = { object_types: [CUSTOMER], link_types: [] }  // the version before: no orders yet
const NOTHING = { limits: LIMITS, version: null, definition: null, bindings: [] }
export const run = (kind: string, state: string, more: Json = {}) => ({ id: id(500), kind: `ontology.${kind}`, state, created_at: ago(0.01), updated_at: ago(0), error_code: null, error_message: null, result: null, ...more })
export const draft = (more: Json = {}) => structuredClone({ id: id(600), version_no: 1, state: 'DRAFT', row_version: 1, definition: { object_types: [], link_types: [] }, validation: null, items: ITEMS, ...more }) as Json

const customer = (n: number) => ({ key: `C-${n}`, title: n === 1 ? '김하늘' : `고객 ${n}`, properties: { id: `C-${n}`, name: n === 1 ? '김하늘' : `고객 ${n}`, grade: n === 2 ? null : '우수' }, violations: n === 2 ? [{ rule_id: id(14), label: '등급: 비어 있지 않음', severity: 'warn' }] : [] })
const order = (n: number) => ({ key: `A~2${n}`, title: `A~2${n}`, properties: { id: `A/${n}`, customer_id: 'C-1', amount: 1_250_000 + n, ordered_at: '2026-12-01' }, violations: [] })
const stamp = (type: string, truncated: boolean | null) => ({ object_type: type, ontology_version: 1, dataset_version_id: id(300), truncated })

export type World = { role: string; onto: Json; draft: Json | null; runs: Json[]; sets: Json[] }
export type Call = { method: string; path: string; query: URLSearchParams; body: Json | null }

/** Serves the console with this world. `on` may answer a call itself. Returns the world (it changes) and the calls made. */
export async function mockOntology(page: Page, start: Partial<World> = {}, on?: (route: Route, c: Call) => Promise<void> | undefined) {
  const w: World = { role: 'owner', onto: NOTHING, draft: null, runs: [], sets: SETS, ...start }
  const calls: Call[] = []
  const touch = () => { const d = w.draft!; d.row_version++; d.state = 'DRAFT'; d.validation = null }
  const answer = (c: Call): unknown => {
    const p = c.path.replace('/ontology', ''), d = w.draft
    if (c.path === '/auth/session') return { authenticated: true, sub: 'google:1', name: '김하늘', email: 'member@example.com' }
    if (c.path === '/me') return { sub: 'google:1', email: 'member@example.com', memberships: [{ tenant_id: TID, slug: 'sky', name: '하늘상점', role: w.role, state: 'ACTIVE' }] }
    if (c.path === '/datasets') return w.sets
    if (c.path === '/ontology') return w.onto
    if (p === '/runs') return w.runs
    if (p === '/versions') return [version(DEFINITION, 2), { ...version(OLD, 1), state: 'RETIRED', published_at: ago(200) }]
    if (p === `/versions/${id(401)}`) return { ...version(OLD, 1), state: 'RETIRED', definition: OLD }
    if (/^\/bindings\/[^/]+\/check$/.test(p)) { for (const b of w.onto.bindings) if (p.includes(b.dataset_id)) b.status = 'checking'; return { job_id: id(500), already_queued: false } }
    if (p === '/draft' && c.method === 'GET') return w.draft
    if (p === '/draft' && c.method === 'POST') return (w.draft = draft({ items: [], definition: c.body?.from_version_id ? OLD : w.onto.definition }))
    if (p === '/draft' && c.method === 'PUT') { d!.definition = c.body!.definition; touch(); return { id: d!.id, state: d!.state, row_version: d!.row_version } }
    if (p === '/draft' && c.method === 'DELETE') { w.draft = null; return {} }
    if (p === '/extract') { w.runs = [run('extract', 'RUNNING')]; return { job_id: id(500), already_queued: false } }
    if (p === '/draft/validate') { w.runs = [run('validate', 'RUNNING'), ...w.runs]; return { job_id: id(500), already_queued: false } }
    if (p === '/draft/publish') { w.onto = { limits: LIMITS, version: version(d!.definition), definition: d!.definition, bindings: d!.definition.object_types.map((o: Json) => binding(o, 1204)) }; w.draft = null; return w.onto }
    const m = /^\/draft\/items\/([^/]+)(?:\/(\w+))?$/.exec(p)
    if (m && d) {
      const it = d.items.find((i: Json) => i.id === m[1]), v = c.body!.final ?? it.proposed, def = d.definition
      const drop = (x: Json) => { def.object_types = def.object_types.filter((o: Json) => o.id !== x.id); def.link_types = def.link_types.filter((l: Json) => ![l.id, l.from_id, l.to_id].includes(x.id)) }
      const reopened: string[] = []
      if (m[2] === 'accept' || !m[2]) {
        if (it.kind === 'rule') def.object_types.find((o: Json) => o.id === v.object_type_id).rules.push(v.rule)
        else { const list = it.kind === 'object' ? def.object_types : def.link_types, at = list.findIndex((x: Json) => x.id === v.id); if (at < 0) list.push(structuredClone(v)); else list[at] = structuredClone(v) }
        it.state = m[2] ? 'ACCEPTED' : 'EDITED'; it.final = c.body!.final ?? null
      } else {
        if (it.kind === 'object') for (const x of d.items) if (x !== it && ['ACCEPTED', 'EDITED'].includes(x.state) && [x.proposed.from_id, x.proposed.to_id, x.proposed.object_type_id].includes(it.proposed.id)) { x.state = 'PROPOSED'; reopened.push(x.id) }
        if (it.kind !== 'rule') drop(it.proposed)
        it.state = m[2] === 'reject' ? 'REJECTED' : 'PROPOSED'; it.final = null
      }
      it.row_version++; touch()
      return { item: it, draft: { id: d.id, state: d.state, row_version: d.row_version }, reopened }
    }
    const [, , type, key, , link] = p.split('/')
    if (link) {
      const many = type === 'customer', at = Number(c.query.get('cursor') ?? 0)
      return { ...stamp(many ? 'order' : 'customer', null), items: many ? [1, 2, 3, 4, 5].map((n) => order(at + n)) : [customer(1)], total: many ? 12 : 1, next_cursor: many && at < 5 ? '5' : null, link, direction: c.query.get('direction'), verified: false }
    }
    if (key) return type === 'customer' ? { ...customer(Number(key.slice(2))), ...stamp(type, false), links: [{ link: 'order_customer', label: '주문한 고객', direction: 'from', object_type: 'order', many: true }] }
      : { ...order(1), ...stamp(type, true), links: [{ link: 'order_customer', label: '주문한 고객', direction: 'to', object_type: 'customer', many: false }] }
    if (type) {
      const q = c.query.get('where')?.split(':')[2], at = Number(c.query.get('cursor') ?? 0)
      const items = q === '없음' ? [] : q ? [customer(1)] : Array.from({ length: 20 }, (_, i) => (type === 'customer' ? customer : order)(at + i + 1))
      return { ...stamp(type, type === 'order'), items, total: q ? items.length : 1204, next_cursor: q || at >= 20 ? null : String(at + 20) }
    }
    return undefined
  }
  await page.route((u) => u.pathname.startsWith('/api/'), async (route) => {
    const url = new URL(route.request().url())
    const c: Call = { method: route.request().method(), path: decodeURIComponent(url.pathname.replace('/api/v1', '')), query: url.searchParams, body: route.request().postDataJSON() }
    calls.push(c)
    const own = on?.(route, c)
    if (own) return own
    const body = answer(c)
    return body === undefined ? problem(route, 404, 'VAL.NOT_FOUND', '찾을 수 없어요.') : route.fulfill({ json: body as object })
  })
  return { w, calls }
}
