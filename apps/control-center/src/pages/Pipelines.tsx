import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  addEdge, Background, Controls, Handle, Position, ReactFlow, useEdgesState, useNodesState,
  type Connection as Wire, type Edge, type Node, type NodeProps,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { api, download, type AiModels, type Catalog, type Connection, type Dataset, type DatasetSummary, type FieldSpec, type Preset, type Role } from '../lib/api'
import { Icon, type IconName } from '../lib/icons'
import { navigate } from '../lib/nav'
import { Select } from '../lib/select'
import { btn, Chip, Empty, ErrorBox, PageTitle } from '../lib/ui'

// Data pipelines (udcp/pipelines.py): sources -> transforms -> one output, previewed here or downloaded as CSV.
type StepType = 'source.dataset' | 'source.table' | 'source.sql' | 'filter' | 'select' | 'rename' | 'sort' | 'limit'
  | 'aggregate' | 'join' | 'union' | 'ai' | 'tidy' | 'output'
type Cfg = Record<string, unknown>
type NodeState = { state: 'ok' | 'error' | 'skipped'; rows?: number; truncated?: boolean; code?: string; message?: string; plan?: AiPlan }
type AiPlan = { steps: { type: StepType; config: Cfg; why: string }[]; summary: string; model: string; for: [string, string | null] }
type StepData = { type: StepType; config: Cfg; status?: NodeState }
type Step = Node<StepData, 'step'>
type GraphJson = { nodes: { id: string; type: StepType; config: Cfg; position?: { x: number; y: number } | null }[]; edges: { source: string; target: string; targetHandle?: string | null }[] }
type Pipeline = { id: string; name: string; graph: GraphJson; updated_at: string }
type RunResult = { nodes: Record<string, NodeState>; target: string; result: { columns: string[]; rows: Record<string, unknown>[]; total: number } | null }

const KINDS: Record<StepType, { label: string; icon: IconName; inputs: number; about: string }> = {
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
const MANUAL: StepType[] = ['tidy', 'filter', 'select', 'rename', 'join', 'union', 'aggregate', 'sort', 'limit']
const EXAMPLES = ['지역별 매출 합계를 큰 순으로', '최근 30일 주문만 남겨 줘', '이메일·전화번호 열은 빼 줘', '상위 10개만 보여 줘']
const NUM = new Set(['integer', 'number', 'numeric', 'bigint', 'int', 'int4', 'int8', 'float8', 'double precision', 'real', 'decimal', 'smallint'])
// English column-name words -> plain Korean, so suggestions read like a request, not a schema. Unknown words: no label.
const WORD: Record<string, string> = {
  primary: '', value: '금액', val: '값', amount: '금액', amt: '금액', price: '가격', cost: '비용', sales: '매출', revenue: '매출',
  net: '순', gross: '총', wgt: '중량', weight: '중량', qty: '수량', quantity: '수량', volume: '물량', count: '건수', cnt: '건수',
  total: '합계', avg: '평균', fob: '본선인도', cif: '운임포함', date: '날짜', dt: '날짜', day: '일', month: '월', year: '연도', yr: '연도',
  period: '기간', ref: '기준', reporter: '신고국', partner: '상대국', partner2: '경유국', country: '국가', region: '지역', city: '도시',
  area: '지역', item: '품목', cmd: '품목', commodity: '품목', product: '상품', category: '분류', kind: '품종', type: '유형', desc: '이름',
  name: '이름', nm: '이름', flow: '거래 구분', market: '시장', unit: '단위', rank: '순위', rate: '비율', ratio: '비율', pct: '비율',
  temp: '기온', order: '주문', customer: '고객', user: '사용자', status: '상태', grade: '등급', origin: '원산지', trade: '거래', import: '수입',
  export: '수출', indicator: '지표', population: '인구', gdp: 'GDP', mot: '운송수단', customs: '세관', alt: '보조', last: '최근', first: '처음',
}
const SKIP = /(^|_)(id|code|cd|seq|no|key|uuid|is|has|flag|estimated|aggr(level)?|level|typecode|classification)$|^(is|has)[A-Z_]|Code$|Id$/i
const hasHangul = (x: string) => /[가-힣]/.test(x)
function label(name: string): string | null {
  if (hasHangul(name)) return name
  const words = name.replace(/([a-z0-9])([A-Z])/g, '$1 $2').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean)
  if (!words.length || words.some((w) => !(w in WORD))) return null
  const ko = words.map((w) => WORD[w]).filter(Boolean)
  return ko.length ? [...new Set(ko)].join(' ').replace('순 중량', '순중량').replace('총 중량', '총중량') : null
}
const METRIC = [/value|amount|amt|sales|revenue|금액|매출/i, /price|cost|가격|비용/i, /wgt|weight|qty|quantity|volume|수량|물량|중량/i]
const metricRank = (n: string) => { const i = METRIC.findIndex((r) => r.test(n)); return i < 0 ? 9 : i }
// 이/가: by whether the last Hangul syllable has a final consonant
const ga = (w: string) => { const c = w.charCodeAt(w.length - 1) - 0xac00; return w + (c >= 0 && c < 11172 && c % 28 ? '이' : '가') }

