import { memo, useCallback, useEffect, useRef, useState } from 'react'
import { addEdge, Background, Controls, ReactFlow, useEdgesState, useNodesState, type Connection as Wire, type Edge, type EdgeChange, type NodeChange, type OnSelectionChangeParams } from '@xyflow/react'
import { api, download, errorCode, type AiModels, type Connection, type DatasetSummary, type Preset, type Role } from '../lib/api'
import { Icon } from '../lib/icons'
import { appUrl, navigate } from '../lib/nav'
import { Dialog, dialogFooter, useConfirm } from '../lib/dialog'
import { ago, toNum } from '../lib/labels'
import { useWide } from '../lib/media'
import { Select } from '../lib/select'
import { btn, Chip, Empty, ErrorBox, inputSm, PageTitle } from '../lib/ui'
import { type StepType, type Cfg, type Step, type Pipeline, type RunResult, KINDS, toGraph, fromGraph, RECIPE, RECIPE_MAX, toB64, readRecipe, typedIn, withoutTyped, planError, invalid } from '../components/pipelines/model'
import { StepNode, summary } from '../components/pipelines/StepNode'
import { Config } from '../components/pipelines/StepConfig'
import { ValueCell } from '../components/data/ValueCell'
import '@xyflow/react/dist/style.css'

const MANUAL: StepType[] = ['tidy', 'filter', 'select', 'rename', 'join', 'union', 'aggregate', 'sort', 'limit']

const LOW = 10  // AI uses left this month from which the page says so; above it the number is on the usage page
const nodeTypes = { step: StepNode }
const FIT = { maxZoom: 1, padding: 0.04 }
const EDGE = { type: 'smoothstep', pathOptions: { borderRadius: 14 } }
const PRO = { hideAttribution: true }
const DELETE_KEYS = ['Backspace', 'Delete']
const TYPING = 'input, textarea, select, [contenteditable=""], [contenteditable="true"]'
const DISCARD = { title: '저장하지 않은 변경이 있어요', ok: '버리기' }
// Korean names for React Flow's own controls and keyboard help; connections can also be set from the block panel.
const ARIA = {
  'controls.ariaLabel': '보기 조절', 'controls.zoomIn.ariaLabel': '확대', 'controls.zoomOut.ariaLabel': '축소',
  'controls.fitView.ariaLabel': '전체 보기', 'handle.ariaLabel': '연결 점',
  'node.a11yDescription.default': 'Enter로 블록을 고르고, 화살표로 옮기고, Delete로 지워요. 연결은 블록 설정에서 바꿔요.',
  'node.a11yDescription.keyboardDisabled': 'Enter로 블록을 골라요. 연결은 블록 설정에서 바꿔요.',
  'node.a11yDescription.ariaLiveMessage': ({ direction }: { direction: string }) => `블록을 ${({ up: '위', down: '아래', left: '왼쪽', right: '오른쪽' } as Record<string, string>)[direction] ?? ''}로 옮겼어요`,
  'edge.a11yDescription.default': 'Enter로 연결을 고르고 Delete로 지워요.',
}

// A toolbar dropdown on <details>: a native disclosure for keyboard and screen readers; picking an item closes it.
function Menu({ label, icon, children }: { label: string; icon: 'download' | 'menu'; children: React.ReactNode }) {
  const ref = useRef<HTMLDetailsElement>(null)
  return (
    <details ref={ref} className="relative" onClick={(e) => { if ((e.target as Element).closest('[data-item]')) ref.current!.open = false }}
      onKeyDown={(e) => { if (e.key === 'Escape' && ref.current!.open) { ref.current!.open = false; ref.current!.querySelector('summary')!.focus() } }}
      onBlur={(e) => { if (e.relatedTarget && !ref.current!.contains(e.relatedTarget)) ref.current!.open = false }}>
      <summary aria-label={icon === 'menu' ? label : undefined} className={`${btn('grey', 'sm')} list-none [&::-webkit-details-marker]:hidden`}>
        <Icon name={icon} />{icon !== 'menu' && <>{label}<Icon name="chevron" className="size-3.5 rotate-90" /></>}
      </summary>
      <div className="absolute left-0 z-20 mt-1.5 grid w-max min-w-44 gap-0.5 rounded-2xl sm:left-auto sm:right-0 bg-white p-1.5 shadow-[0_12px_32px_rgba(0,23,51,0.14)] ring-1 ring-grey-200">{children}</div>
    </details>
  )
}
const item = 'flex min-h-10 w-full items-center gap-2 rounded-xl px-3 text-left text-[14px] text-body hover:bg-grey-100 disabled:pointer-events-none disabled:opacity-40'

