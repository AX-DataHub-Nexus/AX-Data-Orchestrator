import { type Edge, type Node } from '@xyflow/react'
import { ApiError } from '../../lib/api'
import { type IconName } from '../../lib/icons'

// Data pipelines (udcp/pipelines.py): sources -> transforms -> one output, previewed here or downloaded as CSV.
export type StepType = 'source.dataset' | 'source.table' | 'source.sql' | 'filter' | 'select' | 'rename' | 'sort' | 'limit'
  | 'aggregate' | 'join' | 'union' | 'ai' | 'tidy' | 'output'

export type Cfg = Record<string, unknown>

type NodeState = { state: 'ok' | 'error' | 'skipped'; rows?: number; truncated?: boolean; code?: string; message?: string; plan?: AiPlan }

export type AiPlan = { steps: { type: StepType; config: Cfg; why: string }[]; summary: string; model: string; for: [string, string | null] }

export type StepData = { type: StepType; config: Cfg; status?: NodeState }

export type Step = Node<StepData, 'step'>

type GraphJson = { nodes: { id: string; type: StepType; config: Cfg; position?: { x: number; y: number } | null }[]; edges: { source: string; target: string; targetHandle?: string | null }[] }

export type Pipeline = { id: string; name: string; graph: GraphJson; updated_at: string; row_version: number }

export type RunResult = { nodes: Record<string, NodeState>; target: string; result: { columns: string[]; rows: Record<string, unknown>[]; total: number; truncated: boolean } | null }

export const KINDS: Record<StepType, { label: string; icon: IconName; inputs: number; about: string }> = {
  'source.dataset': { label: '데이터셋', icon: 'table', inputs: 0, about: '저장된 데이터셋의 최신 버전' },
  'source.table': { label: 'DB 표', icon: 'db', inputs: 0, about: '연결된 DB의 표 하나' },
  'source.sql': { label: 'SQL 쿼리', icon: 'code', inputs: 0, about: '읽기 전용 쿼리 한 문장' },
  filter: { label: '조건 거르기', icon: 'menu', inputs: 1, about: '조건에 맞는 행만 남겨요' },
  select: { label: '열 고르기', icon: 'grid', inputs: 1, about: '필요한 열만 남겨요' },
  rename: { label: '열 이름 바꾸기', icon: 'log', inputs: 1, about: '결과에 쓸 이름으로 바꿔요' },
  join: { label: '합치기', icon: 'chain', inputs: 2, about: '두 흐름을 키로 이어 붙여요 (조인)' },
  union: { label: '이어 쌓기', icon: 'layers', inputs: 2, about: '같은 모양의 행을 위아래로 쌓아요' },
  aggregate: { label: '묶어서 집계', icon: 'table', inputs: 1, about: '그룹별 개수·합계·평균' },
  sort: { label: '정렬', icon: 'arrow', inputs: 1, about: '한 열 기준으로 정렬해요' },
  limit: { label: '개수 제한', icon: 'box', inputs: 1, about: '앞에서 N행만 남겨요' },
  tidy: { label: '자동 정리', icon: 'check', inputs: 1, about: '값을 보고 숫자·날짜를 맞추고, 연·월 열을 만들고, 빈 열·중복을 지우고 열 순서와 정렬까지 정리해요' },
  ai: { label: 'AI Agent', icon: 'spark', inputs: 1, about: '원하는 결과를 말로 적으면 AI가 알맞게 가공해요' },
  output: { label: '최종 결과', icon: 'check', inputs: 1, about: '미리보기와 CSV로 나갈 결과' },
}

export const OPS = [['eq', '같음'], ['ne', '다름'], ['gt', '보다 큼'], ['gte', '이상'], ['lt', '보다 작음'], ['lte', '이하'],
  ['contains', '포함'], ['empty', '비어 있음'], ['not_empty', '값 있음']] as const

export const list = (v: unknown) => (Array.isArray(v) ? v.map(String) : [])