// Requests that fit the chosen data, from its column profile (types, distinct counts, personal-data flags), worded for
// people rather than schemas. Local and free: nothing is sent anywhere to make them.
function suggest(fields: FieldSpec[]): string[] {
  const usable = fields.filter((f) => String(f.type) !== 'boolean' && !SKIP.test(f.name)).map((f) => ({ ...f, ko: label(f.name) }))
    .filter((f): f is FieldSpec & { ko: string } => !!f.ko)
  const isNum = (f: FieldSpec) => NUM.has(String(f.type).toLowerCase())
  const yearish = (f: FieldSpec) => /year|yr|연도|년도/i.test(f.name)
  const timeish = (f: FieldSpec) => yearish(f) || /period|month|기간|월$/i.test(f.name)
  const num = usable.filter((f) => isNum(f) && !timeish(f)).sort((a, b) => metricRank(a.name) - metricRank(b.name))
  const date = usable.find((f) => f.format === 'date' || /timestamp|date/i.test(String(f.type)))
  const year = usable.find(yearish)
  const cats = usable.filter((f) => !isNum(f) && f !== date && !timeish(f) && !f.pii && (f.distinct == null || (f.distinct > 1 && f.distinct <= 60)))
  const c0 = cats.find((f) => /desc|name|nm|이름|명$/i.test(f.name)) ?? cats[0]
  const cat = c0 && { ...c0, ko: c0.ko.replace(/ 이름$/, '') }  // "신고국 이름별" reads as "신고국별"
  const pii = fields.filter((f) => f.pii)
  const out: string[] = []
  if (cat && num[0]) out.push(`${cat.ko}별 ${num[0].ko} 합계를 큰 순으로 보여 줘`)
  if (date && num[0]) out.push(`월별 ${num[0].ko} 추이를 보여 줘`)
  else if (year && num[0]) out.push(`연도별 ${num[0].ko} 추이를 보여 줘`)
  if (date) out.push('최근 30일 데이터만 남겨 줘')
  if (cat && num[1]) out.push(`${cat.ko}별 ${num[1].ko} 평균을 보여 줘`)
  if (pii.length) out.push('개인정보(이메일·전화번호 등) 열은 빼 줘')
  if (num[0]) out.push(`${ga(num[0].ko)} 큰 상위 10개만 보여 줘`)
  if (fields.some((f) => (f.null_rate ?? 0) > 0.2)) out.push('빈 값이 많은 행은 빼 줘')
  return out.slice(0, 5)
}

const OPS = [['eq', '같음'], ['ne', '다름'], ['gt', '보다 큼'], ['gte', '이상'], ['lt', '보다 작음'], ['lte', '이하'],
  ['contains', '포함'], ['empty', '비어 있음'], ['not_empty', '값 있음']] as const
const AGG = [['count', '개수'], ['sum', '합계'], ['avg', '평균'], ['min', '최솟값'], ['max', '최댓값']] as const
const field = 'h-10 rounded-[12px] border border-grey-200 bg-white px-3 text-[14px] text-ink focus:border-primary focus:outline-none focus:ring-4 focus:ring-primary/15'
const small = `${field} w-full`
const labelCls = 'grid gap-1 text-[13px] font-semibold text-body'
const list = (v: unknown) => (Array.isArray(v) ? v.map(String) : [])

function summary(d: StepData): string {
  const c = d.config
  switch (d.type) {
    case 'source.dataset': case 'source.sql': return String(c.label ?? '설정 필요')
    case 'source.table': return c.table ? `${c.label ?? ''} · ${c.schema ?? 'public'}.${c.table}` : `${c.label ?? ''} · 표를 고르세요`
    case 'filter': return c.column ? `${c.column} ${OPS.find((o) => o[0] === (c.op ?? 'eq'))?.[1] ?? ''} ${c.value ?? ''}` : '조건을 정하세요'
    case 'select': return list(c.columns).join(', ') || '열을 고르세요'
    case 'rename': return Object.entries((c.mapping as Cfg) ?? {}).map(([a, b]) => `${a}→${b}`).join(', ') || '바꿀 이름을 정하세요'
    case 'join': return c.left_key ? `${c.left_key} = ${c.right_key ?? '?'} (${c.how === 'left' ? '왼쪽 모두' : '양쪽 일치'})` : '키를 정하세요'
    case 'aggregate': return list(c.group_by).length ? `${list(c.group_by).join(', ')}별` : '전체 집계'
    case 'sort': return c.column ? `${c.column} ${c.desc ? '내림차순' : '오름차순'}` : '열을 정하세요'
    case 'limit': return `${c.n ?? 100}행`
    case 'ai': return String(c.instruction || '원하는 결과를 적어 주세요')
    default: return KINDS[d.type].about
  }
}

function StepNode({ data, selected }: NodeProps<Step>) {
  const k = KINDS[data.type]
  const s = data.status
  return (
    <div className={`w-[220px] rounded-xl border bg-white px-3 py-2.5 shadow-[0_1px_2px_rgba(0,0,0,0.06)] transition-shadow ${selected ? 'border-primary ring-2 ring-primary/20' : s?.state === 'error' ? 'border-err/40' : 'border-grey-200'}`}>
      {data.type === 'join'
        ? <><Handle type="target" id="left" position={Position.Left} style={{ top: '35%' }} /><Handle type="target" id="right" position={Position.Left} style={{ top: '72%' }} /></>
        : k.inputs > 0 && <Handle type="target" position={Position.Left} />}
      <div className="flex min-w-0 items-center gap-1.5 text-[13px] font-bold text-ink"><Icon name={k.icon} className="size-3.5 shrink-0 text-primary" /><span className="min-w-0 truncate">{k.label}</span></div>
      <div className="mt-0.5 truncate text-[12px] text-sub" title={summary(data)}>{summary(data)}</div>
      {data.type === 'join' && <div className="mt-1 text-[11px] text-sub">위 점: 왼쪽 · 아래 점: 오른쪽</div>}
      {s && <div className="mt-1.5 border-t border-grey-100 pt-1.5 text-[12px] font-semibold">
        {s.state === 'ok' ? <span className="tabular-nums text-ok">{s.rows?.toLocaleString('ko-KR')}행{s.truncated ? ' (잘림)' : ''}</span>
          : s.state === 'error' ? <span className="line-clamp-2 text-err" title={s.message}>{s.message}</span> : <span className="text-sub">앞 단계 오류로 건너뜀</span>}
      </div>}
      {data.type !== 'output' && <Handle type="source" position={Position.Right} />}
    </div>
  )
}
const nodeTypes = { step: StepNode }

const toGraph = (nodes: Step[], edges: Edge[]): GraphJson => ({
  nodes: nodes.map((n) => ({ id: n.id, type: n.data.type, config: n.data.config, position: n.position })),
  edges: edges.map((e) => ({ source: e.source, target: e.target, targetHandle: e.targetHandle ?? null })),
})
const fromGraph = (g: GraphJson): [Step[], Edge[]] => [
  g.nodes.map((n, i) => ({ id: n.id, type: 'step', position: n.position ?? { x: 40 + i * 240, y: 80 }, data: { type: n.type, config: n.config } })),
  g.edges.map((e) => ({ id: `${e.source}-${e.target}-${e.targetHandle ?? ''}`, source: e.source, target: e.target, targetHandle: e.targetHandle ?? undefined })),
]

