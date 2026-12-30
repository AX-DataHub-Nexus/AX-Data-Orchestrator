import type { Connection, DatasetSummary } from './api'
import type { Pipeline } from '../components/pipelines/model'
import { ago, freshness, JOB, resultText, STATE } from './labels'
import type { Tone } from './ui'

// Where the workspace's data comes from and where it ends up: connection -> data -> pipeline -> result. Built only from
// records the API returned; nothing is guessed. A list that could not be read is null, so it is never drawn as empty.
export type FlowNode = { id: string; stage: 0 | 1 | 2 | 3; name: string; note: string; status: string | null; tone: Tone; to: string; from: string[] }
export type Alert = { id: string; tone: 'err' | 'warn'; name: string; text: string; to: string; go: string }
export type Lists = { conns: Connection[] | null; sets: DatasetSummary[] | null; pipes: Pipeline[] | null }

const RANK: Record<Tone, number> = { err: 0, warn: 1, blue: 2, grey: 3, ok: 3 }

function setNode(s: DatasetSummary, now: number): FlowNode {
  const late = freshness(s, now)
  const [status, tone]: [string | null, Tone] = s.job_state && s.job_state !== 'COMPLETED' ? JOB[s.job_state] ?? [null, 'grey']
    : late ? [late, 'warn'] : s.warnings > 0 ? [`확인 ${s.warnings}`, 'warn'] : [null, 'ok']
  return { id: s.id, stage: s.source.pipeline_id ? 3 : 1, name: s.name, status, tone, to: `/app/data?dataset=${s.id}`,
    note: [s.row_count != null ? `${s.row_count.toLocaleString('ko-KR')}행` : '아직 데이터 없음', s.version_at && ago(s.version_at)].filter(Boolean).join(' · '),
    from: [s.source.pipeline_id, s.connection_id].filter((x): x is string => !!x) }
}

export function buildFlow({ conns, sets, pipes }: Lists, now: number): FlowNode[] {
  const nodes: FlowNode[] = []
  for (const c of conns ?? []) {
    if (c.preset === 'webhook_out') continue  // sends alerts out; no data comes from it
    const [status, tone] = STATE[c.state]
    nodes.push({ id: c.id, stage: 0, name: c.name, status, tone, note: c.last_test ? `${ago(c.last_test.at)} 확인` : '확인한 적 없음', to: `/app/sources?connection=${c.id}`, from: [] })
  }
  for (const s of sets ?? []) nodes.push(setNode(s, now))
  for (const p of pipes ?? []) {
    const from = new Set<string>(), names = new Set<string>()
    for (const n of p.graph.nodes) {
      if (!String(n.type).startsWith('source.')) continue
      const c = n.config, conn = String(c.connection_id ?? '')
      let id = String(c.dataset_id ?? '')
      let name = String((sets ?? []).find((s) => s.id === id)?.name ?? c.label ?? '')
      if (n.type !== 'source.dataset') {  // read straight from the database: the table stands where a dataset would
        const table = n.type === 'source.table' && c.table ? String(c.table) : null
        name = table ?? 'SQL 조회'
        id = `${conn}/${table ? `${c.schema ?? 'public'}.${table}` : `${p.id}.${n.id}`}`
        if (!nodes.some((x) => x.id === id)) nodes.push({ id, stage: 1, name, note: 'DB에서 바로 읽음', status: null, tone: 'ok', to: `/app/pipelines?id=${p.id}`, from: [conn] })
      }
      from.add(id)
      if (name) names.add(name)
    }
    nodes.push({ id: p.id, stage: 2, name: p.name, note: names.size ? `${[...names].join(', ')} 사용` : '쓰는 데이터 없음', status: null, tone: 'ok', to: `/app/pipelines?id=${p.id}`, from: [...from] })
  }
  return nodes
}

/** The first `max` of each stage, trouble first, then ordered under what they come from so the lines cross less. */
export function visibleStages(nodes: FlowNode[], max: number): FlowNode[][] {
  const out: FlowNode[][] = []
  for (const stage of [0, 1, 2, 3]) {
    const shown = nodes.filter((n) => n.stage === stage).sort((a, b) => RANK[a.tone] - RANK[b.tone]).slice(0, max)
    const prev = out.at(-1) ?? []
    const at = (n: FlowNode) => {
      const i = n.from.map((f) => prev.findIndex((p) => p.id === f)).filter((x) => x >= 0)
      return i.length ? i.reduce((a, b) => a + b, 0) / i.length : max
    }
    out.push(stage ? shown.map((n) => [at(n), n] as const).sort((a, b) => a[0] - b[0]).map(([, n]) => n) : shown)
  }
  return out
}

/** Everything up- and downstream of one node, itself included. */
export function related(nodes: FlowNode[], id: string): Set<string> {
  const walk = (next: (n: string) => string[]) => {
    const seen = new Set([id]), queue = [id]
    while (queue.length) for (const n of next(queue.pop()!)) if (!seen.has(n)) { seen.add(n); queue.push(n) }
    return seen
  }
  return new Set([...walk((x) => nodes.find((n) => n.id === x)?.from ?? []), ...walk((x) => nodes.filter((n) => n.from.includes(x)).map((n) => n.id))])
}

/** What needs a person, worst first, each with the place to fix it. */
export function buildAlerts({ conns, sets }: Lists, now: number): Alert[] {
  const out: Alert[] = []
  for (const c of conns ?? []) {
    const tone = STATE[c.state][1], at = { id: c.id, name: c.name, to: `/app/sources?connection=${c.id}`, go: '연결 보기' }
    if (tone === 'err' || tone === 'warn') out.push({ ...at, tone, text: resultText(c.state, c.last_test?.error_code) })
    else if (c.secret_expires_at) {
      const days = Math.ceil((new Date(c.secret_expires_at).getTime() - now) / 86_400_000)
      if (days <= 7) out.push({ ...at, tone: 'warn', text: days <= 0 ? '키가 만료됐어요. 새 키로 바꿔 주세요.' : `키가 ${days}일 뒤에 만료돼요. 그 전에 새 키로 바꿔 주세요.` })
    }
  }
  for (const s of sets ?? []) {
    const at = { id: s.id, name: s.name, to: `/app/data?dataset=${s.id}`, go: '데이터셋 보기' }, late = freshness(s, now)
    if (s.job_state === 'FAILED') out.push({ ...at, tone: 'err', text: s.job_error_message ?? '데이터를 가져오지 못했어요.' })
    else if (late) out.push({ ...at, tone: 'warn', text: `${late}. 새로 가져와야 최신이 돼요.` })
  }
  return out.sort((a, b) => RANK[a.tone] - RANK[b.tone])
}
