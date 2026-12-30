import { useSyncExternalStore } from 'react'
import type { components } from '../../../../../packages/types/api'
import { navigate } from '../../lib/nav'
import type { Tone } from '../../lib/ui'

// The API's shapes (packages/types, generated). Ids and lists that have a default on input are always there in answers.
type S = components['schemas']
export type Property = S['Property'] & { id: string }
export type Rule = S['Rule'] & { id: string }
export type ObjectType = Omit<S['ObjectType'], 'id' | 'properties' | 'rules'> & { id: string; properties: Property[]; rules: Rule[] }
export type LinkType = S['LinkType'] & { id: string }
export type RuleProposal = { object_type_id: string; rule: Rule }
export type Definition = { object_types: ObjectType[]; link_types: LinkType[] }
export type Item = Omit<S['Item'], 'proposed' | 'final'> & { proposed: Value; final: Value | null }
export type Value = ObjectType | LinkType | RuleProposal
export type Validation = S['Validation']
export type Draft = Omit<S['DraftOut'], 'definition' | 'items'> & { definition: Definition; items: Item[] }
export type Published = Omit<S['OntologyOut'], 'definition'> & { definition: Definition | null }
export type Binding = S['Binding']
export type Version = S['VersionOut']
export type Run = Omit<S['RunOut'], 'result'> & { result: ExtractResult | null }
export type ExtractResult = {
  draft_id?: string; proposed?: number; skipped?: { name: string; error_code: string; error_message?: string }[]; stale?: boolean
  ai?: { calls: number; error_code: string | null; not_sent: string[] }
}
export type Obj = S['ObjectOut']
export type ObjPage = S['ObjectPage']
export type ObjDetail = S['ObjectDetail']
export type LinkRef = S['LinkRef']
export type LinkedPage = S['LinkedPage']
export type Kind = Item['kind']

/** Without a name property the API's title is the key as it goes in a URL (A~21 for A/1): shown as people wrote it. */
export const titleOf = (x: Obj) => x.title !== x.key ? x.title : x.key.split('|').map((k) => k.replaceAll('~2', '/').replaceAll('~1', '|').replaceAll('~0', '~')).join(' · ')

export const num = (n: number) => n.toLocaleString('ko-KR')
export const active = (r: Run) => !['COMPLETED', 'FAILED', 'CANCELLED'].includes(r.state)

/** One thing to decide or change: a proposal, or something that is in the draft without one (published before). */
export type Entry = { id: string; kind: Kind; value: Value; item?: Item; state: Item['state'] | 'KEPT' }
export const STATE: Record<Entry['state'], [string, Tone]> = {
  PROPOSED: ['결정 전', 'blue'], ACCEPTED: ['승인함', 'ok'], EDITED: ['고쳐서 승인함', 'ok'], REJECTED: ['거절함', 'grey'],
  SUPERSEDED: ['바뀜', 'grey'], KEPT: ['이미 쓰는 중', 'grey'],
}

export const isRule = (v: Value): v is RuleProposal => 'rule' in v
export const isLink = (v: Value): v is LinkType => 'from_id' in v
export const labelOf = (v: Value) => (isRule(v) ? v.rule.label : v.label)
const idOf = (v: Value) => (isRule(v) ? v.rule.id : v.id)

/** What the draft holds now for this id. An accepted object may have gained rules since, so edits start from here. */
function current(d: Definition, kind: Kind, id: string): Value | undefined {
  if (kind === 'object') return d.object_types.find((o) => o.id === id)
  if (kind === 'link') return d.link_types.find((l) => l.id === id)
  const o = d.object_types.find((x) => x.rules.some((r) => r.id === id))
  return o && { object_type_id: o.id, rule: o.rules.find((r) => r.id === id)! }
}

export function entries(d: Draft, kind: Kind): Entry[] {
  const of = d.items.filter((i) => i.kind === kind).map((item): Entry => {
    const id = idOf(item.proposed)
    return { id, kind, item, state: item.state, value: current(d.definition, kind, id) ?? item.final ?? item.proposed }
  })
  const have = new Set(of.map((e) => e.id))
  const kept = kind === 'object' ? d.definition.object_types : kind === 'link' ? d.definition.link_types : []
  return [...of, ...kept.filter((v) => !have.has(v.id)).map((value): Entry => ({ id: value.id, kind, value, state: 'KEPT' }))]
}

/** The objects a link or rule needs that are not approved yet, by name. */
export function waitsFor(d: Draft, v: Value): string[] {
  const need = isRule(v) ? [v.object_type_id] : isLink(v) ? [...new Set([v.from_id, v.to_id])] : []
  return need.filter((id) => !d.definition.object_types.some((o) => o.id === id)).map((id) => objectName(d, id))
}
export function objectName(d: Draft, id: string): string {
  const o = d.definition.object_types.find((x) => x.id === id) ?? d.items.find((i) => i.kind === 'object' && idOf(i.proposed) === id)?.proposed
  return o ? labelOf(o) : '알 수 없는 객체'
}

const prop = (o: ObjectType, column: string) => o.properties.find((p) => p.source_column === column)?.label ?? column
export const keyText = (o: ObjectType) => o.key.map((c) => prop(o, c)).join(' + ')

