import { useState } from 'react'
import { api, type Connection, type Preset } from '../../lib/api'
import { importData } from '../../lib/connect'
import { Select } from '../../lib/select'
import { btn, Card, ErrorBox, Field, input } from '../../lib/ui'
import { WriteModeField } from './WriteMode'
import { WRITE_REPLACE, writeModeBody, writeModeError } from './writeRules'

// ---- New dataset from an HTTP connection (GET path, optional paging). Mirrors DatasetIn's patterns and ranges. ----
const PATH_RE = /^(\/[^\s#]*)?$/

const DOT_RE = /^[A-Za-z0-9_.-]*$/

const PAGE_RE = /^[A-Za-z0-9_.[\]-]*$/

const EMPTY_HTTP = { conn: '', name: '', path: '', records: '', page: '', next: '', pages: '1', size: '100' }

export function NewHttpDataset({ tenant, conns, presets, onCreated }: { tenant: string; conns: Connection[]; presets: Preset[]; onCreated: (id: string) => void }) {
  const [f, setF] = useState(() => ({ ...EMPTY_HTTP, conn: new URLSearchParams(window.location.search).get('connection') ?? '' }))
  const [wm, setWm] = useState(WRITE_REPLACE)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const set = (k: keyof typeof EMPTY_HTTP) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value })
  const pages = Number(f.pages)
  const bad = {
    path: !PATH_RE.test(f.path) ? '/로 시작하고 공백이나 #이 없어야 해요.' : '',
    records: !DOT_RE.test(f.records) ? '영문, 숫자, _ . - 만 쓸 수 있어요.' : '',
    page: !PAGE_RE.test(f.page) ? '영문, 숫자, _ . - [ ] 만 쓸 수 있어요.' : '',
    next: f.next === '@link' ? '' : !DOT_RE.test(f.next) ? '영문, 숫자, _ . - 만 쓸 수 있어요.' : f.next && !f.page.trim() ? '페이지 파라미터 이름을 먼저 적어 주세요.' : '',
    pages: !Number.isInteger(pages) || pages < 1 || pages > 50 ? '1에서 50 사이 정수로 적어 주세요.' : '',
    size: !Number.isInteger(Number(f.size)) || Number(f.size) < 1 || Number(f.size) > 1000 ? '1에서 1000 사이 정수로 적어 주세요.' : '',
  }
  const ranged = f.path.includes('{start}') && f.path.includes('{end}')  // ECOS, 식품안전나라: row range in the path
  const conn = conns.some((c) => c.id === f.conn) ? f.conn : conns[0]?.id ?? ''
  const ok = conn && f.name.trim() && f.path && !Object.values(bad).some(Boolean) && !writeModeError(wm)
  const source = presets.find((p) => p.key === conns.find((c) => c.id === conn)?.preset)
  const samples = source?.samples?.slice(0, 6) ?? []
  const take = async (s: (typeof samples)[number]) => {
    if (busy) return
    setBusy(true); setError(null)
    try {
      onCreated(await importData(tenant, { connection_id: conn, name: `${source!.name} · ${s.title}`, path: s.path, records_path: s.records_path, page_param: s.page_param ?? '', max_pages: s.page_param ? 5 : 1 }))
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  const submit = async () => {
    setBusy(true)
    setError(null)
    try {
      const page = f.page.trim()
      const made = await api<{ id: string }>('/datasets', { tenant, method: 'POST', body: JSON.stringify({
        connection_id: conn, name: f.name.trim(), path: f.path, records_path: f.records,
        ...(page && { page_param: page, next_path: f.next, max_pages: pages }),
        ...(f.next === '@link' && { next_path: '@link', max_pages: pages }),
        ...(ranged && { page_size: Number(f.size), max_pages: pages }), ...writeModeBody(wm) }) })
      setF(EMPTY_HTTP)
      setWm(WRITE_REPLACE)
      onCreated(made.id)
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  return (
    <Card title="API에서 데이터셋 만들기" className="rise">
      <div className="grid gap-4">
      <ErrorBox error={error} />
      {conns.length > 1 && <Select label="연결" value={conn} onChange={(v) => setF({ ...f, conn: v })} options={conns.map((c) => ({ value: c.id, label: c.name }))} />}
      {samples.length > 0 && (
        <ul className="grid gap-2 sm:grid-cols-2" aria-label="바로 가져올 수 있는 데이터">
          {samples.map((x) => (
            <li key={x.title} className="flex items-center justify-between gap-3 rounded-2xl border border-grey-100 px-4 py-3">
              <span className="min-w-0"><span className="block text-[15px] font-semibold">{x.title}</span>{x.notes && <span className="block text-[13px] text-sub">{x.notes}</span>}</span>
              <button type="button" aria-label={`${x.title} 가져오기`} className={`${btn('weak', 'sm')} shrink-0 max-sm:h-11`} disabled={busy} onClick={() => void take(x)}>가져오기</button>
            </li>
          ))}
        </ul>
      )}
      {/* keyed by the source: a form left open for one connection does not stay open for the next */}
      <details key={conn} open={!samples.length || undefined}>
      <summary className={samples.length ? 'min-h-8 cursor-pointer text-[15px] font-semibold text-body' : 'hidden'}>주소를 직접 적어 가져오기</summary>
      <form className={`grid gap-4 ${samples.length ? 'mt-4' : ''}`} onSubmit={(e) => { e.preventDefault(); if (ok) void submit() }}>
        <Field label="이름"><input className={input} required maxLength={100} value={f.name} onChange={set('name')} placeholder="예: 주문 목록" /></Field>
        <Field label="GET 경로" hint="연결의 기본 주소 뒤에 붙는 경로예요." error={bad.path || undefined}>
          <input className={input} required maxLength={300} value={f.path} onChange={set('path')} placeholder="예: /v1/orders?status=paid" />
        </Field>
        <Field label="목록 위치 (선택)" hint="응답에서 행 목록이 있는 곳이에요. 비우면 응답 전체를 봐요." error={bad.records || undefined}>
          <input className={input} maxLength={100} value={f.records} onChange={set('records')} placeholder="예: data.items" />
        </Field>
        <details className="rounded-2xl border border-grey-100 px-4 py-3" open={!!(bad.size || bad.page || bad.next || bad.pages) || undefined}>
          <summary className="cursor-pointer text-[15px] font-semibold text-body">페이지 처리 (선택)</summary>
          <div className="mt-4 grid gap-4">
            <p className="text-[13px] text-sub">경로에 행 번호가 들어가는 API(예: /1/100/)는 그 자리에 <code className="font-mono">{'{start}'}</code>와 <code className="font-mono">{'{end}'}</code>를 쓰면 페이지당 행 수만큼 넘겨요. 다음 페이지 주소 전체를 돌려주는 API는 그 위치를 '다음 커서 위치'에 적어요(같은 주소만 따라가요). 응답 헤더(Link)로 알려 주는 API는 <code className="font-mono">@link</code>라고 적어요.</p>
            {ranged && <Field label="페이지당 행 수" hint="1~1000. API가 한 번에 주는 최대 행 수에 맞춰요." error={bad.size || undefined}>
              <input className={input} type="number" inputMode="numeric" min={1} max={1000} step={1} value={f.size} onChange={set('size')} />
            </Field>}
            <Field label="페이지 파라미터 이름" hint="다음 페이지를 요청할 때 쓰는 쿼리 이름이에요. 비우면 한 페이지만 가져와요." error={bad.page || undefined}>
              <input className={input} maxLength={40} value={f.page} onChange={set('page')} placeholder="예: page, cursor" />
            </Field>
            <Field label="다음 커서 위치" hint="응답에서 다음 커서 값이 있는 곳이에요. 비우면 페이지 번호 방식(1, 2, 3…)으로 넘겨요." error={bad.next || undefined}>
              <input className={input} maxLength={100} value={f.next} onChange={set('next')} placeholder="예: meta.next_cursor" />
            </Field>
            <Field label="최대 페이지 수" hint="1~50. 1이면 페이지를 넘기지 않아요." error={bad.pages || undefined}>
              <input className={input} type="number" inputMode="numeric" min={1} max={50} step={1} value={f.pages} onChange={set('pages')} />
            </Field>
          </div>
        </details>
        <details className="rounded-2xl border border-grey-100 px-4 py-3">
          <summary className="cursor-pointer text-[15px] font-semibold text-body">새로 가져올 때 (선택)</summary>
          <div className="mt-4"><WriteModeField value={wm} onChange={setWm} /></div>
        </details>
        <div className="flex justify-end"><button className={btn()} disabled={!ok || busy}>{busy ? '만드는 중…' : '만들고 가져오기'}</button></div>
      </form>
      </details>
      </div>
    </Card>
  )
}