// AI output is untrusted (AGENTS.md rule 6): checked against the node schema (udcp/pipelines.py) before it is applied.
const has = (v: unknown) => typeof v === 'string' ? v.trim() !== '' : v != null
const MAX_IN: Record<StepType, number> = { 'source.dataset': 0, 'source.table': 0, 'source.sql': 0, join: 2, union: 20, filter: 1, select: 1, rename: 1, sort: 1, limit: 1, aggregate: 1, ai: 1, tidy: 1, output: 1 }
const AGG_OPS = ['count', 'sum', 'avg', 'min', 'max']

function stepError(type: unknown, config: unknown): string | null {
  if (typeof type !== 'string' || !(type in KINDS)) return `알 수 없는 블록 종류(${String(type).slice(0, 40)})가 있어요.`
  const t = type as StepType, k = KINDS[t].label
  if (config == null || typeof config !== 'object' || Array.isArray(config)) return `'${k}' 블록의 설정 형식이 맞지 않아요.`
  const c = config as Cfg
  const need = (ok: boolean, what: string) => (ok ? null : `'${k}' 블록에 ${what}이 없어요.`)
  switch (t) {
    case 'source.dataset': return need(has(c.dataset_id), '데이터셋')
    case 'source.table': return need(has(c.connection_id), '연결')
    case 'source.sql': return need(has(c.connection_id) && has(c.sql), '연결이나 쿼리')
    case 'filter': return need(has(c.column) && OPS.some((o) => o[0] === (c.op ?? 'eq')), '열이나 올바른 조건')
    case 'select': return need(list(c.columns).length > 0, '남길 열')
    case 'sort': return need(has(c.column), '기준 열')
    case 'join': return need(has(c.left_key) && has(c.right_key), '키 열')
    case 'rename': return need(c.mapping == null || (typeof c.mapping === 'object' && !Array.isArray(c.mapping)), '올바른 이름 표')
    case 'limit': return need(c.n == null || Number(c.n) >= 1, '올바른 행 수')
    case 'aggregate': {
      const ms = c.metrics ?? [{ op: 'count' }]
      return need(Array.isArray(ms) && ms.every((m) => m && AGG_OPS.includes(String(m.op ?? 'count')) && (String(m.op ?? 'count') === 'count' || has(m.column))), '올바른 집계')
    }
    case 'ai': return need(has(c.instruction), '요청 문장')
    default: return null
  }
}

/** A Korean reason the AI step's plan can't be applied, or null when it fits. */
export function planError(plan: unknown): string | null {
  const p = plan as AiPlan | null
  if (!p || !Array.isArray(p.steps)) return 'AI가 만든 가공 계획의 형식이 맞지 않아 적용하지 않았어요.'
  for (const st of p.steps) {
    const e = st && (['source.dataset', 'source.table', 'source.sql', 'join', 'union', 'ai', 'output'].includes(st.type)
      ? `AI 계획에는 쓸 수 없는 블록(${KINDS[st.type].label})이 있어요.` : stepError(st.type, st.config))
    if (!st || e) return `AI가 만든 가공 계획을 적용하지 않았어요. ${e ?? '빈 단계가 있어요.'}`
  }
  return null
}

/** A Korean reason an AI-proposed graph can't be applied, or null when it fits the node schema. */
export function graphError(graph: unknown): string | null {
  const g = graph as GraphJson | null
  const bad = (why: string) => `AI가 제안한 파이프라인을 만들지 않았어요. ${why}`
  if (!g || !Array.isArray(g.nodes) || !Array.isArray(g.edges) || g.nodes.length > 50 || g.edges.length > 100) return bad('구성 형식이 맞지 않아요.')
  const byId = new Map<string, StepType>()
  for (const n of g.nodes) {
    if (!n || typeof n.id !== 'string' || !/^[A-Za-z0-9_-]{1,40}$/.test(n.id) || byId.has(n.id)) return bad('블록 이름이 비었거나 겹쳐요.')
    const e = stepError(n.type, n.config ?? {})
    if (e) return bad(e)
    byId.set(n.id, n.type)
  }
  if ([...byId.values()].filter((t) => t === 'output').length !== 1) return bad("'최종 결과' 블록이 하나여야 해요.")
  const ins = new Map<string, number>()
  for (const e of g.edges) {
    const s = e && byId.get(e.source), t = e && byId.get(e.target)
    if (!s || !t) return bad('없는 블록으로 이어진 선이 있어요.')
    if (s === 'output') return bad("'최종 결과' 블록 뒤로는 이을 수 없어요.")
    if (t === 'join' && e.targetHandle !== 'left' && e.targetHandle !== 'right') return bad("'합치기' 블록의 입력 위치가 맞지 않아요.")
    ins.set(e.target, (ins.get(e.target) ?? 0) + 1)
    if (ins.get(e.target)! > MAX_IN[t]) return bad(`'${KINDS[t].label}' 블록에 들어오는 선이 너무 많아요.`)
  }
  return null
}

