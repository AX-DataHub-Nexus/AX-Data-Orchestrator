import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  addEdge, Background, Controls, Handle, Position, ReactFlow, useEdgesState, useNodesState,
  type Connection as Wire, type Edge, type Node, type NodeProps,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { api, download, type AiModels, type Catalog, type Connection, type DatasetSummary, type Preset, type Role } from '../lib/api'
import { Icon, type IconName } from '../lib/icons'
import { navigate } from '../lib/nav'
import { Select } from '../lib/select'
import { btn, Chip, Empty, ErrorBox, PageTitle } from '../lib/ui'

// Data pipelines (udcp/pipelines.py): sources -> transforms -> one output, previewed here or downloaded as CSV.
type StepType = 'source.dataset' | 'source.table' | 'source.sql' | 'filter' | 'select' | 'rename' | 'sort' | 'limit'
  | 'aggregate' | 'join' | 'union' | 'ai' | 'output'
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
  ai: { label: 'AI Agent', icon: 'spark', inputs: 1, about: '원하는 결과를 말로 적으면 AI가 알맞게 가공해요' },
  output: { label: '최종 결과', icon: 'check', inputs: 1, about: '미리보기와 CSV로 나갈 결과' },
}
const MANUAL: StepType[] = ['filter', 'select', 'rename', 'join', 'union', 'aggregate', 'sort', 'limit']
const EXAMPLES = ['지역별 매출 합계를 큰 순으로', '최근 30일 주문만 남겨 줘', '이메일·전화번호 열은 빼 줘', '상위 10개만 보여 줘']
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
    <div className={`w-[200px] rounded-xl border bg-white px-3 py-2.5 shadow-sm ${selected ? 'border-primary ring-2 ring-primary/20' : 'border-grey-200'}`}>
      {data.type === 'join'
        ? <><Handle type="target" id="left" position={Position.Left} style={{ top: '35%' }} /><Handle type="target" id="right" position={Position.Left} style={{ top: '72%' }} /></>
        : k.inputs > 0 && <Handle type="target" position={Position.Left} />}
      <div className="flex items-center gap-1.5 text-[13px] font-bold text-ink"><Icon name={k.icon} className="size-3.5 text-primary" />{k.label}</div>
      <div className="mt-0.5 truncate text-[12px] text-sub">{summary(data)}</div>
      {data.type === 'join' && <div className="mt-1 text-[11px] text-sub">위 점: 왼쪽 · 아래 점: 오른쪽</div>}
      {s && <div className="mt-1.5 text-[12px] font-semibold">
        {s.state === 'ok' ? <span className="text-ok">{s.rows?.toLocaleString()}행{s.truncated ? ' (잘림)' : ''}</span>
          : s.state === 'error' ? <span className="text-err">{s.message}</span> : <span className="text-sub">앞 단계 오류로 건너뜀</span>}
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

  const newId = (type: StepType) => `${type.split('.').pop()}_${Math.random().toString(36).slice(2, 7)}`
  const spot = (i: number) => ({ x: 40 + (i % 4) * 240, y: 40 + Math.floor(i / 4) * 150 })  // wraps, so new blocks stay in view
  const add = (type: StepType, config: Cfg = {}) => {
    if (nodes.length === 0 && type.startsWith('source.')) {  // first data picked: lay out data -> AI -> result at once
      const ids = [newId(type), newId('ai'), newId('output')]
      const types: StepType[] = [type, 'ai', 'output']
      setNodes(ids.map((id, i) => ({ id, type: 'step', position: spot(i), selected: i === 1, data: { type: types[i], config: i === 0 ? config : {} } })))
      setEdges([{ id: `${ids[0]}-${ids[1]}`, source: ids[0], target: ids[1] }, { id: `${ids[1]}-${ids[2]}`, source: ids[1], target: ids[2] }])
      setPicked(ids[1]); setSaved(false)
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
  // only data that is connected right now: a failed or unconfigured connection would only fail on run
  const live = new Set(conns.filter((c) => c.state === 'CONNECTED').map((c) => c.id))
  const pgConns = conns.filter((c) => c.kind === 'postgres' && live.has(c.id))
  const liveSets = datasets.filter((d) => d.version_id && (d.connection_id === null || live.has(d.connection_id)))  // a pipeline's stored result has no connection
  const rowBtn = 'flex items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] hover:bg-grey-100 disabled:opacity-50'

  return (
    <div className="grid gap-6">
      <PageTitle title="데이터 가공" sub="연결된 DB와 데이터셋을 블록으로 이어, 목적에 맞는 결과 데이터로 뽑아내요." />
      <ErrorBox error={error} />
      {models && models.credits === 0 && !models.providers.some((p) => p.source === 'workspace') && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-primary/5 px-4 py-3">
          <p className="text-[14px]"><Chip tone="blue">무료</Chip> <span className="ml-1">Gemini로 이번 달 {models.free.left}건 더 무료로 쓸 수 있어요. 다 쓰면 크레딧으로 이어서 쓸 수 있어요.</span></p>
          <button className={btn('primary', 'sm')} onClick={() => navigate('/app/billing')}>크레딧 충전</button>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 rounded-[var(--radius-card)] bg-white p-3">
        <Select size="sm" className="w-56" value={current ?? ''} placeholder={items?.length ? '저장된 파이프라인' : '저장된 파이프라인 없음'}
          options={(items ?? []).map((p) => ({ value: p.id, label: p.name }))}
          onChange={(v) => open(items?.find((p) => p.id === v) ?? null)} />
        <button className={btn('grey', 'sm')} onClick={() => open(null)}><Icon name="plus" />새로 만들기</button>
        <input aria-label="파이프라인 이름" className={`${field} w-56`} value={name} maxLength={80} disabled={!canEdit}
          onChange={(e) => { setName(e.target.value); setSaved(false) }} />
        <div className="ml-auto flex flex-wrap gap-2">
          {current && canEdit && <button className={btn('danger', 'sm')} onClick={() => void remove()}><Icon name="trash" />삭제</button>}
          {canEdit && <button className={btn('grey', 'sm')} disabled={busy || (saved && !!current)} onClick={() => void save()}>{saved && current ? '저장됨' : '저장'}</button>}
          <button className={btn('weak', 'sm')} disabled={busy || !hasOutput} onClick={() => void exportAs('csv')}><Icon name="download" />CSV</button>
          <button className={btn('weak', 'sm')} disabled={busy || !hasOutput} onClick={() => void exportAs('xlsx')}><Icon name="download" />Excel</button>
          {canEdit && <button className={btn('weak', 'sm')} disabled={busy || !hasOutput || stored === current} onClick={() => void saveAsDataset()}><Icon name="table" />{stored === current && current ? '데이터셋에 저장함' : '데이터셋으로 저장'}</button>}
          <button className={btn('primary', 'sm')} disabled={busy || !hasOutput} onClick={() => void run()}>{busy ? '실행 중…' : '실행'}</button>
        </div>
      </div>

      <div className="grid gap-3 lg:grid-cols-[200px_minmax(0,1fr)_280px]">
        <aside aria-label="블록" className="grid content-start gap-5 rounded-[var(--radius-card)] bg-white p-4">
          <div className="grid gap-1">
            <h2 className="text-[13px] font-bold text-ink">1. 데이터 고르기</h2>
            {liveSets.length === 0 && pgConns.length === 0 && <p className="text-[12px] leading-relaxed text-sub">지금 연결된 데이터가 없어요. '데이터 연결'에서 연결 확인을 먼저 해 주세요.</p>}
            {liveSets.map((d) => (
              <button key={d.id} disabled={!canEdit} className={rowBtn} onClick={() => add('source.dataset', { dataset_id: d.id, label: d.name })}>
                <Icon name="table" className="size-3.5 shrink-0 text-sub" /><span className="truncate">{d.name}</span></button>
            ))}
            {pgConns.map((c) => (
              <button key={c.id} disabled={!canEdit} className={rowBtn} onClick={() => add('source.table', { connection_id: c.id, label: c.name })}>
                <Icon name="db" className="size-3.5 shrink-0 text-sub" /><span className="truncate">{c.name}</span></button>
            ))}
          </div>
          <div className="grid gap-1.5">
            <h2 className="text-[13px] font-bold text-ink">2. 가공하기</h2>
            <button disabled={!canEdit} className={btn('weak', 'sm')} onClick={() => add('ai')}><Icon name="spark" />AI Agent</button>
            <details className="group">
              <summary className="cursor-pointer list-none rounded-lg px-2 py-1.5 text-[12px] font-semibold text-sub hover:bg-grey-100">다른 옵션 <span className="group-open:hidden">▸</span><span className="hidden group-open:inline">▾</span></summary>
              <div className="mt-1 grid gap-0.5">
                {MANUAL.map((t) => (
                  <button key={t} disabled={!canEdit} title={KINDS[t].about} className={rowBtn} onClick={() => add(t)}>
                    <Icon name={KINDS[t].icon} className="size-3.5 shrink-0 text-sub" />{KINDS[t].label}</button>
                ))}
              </div>
            </details>
          </div>
          <div className="grid gap-1">
            <h2 className="text-[13px] font-bold text-ink">3. 결과</h2>
            <button disabled={!canEdit} className={rowBtn} onClick={() => add('output')}><Icon name="check" className="size-3.5 shrink-0 text-sub" />최종 결과</button>
          </div>
        </aside>

        <div className="h-[560px] overflow-hidden rounded-[var(--radius-card)] border border-grey-100 bg-white">
          {nodes.length === 0 ? (
            <Empty icon="layers" title="왼쪽에서 쓸 데이터를 하나 고르세요"
              body="데이터를 고르면 'AI Agent'와 '최종 결과'가 자동으로 이어져요. 원하는 결과를 말로 적고 실행만 누르면 돼요." />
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

        <aside aria-label="블록 설정" className="grid content-start gap-3 rounded-[var(--radius-card)] bg-white p-4">
          {!sel ? <p className="text-[13px] leading-relaxed text-sub">블록을 누르면 여기서 설정해요. 블록끼리는 오른쪽 점을 다음 블록 왼쪽 점으로 끌어 이어요.</p> : (
            <>
              <div className="flex items-center gap-2"><Icon name={KINDS[sel.data.type].icon} className="size-4 text-primary" /><h2 className="text-[15px] font-bold">{KINDS[sel.data.type].label}</h2></div>
              <p className="text-[12px] text-sub">{KINDS[sel.data.type].about}</p>
              <Config key={sel.id} step={sel} tenant={tenant} columns={columns} disabled={!canEdit} onChange={(p) => setConfig(sel.id, p)} />
              <button className={btn('grey', 'sm')} disabled={busy} onClick={() => void run(sel.id)}>이 단계까지 미리보기</button>
            </>
          )}
        </aside>
      </div>

      {result && (
        <section className="rounded-[var(--radius-card)] bg-white p-6">
          <header className="mb-4 flex flex-wrap items-center gap-2">
            <h2 className="text-[17px] font-bold">미리보기</h2>
            <Chip tone="grey">{KINDS[nodes.find((n) => n.id === result.target)?.data.type ?? 'output'].label}</Chip>
            {result.result && <span className="text-[13px] text-sub">전체 {result.result.total.toLocaleString()}행 중 {result.result.rows.length}행</span>}
          </header>
          {!result.result ? <p className="text-[14px] text-err">앞 단계에서 오류가 나서 결과가 없어요. 빨간 글씨가 보이는 블록의 설정을 확인하세요.</p>
            : result.result.rows.length === 0 ? <Empty icon="search" title="조건에 맞는 행이 없어요" body="필터 조건을 넓히거나 앞 단계의 설정을 확인해 보세요." /> : (
              <div className="max-h-[420px] overflow-auto rounded-xl border border-grey-100">
                <table className="w-full text-left text-[13px]">
                  <thead className="sticky top-0 bg-grey-50"><tr>{result.result.columns.map((c) => <th key={c} className="whitespace-nowrap px-3 py-2 font-semibold text-body">{c}</th>)}</tr></thead>
                  <tbody>{result.result.rows.map((r, i) => (
                    <tr key={i} className="border-t border-grey-100">{result.result!.columns.map((c) => <td key={c} className="max-w-[240px] truncate whitespace-nowrap px-3 py-1.5">{r[c] == null ? '' : typeof r[c] === 'object' ? JSON.stringify(r[c]) : String(r[c])}</td>)}</tr>
                  ))}</tbody>
                </table>
              </div>
            )}
        </section>
      )}
      {!saved && canEdit && nodes.length > 0 && <p className="text-[13px] text-sub">저장하지 않은 변경이 있어요.</p>}
    </div>
  )
}

function Config({ step, tenant, columns, disabled, onChange }: { step: Step; tenant: string; columns: string[]; disabled: boolean; onChange: (p: Cfg) => void }) {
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
      case 'ai': return <AiConfig cfg={c} disabled={disabled} onChange={onChange} />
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

function AiConfig({ cfg, disabled, onChange }: { cfg: Cfg; disabled: boolean; onChange: (p: Cfg) => void }) {
  const ask = String(cfg.instruction ?? '')
  const plan = cfg.plan as AiPlan | undefined
  const fresh = plan && plan.for?.[0] === ask.trim() && (plan.for?.[1] ?? null) === ((cfg.model as string) || null)
  return (
    <div className="grid gap-2.5">
      <label className={labelCls}>어떤 결과가 필요하세요?
        <textarea className="min-h-24 rounded-[12px] border border-grey-200 p-3 text-[14px] font-normal leading-relaxed focus:border-primary focus:outline-none focus:ring-4 focus:ring-primary/15"
          disabled={disabled} maxLength={1000} placeholder="예: 지역별 매출 합계를 큰 순으로 보여 줘" value={ask} onChange={(e) => onChange({ instruction: e.target.value })} />
      </label>
      <div className="flex flex-wrap gap-1">
        {EXAMPLES.map((x) => <button key={x} disabled={disabled} className="rounded-full bg-grey-100 px-2.5 py-1 text-[12px] text-body hover:bg-grey-200" onClick={() => onChange({ instruction: x })}>{x}</button>)}
      </div>
      <div className="grid gap-1 text-[13px] font-semibold text-body">
        <span className="font-normal text-[12px] leading-relaxed text-sub">AI에는 열 이름과 가린 예시 몇 줄만 보내고, 실제 가공은 Nexus 안에서 해요.</span>
      </div>
      {plan && (
        <div className={`grid gap-1.5 rounded-xl p-3 text-[13px] ${fresh ? 'bg-primary-weak/60' : 'bg-grey-100'}`}>
          <span className="font-semibold">{fresh ? 'AI가 이렇게 가공해요' : '요청이 바뀌어 실행하면 다시 만들어요'}</span>
          {plan.summary && <span className="text-body">{plan.summary}</span>}
          <ol className="grid gap-0.5 pl-4 text-[12px] text-body [list-style:decimal]">
            {plan.steps.map((st, i) => <li key={i}>{KINDS[st.type]?.label ?? st.type}{st.why ? ` · ${st.why}` : ''}</li>)}
          </ol>
          <span className="text-[11px] text-sub">{plan.model}</span>
        </div>
      )}
    </div>
  )
}