// Recipe link: the graph in the URL hash (never sent to a server). Opened as an unsaved copy; running or saving goes
// through the normal endpoints, so the opener's own role and data decide what works.
const RECIPE = '#recipe='
const toB64 = (s: string) => { let b = ''; for (const c of new TextEncoder().encode(s)) b += String.fromCharCode(c); return btoa(b).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '') }
const fromB64 = (s: string) => new TextDecoder().decode(Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0)))
const readRecipe = (hash: string): { name: string; graph: GraphJson } | null => {
  if (!hash.startsWith(RECIPE)) return null
  try {
    const r = JSON.parse(fromB64(hash.slice(RECIPE.length)))
    return typeof r?.name === 'string' && Array.isArray(r?.graph?.nodes) && Array.isArray(r?.graph?.edges) ? { name: r.name.slice(0, 80), graph: r.graph } : null
  } catch { return null }
}

export function Pipelines({ tenant, role }: { tenant: string; role: Role }) {
  const canEdit = role !== 'viewer'
  const [items, setItems] = useState<Pipeline[] | null>(null)
  const [current, setCurrent] = useState<string | null>(null)
  const [name, setName] = useState('새 파이프라인')
  const [nodes, setNodes, onNodesChange] = useNodesState<Step>([])
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([])
  const [picked, setPicked] = useState<string | null>(null)
  const [conns, setConns] = useState<(Connection & { kind?: string })[]>([])
  const [datasets, setDatasets] = useState<DatasetSummary[]>([])
  const [result, setResult] = useState<RunResult | null>(null)
  const [columns, setColumns] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [saved, setSaved] = useState(true)
  const [models, setModels] = useState<AiModels | null>(null)
  const [recipe, setRecipe] = useState<'opened' | 'bad' | 'copied' | null>(null)
  const [apiDocs, setApiDocs] = useState<string | null>(null)  // the saved result's API reference, given with a copied recipe

  const load = useCallback(() => api<{ items: Pipeline[] }>('/pipelines', { tenant }).then((r) => setItems(r.items), setError), [tenant])
  const sources = useCallback(() => Promise.all([api<Connection[]>('/connections', { tenant }), api<DatasetSummary[]>('/datasets', { tenant }), api<Preset[]>('/connection-presets')])
    .then(([c, d, p]) => { setConns(c.map((x) => ({ ...x, kind: p.find((q) => q.key === x.preset)?.kind }))); setDatasets(d) }, setError), [tenant])
  useEffect(() => {
    void load(); void sources()
    api<AiModels>('/assistant/models', { tenant }).then(setModels, () => setModels(null))  // no AI configured: the AI step says so on run
    // a connection or dataset made in another tab shows up when the user comes back
    const back = () => { if (document.visibilityState === 'visible') { void load(); void sources() } }
    document.addEventListener('visibilitychange', back)
    return () => document.removeEventListener('visibilitychange', back)
  }, [tenant, load, sources])
  useEffect(() => {  // closing the tab with unsaved blocks asks first
    if (saved) return
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault() }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [saved])

  const open = (p: Pipeline | null, force = false) => {
    if (!force && !saved && nodes.length > 0 && !window.confirm('저장하지 않은 변경이 있어요. 버리고 열까요?')) return
    const [n, e] = p ? fromGraph(p.graph) : [[], []]
    setNodes(n); setEdges(e); setCurrent(p?.id ?? null); setName(p?.name ?? '새 파이프라인')
    setPicked(null); setResult(null); setSaved(true)
  }

  const dirty = useRef(false)
  dirty.current = !saved && nodes.length > 0
  useEffect(() => {  // a recipe link (on load, or pasted while here): open it as a new, unsaved pipeline
    const take = () => {
      const hash = window.location.hash
      if (!hash.startsWith(RECIPE)) return
      history.replaceState(null, '', window.location.pathname + window.location.search)
      const r = readRecipe(hash)
      if (!r) { setRecipe('bad'); return }
      if (dirty.current && !window.confirm('저장하지 않은 변경이 있어요. 버리고 레시피를 열까요?')) return
      const [n, e] = fromGraph(r.graph)
      setNodes(n); setEdges(e); setCurrent(null); setName(r.name || '새 파이프라인'); setPicked(null); setResult(null); setSaved(false); setRecipe('opened')
    }
    take()
    window.addEventListener('hashchange', take)
    return () => window.removeEventListener('hashchange', take)
  }, [setNodes, setEdges])
  const copyRecipe = async () => {
    const url = `${window.location.origin}/app/pipelines${RECIPE}${toB64(JSON.stringify({ name, graph: toGraph(nodes, edges) }))}`
    const out = current ? datasets.find((d) => d.source.pipeline_id === current) : undefined
    const docs = out ? `${window.location.origin}/app/api-docs?dataset=${out.id}` : null
    setApiDocs(docs)
    try { await navigator.clipboard.writeText(docs ? `레시피: ${url}\nAPI 문서: ${docs}` : url); setRecipe('copied') } catch (err) { setError(err) }
  }

  const newId = (type: StepType) => `${type.split('.').pop()}_${Math.random().toString(36).slice(2, 7)}`
  const spot = (i: number) => ({ x: 40 + (i % 4) * 240, y: 40 + Math.floor(i / 4) * 150 })  // wraps, so new blocks stay in view
  const add = (type: StepType, config: Cfg = {}) => {
    if (nodes.length === 0 && type.startsWith('source.')) {  // first data picked: lay out data -> AI -> result at once
      // data -> auto clean -> AI -> result: values and types are fixed before the AI plans on them
      const types: StepType[] = [type, 'tidy', 'ai', 'output']
      const ids = types.map(newId)
      setNodes(ids.map((id, i) => ({ id, type: 'step', position: spot(i), selected: i === 2, data: { type: types[i], config: i === 0 ? config : {} } })))
      setEdges(ids.slice(1).map((id, i) => ({ id: `${ids[i]}-${id}`, source: ids[i], target: id })))
      setPicked(ids[2]); setSaved(false)
      return
    }
    const id = newId(type)
    const node: Step = { id, type: 'step', position: spot(nodes.length), data: { type, config } }
    setNodes((ns) => [...ns.map((n) => ({ ...n, selected: false })), { ...node, selected: true }])
    const from = nodes.find((n) => n.id === picked)
    if (from && from.data.type !== 'output' && KINDS[type].inputs === 1) {
      setEdges((es) => addEdge({ source: from.id, target: id, sourceHandle: null, targetHandle: null }, es))  // chain from the selected step
    }
    setPicked(id); setSaved(false)
  }
  const setConfig = (id: string, patch: Cfg) => {
    setNodes((ns) => ns.map((n) => (n.id === id ? { ...n, data: { ...n.data, config: { ...n.data.config, ...patch }, status: undefined } } : n)))
    setSaved(false)
  }
  const onConnect = useCallback((w: Wire) => {
    const t = nodes.find((n) => n.id === w.target)?.data.type
    // one wire per input: a new one replaces the old, except union which stacks any number
    setEdges((es) => addEdge(w, t === 'union' ? es : es.filter((e) => !(e.target === w.target && (e.targetHandle ?? null) === (w.targetHandle ?? null)))))
    setSaved(false)
  }, [nodes, setEdges])

  const run = async (nodeId?: string) => {
    setBusy(true); setError(null)
    try {
      const r = await api<RunResult>('/pipelines/run', { tenant, method: 'POST', body: JSON.stringify({ graph: toGraph(nodes, edges), node_id: nodeId ?? null }) })
      setResult(r)
      if (r.result) { const got = r.result.columns; setColumns((c) => [...new Set([...c, ...got])]) }
      // an AI step's plan is kept with the pipeline, so reruns and CSV exports reuse it without asking the AI again
      setNodes((ns) => ns.map((n) => { const st = r.nodes[n.id]; return { ...n, data: { ...n.data, status: st, config: st?.plan ? { ...n.data.config, plan: st.plan } : n.data.config } } }))
      if (Object.values(r.nodes).some((x) => x.plan)) setSaved(false)
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  const save = async (): Promise<string | null> => {
    setBusy(true); setError(null)
    try {
      const body = JSON.stringify({ name: name.trim() || '새 파이프라인', graph: toGraph(nodes, edges) })
      const p = current ? await api<Pipeline>(`/pipelines/${current}`, { tenant, method: 'PUT', body })
        : await api<Pipeline>('/pipelines', { tenant, method: 'POST', body })
      setCurrent(p.id); setSaved(true); void load()
      return p.id
    } catch (err) { setError(err); return null } finally { setBusy(false) }
  }
  const exportAs = async (fmt: 'csv' | 'xlsx') => {
    const id = saved && current ? current : canEdit ? await save() : null
    if (!id) return
    try { await download(`/pipelines/${id}/export.${fmt}`, tenant, `${name.trim() || 'pipeline'}.${fmt}`) } catch (err) { setError(err) }
  }
  const [stored, setStored] = useState<string | null>(null)
  const saveAsDataset = async () => {  // the worker runs it and keeps the result: refresh, schedule, API like any dataset
    const id = saved && current ? current : await save()
    if (!id) return
    setBusy(true); setError(null)
    try {
      await api('/datasets', { tenant, method: 'POST', body: JSON.stringify({ pipeline_id: id, name: `${name.trim() || '파이프라인'} 결과`.slice(0, 100) }) })
      setStored(id)
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  const remove = async () => {
    if (!current || !window.confirm(`'${name}' 파이프라인을 지울까요? 원본 데이터는 그대로예요.`)) return
    try { await api(`/pipelines/${current}`, { tenant, method: 'DELETE' }); open(null, true); void load() } catch (err) { setError(err) }
  }

  const sel = nodes.find((n) => n.id === picked) ?? null
  const hasOutput = nodes.some((n) => n.data.type === 'output')
  // the nearest source block feeding a step (first input at each hop), for column-aware suggestions
  const upstream = (id: string): Step['data'] | null => {
    for (let at = id, hops = 0; hops < 20; hops++) {
      const from = edges.find((e) => e.target === at)?.source
      const n = nodes.find((x) => x.id === from)
      if (!n) return null
      if (String(n.data.type).startsWith('source.')) return n.data
      at = n.id
    }
    return null
  }
  // only data that is connected right now: a failed or unconfigured connection would only fail on run
  const live = new Set(conns.filter((c) => c.state === 'CONNECTED').map((c) => c.id))
  const pgConns = conns.filter((c) => c.kind === 'postgres' && live.has(c.id))
  const liveSets = datasets.filter((d) => d.version_id && (d.connection_id === null || live.has(d.connection_id)))  // a pipeline's stored result has no connection
  // an API connection becomes pipeline input once its data is fetched into a dataset; offer that step instead of hiding it
  const apiConns = conns.filter((c) => c.kind !== 'postgres' && !datasets.some((d) => d.connection_id === c.id && d.version_id))
  const rowBtn = 'flex min-h-9 w-full min-w-0 items-center gap-2 rounded-lg px-2 text-left text-[13px] text-body transition-colors hover:bg-grey-100 disabled:pointer-events-none disabled:opacity-40 pointer-coarse:min-h-11'
  const rows = result?.result
  // right-align and tabular-figure columns whose every value is a number
  const numCols = new Set((rows?.columns ?? []).filter((c) => rows!.rows.some((r) => r[c] != null) && rows!.rows.every((r) => r[c] == null || typeof r[c] === 'number')))
  const cell = (v: unknown) => (v == null ? '' : typeof v === 'number' ? v.toLocaleString('ko-KR') : typeof v === 'object' ? JSON.stringify(v) : String(v))

  return (
    <div className="grid min-w-0 gap-6">
      <PageTitle title="데이터 가공" sub="연결된 DB와 데이터셋을 블록으로 이어, 목적에 맞는 결과 데이터로 뽑아내요." />
      <ErrorBox error={error} />
      {models && models.credits === 0 && !models.providers.some((p) => p.source === 'workspace') && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-primary/15 bg-primary/5 px-4 py-3">
          <p className="min-w-0 flex-1 text-[14px] text-body">Nexus 에이전트 토큰이 이번 달 <b className="font-semibold tabular-nums text-ink">{models.free.left.toLocaleString('ko-KR')}</b>개 남았어요. 다 쓰면 크레딧으로 이어서 쓸 수 있어요.</p>
          <button className={btn('primary', 'sm')} onClick={() => navigate('/app/billing')}>크레딧 충전</button>
        </div>
      )}

      <div role="toolbar" aria-label="파이프라인" className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-[var(--radius-card)] border border-grey-200 bg-white p-2.5">
        <div className="flex min-w-0 flex-[1_1_360px] flex-wrap items-center gap-2">
          <Select size="sm" className="w-full min-w-0 sm:w-52" value={current ?? ''} placeholder={items?.length ? '저장된 파이프라인' : '저장된 파이프라인 없음'}
            options={(items ?? []).map((p) => ({ value: p.id, label: p.name }))}
            onChange={(v) => open(items?.find((p) => p.id === v) ?? null)} />
          <input aria-label="파이프라인 이름" className={`${field.replace('h-10', 'h-9')} min-w-0 flex-1 font-semibold sm:max-w-72`} value={name} maxLength={80} disabled={!canEdit}
            onChange={(e) => { setName(e.target.value); setSaved(false) }} />
          {!saved && canEdit && nodes.length > 0 && <span role="status"><Chip tone="warn">저장 안 됨</Chip></span>}
          <button className={btn('grey', 'sm')} onClick={() => open(null)}><Icon name="plus" />새로 만들기</button>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {current && canEdit && <button className={btn('danger', 'sm')} onClick={() => void remove()} title="파이프라인 삭제"><Icon name="trash" />삭제</button>}
          {canEdit && <button className={btn('grey', 'sm')} disabled={busy || (saved && !!current)} onClick={() => void save()}>{saved && current ? '저장됨' : '저장'}</button>}
          <button className={btn('weak', 'sm')} disabled={nodes.length === 0} onClick={() => void copyRecipe()}
            title="블록 구성만 링크에 담겨요. 데이터는 담기지 않아요."><Icon name="link" />레시피 링크</button>
          <button className={btn('weak', 'sm')} disabled={busy || !hasOutput} onClick={() => void exportAs('csv')}><Icon name="download" />CSV</button>
          <button className={btn('weak', 'sm')} disabled={busy || !hasOutput} onClick={() => void exportAs('xlsx')}><Icon name="download" />Excel</button>
          {canEdit && <button className={btn('weak', 'sm')} disabled={busy || !hasOutput || stored === current} onClick={() => void saveAsDataset()}><Icon name="table" />{stored === current && current ? '데이터셋에 저장함' : '데이터셋으로 저장'}</button>}
          <span aria-hidden="true" className="mx-1 hidden h-6 w-px bg-grey-200 sm:block" />
          <button className={`${btn('primary', 'sm')} min-w-20`} disabled={busy || !hasOutput} onClick={() => void run()}
            title={hasOutput ? undefined : "'최종 결과' 블록이 있어야 실행할 수 있어요"}>{busy ? '실행 중…' : '실행'}</button>
        </div>
      </div>

      {recipe && (
        <p role="status" className="rounded-[var(--radius-card)] border border-grey-200 bg-grey-50 px-4 py-3 text-[14px] leading-relaxed text-body">
          {recipe === 'opened' ? '링크로 받은 레시피를 열었어요. 아직 저장되지 않았어요. 블록과 SQL을 확인한 뒤 실행하거나 저장해 주세요. 이 워크스페이스에 없는 데이터를 쓰는 블록은 실행할 때 찾을 수 없다고 나와요.'
            : recipe === 'bad' ? '레시피 링크를 읽지 못했어요. 링크가 잘렸는지 확인해 주세요.'
            : '레시피 링크를 복사했어요. 블록 구성만 담기고 데이터는 담기지 않아요. 받는 사람은 자기 권한으로만 실행할 수 있어요.'}
          {recipe === 'copied' && (apiDocs
            ? <span className="mt-2 flex flex-wrap items-center gap-2">결과 데이터의 API 문서 주소도 함께 복사했어요.
                <button className={btn('weak', 'sm')} onClick={() => navigate(apiDocs.slice(window.location.origin.length))}>API 문서 열기</button></span>
            : <span className="mt-2 block">결과를 '데이터셋으로 저장'하면 API 문서(Swagger) 주소도 함께 드려요.</span>)}
        </p>
      )}

      {/* 3 columns only from xl: next to the 256px app sidebar, lg leaves too little room for the canvas */}
      <div className="grid min-w-0 gap-3 lg:grid-cols-[208px_minmax(0,1fr)] xl:grid-cols-[216px_minmax(0,1fr)_300px]">
        <aside aria-label="블록" className="grid min-w-0 content-start divide-y divide-grey-100 rounded-[var(--radius-card)] border border-grey-200 bg-white">
          <div className="grid min-w-0 gap-1 p-3">
            <StepHead n={1}>데이터 고르기</StepHead>
            {liveSets.length === 0 && pgConns.length === 0 && apiConns.length === 0 && <p className="px-2 text-[12px] leading-relaxed text-sub">지금 연결된 데이터가 없어요. '데이터 연결'에서 연결 확인을 먼저 해 주세요.</p>}
            {liveSets.map((d) => (
              <button key={d.id} disabled={!canEdit} className={rowBtn} title={d.name} onClick={() => add('source.dataset', { dataset_id: d.id, label: d.name })}>
                <Icon name="table" className="size-3.5 shrink-0 text-sub" /><span className="min-w-0 truncate">{d.name}</span></button>
            ))}
            {pgConns.map((c) => (
              <button key={c.id} disabled={!canEdit} className={rowBtn} title={c.name} onClick={() => add('source.table', { connection_id: c.id, label: c.name })}>
                <Icon name="db" className="size-3.5 shrink-0 text-sub" /><span className="min-w-0 truncate">{c.name}</span></button>
            ))}
            {apiConns.length > 0 && <p className="mt-2 px-2 text-[11px] font-semibold text-sub">가져오기가 필요한 연결</p>}
            {apiConns.map((c) => (
              <button key={c.id} className={rowBtn} title={`${c.name} · ${live.has(c.id) ? '데이터를 데이터셋으로 먼저 가져와요' : '연결 확인이 끝나야 쓸 수 있어요'}`}
                onClick={() => navigate(live.has(c.id) ? `/app/data?connection=${c.id}` : '/app/sources')}>
                <Icon name="link" className="size-3.5 shrink-0 text-sub" /><span className="min-w-0 flex-1 truncate">{c.name}</span>
                <span className="shrink-0 text-[11px] font-semibold text-primary-text">{live.has(c.id) ? '가져오기' : '연결 확인'}</span></button>
            ))}
          </div>
          <div className="grid min-w-0 gap-1 p-3">
            <StepHead n={2}>가공하기</StepHead>
            <button disabled={!canEdit} className={`${btn('weak', 'sm')} w-full`} onClick={() => add('ai')}><Icon name="spark" />AI Agent</button>
            <details className="group">
              <summary className="flex min-h-9 cursor-pointer list-none items-center justify-between rounded-lg px-2 text-[12px] font-semibold text-sub hover:bg-grey-100 pointer-coarse:min-h-11">다른 옵션 <span className="group-open:hidden">▸</span><span className="hidden group-open:inline">▾</span></summary>
              <div className="mt-1 grid gap-0.5">
                {MANUAL.map((t) => (
                  <button key={t} disabled={!canEdit} title={KINDS[t].about} className={rowBtn} onClick={() => add(t)}>
                    <Icon name={KINDS[t].icon} className="size-3.5 shrink-0 text-sub" /><span className="min-w-0 truncate">{KINDS[t].label}</span></button>
                ))}
              </div>
            </details>
          </div>
          <div className="grid min-w-0 gap-1 p-3">
            <StepHead n={3}>결과</StepHead>
            <button disabled={!canEdit} className={rowBtn} onClick={() => add('output')}><Icon name="check" className="size-3.5 shrink-0 text-sub" /><span className="min-w-0 truncate">최종 결과</span></button>
          </div>
        </aside>

        <div className="h-[420px] min-w-0 overflow-hidden rounded-[var(--radius-card)] border border-grey-200 bg-grey-50 sm:h-[520px] xl:h-[600px]">
          {nodes.length === 0 ? (
            <div className="grid h-full place-items-center overflow-auto p-4">
              <Empty icon="layers" title="왼쪽에서 쓸 데이터를 하나 고르세요"
                body="데이터를 고르면 'AI Agent'와 '최종 결과'가 자동으로 이어져요. 원하는 결과를 말로 적고 실행만 누르면 돼요." />
            </div>
          ) : (
            <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView fitViewOptions={{ maxZoom: 1 }} proOptions={{ hideAttribution: true }}
              onNodesChange={(c) => { onNodesChange(c); if (c.some((x) => x.type === 'remove' || (x.type === 'position' && x.dragging === false))) setSaved(false) }}
              onEdgesChange={(c) => { onEdgesChange(c); if (c.some((x) => x.type === 'remove')) setSaved(false) }}
              onConnect={onConnect} nodesConnectable={canEdit} nodesDraggable={canEdit}
              onSelectionChange={({ nodes: s }) => setPicked(s[0]?.id ?? null)} deleteKeyCode={canEdit ? ['Backspace', 'Delete'] : null}>
              <Background gap={20} />
              <Controls showInteractive={false} />
            </ReactFlow>
          )}
        </div>

        <aside aria-label="블록 설정" className="grid min-w-0 content-start rounded-[var(--radius-card)] border border-grey-200 bg-white lg:col-span-2 xl:col-span-1 xl:max-h-[600px] xl:overflow-y-auto">
          {!sel ? (
            <div className="grid gap-2 p-4">
              <p className="text-[12px] font-semibold text-sub">블록 설정</p>
              <p className="text-[13px] leading-relaxed text-sub">블록을 누르면 여기서 설정해요. 블록끼리는 오른쪽 점을 다음 블록 왼쪽 점으로 끌어 이어요.</p>
            </div>
          ) : (
            <>
              <header className="grid gap-1 border-b border-grey-100 p-4">
                <div className="flex min-w-0 items-center gap-2"><Icon name={KINDS[sel.data.type].icon} className="size-4 shrink-0 text-primary" /><h2 className="min-w-0 truncate text-[15px] font-bold text-ink">{KINDS[sel.data.type].label}</h2></div>
                <p className="text-[12px] leading-relaxed text-sub">{KINDS[sel.data.type].about}</p>
              </header>
              <div className="grid min-w-0 gap-3 p-4">
                <Config key={sel.id} step={sel} tenant={tenant} columns={columns} disabled={!canEdit} onChange={(p) => setConfig(sel.id, p)} source={upstream(sel.id)} />
                <button className={`${btn('grey', 'sm')} w-full`} disabled={busy} onClick={() => void run(sel.id)}>{busy ? '실행 중…' : '이 단계까지 미리보기'}</button>
              </div>
            </>
          )}
        </aside>
      </div>

      {result && (
        <section aria-label="미리보기" className="min-w-0 rounded-[var(--radius-card)] border border-grey-200 bg-white p-4 md:p-5">
          <header className="mb-3 flex flex-wrap items-center gap-2">
            <h2 className="text-[16px] font-semibold tracking-tight text-ink">미리보기</h2>
            <Chip tone="grey">{KINDS[nodes.find((n) => n.id === result.target)?.data.type ?? 'output'].label}</Chip>
            {rows && <span className="ml-auto text-[13px] tabular-nums text-sub">전체 {rows.total.toLocaleString('ko-KR')}행 중 {rows.rows.length.toLocaleString('ko-KR')}행 · 열 {rows.columns.length}개</span>}
          </header>
          {!rows ? <p className="rounded-xl bg-err-weak px-4 py-3 text-[14px] text-err">앞 단계에서 오류가 나서 결과가 없어요. 빨간 글씨가 보이는 블록의 설정을 확인하세요.</p>
            : rows.rows.length === 0 ? <Empty icon="search" title="조건에 맞는 행이 없어요" body="필터 조건을 넓히거나 앞 단계의 설정을 확인해 보세요." /> : (
              <div className="max-h-[440px] max-w-full overflow-auto overscroll-x-contain rounded-xl border border-grey-200">
                <table className="min-w-full text-left text-[13px]">
                  <thead className="sticky top-0 z-[1] bg-grey-50 shadow-[inset_0_-1px_0_var(--color-grey-200)]">
                    <tr>{rows.columns.map((c) => <th key={c} scope="col" title={c} className={`max-w-[240px] truncate whitespace-nowrap px-3 py-2 text-[12px] font-semibold text-body ${numCols.has(c) ? 'text-right' : ''}`}>{c}</th>)}</tr>
                  </thead>
                  <tbody className="divide-y divide-grey-100">{rows.rows.map((r, i) => (
                    <tr key={i} className="hover:bg-grey-50">{rows.columns.map((c) => {
                      const v = cell(r[c])
                      return <td key={c} title={v.length > 30 ? v : undefined} className={`max-w-[240px] truncate whitespace-nowrap px-3 py-1.5 ${numCols.has(c) ? 'text-right tabular-nums' : ''}`}>{v}</td>
                    })}</tr>
                  ))}</tbody>
                </table>
              </div>
            )}
        </section>
      )}
    </div>
  )
}

function StepHead({ n, children }: { n: number; children: string }) {
  return (
    <h2 className="mb-1 flex items-center gap-2 px-2 text-[13px] font-semibold text-ink">
      <span aria-hidden="true" className="grid size-5 shrink-0 place-items-center rounded-md bg-grey-100 text-[11px] font-bold tabular-nums text-body">{n}</span>{children}
    </h2>
  )
}

function Config({ step, tenant, columns, disabled, onChange, source }: { step: Step; tenant: string; columns: string[]; disabled: boolean; onChange: (p: Cfg) => void; source: Step['data'] | null }) {
  const c = step.data.config
  const dl = `cols-${step.id}`
  const col = (key: string, label: string) => (
    <label className={labelCls}>{label}
      <input className={small} list={dl} disabled={disabled} value={String(c[key] ?? '')} onChange={(e) => onChange({ [key]: e.target.value })} />
    </label>
  )
  const cols = (key: string, label: string) => (
    <label className={labelCls}>{label}
      <input className={small} list={dl} disabled={disabled} placeholder="쉼표로 구분" defaultValue={list(c[key]).join(', ')}
        onChange={(e) => onChange({ [key]: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })} />
    </label>
  )
  const body = (() => {
    switch (step.data.type) {
      case 'ai': return <AiConfig cfg={c} disabled={disabled} onChange={onChange} tenant={tenant} source={source} />
      case 'source.table': return <TablePick tenant={tenant} cfg={c} disabled={disabled} onChange={onChange} />
      case 'source.sql': return (
        <label className={labelCls}>읽기 전용 쿼리
          <textarea className="min-h-28 rounded-[12px] border border-grey-200 p-3 font-mono text-[13px] font-normal focus:border-primary focus:outline-none" disabled={disabled}
            value={String(c.sql ?? '')} onChange={(e) => onChange({ sql: e.target.value })} />
          <span className="font-normal text-sub">select·with로 시작하는 한 문장, 최대 5,000행을 읽어요.</span>
        </label>)
      case 'source.dataset': return <p className="text-[13px]">{String(c.label ?? '')} · 최대 5,000행</p>
      case 'filter': return <>{col('column', '열')}
        <Select size="sm" value={String(c.op ?? 'eq')} onChange={(v) => onChange({ op: v })} options={OPS.map(([v, l]) => ({ value: v, label: l }))} disabled={disabled} />
        {c.op !== 'empty' && c.op !== 'not_empty' && <label className={labelCls}>값
          <input className={small} disabled={disabled} value={String(c.value ?? '')} onChange={(e) => onChange({ value: e.target.value })} /></label>}</>
      case 'select': return cols('columns', '남길 열')
      case 'rename': return (
        <label className={labelCls}>바꿀 이름 (원래이름=새이름, 한 줄에 하나)
          <textarea className="min-h-24 rounded-[12px] border border-grey-200 p-3 text-[13px] font-normal focus:border-primary focus:outline-none" disabled={disabled}
            defaultValue={Object.entries((c.mapping as Cfg) ?? {}).map(([a, b]) => `${a}=${b}`).join('\n')}
            onChange={(e) => onChange({ mapping: Object.fromEntries(e.target.value.split('\n').map((l) => l.split('=').map((s) => s.trim())).filter((p) => p.length === 2 && p[0] && p[1])) })} />
        </label>)
      case 'join': return <>{col('left_key', '왼쪽 키 열')}{col('right_key', '오른쪽 키 열')}
        <Select size="sm" value={String(c.how ?? 'inner')} disabled={disabled} onChange={(v) => onChange({ how: v })}
          options={[{ value: 'inner', label: '양쪽에 다 있는 행만' }, { value: 'left', label: '왼쪽 행은 모두 남기기' }]} /></>
      case 'aggregate': {
        const m = ((c.metrics as Cfg[] | undefined) ?? [{ op: 'count' }])[0]
        return <>{cols('group_by', '묶을 열 (비우면 전체)')}
          <Select size="sm" value={String(m.op ?? 'count')} disabled={disabled} onChange={(v) => onChange({ metrics: [{ ...m, op: v }] })} options={AGG.map(([v, l]) => ({ value: v, label: l }))} />
          {m.op !== 'count' && <label className={labelCls}>계산할 열
            <input className={small} list={dl} disabled={disabled} value={String(m.column ?? '')} onChange={(e) => onChange({ metrics: [{ ...m, column: e.target.value }] })} /></label>}</>
      }
      case 'sort': return <>{col('column', '기준 열')}
        <Select size="sm" value={c.desc ? 'desc' : 'asc'} disabled={disabled} onChange={(v) => onChange({ desc: v === 'desc' })}
          options={[{ value: 'asc', label: '오름차순' }, { value: 'desc', label: '내림차순' }]} /></>
      case 'limit': return (
        <label className={labelCls}>남길 행 수
          <input type="number" min={1} max={20000} className={small} disabled={disabled} value={Number(c.n ?? 100)} onChange={(e) => onChange({ n: Number(e.target.value) })} /></label>)
      case 'tidy': return <p className="text-[13px] leading-relaxed text-sub">설정할 것이 없어요. 실제 값을 보고 숫자("1,200원" → 1200)·날짜("2026.12.01" → 2026-12-01)를 맞추고, 날짜 열마다 연·월 열을 만들고, 빈 열과 중복 행을 지운 뒤 키 → 날짜 → 글자 → 숫자 순으로 열을 놓고 키(없으면 날짜) 기준으로 정렬해요.</p>
      default: return null
    }
  })()
  return <div className="grid gap-2.5">{body}<datalist id={dl}>{columns.map((x) => <option key={x} value={x} />)}</datalist></div>
}

function TablePick({ tenant, cfg, disabled, onChange }: { tenant: string; cfg: Cfg; disabled: boolean; onChange: (p: Cfg) => void }) {
  const [cat, setCat] = useState<Catalog | null>(null)
  const [error, setError] = useState<unknown>(null)
  const id = String(cfg.connection_id ?? '')
  useEffect(() => { api<Catalog>(`/connections/${id}/catalog`, { tenant }).then(setCat, setError) }, [id, tenant])
  const tables = useMemo(() => (cat?.groups ?? []).flatMap((g) => g.items.filter((i) => i.type === 'table' || i.type === 'view')
    .map((i) => ({ value: `${g.name}.${i.name}`, label: `${g.name}.${i.name}` }))), [cat])
  const read = async () => { try { setCat(await api<Catalog>(`/connections/${id}/catalog`, { tenant, method: 'POST' })) } catch (err) { setError(err) } }
  return (
    <div className="grid gap-2">
      <ErrorBox error={error} />
      {cat && !cat.at ? <button className={btn('weak', 'sm')} disabled={disabled} onClick={() => void read()}>표 목록 읽기</button> : (
        <Select size="sm" value={cfg.table ? `${cfg.schema ?? 'public'}.${cfg.table}` : ''} placeholder="표를 고르세요" disabled={disabled} options={tables}
          onChange={(v) => { const i = v.indexOf('.'); onChange({ schema: v.slice(0, i), table: v.slice(i + 1) }) }} />
      )}
      <p className="flex items-center justify-between gap-2 text-[12px] text-sub">처음 5,000행을 읽어요.
        {cat?.at && <button className="font-semibold text-primary-text disabled:opacity-50" disabled={disabled} onClick={() => void read()}>목록 새로 읽기</button>}</p>
    </div>
  )
}

function AiConfig({ cfg, disabled, onChange, tenant, source }: { cfg: Cfg; disabled: boolean; onChange: (p: Cfg) => void; tenant: string; source: Step['data'] | null }) {
  const ask = String(cfg.instruction ?? '')
  const [picks, setPicks] = useState<{ from: string; items: string[] } | null>(null)
  const sc = source?.config ?? {}
  const key = source ? `${source.type}:${String(sc.dataset_id ?? sc.connection_id ?? '')}:${String(sc.schema ?? '')}.${String(sc.table ?? '')}` : ''
  useEffect(() => {
    let live = true
    const done = (from: string, f: FieldSpec[]) => { if (live) setPicks({ from, items: suggest(f) }) }
    if (source?.type === 'source.dataset' && sc.dataset_id) {
      api<Dataset>(`/datasets/${String(sc.dataset_id)}`, { tenant }).then((d) => done(d.name, d.latest?.fields ?? []), () => done('', []))
    } else if (source?.type === 'source.table' && sc.connection_id && sc.table) {
      api<Catalog>(`/connections/${String(sc.connection_id)}/catalog`, { tenant }).then((c) => {
        const it = c.groups.find((g) => g.name === (sc.schema ?? 'public'))?.items.find((i) => i.name === sc.table)
        done(String(sc.table), (it?.columns ?? []).map((x) => ({ name: x.name, type: x.type })))
      }, () => done('', []))
    } else setPicks(null)
    return () => { live = false }
  }, [key, tenant])  // eslint-disable-line react-hooks/exhaustive-deps -- key covers the source fields read here
  const plan = cfg.plan as AiPlan | undefined
  const fresh = plan && plan.for?.[0] === ask.trim() && (plan.for?.[1] ?? null) === ((cfg.model as string) || null)
  return (
    <div className="grid gap-2.5">
      <label className={labelCls}>어떤 결과가 필요하세요?
        <textarea className="min-h-24 rounded-[12px] border border-grey-200 p-3 text-[14px] font-normal leading-relaxed focus:border-primary focus:outline-none focus:ring-4 focus:ring-primary/15"
          disabled={disabled} maxLength={1000} placeholder="예: 지역별 매출 합계를 큰 순으로 보여 줘" value={ask} onChange={(e) => onChange({ instruction: e.target.value })} />
      </label>
      <div className="flex min-w-0 flex-wrap gap-1.5">
        {picks && picks.items.length > 0 && <span className="w-full text-[12px] text-sub">{picks.from ? `'${picks.from}'` : '고른 데이터'}의 열을 보고 고른 추천이에요</span>}
        {(picks?.items.length ? picks.items : EXAMPLES).map((x) => <button key={x} disabled={disabled} className="min-h-7 max-w-full rounded-lg border border-grey-200 bg-white px-2.5 py-1 text-left text-[12px] text-body transition-colors hover:border-primary/40 hover:bg-primary/5 disabled:opacity-40 pointer-coarse:min-h-11" onClick={() => onChange({ instruction: x })}>{x}</button>)}
      </div>
      <div className="grid gap-1 text-[13px] font-semibold text-body">
        <span className="font-normal text-[12px] leading-relaxed text-sub">AI에는 열 이름과 가린 예시 몇 줄만 보내고, 실제 가공은 Nexus 안에서 해요.</span>
      </div>
      {plan && (
        <div className={`grid min-w-0 gap-1.5 rounded-xl border p-3 text-[13px] ${fresh ? 'border-primary/15 bg-primary-weak/60' : 'border-grey-200 bg-grey-50'}`}>
          <span className="font-semibold">{fresh ? 'AI가 이렇게 가공해요' : '요청이 바뀌어 실행하면 다시 만들어요'}</span>
          {plan.summary && <span className="text-body">{plan.summary}</span>}
          <ol className="grid gap-0.5 pl-4 text-[12px] text-body [list-style:decimal]">
            {plan.steps.map((st, i) => <li key={i}>{KINDS[st.type]?.label ?? st.type}{st.why ? ` · ${st.why}` : ''}</li>)}
          </ol>
          <span className="truncate text-[11px] text-sub" title={plan.model}>{plan.model}</span>
        </div>
      )}
    </div>
  )
}