export const invalid = (message: string) => new ApiError({ error_code: 'VAL.INVALID_INPUT', error_message: message, recovery_action: '', trace_id: '' })

export const toGraph = (nodes: Step[], edges: Edge[]): GraphJson => ({
  nodes: nodes.map((n) => ({ id: n.id, type: n.data.type, config: n.data.config, position: n.position })),
  edges: edges.map((e) => ({ source: e.source, target: e.target, targetHandle: e.targetHandle ?? null })),
})

export const fromGraph = (g: GraphJson): [Step[], Edge[]] => [
  g.nodes.map((n, i) => ({ id: n.id, type: 'step', position: n.position ?? { x: 40 + i * 240, y: 80 }, data: { type: n.type, config: n.config } })),
  g.edges.map((e) => ({ id: `${e.source}-${e.target}-${e.targetHandle ?? ''}`, source: e.source, target: e.target, targetHandle: e.targetHandle ?? undefined })),
]

// Recipe link: the graph in the URL hash (never sent to a server). Opened as an unsaved copy; running or saving goes
// through the normal endpoints, so the opener's own role and data decide what works.
export const RECIPE = '#recipe='
export const RECIPE_MAX = 20_000  // characters; a link past it is neither made nor opened

/** What people typed into the blocks and a link would carry: SQL, filter values, AI instructions (and the saved AI plan made from one). */
export const typedIn = (g: GraphJson): { label: string; text: string }[] => g.nodes.flatMap(({ type, config: c }) => {
  const v = type === 'source.sql' ? c.sql : type === 'filter' ? c.value : type === 'ai' ? c.instruction : null
  return has(v) ? [{ label: type === 'filter' ? '조건 값' : KINDS[type].label, text: String(v) }] : []
})

export const withoutTyped = (g: GraphJson): GraphJson => ({ ...g, nodes: g.nodes.map((n) => {
  if (n.type === 'source.sql') return { ...n, config: { ...n.config, sql: '' } }
  if (n.type === 'filter') return { ...n, config: { ...n.config, value: '' } }
  if (n.type === 'ai') return { ...n, config: { ...n.config, instruction: '', plan: undefined } }
  return n
}) })

export const toB64 = (s: string) => { let b = ''; for (const c of new TextEncoder().encode(s)) b += String.fromCharCode(c); return btoa(b).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '') }

const fromB64 = (s: string) => new TextDecoder().decode(Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0)))

export const readRecipe = (hash: string): { name: string; graph: GraphJson } | null => {
  if (!hash.startsWith(RECIPE) || hash.length > RECIPE_MAX) return null
  try {
    const r = JSON.parse(fromB64(hash.slice(RECIPE.length)))
    const { nodes, edges } = r.graph
    const fits = typeof r.name === 'string' && Array.isArray(nodes) && Array.isArray(edges) && nodes.length <= 50 && edges.length <= 100
      && nodes.every((n) => typeof n.id === 'string' && Object.hasOwn(KINDS, n.type) && n.config && typeof n.config === 'object' && !Array.isArray(n.config)
        && (n.position == null || (Number.isFinite(n.position.x) && Number.isFinite(n.position.y))))
      && edges.every((e) => typeof e.source === 'string' && typeof e.target === 'string')
    return fits ? { name: r.name.slice(0, 80), graph: { nodes, edges } } : null
  } catch { return null }
}