export function Pipelines({ tenant, role, active = true }: { tenant: string; role: Role; active?: boolean }) {
  const canEdit = role !== 'viewer'
  const [items, setItems] = useState<Pipeline[] | null>(null)
  const [current, setCurrent] = useState<string | null>(null)
  const version = useRef<number | null>(null)  // row_version loaded: a save over someone else's newer one gets 409
  const [name, setName] = useState('새 파이프라인')
  const [nodes, setNodes, onNodesChange] = useNodesState<Step>([])
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([])
  const [picked, setPicked] = useState<string | null>(null)
  const [conns, setConns] = useState<(Connection & { kind?: string; dataset?: Preset['dataset'] })[]>([])
  const [datasets, setDatasets] = useState<DatasetSummary[]>([])
  const [result, setResult] = useState<RunResult | null>(null)
  const [columns, setColumns] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [saving, setSaving] = useState(false)  // the editor is inert meanwhile: an edit would be marked as saved
  const doc = useRef(0)  // which pipeline is on screen: a reply for an earlier one must not attach to this one
  const [error, setError] = useState<unknown>(null)
  const [saved, setSaved] = useState(true)
  const [models, setModels] = useState<AiModels | null>(null)
  const [recipe, setRecipe] = useState<'opened' | 'bad' | 'copied' | null>(null)
  const [apiDocs, setApiDocs] = useState<string | null>(null)  // the saved result's API reference, given with a copied recipe
  const [ask, confirmEl] = useConfirm()
  const [sharing, setSharing] = useState(false)  // the question before a recipe link carries what was typed into the blocks
  const [foreign, setForeign] = useState<ReturnType<typeof typedIn>>([])  // SQL and AI instructions of an opened link, until its first run
  const wide = useWide()
  const [closedFor, setClosedFor] = useState<string | null>(null)  // below lg the block panel is a dialog; closed only for this block

  const load = useCallback(() => api<{ items: Pipeline[] }>('/pipelines', { tenant }).then((r) => setItems(r.items), setError), [tenant])
  const sources = useCallback(() => Promise.all([api<Connection[]>('/connections', { tenant }), api<DatasetSummary[]>('/datasets', { tenant }), api<Preset[]>('/connection-presets')])
    .then(([c, d, p]) => { setConns(c.map((x) => { const q = p.find((y) => y.key === x.preset); return { ...x, kind: q?.kind, dataset: q?.dataset } })); setDatasets(d) }, setError), [tenant])
  useEffect(() => {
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

  const open = async (p: Pipeline | null, force = false) => {
    if (!force && !saved && nodes.length > 0 && !(await ask({ ...DISCARD, body: '버리고 다른 파이프라인을 열까요?' }))) return
    const [n, e] = p ? fromGraph(p.graph) : [[], []]
    doc.current++
    setNodes(n); setEdges(e); setCurrent(p?.id ?? null); setName(p?.name ?? '새 파이프라인'); version.current = p?.row_version ?? null
    setPicked(null); setResult(null); setSaved(true); setForeign([])
  }

  const dirty = useRef(false)
  const nodesNow = useRef<Step[]>([])  // read by stable handlers, so dragging doesn't rebuild them every frame
  useEffect(() => { dirty.current = !saved && nodes.length > 0; nodesNow.current = nodes }, [saved, nodes])
  // Backspace in a form field (or on another page while this one is hidden) must not delete blocks
  const [typing, setTyping] = useState(false)
  useEffect(() => {
    const on = (e: FocusEvent) => setTyping(e.type === 'focusin' && e.target instanceof Element && e.target.matches(TYPING))
    document.addEventListener('focusin', on)
    document.addEventListener('focusout', on)  // clicking the canvas blurs to <body>, which fires no focusin
    return () => { document.removeEventListener('focusin', on); document.removeEventListener('focusout', on) }
  }, [])
  useEffect(() => {  // a recipe link (on load, or pasted while here): open it as a new, unsaved pipeline
    const take = async () => {
      const hash = window.location.hash
      if (!hash.startsWith(RECIPE)) return
      history.replaceState(null, '', window.location.pathname + window.location.search)
      const r = readRecipe(hash)
      if (!r) { setRecipe('bad'); return }
      if (dirty.current && !(await ask({ ...DISCARD, body: '버리고 받은 레시피를 열까요?' }))) return
      const [n, e] = fromGraph(r.graph)
      doc.current++
      setNodes(n); setEdges(e); setCurrent(null); version.current = null; setName(r.name || '새 파이프라인'); setPicked(null); setResult(null); setSaved(false); setRecipe('opened')
      setForeign(typedIn(r.graph).filter((x) => x.label !== '조건 값'))
    }
    const onHash = () => void take()
    onHash()
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [setNodes, setEdges, ask])
  const out = current ? datasets.find((d) => d.source.pipeline_id === current) : undefined  // this pipeline's stored result
  const typed = sharing ? typedIn(toGraph(nodes, edges)) : []
  const copyRecipe = async (blank = false) => {
    setSharing(false)
    // No rows, but dataset and connection ids, column names and everything typed into the blocks (unless blanked) go with
    // the link. It opens in the reader's own workspace; the API docs belong to this one.
    const graph = toGraph(nodes, edges)
    const hash = RECIPE + toB64(JSON.stringify({ name, graph: blank ? withoutTyped(graph) : graph }))
    if (hash.length > RECIPE_MAX) { setError(invalid('레시피가 너무 길어 링크로 만들 수 없어요. 블록이나 쿼리를 줄여 주세요.')); return }
    const url = `${window.location.origin}/app/pipelines${hash}`
    const docs = out ? `${window.location.origin}${appUrl(`/app/api-docs?dataset=${out.id}`)}` : null
    setApiDocs(docs)
    try { await navigator.clipboard.writeText(docs ? `레시피: ${url}\nAPI 문서: ${docs}` : url); setRecipe('copied') } catch (err) { setError(err) }
  }

  const newId = (type: StepType) => `${type.split('.').pop()}_${Math.random().toString(36).slice(2, 7)}`
  const spot = (i: number) => ({ x: 40 + (i % 4) * 240, y: 40 + Math.floor(i / 4) * 150 })  // wraps, so new blocks stay in view
  const add = (type: StepType, config: Cfg = {}, fresh = false) => {
    if ((fresh || nodes.length === 0) && type.startsWith('source.')) {  // first data picked: lay out data -> AI -> result at once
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
  // this page stays mounted while hidden (Console KEEP): coming back reloads what other pages may have added, and a
  // ?dataset=<id> link (the chat's "데이터 가공하기") starts a new pipeline with that dataset as its source
  const wanted = useRef<string | null>(null)
  useEffect(() => {
    if (!active) return
    const q = new URLSearchParams(window.location.search)
    wanted.current = q.get('dataset')
    const pid = q.get('id')
    if (pid) {  // ?id=<pipeline>: open that one (the chat's pipeline card links here)
      history.replaceState(null, '', window.location.pathname + window.location.hash)
      api<Pipeline>(`/pipelines/${pid}`, { tenant }).then((p) => void open(p), setError)
    }
    void load(); void sources()
  }, [active, load, sources])  // eslint-disable-line react-hooks/exhaustive-deps -- open/tenant: read when the page becomes active
  useEffect(() => {
    const d = wanted.current ? datasets.find((x) => x.id === wanted.current) : undefined
    if (!d) return
    wanted.current = null
    history.replaceState(null, '', window.location.pathname + window.location.hash)
    void (async () => {
      if (dirty.current && !(await ask({ ...DISCARD, body: '버리고 이 데이터셋으로 새로 만들까요?' }))) return
      void open(null, true)
      setName(`${d.name} 가공`)
      add('source.dataset', { dataset_id: d.id, label: d.name }, true)
    })()
  }, [datasets])  // eslint-disable-line react-hooks/exhaustive-deps -- runs when the dataset list arrives
  const setConfig = useCallback((id: string, patch: Cfg) => {
    setNodes((ns) => ns.map((n) => (n.id === id ? { ...n, data: { ...n.data, config: { ...n.data.config, ...patch }, status: undefined } } : n)))
    setSaved(false)
  }, [setNodes])
  const onConnect = useCallback((w: Wire) => {
    const t = nodesNow.current.find((n) => n.id === w.target)?.data.type
    // one wire per input: a new one replaces the old, except union which stacks any number
    setEdges((es) => addEdge(w, t === 'union' ? es : es.filter((e) => !(e.target === w.target && (e.targetHandle ?? null) === (w.targetHandle ?? null)))))
    setSaved(false)
  }, [setEdges])
  const nodesChange = useCallback((c: NodeChange<Step>[]) => {
    onNodesChange(c)
    if (c.some((x) => x.type === 'remove' || (x.type === 'position' && x.dragging === false))) setSaved(false)
  }, [onNodesChange])
  const edgesChange = useCallback((c: EdgeChange[]) => { onEdgesChange(c); if (c.some((x) => x.type === 'remove')) setSaved(false) }, [onEdgesChange])
  const selectionChange = useCallback(({ nodes: s }: OnSelectionChangeParams) => setPicked(s[0]?.id ?? null), [])

  // SQL and AI instructions that came with a link run only after the reader says so
  const trusted = async () => {
    if (!foreign.length) return true
    if (!(await ask({ title: '링크에서 온 레시피를 실행할까요?', tone: 'primary', ok: '실행',
      body: '화면에 보이는 SQL과 AI 요청이 내 권한으로 실행돼요. 내용을 확인했을 때만 실행해 주세요.' }))) return false
    setForeign([])
    return true
  }
  const run = async (nodeId?: string) => {
    if (!(await trusted())) return
    setBusy(true); setError(null)
    const at = doc.current
    try {
      const r = await api<RunResult>('/pipelines/run', { tenant, method: 'POST', body: JSON.stringify({ graph: toGraph(nodes, edges), node_id: nodeId ?? null }) })
      if (at !== doc.current) return
      // an AI plan is untrusted output: one that doesn't fit the step schema is neither shown nor kept
      const bad = Object.values(r.nodes).map((x) => (x.plan ? planError(x.plan) : null)).find(Boolean)
      if (bad) { setError(invalid(bad)); setResult(null); return }
      setResult(r)
      if (r.result) { const got = r.result.columns; setColumns((c) => [...new Set([...c, ...got])]) }
      // an AI step's plan is kept with the pipeline, so reruns and CSV exports reuse it without asking the AI again
      setNodes((ns) => ns.map((n) => { const st = r.nodes[n.id]; return { ...n, data: { ...n.data, status: st, config: st?.plan ? { ...n.data.config, plan: st.plan } : n.data.config } } }))
      if (Object.values(r.nodes).some((x) => x.plan)) setSaved(false)
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  const save = async (): Promise<string | null> => {
    setBusy(true); setSaving(true); setError(null)
    const at = doc.current
    try {
      const body = JSON.stringify({ name: name.trim() || '새 파이프라인', graph: toGraph(nodes, edges), row_version: current ? version.current : null })
      const p = current ? await api<Pipeline>(`/pipelines/${current}`, { tenant, method: 'PUT', body })
        : await api<Pipeline>('/pipelines', { tenant, method: 'POST', body })
      if (at === doc.current) { setCurrent(p.id); version.current = p.row_version; setSaved(true) }  // else another was opened by a link
      void load()
      return p.id
    } catch (err) { setError(err); return null } finally { setBusy(false); setSaving(false) }
  }
  const exportAs = async (fmt: 'csv' | 'xlsx' | 'parquet') => {
    const id = saved && current ? current : canEdit ? await save() : null
    if (!id) return
    try { await download(`/pipelines/${id}/export.${fmt}`, tenant, `${name.trim() || 'pipeline'}.${fmt}`) } catch (err) { setError(err) }
  }
  // asked fresh: this page stays open for long, and another tab or person may have stored or deleted a result since
  const resultsOf = async (id: string) => (await api<DatasetSummary[]>('/datasets', { tenant })).filter((d) => d.source.pipeline_id === id)
  const [stored, setStored] = useState<{ pipeline: string; dataset: string; again: boolean } | null>(null)
  const saveAsDataset = async () => {  // the worker runs it and keeps the result: refresh, schedule, API like any dataset
    if (!(await trusted())) return
    const id = saved && current ? current : await save()
    if (!id) return
    setBusy(true); setError(null)
    try {
      const old = (await resultsOf(id))[0]
      if (old) await api(`/datasets/${old.id}/refresh`, { tenant, method: 'POST' })
      const d = old ?? await api<{ id: string }>('/datasets', { tenant, method: 'POST', body: JSON.stringify({ pipeline_id: id, name: `${name.trim() || '파이프라인'} 결과`.slice(0, 100) }) })
      setStored({ pipeline: id, dataset: d.id, again: !!old })
      void sources()
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  const remove = async () => {
    if (!current) return
    try {
      const made = (await resultsOf(current)).map((d) => `'${d.name}'`).join(', ')
      const body = made ? `이 파이프라인으로 만든 ${made} 데이터셋은 남지만, 더 이상 자동으로 갱신되지 않아요. 원본 데이터는 그대로예요.` : '원본 데이터는 그대로예요.'
      if (!(await ask({ title: `'${name}' 파이프라인을 지울까요?`, body, ok: '삭제', tone: 'danger' }))) return
      await api(`/pipelines/${current}`, { tenant, method: 'DELETE' }); void open(null, true); void load()
    } catch (err) { setError(err) }
  }
  // without dragging: a block's inputs are picked from a list, and the block is removed with a button
  const removeBlock = (id: string) => {
    setNodes((ns) => ns.filter((n) => n.id !== id)); setEdges((es) => es.filter((e) => e.source !== id && e.target !== id))
    setPicked(null); setSaved(false)
  }
  const pickBlock = (id: string) => { setNodes((ns) => ns.map((n) => ({ ...n, selected: n.id === id }))); setPicked(id); setClosedFor(null) }
  const nodeName = (id: string) => {
    const n = nodes.find((x) => x.id === id)
    if (!n) return '?'
    const same = nodes.filter((x) => x.data.type === n.data.type)
    return `${KINDS[n.data.type].label}${same.length > 1 ? ` ${same.indexOf(n) + 1}` : ''}`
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
  const waiting = conns.filter((c) => c.kind !== 'postgres' && c.kind !== 'webhook_out' && !datasets.some((d) => d.connection_id === c.id && d.version_id))
  const apiConns = waiting.filter((c) => c.dataset)
  const listConns = waiting.filter((c) => !c.dataset)  // files, documents, caches: their list can be seen, but no dataset is made from them
  const connRow = (c: (typeof conns)[number]) => {
    const [does, why] = !live.has(c.id) ? ['연결 확인', '연결 확인이 끝나야 쓸 수 있어요'] : c.dataset && canEdit ? ['가져오기', '데이터를 데이터셋으로 먼저 가져와요'] : ['보기', '무엇이 있는지 목록을 봐요']
    return (
      <button key={c.id} className={rowBtn} title={`${c.name} · ${why}`} onClick={() => navigate(live.has(c.id) ? `/app/data?connection=${c.id}` : '/app/sources')}>
        <Icon name="link" className="size-3.5 shrink-0 text-sub" /><span className="min-w-0 flex-1 truncate">{c.name}</span>
        <span className="shrink-0 text-[12px] font-semibold text-primary-text">{does}</span></button>
    )
  }
  const rowBtn = 'flex min-h-9 w-full min-w-0 items-center gap-2 rounded-lg px-2 text-left text-[13px] text-body transition-colors hover:bg-grey-100 disabled:pointer-events-none disabled:opacity-40 pointer-coarse:min-h-11'
  const rows = result?.result
  const ariaEdges = edges.map((e) => ({ ...e, ...EDGE, ariaLabel: `${nodeName(e.source)}에서 ${nodeName(e.target)}(으)로 연결` }))
  const ariaNodes = nodes.map((n) => ({ ...n, ariaLabel: `${nodeName(n.id)}, ${summary(n.data)}` }))

  const inputs = (st: Step): ('left' | 'right' | null)[] => KINDS[st.data.type].inputs === 0 ? [] : st.data.type === 'join' ? ['left', 'right'] : [null]
  const others = (st: Step) => nodes.filter((n) => n.id !== st.id && n.data.type !== 'output').map((n) => ({ value: n.id, label: nodeName(n.id) }))
  const panel = (st: Step) => (
    <>
      <header className="grid gap-1 border-b border-grey-100 p-4">
        <div className="flex min-w-0 items-center gap-2"><Icon name={KINDS[st.data.type].icon} className="size-4 shrink-0 text-primary" /><h2 className="min-w-0 truncate text-[15px] font-bold text-ink">{KINDS[st.data.type].label}</h2></div>
        <p className="text-[12px] leading-relaxed text-sub">{KINDS[st.data.type].about}</p>
      </header>
      <div className="grid min-w-0 gap-3 p-4">
        {st.data.status?.state === 'error' && <p className="rounded-xl border border-err/20 bg-err-weak px-3 py-2 text-[13px] leading-relaxed text-err">오류: {st.data.status.message}</p>}
        {st.data.type === 'union'
          ? <div className="grid gap-1.5">
              <p className="text-[13px] font-semibold text-body">입력 블록</p>
              {edges.filter((e) => e.target === st.id).map((e) => (
                <div key={e.id} className="flex items-center justify-between gap-2 rounded-lg bg-grey-50 px-3 py-1.5 text-[13px]">{nodeName(e.source)}
                  <button className={btn('grey', 'sm')} disabled={!canEdit} aria-label={`${nodeName(e.source)} 입력 빼기`}
                    onClick={() => { setEdges((es) => es.filter((x) => x.id !== e.id)); setSaved(false) }}>빼기</button></div>
              ))}
              <Select label="입력 추가" size="sm" value="" placeholder="입력 추가" disabled={!canEdit}
                options={others(st).filter((o) => !edges.some((e) => e.target === st.id && e.source === o.value))}
                onChange={(source) => onConnect({ source, target: st.id, sourceHandle: null, targetHandle: null })} />
            </div>
          : inputs(st).map((h) => {
            const label = h === 'left' ? '왼쪽 입력' : h === 'right' ? '오른쪽 입력' : '입력 블록'
            return (
              <div key={h ?? 'in'} className="grid gap-1 text-[13px] font-semibold text-body">{label}
                <Select label={label} size="sm" disabled={!canEdit} placeholder="고르세요"
                  value={edges.find((e) => e.target === st.id && (e.targetHandle ?? null) === h)?.source ?? ''} options={others(st)}
                  onChange={(source) => onConnect({ source, target: st.id, sourceHandle: null, targetHandle: h })} />
              </div>
            )
          })}
        <Config key={st.id} id={st.id} data={st.data} tenant={tenant} columns={columns} disabled={!canEdit} onSet={setConfig} source={upstream(st.id)} />
        <button className={`${btn('grey', 'sm')} w-full`} disabled={busy} onClick={() => void run(st.id)}>{busy ? '실행 중…' : '이 블록까지 미리보기'}</button>
        {canEdit && <button className={`${btn('danger', 'sm')} w-full`} onClick={() => removeBlock(st.id)}><Icon name="trash" />블록 삭제</button>}
      </div>
    </>
  )

  return (
    <div className="grid min-w-0 gap-6">
      {confirmEl}
      <Dialog open={sharing} onClose={() => setSharing(false)} title="직접 쓴 내용도 링크에 담겨요">
        <p className="text-[16px] leading-relaxed text-body">링크를 받은 사람은 아래 내용을 그대로 볼 수 있어요. 이름이나 전화번호가 있으면 비우고 복사해 주세요.</p>
        <TypedList items={typed} />
        <div className={dialogFooter}>
          <button className={`${btn('primary', 'lg')} col-span-2`} onClick={() => void copyRecipe(true)}>값을 비우고 복사</button>
          <button className={btn('grey', 'lg')} onClick={() => setSharing(false)}>취소</button>
          <button className={btn('grey', 'lg')} onClick={() => void copyRecipe()}>그대로 복사</button>
        </div>
      </Dialog>
      <PageTitle title="데이터 가공" sub="연결된 DB와 데이터셋을 블록으로 이어, 목적에 맞는 결과 데이터로 뽑아내요." />
      <ErrorBox error={error} action={errorCode(error) === 'VAL.EXPORT_TOO_LARGE' && <button className={btn('grey', 'sm')} onClick={() => { setError(null); void exportAs('csv') }}>CSV로 받기</button>} />
      {models && models.credits === 0 && models.free.left <= LOW && !models.providers.some((p) => p.source === 'workspace') && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-primary/15 bg-primary/5 px-4 py-3">
          <p className="min-w-0 flex-1 text-[14px] text-body">이번 달 AI 사용 횟수가 <b className="font-semibold tabular-nums text-ink">{models.free.left.toLocaleString('ko-KR')}</b>회 남았어요. 다 쓰면 다음 달 1일에 다시 채워지고, AI 키를 넣으면 이어서 쓸 수 있어요.</p>
          <button className={btn('grey', 'sm')} onClick={() => navigate('/app/billing')}>사용량 보기</button>
        </div>
      )}

      <div role="toolbar" aria-label="파이프라인" className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-[var(--radius-card)] border border-grey-200 bg-white p-2.5">
        <div className="flex min-w-0 flex-[1_1_360px] flex-wrap items-center gap-2">
          <Select label="저장된 파이프라인" size="sm" className="w-full min-w-0 sm:w-52" value={current ?? ''} disabled={busy || items === null}
            placeholder={items === null ? '불러오는 중…' : items.length ? '저장된 파이프라인' : '저장된 파이프라인 없음'}
            options={(items ?? []).map((p) => ({ value: p.id, label: p.name }))}
            onChange={(v) => void open(items?.find((p) => p.id === v) ?? null)} />
          <input aria-label="파이프라인 이름" className={`${inputSm} min-w-0 flex-1 font-semibold sm:max-w-72`} value={name} maxLength={80} disabled={busy || !canEdit}
            onChange={(e) => { setName(e.target.value); setSaved(false) }} />
          {!saved && canEdit && nodes.length > 0 && <Chip tone="warn">저장 안 됨</Chip>}
          <button className={btn('grey', 'sm')} disabled={busy} onClick={() => void open(null)}><Icon name="plus" />새로 만들기</button>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Menu label="내보내기" icon="download">
            <button data-item className={item} disabled={nodes.length === 0} onClick={() => { if (typedIn(toGraph(nodes, edges)).length) setSharing(true); else void copyRecipe() }}
              title="블록 구성과 블록에 쓴 내용이 링크에 담겨요. 데이터 행은 담기지 않아요."><Icon name="link" />레시피 링크 복사</button>
            <button data-item className={item} disabled={busy || !hasOutput} onClick={() => void exportAs('csv')}><Icon name="download" />CSV로 받기</button>
            <button data-item className={item} disabled={busy || !hasOutput} onClick={() => void exportAs('xlsx')}><Icon name="download" />Excel로 받기</button>
            <button data-item className={item} disabled={busy || !hasOutput} onClick={() => void exportAs('parquet')}
              title="분석 도구용 파일이에요. 엑셀로는 열 수 없어요."><Icon name="download" />Parquet로 받기</button>
            {canEdit && <button data-item className={item} disabled={busy || !hasOutput} onClick={() => void saveAsDataset()}><Icon name="table" />{out ? '결과 데이터셋 다시 만들기' : '데이터셋으로 저장'}</button>}
          </Menu>
          {current && canEdit && <Menu label="더 보기" icon="menu">
            <button data-item className={`${item} text-err`} onClick={() => void remove()}><Icon name="trash" />파이프라인 삭제</button>
          </Menu>}
          {canEdit && <button className={btn('grey', 'sm')} disabled={busy || (saved && !!current)} onClick={() => void save()}>{saved && current ? '저장됨' : '저장'}</button>}
          <button className={`${btn('primary', 'sm')} min-w-20`} disabled={busy || !hasOutput} onClick={() => void run()}
            title={hasOutput ? undefined : "'최종 결과' 블록이 있어야 실행할 수 있어요"}>{busy ? '실행 중…' : '실행'}</button>
        </div>
      </div>
      <p role="status" className="sr-only">{busy ? '실행 중이에요' : result ? (result.result ? `실행 완료, 전체 ${result.result.total}행` : "실행 실패, '오류'가 표시된 블록의 설정을 확인하세요") : ''}</p>

      <div role="status">{stored && stored.pipeline === current && (
        <p className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-card)] border border-grey-200 bg-grey-50 px-4 py-3 text-[14px] leading-relaxed text-body last:mb-0">
          {stored.again ? '이미 만든 결과 데이터셋을 새로 채우고 있어요.' : '결과를 데이터셋으로 만들고 있어요.'}
          <button className={btn('grey', 'sm')} onClick={() => navigate(`/app/data?dataset=${stored.dataset}`)}>데이터셋 보기</button>
        </p>
      )}{recipe && (
        <p className="rounded-[var(--radius-card)] border border-grey-200 bg-grey-50 px-4 py-3 text-[14px] leading-relaxed text-body">
          {recipe === 'opened' ? '링크로 받은 레시피를 열었어요. 아직 저장되지 않았어요. 블록과 SQL을 확인한 뒤 실행하거나 저장해 주세요. 이 워크스페이스에 없는 데이터를 쓰는 블록은 실행할 때 찾을 수 없다고 나와요.'
            : recipe === 'bad' ? '레시피 링크를 읽지 못했어요. 링크가 잘렸는지 확인해 주세요.'
            : '레시피 링크를 복사했어요. 블록 구성만 담기고 데이터 행은 담기지 않아요. 받는 사람은 자기 권한으로만 실행할 수 있어요.'}
          {recipe === 'copied' && (apiDocs
            ? <span className="mt-2 flex flex-wrap items-center gap-2">결과 데이터의 API 문서 주소도 함께 복사했어요.
                <button className={btn('grey', 'sm')} onClick={() => navigate(apiDocs.slice(window.location.origin.length))}>API 문서 열기</button></span>
            : <span className="mt-2 block">결과를 '데이터셋으로 저장'하면 API 문서(Swagger) 주소도 함께 드려요.</span>)}
        </p>
      )}{foreign.length > 0 && (
        <div className="mt-2 rounded-[var(--radius-card)] border border-grey-200 bg-white px-4 py-3">
          <p className="text-[14px] font-semibold">링크에서 온 내용이에요. 실행하기 전에 확인해 주세요.</p>
          <TypedList items={foreign} />
        </div>
      )}</div>

      {nodes.length === 0 && !current && items && items.length > 0 && (
        <section inert={saving} aria-labelledby="saved-pipelines" className="overflow-hidden rounded-[var(--radius-card)] border border-grey-200 bg-white">
          <h2 id="saved-pipelines" className="border-b border-grey-200 bg-grey-50 px-4 py-2 text-[13px] font-semibold text-body">저장한 파이프라인 <span className="tabular-nums text-sub">{items.length}</span></h2>
          <ul className="max-h-[300px] divide-y divide-grey-100 overflow-y-auto">
            {items.map((p) => {
              const made = datasets.find((d) => d.source.pipeline_id === p.id)
              return (
                <li key={p.id}><button className="flex min-h-14 w-full items-center gap-4 px-4 py-2 text-left transition-colors hover:bg-grey-50" onClick={() => void open(p)}>
                  <Icon name="layers" className="size-[18px] shrink-0 text-sub" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[15px] font-semibold text-ink" title={p.name}>{p.name}</span>
                    <span className="block truncate text-[13px] tabular-nums text-sub">{made ? `결과 '${made.name}'${made.row_count != null ? ` ${made.row_count.toLocaleString('ko-KR')}행` : ''}` : '저장한 결과 없음'}</span>
                  </span>
                  <span className="shrink-0 text-[13px] text-sub max-sm:hidden">{ago(p.updated_at)} 고침</span>
                  <Icon name="chevron" className="size-4 shrink-0 text-grey-400" />
                </button></li>
              )
            })}
          </ul>
        </section>
      )}

      {/* 3 columns only from xl: next to the 256px app sidebar, lg leaves too little room for the canvas */}
      <div inert={saving} className="grid min-w-0 gap-3 lg:grid-cols-[208px_minmax(0,1fr)] xl:grid-cols-[216px_minmax(0,1fr)_300px]">
        <aside aria-label="블록" className="grid min-w-0 content-start divide-y divide-grey-100 rounded-[var(--radius-card)] border border-grey-200 bg-white">
          <div className="grid min-w-0 gap-1 p-3">
            <StepHead n={1}>데이터 고르기</StepHead>
            {liveSets.length === 0 && pgConns.length === 0 && waiting.length === 0 && <p className="px-2 text-[12px] leading-relaxed text-sub">지금 연결된 데이터가 없어요. '데이터 연결'에서 연결 확인을 먼저 해 주세요.</p>}
            {liveSets.map((d) => (
              <button key={d.id} disabled={!canEdit} className={rowBtn} title={d.name} onClick={() => add('source.dataset', { dataset_id: d.id, label: d.name })}>
                <Icon name="table" className="size-3.5 shrink-0 text-sub" /><span className="min-w-0 truncate">{d.name}</span></button>
            ))}
            {pgConns.map((c) => (
              <button key={c.id} disabled={!canEdit} className={rowBtn} title={c.name} onClick={() => add('source.table', { connection_id: c.id, label: c.name })}>
                <Icon name="db" className="size-3.5 shrink-0 text-sub" /><span className="min-w-0 truncate">{c.name}</span></button>
            ))}
            {apiConns.length > 0 && <p className="mt-2 px-2 text-[12px] font-semibold text-sub">가져오기가 필요한 연결</p>}
            {apiConns.map(connRow)}
            {listConns.length > 0 && <p className="mt-2 px-2 text-[12px] font-semibold text-sub">목록 보기만 돼요</p>}
            {listConns.map(connRow)}
          </div>
          <div className="grid min-w-0 gap-1 p-3">
            <StepHead n={2}>가공하기</StepHead>
            <button disabled={!canEdit} className={`${btn('weak', 'sm')} w-full`} onClick={() => add('ai')}><Icon name="spark" />AI 가공</button>
            <details className="group">
              <summary className="flex min-h-9 cursor-pointer list-none items-center justify-between rounded-lg px-2 text-[12px] font-semibold text-sub hover:bg-grey-100 pointer-coarse:min-h-11">다른 옵션 <Icon name="chevron" className="size-4 transition-transform group-open:rotate-90" /></summary>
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

        <div className="h-[420px] min-w-0 overflow-hidden rounded-[var(--radius-card)] border border-grey-200 bg-grey-50 sm:h-[520px]">
          {nodes.length === 0 ? (
            <div className="grid h-full place-items-center overflow-auto p-4">
              <Empty icon="layers" title="왼쪽에서 쓸 데이터를 하나 고르세요"
                body="데이터를 고르면 'AI 가공'과 '최종 결과'가 자동으로 이어져요. 원하는 결과를 말로 적고 실행만 누르면 돼요. 휴대폰에서는 끌어서 잇는 대신 블록 설정에서 입력 블록을 골라요." />
            </div>
          ) : (
            <ReactFlow nodes={ariaNodes} edges={ariaEdges} nodeTypes={nodeTypes} ariaLabelConfig={ARIA} fitView fitViewOptions={FIT} proOptions={PRO}
              onNodesChange={nodesChange} onEdgesChange={edgesChange}
              onConnect={onConnect} nodesConnectable={canEdit} nodesDraggable={canEdit}
              onSelectionChange={selectionChange} deleteKeyCode={canEdit && active && !typing ? DELETE_KEYS : null}>
              <Background gap={20} />
              <Controls showInteractive={false} />
            </ReactFlow>
          )}
        </div>

        <aside aria-label="블록 설정" className="grid min-w-0 content-start rounded-[var(--radius-card)] border border-grey-200 bg-white lg:col-span-2 xl:col-span-1 xl:max-h-[520px] xl:overflow-y-auto">
          {!sel || !wide ? (
            <div className="grid gap-2 p-4">
              <h2 className="text-[13px] font-semibold text-ink">{nodes.length ? '데이터가 지나는 순서' : '블록 설정'}</h2>
              {nodes.length > 0 && (
                <ol className="-mx-2">
                  {[...nodes].sort((a, b) => a.position.x - b.position.x || a.position.y - b.position.y).map((n) => {
                    const st = n.data.status
                    return (
                      <li key={n.id}><button className="flex min-h-11 w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-grey-50" onClick={() => pickBlock(n.id)}>
                        <Icon name={KINDS[n.data.type].icon} className="size-4 shrink-0 text-sub" />
                        <span className="min-w-0 flex-1"><span className="block truncate text-[13px] font-semibold text-ink">{nodeName(n.id)}</span><span className="block truncate text-[12px] text-sub">{summary(n.data)}</span></span>
                        {st && <span className={`shrink-0 text-[12px] font-semibold tabular-nums ${st.state === 'ok' ? 'text-ok' : st.state === 'error' ? 'text-err' : 'text-sub'}`}>{st.state === 'ok' ? `${(st.rows ?? 0).toLocaleString('ko-KR')}행` : st.state === 'error' ? '오류' : '건너뜀'}</span>}
                      </button></li>
                    )
                  })}
                </ol>
              )}
              <p className="text-[13px] leading-relaxed text-sub">블록을 누르면 {wide ? '여기서' : '창이 열려'} 설정해요. 블록끼리는 오른쪽 점을 다음 블록 왼쪽 점으로 끌어 잇거나, 블록 설정의 '입력 블록'에서 골라요.</p>
              {sel && !wide && <button className={btn('grey', 'sm')} onClick={() => setClosedFor(null)}>{KINDS[sel.data.type].label} 설정 열기</button>}
            </div>
          ) : panel(sel)}
        </aside>
      </div>
      {!wide && sel && <Dialog open={closedFor !== sel.id} onClose={() => setClosedFor(sel.id)} title={`${KINDS[sel.data.type].label} 설정`}>{panel(sel)}</Dialog>}

      {result && (
        <section aria-label="미리보기" className="min-w-0 rounded-[var(--radius-card)] border border-grey-200 bg-white p-4 md:p-5">
          <header className="mb-3 flex flex-wrap items-center gap-2">
            <h2 className="text-[16px] font-semibold tracking-tight text-ink">미리보기</h2>
            <Chip tone="grey">{KINDS[nodes.find((n) => n.id === result.target)?.data.type ?? 'output'].label}</Chip>
            {canEdit && (saved && current ? <Chip tone="grey">저장됨</Chip> : <Chip tone="warn">저장되지 않은 변경</Chip>)}
            {rows && <span className="ml-auto text-[13px] tabular-nums text-sub">전체 {rows.total.toLocaleString('ko-KR')}행 중 {rows.rows.length.toLocaleString('ko-KR')}행 · 열 {rows.columns.length}개</span>}
          </header>
          {rows?.truncated && <p className="mb-3 rounded-xl border border-grey-200 bg-grey-50 px-4 py-3 text-[14px] text-body"><b className="font-semibold text-ink">원본의 일부만 계산했어요.</b> 행 수와 합계, CSV·Excel 파일은 전체 데이터의 값이 아닐 수 있어요.</p>}
          {!rows ? <p className="rounded-xl bg-err-weak px-4 py-3 text-[14px] text-err">앞 단계에서 오류가 나서 결과가 없어요. '오류'가 표시된 블록을 눌러 설정을 확인하세요.</p>
            : rows.rows.length === 0 ? <Empty icon="search" title="조건에 맞는 행이 없어요" body="필터 조건을 넓히거나 앞 단계의 설정을 확인해 보세요." /> : <Preview rows={rows} />}
        </section>
      )}
    </div>
  )
}

// memo: the table only changes with a new run, not on every frame while blocks are dragged
const Preview = memo(function Preview({ rows }: { rows: NonNullable<RunResult['result']> }) {
  // right-align and tabular-figure columns whose every value reads as a number ("1,234" included)
  const numCols = new Set(rows.columns.filter((c) => rows.rows.some((r) => r[c] != null) && rows.rows.every((r) => r[c] == null || toNum(r[c]) !== null)))
  return (
    <div tabIndex={0} role="region" aria-label="미리보기 표" className="max-h-[440px] max-w-full overflow-auto overscroll-x-contain rounded-xl border border-grey-200">
      <table className="data-table">
        <caption className="sr-only">실행 결과 미리보기</caption>
        <thead>
          <tr>{rows.columns.map((c) => <th key={c} scope="col" title={c} className={`max-w-[240px] truncate ${numCols.has(c) ? 'num' : ''}`}>{c}</th>)}</tr>
        </thead>
        <tbody>{rows.rows.map((r, i) => (
          <tr key={i}>{rows.columns.map((c) => (
            <td key={c} className={`max-w-[240px] truncate ${numCols.has(c) ? 'num' : ''}`}><ValueCell v={r[c]} num /></td>
          ))}</tr>
        ))}</tbody>
      </table>
    </div>
  )
})

function TypedList({ items }: { items: { label: string; text: string }[] }) {
  return (
    <ul className="mt-2 max-h-60 space-y-2 overflow-y-auto" tabIndex={0} aria-label="블록에 쓴 내용">
      {items.map((x, i) => <li key={i} className="text-[14px]"><span className="text-sub">{x.label}</span>
        <pre className="mt-0.5 whitespace-pre-wrap break-words rounded-lg bg-grey-50 px-3 py-2 font-mono text-[13px]">{x.text}</pre></li>)}
    </ul>
  )
}

function StepHead({ n, children }: { n: number; children: string }) {
  return (
    <h2 className="mb-1 flex items-center gap-2 px-2 text-[13px] font-semibold text-ink">
      <span aria-hidden="true" className="grid size-5 shrink-0 place-items-center rounded-md bg-grey-100 text-[12px] font-bold tabular-nums text-body">{n}</span>{children}
    </h2>
  )
}