/** Why it was proposed, only from what the API reports. Shares are rounded down, so 100% means every row. */
export function reasons({ item, value }: Entry): string[] {
  if (!item) return []
  const e = item.evidence, out: string[] = []
  const share = (n: number, of: number) => (of ? ` (${Math.floor((n / of) * 100)}%)` : '')
  if (item.kind === 'object') {
    const o = value as ObjectType, first = item.proposed as ObjectType
    if (e.dataset) out.push(`'${e.dataset}' 데이터셋${e.rows != null ? ` ${num(e.rows)}행` : ''}에서 찾았어요.`)
    if (first.key.length && e.key_checked_rows) out.push(`${num(e.key_checked_rows)}행을 모두 봤더니 '${keyText({ ...o, key: first.key })}' 값이 비어 있지도, 겹치지도 않았어요.`)
    if (!first.key.length) out.push('하나씩 구분할 수 있는 열을 찾지 못했어요. 직접 골라 주세요.')
    if (e.other_keys?.length) out.push(`구분하는 열로 쓸 수 있는 다른 후보: ${e.other_keys.map((c) => prop(o, c)).join(', ')}`)
    if (e.truncated) out.push('원본의 일부 행만 가져온 데이터예요.')
    if (e.not_object) out.push(`AI 의견: 객체가 아닐 수도 있어요. ${e.not_object}`)
  } else if (item.kind === 'link') {
    if (e.by) out.push({ foreign_key: '원본 DB에 두 표가 이어져 있다고 등록돼 있어요.', name: '두 데이터셋의 열 이름이 서로 맞아요.', values: '열 이름은 다르지만 두 열에 같은 값이 들어 있어요.' }[e.by])
    if (e.rows != null && e.matched != null) out.push(`값이 있는 ${num(e.rows)}행 중 ${num(e.matched)}행이 상대를 찾았어요${share(e.matched, e.rows)}.`)
    if (e.verified === false) out.push('원본을 전부 가져왔는지 확인되지 않아, 이 숫자는 아직 확실하지 않아요.')
  } else {
    if (e.rows != null && e.broken != null) out.push(e.broken ? `${num(e.rows)}행 중 ${num(e.broken)}행이 이 규칙에 맞지 않아요.` : `${num(e.rows)}행이 모두 이 규칙에 맞아요.`)
    if (e.truncated) out.push('원본의 일부 행만 가져온 데이터예요.')
  }
  if (e.ai) out.push(item.kind === 'rule' ? 'AI가 제안했어요.' : 'AI가 이름이나 설명을 다듬었어요.')
  return out
}

export const SEVERITY: Record<Rule['severity'], [string, Tone]> = { info: ['참고', 'grey'], warn: ['주의', 'warn'], block: ['꼭 확인', 'err'] }
export const sentence = (l: LinkType, from: string, to: string) =>
  `${from} 하나는 ${to} 하나와 이어져요. ${to} 하나에는 ${from} ${l.cardinality === '1:1' ? '하나만 이어져요' : '여러 개가 이어질 수 있어요'}.`

export type Change = { what: '새로 생겨요' | '바뀌어요' | '빠져요'; kind: '객체' | '관계'; label: string }
/** What publishing changes, compared by id with what is published now. */
export function changes(now: Definition | null, next: Definition): Change[] {
  const compare = (kind: Change['kind'], a: { id: string; label: string }[], b: { id: string; label: string }[]): Change[] => [
    ...b.filter((x) => !a.some((y) => y.id === x.id)).map((x) => ({ what: '새로 생겨요' as const, kind, label: x.label })),
    ...b.filter((x) => { const y = a.find((z) => z.id === x.id); return y && JSON.stringify(y) !== JSON.stringify(x) }).map((x) => ({ what: '바뀌어요' as const, kind, label: x.label })),
    ...a.filter((x) => !b.some((y) => y.id === x.id)).map((x) => ({ what: '빠져요' as const, kind, label: x.label })),
  ]
  return [...compare('객체', now?.object_types ?? [], next.object_types), ...compare('관계', now?.link_types ?? [], next.link_types)]
}

// The screen's place (view, object kind, object, search) lives in the query, so back and shared links work.
const subscribe = (f: () => void) => { window.addEventListener('popstate', f); return () => window.removeEventListener('popstate', f) }
export function usePlace() {
  const q = new URLSearchParams(useSyncExternalStore(subscribe, () => window.location.search))
  return { view: q.get('view'), type: q.get('type'), key: q.get('key'), by: q.get('by'), q: q.get('q'), issue: q.get('issue') }
}
export function go(place: Record<string, string>) {
  const q = new URLSearchParams(place).toString()
  navigate(`/app/ontology${q ? `?${q}` : ''}`)
}

// Phones swipe a row of cards sideways (the next one peeks in); from sm on they stack or sit in a grid.
export const swipe = 'no-scrollbar grid gap-3 max-sm:-mx-4 max-sm:snap-x max-sm:snap-mandatory max-sm:scroll-px-4 max-sm:auto-cols-[86%] max-sm:has-[>:only-child]:auto-cols-[100%] max-sm:grid-flow-col max-sm:items-start max-sm:overflow-x-auto max-sm:px-4 max-sm:py-1 max-sm:*:snap-start'
