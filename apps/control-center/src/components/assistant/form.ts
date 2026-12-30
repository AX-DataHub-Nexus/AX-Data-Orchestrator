import { useState } from 'react'

// One source's connect form (server: udcp/connectform.py). Non-secret fields only: keys go through the key inputs.
export type FormField = { name: string; label: string; at: 'path' | 'query' | 'meta'; required: boolean; pattern: string | null; options: [string, string][] | null; help: string; value: string; raw: boolean; filled?: boolean }
export type Form = { source: string; access: 'api' | 'crawl' | 'guide'; path: string; fields: FormField[]; page_param: string; note: string; guide: string[]; links: { label: string; url: string }[]; name_by?: string[] }
export type Values = Record<string, string>

// A plain path form: older saved cards (a tested sample) and research drafts without a derived form
export const pathForm = (path: string, records = '', page = ''): Form => ({
  source: '', access: 'api', path: '{path}', page_param: page, note: '', guide: [], links: [], fields: [
    { name: 'path', label: '가져올 경로', at: 'path', required: true, pattern: '^/[^\\s#]{0,299}$', options: null, help: '기본 주소 뒤에 붙는 경로와 조건(GET). 예: /v1/items?page=1', value: path, raw: true },
    { name: 'records_path', label: '목록 위치', at: 'meta', required: false, pattern: '^[A-Za-z0-9_.-]{0,100}$', options: null, help: '비우면 자동으로 찾아요.', value: records, raw: false }],
})

const rx = (p: string) => { try { return new RegExp(p) } catch { return null } }

// Same rules and wording as connectform._ok
export function fieldError(f: FormField, raw: string | undefined): string | null {
  const v = (raw ?? '').trim()
  if (!v) return f.required ? `${f.label}을(를) 입력해 주세요.` : null
  if (v.length > 300) return `${f.label}이(가) 너무 길어요(300자까지).`
  if (f.options && !f.options.some(([o]) => o === v)) return `${f.label}은(는) 목록에서 골라 주세요.`
  if (f.pattern && !rx(f.pattern)?.test(v)) return `${f.label} 형식이 맞지 않아요.${f.help ? ` ${f.help}` : ''}`
  return null
}

export const formErrors = (form: Form, vals: Values) => form.fields.some((f) => fieldError(f, vals[f.name]))

// Same as connectform.build_path: unnamed placeholders ({yesterday}) stay for the server to fill per request
export function buildPath(form: Form, vals: Values): string {
  let path = form.path
  const query: string[] = []
  for (const f of form.fields) {
    const v = (vals[f.name] ?? '').trim()
    const enc = f.raw ? v : f.name === 'dataset' ? encodeURIComponent(v).replace(/%2F/g, '/') : encodeURIComponent(v)
    if (f.at === 'path') path = path.split(`{${f.name}}`).join(enc)
    else if (f.at === 'query' && v) query.push(`${f.name}=${enc}`)
  }
  path = path.replace(/[?&]+$/, '')
  return query.length ? `${path}${path.includes('?') ? '&' : '?'}${query.join('&')}` : path
}

// A dataset's proposed name: the region and period chosen first, so a phone's narrow field shows them, then the source (names are unique in a workspace, and the same
// source is imported once per region and month)
export function datasetName(base: string, form: Form | null, vals: Values): string {
  const said = (form?.name_by ?? []).flatMap((n) => {
    const f = form!.fields.find((x) => x.name === n), v = (vals[n] ?? '').trim()
    const month = /^(20\d\d)(\d\d)$/.exec(v)
    return !f || !v ? [] : f.options?.find(([o]) => o === v)?.[1] ?? (month ? `${month[1]}년 ${Number(month[2])}월` : v === '{last_month}' ? '지난달' : v === '{this_month}' ? '이번 달' : v)
  })
  return [said.join(' '), base].filter(Boolean).join(' · ').slice(0, 100)
}

// Guide commands and links: filled only with values that passed their field rules
export const fill = (t: string, form: Form, vals: Values) => {
  let missing = false
  const out = t.replace(/\{([A-Za-z][A-Za-z0-9_.[\]-]{0,59})\}/g, (m, n: string) => {
    const f = form.fields.find((x) => x.name === n)
    if (!f) return m
    const v = (vals[n] ?? '').trim() || (f.required ? '' : 'all')
    if (!v || fieldError(f, vals[n])) { missing = true; return m }
    return v
  })
  return missing ? null : out
}

// The form's values, kept in step with newer proposals for the same source (live filling from the chat): a newer
// value replaces a field unless the person typed something else there (a cleared field takes it again).
export function useLiveValues(form: Form | null) {
  const incoming: Values = Object.fromEntries((form?.fields ?? []).map((f) => [f.name, f.value ?? '']))
  const sig = JSON.stringify(incoming)
  const [st, setSt] = useState({ sig, seed: incoming, vals: incoming })
  if (st.sig !== sig) {  // adjusting state while rendering (React's documented pattern): no effect, no extra commit
    const vals = Object.fromEntries(Object.entries(incoming).map(([k, v]) => [k, st.vals[k] && st.vals[k] !== st.seed[k] ? st.vals[k] : v]))
    setSt({ sig, seed: incoming, vals })
  }
  return [st.vals, (v: Values) => setSt((s) => ({ ...s, vals: v }))] as const
}

type CardInput = { preset: string; source_name: string; form?: Form | null; draft?: { config: { endpoint?: string } } | null }

// One connection card per source in a conversation: the first proposal keeps its place (and its React state); later
// proposals for the same source update it in place. A field takes a later value only where the model filled it.
// Returns proposal id -> the merged input to render there, or null where an earlier card already shows that source.
export function mergeCards<T extends CardInput>(proposals: { id: string; type: string; input: unknown }[]): Map<string, T | null> {
  const out = new Map<string, T | null>()
  const first = new Map<string, string>()
  for (const p of proposals) {
    if (p.type !== 'connection') continue
    const i = p.input as T
    const k = `${i.preset}|${i.source_name}|${i.draft?.config.endpoint ?? ''}`
    const at = first.get(k)
    if (at === undefined) { first.set(k, p.id); out.set(p.id, i); continue }
    const prev = out.get(at) as T
    const form = prev.form && i.form ? { ...i.form, fields: i.form.fields.map((f) => f.filled ? f : prev.form!.fields.find((x) => x.name === f.name) ?? f) } : i.form ?? prev.form
    out.set(at, { ...i, form })
    out.set(p.id, null)
  }
  return out
}
