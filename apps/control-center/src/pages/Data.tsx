import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  api, download, type Catalog, type CatalogItem, type Connection, type Dataset, type DatasetRun, type DatasetSummary,
  type Preset, type Role,
} from '../lib/api'
import { BrandMark, Icon, type IconName } from '../lib/icons'
import { ago, STATE } from '../lib/labels'
import { navigate } from '../lib/nav'
import { Select } from '../lib/select'
import { Tabs } from '../lib/tabs'
import { TableView, TuningDialog } from './TableView'
import { btn, Card, Chip, Empty, ErrorBox, Field, input, PageTitle, Skeleton, type Tone } from '../lib/ui'
import { DatasetChart } from './Chart'

// Need → research → dataset → result and suggestions (docs/architecture/12). Writes need an editor; viewers read.
const JOB: Record<string, [string, Tone]> = {
  PENDING: ['대기 중', 'grey'], INITIALIZING: ['준비 중', 'blue'], RUNNING: ['가져오는 중', 'blue'], RETRYING: ['다시 시도 중', 'warn'],
  COMPLETED: ['완료', 'ok'], FAILED: ['실패', 'err'], CANCELLED: ['취소됨', 'grey'],
}

// Last runs of one dataset. Remounted (key) when the list's job state changes, so it follows the 3 s polling.
function Runs({ tenant, id, edit, onChanged }: { tenant: string; id: string; edit: boolean; onChanged: () => void }) {
  const [runs, setRuns] = useState<DatasetRun[] | null>(null)
  const [error, setError] = useState<unknown>(null)
  const load = useCallback(() => api<DatasetRun[]>(`/datasets/${id}/runs`, { tenant }).then(setRuns, setError), [tenant, id])
  useEffect(() => { void load() }, [load])
  const cancel = async (jid: string) => {
    try { await api(`/datasets/${id}/runs/${jid}/cancel`, { tenant, method: 'POST' }); await load(); onChanged() } catch (err) { setError(err) }
  }
  if (!runs?.length) return <ErrorBox error={error} />
  const what = (r: DatasetRun) => r.state === 'FAILED' ? (r.error_message ?? r.error_code ?? '')
    : r.state === 'COMPLETED' ? (r.unchanged ? '변경 없음 · 새 버전 안 만듦' : `${(r.rows ?? 0).toLocaleString()}행${r.truncated ? ' (일부만)' : ''}`)
    : r.state === 'RETRYING' ? `다시 시도 ${r.attempt}/${r.max_attempts}${r.error_message ? ` · ${r.error_message}` : ''}` : ''
  return (
    <div>
      <p className="mb-2 text-[15px] font-semibold">실행 이력</p>
      <ErrorBox error={error} />
      <ul className="grid gap-1.5">
        {runs.map((r) => {
          const [label, tone] = JOB[r.state] ?? [r.state, 'grey']
          return (
            <li key={r.id} className="flex min-w-0 items-center gap-2 text-[14px]">
              <Chip tone={tone}>{label}</Chip>
              <span className="shrink-0 text-sub">{ago(r.created_at)}</span>
              <span className="min-w-0 flex-1 truncate" title={what(r)}>{what(r)}</span>
              {edit && r.cancellable && <button className={btn('grey', 'sm')} onClick={() => void cancel(r.id)}>취소</button>}
            </li>
          )
        })}
      </ul>
    </div>
  )
}

function Detail({ tenant, id, edit, jobState, onRefreshed }: { tenant: string; id: string; edit: boolean; jobState: string | null; onRefreshed: () => void }) {
  const [d, setD] = useState<Dataset | null>(null)
  const [rows, setRows] = useState<Record<string, unknown>[] | null>(null)
  const [error, setError] = useState<unknown>(null)
  useEffect(() => {
    api<Dataset>(`/datasets/${id}`, { tenant }).then((x) => {
      setD(x)
      if (x.latest) api<{ rows: Record<string, unknown>[] }>(`/datasets/${id}/rows?limit=500`, { tenant }).then((r) => setRows(r.rows), setError)
    }, setError)
  }, [tenant, id, jobState]) // a run that just finished brings a new version
  const refresh = async () => {
    try { await api(`/datasets/${id}/refresh`, { tenant, method: 'POST' }); onRefreshed() } catch (err) { setError(err) }
  }
  const schedule = async (v: string) => {
    try {
      const r = await api<{ every_hours: 1 | 6 | 24 | null; next_sync_at: string | null }>(`/datasets/${id}/schedule`, { tenant, method: 'PUT', body: JSON.stringify({ every_hours: v ? Number(v) : null }) })
      setD((x) => x && { ...x, sync_every_hours: r.every_hours, next_sync_at: r.next_sync_at })
    } catch (err) { setError(err) }
  }
  const remove = async () => {
    if (!d || !window.confirm(`'${d.name}' 데이터셋과 모든 버전을 지울까요? 연결과 원본은 그대로예요.`)) return
    try { await api(`/datasets/${id}`, { tenant, method: 'DELETE' }); onRefreshed() } catch (err) { setError(err) }
  }
  const cols = d?.latest?.fields.map((f) => f.name).slice(0, 12) ?? []
  const cell = (v: unknown) => (v == null ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v))
  return (
    <div className="mt-3 grid gap-4 rounded-2xl bg-grey-50 p-4">
      <ErrorBox error={error} />
      {d && !d.latest && <Empty icon="table" title="아직 가져온 데이터가 없어요" body="가져오기를 실행하면 최신 버전과 행 수가 여기에 보여요." />}
      {d?.latest && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <p className="flex-1 text-[15px] text-sub">{d.latest.row_count.toLocaleString()}행 · 열 {d.latest.fields.length}개 · 버전 {d.versions.length}개</p>
            <button className={btn('grey', 'sm')} onClick={() => void download(`/datasets/${id}/export.csv`, tenant, `${d.name}.csv`).catch(setError)}>CSV 받기</button>
            <button className={btn('grey', 'sm')} onClick={() => void download(`/datasets/${id}/export.xlsx`, tenant, `${d.name}.xlsx`).catch(setError)}>Excel 받기</button>
            {edit && <button className={btn('grey', 'sm')} onClick={() => void refresh()}><Icon name="refresh" className="size-4" />새로 가져오기</button>}
            {edit && <Select size="sm" label="자동 새로고침" className="w-36" value={String(d.sync_every_hours ?? '')} onChange={(v) => void schedule(v)}
              options={[{ value: '', label: '자동 새로고침 끔' }, { value: '1', label: '1시간마다' }, { value: '6', label: '6시간마다' }, { value: '24', label: '매일' }]} />}
          </div>
          {d.next_sync_at && <p className="-mt-2 text-[13px] text-sub">다음 자동 새로고침: {new Date(d.next_sync_at).toLocaleString('ko-KR')}</p>}
          <details className="rounded-xl border border-grey-200 bg-white px-4 py-3">
            <summary className="cursor-pointer text-[14px] font-semibold">API로 쓰기 <span className="font-normal text-sub">· OpenAPI 3.1</span></summary>
            <div className="mt-3 grid gap-2 text-[13px]">
              <p className="text-sub">이 데이터셋의 최신 버전을 다른 서비스에서 바로 읽을 수 있어요. 데이터셋 권한이 있는 API 토큰을 만들어 Authorization 헤더에 넣으세요.</p>
              <pre className="overflow-x-auto rounded-lg bg-grey-50 p-3 font-mono text-[12px] leading-relaxed">{`curl -H "Authorization: Bearer <API 토큰>" \\
  -H "X-Tenant-Id: ${tenant}" \\
  "${window.location.origin}/api/v1/datasets/${id}/rows?limit=100&offset=0"`}</pre>
              <div className="flex flex-wrap gap-2">
                <button className={btn('primary', 'sm')} onClick={() => navigate(`/app/api-docs?dataset=${id}`)}>API 문서 열기</button>
                <button className={btn('grey', 'sm')} onClick={() => void download(`/datasets/${id}/openapi.json`, tenant, `${d.name}.openapi.json`).catch(setError)}>OpenAPI 문서 받기</button>
                <button className={btn('weak', 'sm')} onClick={() => navigate('/app/billing?tab=tokens')}>API 토큰 만들기</button>
              </div>
            </div>
          </details>
          {d.latest.suggestions.length > 0 && <Advice items={d.latest.suggestions} />}
          {rows && rows.length > 0 && <DatasetChart key={d.latest.id} rows={rows} fields={d.latest.fields} />}
          {rows && rows.length > 0 && (
            <div className="overflow-x-auto rounded-xl bg-white">
              <table className="w-full text-left text-[13px]">
                <caption className="sr-only">데이터 미리보기 (처음 {Math.min(rows.length, 20)}행)</caption>
                <thead><tr>{cols.map((c) => <th key={c} scope="col" className="whitespace-nowrap border-b border-grey-100 px-3 py-2 font-semibold">{c}</th>)}</tr></thead>
                {/* eslint-disable-next-line react/no-array-index-key -- preview rows have no id */}
                <tbody>{rows.slice(0, 20).map((r, i) => <tr key={i}>{cols.map((c) => <td key={c} className="max-w-[220px] truncate border-b border-grey-50 px-3 py-2">{cell(r[c])}</td>)}</tr>)}</tbody>
              </table>
            </div>
          )}
        </>
      )}
      <Runs key={jobState ?? ''} tenant={tenant} id={id} edit={edit} onChanged={onRefreshed} />
      {edit && d && (
        <div className="flex justify-end">
          <button className={btn('danger', 'sm')} onClick={() => void remove()}>데이터셋 삭제</button>
        </div>
      )}
    </div>
  )
}


// ---- Data browser: what each connection holds, by platform -------------------------------------------------
const ITEM: Record<CatalogItem['type'], [string, IconName]> = {
  table: ['테이블', 'table'], view: ['뷰', 'layers'], collection: ['컬렉션', 'box'], key: ['키', 'key'],
  folder: ['폴더', 'box'], object: ['파일', 'log'], endpoint: ['엔드포인트', 'code'],
}
const GROUP: Record<Preset['kind'], string> = {
  postgres: '스키마', sqlserver: '스키마', mysql: '데이터베이스', clickhouse: '데이터베이스', mongodb: '데이터베이스',
  redis: '키 공간', s3: '버킷', http: '기본 주소', oracle: '스키마', webhook: '이벤트', webhook_out: '보내는 주소', sample: '기본 주소',
}
const bytes = (n: number) => n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : n < 1073741824 ? `${(n / 1048576).toFixed(1)} MB` : `${(n / 1073741824).toFixed(1)} GB`
const unusable = (c: Connection) => c.state === 'NOT_CONFIGURED' || c.state === 'DISABLED'

function Item({ item, i, onOpen }: { item: CatalogItem; i: number; onOpen?: () => void }) {
  const [label, icon] = ITEM[item.type] ?? ITEM.table
  const cols = item.columns.length
  const links = (item.fks?.length ?? 0) + (item.refs_in?.length ?? 0)
  const meta = [item.rows != null && `약 ${item.rows.toLocaleString()}행`, item.size != null && bytes(item.size),
    cols > 0 && `열 ${cols}${cols >= 100 ? '+' : ''}개`, links > 0 && `연결 ${links}개`, item.note].filter(Boolean).join(' · ')
  const tables = item.type === 'table' || item.type === 'view'
  return (
    <li className="rise" style={{ '--i': Math.min(i, 12) } as React.CSSProperties}>
      <button type="button" disabled={!tables || !onOpen} onClick={onOpen}
        className="group flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left transition-colors enabled:hover:bg-grey-50">
        <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-grey-100 text-sub"><Icon name={icon} className="size-4" /></span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[15px] font-semibold text-ink">{item.name}</span>
          <span className="block truncate text-[13px] text-sub">{[item.purpose?.about && item.purpose.key !== 'other' ? item.purpose.about : '', meta].filter(Boolean).join(' · ')}</span>
        </span>
        {item.purpose?.traits.includes('개인정보 가능') && <Chip tone="warn">개인정보</Chip>}
        {item.purpose && item.purpose.key !== 'other' ? <Chip tone="blue">{item.purpose.label}</Chip> : <Chip>{label}</Chip>}
        {tables && onOpen && <Icon name="chevron" className="size-4 text-grey-400 transition-transform duration-200 group-hover:translate-x-0.5" />}
      </button>
    </li>
  )
}

function Browser({ tenant, edit, conns, presets }: { tenant: string; edit: boolean; conns: Connection[]; presets: Preset[] }) {
  const [view, setView] = useState<string | null>(null)
  const [tuning, setTuning] = useState(false)
  const [only, setOnly] = useState<string | null>(null)
  const [picked, setPicked] = useState<string | null>(null)
  const [cat, setCat] = useState<Catalog | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [q, setQ] = useState('')
  const preset = (c: Connection) => presets.find((p) => p.key === c.preset)
  const current = conns.find((c) => c.id === picked) ?? conns.find((c) => !unusable(c)) ?? conns[0]
  const refresh = useCallback(async (id: string) => {
    setBusy(true)
    setError(null)
    try { setCat(await api<Catalog>(`/connections/${id}/catalog`, { tenant, method: 'POST' })) } catch (err) { setError(err) } finally { setBusy(false) }
  }, [tenant])
  useEffect(() => {
    if (!current) return
    let live = true
    setCat(null)
    setError(null)
    setQ('')
    setOnly(null)
    setView(null)
    api<Catalog>(`/connections/${current.id}/catalog`, { tenant }).then((c) => {
      if (!live) return
      setCat(c)
      if (!c.at && edit && !unusable(current)) void refresh(current.id)  // first visit: read it once, then it is cached
    }, (err) => live && setError(err))
    return () => { live = false }
  }, [tenant, current?.id, edit, refresh])  // eslint-disable-line react-hooks/exhaustive-deps -- re-read on a new connection only

  const groups = useMemo(() => {
    const t = q.trim().toLowerCase()
    if (!cat) return []
    return cat.groups.map((g) => ({ ...g, items: g.items.filter((i) => (!t || i.name.toLowerCase().includes(t) || g.name.toLowerCase().includes(t)) && (!only || i.purpose?.key === only)) }))
      .filter((g) => !(t || only) || g.items.length > 0)
  }, [cat, q, only])
  const purposes = useMemo(() => {
    const m = new Map<string, [string, number]>()
    for (const g of cat?.groups ?? []) for (const i of g.items) if (i.purpose) m.set(i.purpose.key, [i.purpose.label, (m.get(i.purpose.key)?.[1] ?? 0) + 1])
    return [...m.entries()].sort((a, b) => b[1][1] - a[1][1])
  }, [cat])
  const total = cat?.groups.reduce((n, g) => n + g.items.length, 0) ?? 0

  if (conns.length === 0) {
    return (
      <Empty icon="plug" title="아직 연결된 데이터가 없어요" body="DB, 파일 저장소, API를 연결하면 테이블과 컬렉션을 여기서 한눈에 볼 수 있어요."
        action={<button className={btn()} onClick={() => navigate('/app/sources')}>데이터 연결하기</button>} />
    )
  }
  const cats = [...new Set(conns.map((c) => preset(c)?.category ?? 'API'))]
  const p = current && preset(current)
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-5 lg:grid-cols-[300px_minmax(0,1fr)]">
      <nav aria-label="연결된 플랫폼" className="grid gap-5 rounded-3xl bg-white p-3 ring-1 ring-grey-100 lg:sticky lg:top-6">
        {cats.map((g) => (
          <div key={g}>
            <p className="px-3 pb-1.5 pt-1 text-[13px] font-semibold text-sub">{g}</p>
            <ul className="grid grid-cols-[minmax(0,1fr)] gap-0.5">
              {conns.filter((c) => (preset(c)?.category ?? 'API') === g).map((c) => {
                const on = c.id === current?.id
                const [label, tone] = STATE[c.state]
                return (
                  <li key={c.id}>
                    <button type="button" aria-current={on || undefined} onClick={() => setPicked(c.id)}
                      className={`flex w-full items-center gap-3 rounded-2xl px-3 py-2.5 text-left transition-colors ${on ? 'bg-primary-weak' : 'hover:bg-grey-50'}`}>
                      <BrandMark name={preset(c)?.name ?? c.preset} className="size-9 rounded-xl" />
                      <span className="min-w-0 flex-1">
                        <span className={`block truncate text-[15px] font-semibold ${on ? 'text-primary-text' : 'text-ink'}`}>{c.name}</span>
                        <span className="block truncate text-[12px] text-sub">{preset(c)?.name ?? c.preset}</span>
                      </span>
                      <span title={label} className={`size-2 shrink-0 rounded-full ${tone === 'ok' ? 'bg-ok' : tone === 'err' ? 'bg-err' : tone === 'warn' ? 'bg-warn' : 'bg-grey-300'}`} />
                    </button>
                  </li>
                )
              })}
            </ul>
          </div>
        ))}
      </nav>

      {current && (
        <section key={current.id} className="rise min-w-0 rounded-3xl bg-white p-4 ring-1 ring-grey-100 sm:p-6" aria-label={`${current.name} 데이터`}>
          <header className="flex flex-wrap items-center gap-4">
            <BrandMark name={p?.name ?? current.preset} className="size-12 rounded-2xl" />
            <div className="min-w-0 flex-1">
              <h2 className="truncate text-[20px] font-bold text-ink">{current.name}</h2>
              <p className="text-[14px] text-sub">
                {p?.name ?? current.preset}
                {cat?.at ? ` · ${GROUP[cat.kind]} ${cat.groups.length}개 · 항목 ${total.toLocaleString()}개${cat.truncated ? '+' : ''} · ${ago(cat.at)} 읽음` : ''}
              </p>
            </div>
            {edit && !unusable(current) && ['postgres', 'mysql'].includes(cat?.kind ?? '') && (
              <button className={btn('weak', 'sm')} onClick={() => setTuning(true)}><Icon name="shield" className="size-4" />데이터 진단</button>
            )}
            {edit && !unusable(current) && (
              <button className={btn('grey', 'sm')} disabled={busy} onClick={() => void refresh(current.id)}>
                <Icon name="refresh" className={`size-4 ${busy ? 'animate-spin' : ''}`} />{busy ? '읽는 중…' : '새로 읽기'}
              </button>
            )}
          </header>

          <div className="mt-5 grid grid-cols-[minmax(0,1fr)] gap-4">
            <ErrorBox error={error} />
            {unusable(current) && <p className="rounded-2xl bg-grey-50 px-4 py-3 text-[15px] text-sub">키를 넣고 연결을 확인하면 목록을 읽을 수 있어요. <button className="font-semibold text-primary-text" onClick={() => navigate('/app/sources')}>데이터 연결로 가기</button></p>}
            {!unusable(current) && cat && !cat.at && !busy && !error && <p className="text-[15px] text-sub">{edit ? '아직 읽어 온 목록이 없어요.' : '편집자가 목록을 읽어 오면 여기에 보여요.'}</p>}
            {busy && !cat?.at && (
              <ul className="grid gap-2" aria-hidden="true">{[0, 1, 2, 3].map((i) => <li key={i} className="h-12 animate-pulse rounded-xl bg-grey-100" />)}</ul>
            )}
            {cat?.at && (total > 8 || purposes.length > 1) && (
              <div className="grid gap-4 border-b border-grey-100 pb-5">
                {total > 8 && (
                  <input className={input} type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={`${GROUP[cat.kind]}·이름으로 찾기`} aria-label="목록에서 찾기" />
                )}
                {purposes.length > 1 && (
                  <div className="grid gap-2">
                    <span className="text-[13px] font-semibold text-sub">용도별로 보기</span>
                    <div className="flex flex-wrap gap-2" role="group" aria-label="용도별로 보기">
                      <button type="button" aria-pressed={!only} onClick={() => setOnly(null)}
                        className={`rounded-full px-3.5 py-1.5 text-[13px] font-semibold transition-colors ${!only ? 'bg-ink text-white' : 'bg-grey-100 text-body hover:bg-grey-200'}`}>전체 {total}</button>
                      {purposes.map(([k, [label, n]]) => (
                        <button key={k} type="button" aria-pressed={only === k} onClick={() => setOnly(only === k ? null : k)}
                          className={`rounded-full px-3.5 py-1.5 text-[13px] font-semibold transition-colors ${only === k ? 'bg-ink text-white' : 'bg-grey-100 text-body hover:bg-grey-200'}`}>{label} {n}</button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
            {cat?.at && total === 0 && <Empty icon="db" title="볼 수 있는 항목이 없어요" body="이 연결 계정에 읽기 권한이 있는지 확인해 주세요." />}
            {groups.map((g) => (
              <div key={g.name}>
                <p className="mb-1 flex items-center gap-2 px-3 text-[13px] font-semibold text-sub">
                  <Icon name={cat?.kind === 's3' ? 'box' : cat?.kind === 'http' ? 'link' : 'db'} className="size-3.5" />
                  <span className="truncate">{g.name}</span>
                  <span className="font-normal">{g.count != null ? `키 ${g.count.toLocaleString()}개` : `${g.items.length}개`}</span>
                </p>
                {g.items.length > 0
                  ? <ul className="grid grid-cols-[minmax(0,1fr)] gap-0.5">{g.items.map((it, i) => <Item key={it.type + it.name} item={it} i={i} onOpen={() => setView(`${g.name}.${it.name}`)} />)}</ul>
                  : <p className="px-3 pb-2 text-[13px] text-sub">{cat?.kind === 'redis' ? '키 샘플은 db0에서만 읽어요.' : '항목이 없어요.'}</p>}
              </div>
            ))}
            {q && groups.length === 0 && <Empty icon="search" title={`'${q}'와 맞는 항목이 없어요`} body="다른 이름이나 일부 글자로 찾아보세요." />}
            {cat?.truncated && <p className="text-[13px] text-sub">항목이 많아 앞부분만 보여 드려요.</p>}
          </div>
          {cat && <TableView cat={cat} full={view} tenant={edit ? tenant : undefined} onNavigate={setView} onClose={() => setView(null)} />}
          {['postgres', 'mysql'].includes(cat?.kind ?? '') && <TuningDialog tenant={tenant} connId={current.id} name={current.name} open={tuning} onClose={() => setTuning(false)} />}
        </section>
      )}
    </div>
  )
}

// ---- New dataset from an HTTP connection (GET path, optional paging). Mirrors DatasetIn's patterns and ranges. ----
const PATH_RE = /^(\/[^\s#]*)?$/
const DOT_RE = /^[A-Za-z0-9_.-]*$/
const PAGE_RE = /^[A-Za-z0-9_.[\]-]*$/
const EMPTY_HTTP = { conn: '', name: '', path: '', records: '', page: '', next: '', pages: '1', size: '100' }

function NewHttpDataset({ tenant, conns, onCreated }: { tenant: string; conns: Connection[]; onCreated: () => void }) {
  const [f, setF] = useState(() => ({ ...EMPTY_HTTP, conn: new URLSearchParams(window.location.search).get('connection') ?? '' }))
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
  const conn = f.conn || conns[0]?.id || ''
  const ok = conn && f.name.trim() && f.path && !Object.values(bad).some(Boolean)
  const submit = async () => {
    setBusy(true)
    setError(null)
    try {
      const page = f.page.trim()
      await api('/datasets', { tenant, method: 'POST', body: JSON.stringify({
        connection_id: conn, name: f.name.trim(), path: f.path, records_path: f.records,
        ...(page && { page_param: page, next_path: f.next, max_pages: pages }),
        ...(f.next === '@link' && { next_path: '@link', max_pages: pages }),
        ...(ranged && { page_size: Number(f.size), max_pages: pages }) }) })
      setF(EMPTY_HTTP)
      onCreated()
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  const err = (m: string) => m && <span className="text-[13px] text-err">{m}</span>
  return (
    <Card title="API에서 데이터셋 만들기" className="rise">
      <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); if (ok) void submit() }}>
        <ErrorBox error={error} />
        {conns.length > 1 && <Select label="연결" value={conn} onChange={(v) => setF({ ...f, conn: v })} options={conns.map((c) => ({ value: c.id, label: c.name }))} />}
        <Field label="이름"><input className={input} required maxLength={100} value={f.name} onChange={set('name')} placeholder="예: 주문 목록" /></Field>
        <Field label="GET 경로" hint="연결의 기본 주소 뒤에 붙는 경로예요.">
          <input className={input} required maxLength={300} value={f.path} onChange={set('path')} placeholder="예: /v1/orders?status=paid" aria-invalid={!!bad.path} />
          {err(bad.path)}
        </Field>
        <Field label="목록 위치 (선택)" hint="응답에서 행 목록이 있는 곳이에요. 비우면 응답 전체를 봐요.">
          <input className={input} maxLength={100} value={f.records} onChange={set('records')} placeholder="예: data.items" aria-invalid={!!bad.records} />
          {err(bad.records)}
        </Field>
        <details className="rounded-2xl border border-grey-100 px-4 py-3">
          <summary className="cursor-pointer text-[15px] font-semibold text-body">페이지 처리 (선택)</summary>
          <div className="mt-4 grid gap-4">
            <p className="text-[13px] text-sub">경로에 행 번호가 들어가는 API(예: /1/100/)는 그 자리에 <code className="font-mono">{'{start}'}</code>와 <code className="font-mono">{'{end}'}</code>를 쓰면 페이지당 행 수만큼 넘겨요. 다음 페이지 주소 전체를 돌려주는 API는 그 위치를 '다음 커서 위치'에 적어요(같은 주소만 따라가요). 응답 헤더(Link)로 알려 주는 API는 <code className="font-mono">@link</code>라고 적어요.</p>
            {ranged && <Field label="페이지당 행 수" hint="1~1000. API가 한 번에 주는 최대 행 수에 맞춰요.">
              <input className={input} type="number" inputMode="numeric" min={1} max={1000} step={1} value={f.size} onChange={set('size')} aria-invalid={!!bad.size} />
              {err(bad.size)}
            </Field>}
            <Field label="페이지 파라미터 이름" hint="다음 페이지를 요청할 때 쓰는 쿼리 이름이에요. 비우면 한 페이지만 가져와요.">
              <input className={input} maxLength={40} value={f.page} onChange={set('page')} placeholder="예: page, cursor" aria-invalid={!!bad.page} />
              {err(bad.page)}
            </Field>
            <Field label="다음 커서 위치" hint="응답에서 다음 커서 값이 있는 곳이에요. 비우면 페이지 번호 방식(1, 2, 3…)으로 넘겨요.">
              <input className={input} maxLength={100} value={f.next} onChange={set('next')} placeholder="예: meta.next_cursor" aria-invalid={!!bad.next} />
              {err(bad.next)}
            </Field>
            <Field label="최대 페이지 수" hint="1~50. 1이면 페이지를 넘기지 않아요.">
              <input className={input} type="number" inputMode="numeric" min={1} max={50} step={1} value={f.pages} onChange={set('pages')} aria-invalid={!!bad.pages} />
              {err(bad.pages)}
            </Field>
          </div>
        </details>
        <div className="flex justify-end"><button className={btn()} disabled={!ok || busy}>{busy ? '만드는 중…' : '만들고 가져오기'}</button></div>
      </form>
    </Card>
  )
}

export function Data({ tenant, role }: { tenant: string; role: Role }) {
  const edit = role !== 'viewer'
  const [conns, setConns] = useState<Connection[] | null>(null)
  const [presets, setPresets] = useState<Preset[]>([])
  const [tab, setTab] = useState<'browse' | 'sets'>(() => new URLSearchParams(window.location.search).has('connection') ? 'sets' : 'browse')
  const [sets, setSets] = useState<DatasetSummary[] | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  const load = useCallback(() => {
    Promise.all([api<Connection[]>('/connections', { tenant }), api<DatasetSummary[]>('/datasets', { tenant })])
      .then(([c, d]) => { setConns(c); setSets(d) }, setError)
  }, [tenant])
  useEffect(load, [load])
  useEffect(() => { api<Preset[]>('/connection-presets').then(setPresets, setError) }, [])
  const busy = sets?.some((s) => s.job_state && !['COMPLETED', 'FAILED', 'CANCELLED'].includes(s.job_state))
  useEffect(() => {
    if (!busy) return
    const t = setInterval(() => { if (!document.hidden) load() }, 3000)  // a background tab does not poll
    return () => clearInterval(t)
  }, [busy, load])

  const httpConns = (conns ?? []).filter((c) => !unusable(c) && ['http', 'sample'].includes(presets.find((p) => p.key === c.preset)?.kind ?? ''))
  const TABS = [['browse', '연결된 데이터'], ['sets', `가져온 데이터${sets?.length ? ` ${sets.length}` : ''}`]] as const
  return (
    <>
      <PageTitle title="데이터셋" sub="연결한 곳의 표, 컬렉션, 파일을 여기서 열어 봐요." />
      <ErrorBox error={error} onRetry={conns ? undefined : load} />
      <Tabs label="데이터셋 보기" tabs={TABS} value={tab} onChange={(t) => { setTab(t); if (t === 'sets') load() }}>
      {tab === 'browse' && (conns
        ? <Browser tenant={tenant} edit={edit} conns={conns.filter((c) => c.preset !== 'webhook_out')} presets={presets} />
        : !error && <div className="grid gap-5 lg:grid-cols-[300px_minmax(0,1fr)]"><Skeleton className="h-64" /><Skeleton className="h-96" /></div>)}
      {tab === 'sets' && edit && httpConns.length > 0 && <NewHttpDataset tenant={tenant} conns={httpConns} onCreated={load} />}
      {tab === 'sets' && (
      <Card title="가져온 데이터" className="rise">
        {!sets && !error && <Skeleton className="h-16" count={3} />}
        {sets && sets.length === 0 && <Empty icon="table" title="아직 가져온 데이터가 없어요" body="에이전트에게 필요한 데이터를 말하면 데이터셋을 제안해요. 승인하면 여기에 쌓여요."
          action={<button className={btn('grey')} onClick={() => navigate('/app/assistant')}>에이전트에게 묻기</button>} />}
        {sets && sets.length > 0 && (
          <ul className="grid gap-2">
            {sets.map((s) => {
              const [label, tone] = JOB[s.job_state ?? ''] ?? ['—', 'grey']
              return (
                <li key={s.id}>
                  <button className="flex w-full items-center gap-3 rounded-2xl border border-grey-100 px-4 py-3 text-left hover:bg-grey-50" aria-expanded={open === s.id}
                    onClick={() => setOpen(open === s.id ? null : s.id)}>
                    <span className="flex-1">
                      <span className="block text-[16px] font-semibold">{s.name}</span>
                      <span className="block text-[13px] text-sub">{s.source.pipeline_id ? '데이터 가공 결과' : s.source.sql ? 'SQL 조회' : `GET ${s.source.path}`} · {s.row_count != null ? `${s.row_count.toLocaleString()}행` : '데이터 없음'}{s.version_at ? ` · ${ago(s.version_at)}` : ''}</span>
                    </span>
                    {s.warnings > 0 && <Chip tone="warn">확인 {s.warnings}</Chip>}
                    <Chip tone={tone}>{label}</Chip>
                    <Icon name="chevron" className={`size-5 text-grey-400 transition-transform ${open === s.id ? 'rotate-90' : ''}`} />
                  </button>
                  {s.job_state === 'FAILED' && s.job_error && <p className="px-4 pt-1 text-[13px] text-err">실패 이유: {s.job_error_message ?? s.job_error}</p>}
                  {open === s.id && <Detail tenant={tenant} id={s.id} edit={edit} jobState={s.job_state} onRefreshed={load} />}
                </li>
              )
            })}
          </ul>
        )}
      </Card>
      )}
      </Tabs>
    </>
  )
}

// Profile advice by kind: what to check first (warn), then suggestions (info), each group with its next step.
const ADVICE: { key: string; title: string; about: string; codes: string[]; action?: [string, string] }[] = [
  { key: 'privacy', title: '개인정보', about: '외부로 보내거나 공유하기 전에 확인하세요', codes: ['PII'], action: ['데이터 가공에서 빼기', '/app/pipelines'] },
  { key: 'quality', title: '데이터 품질', about: '비어 있거나 값이 하나뿐인 열', codes: ['EMPTY', 'MOSTLY_EMPTY', 'CONSTANT'], action: ['자동 정리로 다듬기', '/app/pipelines'] },
  { key: 'structure', title: '구조와 키', about: '행을 구분하는 열, 바뀐 열, 안에 든 목록', codes: ['NO_KEY', 'KEY', 'SCHEMA_DRIFT', 'NESTED_LIST'] },
  { key: 'coverage', title: '수집 범위', about: '아직 다 가져오지 않은 데이터', codes: ['MORE_PAGES'] },
  { key: 'use', title: '활용', about: '이 데이터로 바로 할 수 있는 일', codes: ['DATE'], action: ['데이터 가공에서 쓰기', '/app/pipelines'] },
]

function Advice({ items }: { items: { level: string; code: string; message: string; field?: string | null }[] }) {
  const groups = ADVICE.map((g) => ({ ...g, list: items.filter((s) => g.codes.includes(s.code)) }))
  const known = new Set(ADVICE.flatMap((g) => g.codes))
  const other = items.filter((s) => !known.has(s.code))
  if (other.length) groups.push({ key: 'other', title: '기타', about: '', codes: [], list: other })
  const shown = groups.filter((g) => g.list.length).sort((a, b) => Number(b.list.some((s) => s.level === 'warn')) - Number(a.list.some((s) => s.level === 'warn')))
  const warns = items.filter((s) => s.level === 'warn').length
  return (
    <section aria-label="데이터 점검 결과" className="grid gap-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-[15px] font-semibold">데이터 점검 결과</h3>
        <p className="text-[13px] text-sub tabular-nums">확인 필요 {warns}건 · 제안 {items.length - warns}건</p>
      </div>
      <div className="grid gap-2 md:grid-cols-2">
        {shown.map((g) => {
          const warn = g.list.some((s) => s.level === 'warn')
          return (
            <div key={g.key} className={`grid content-start gap-2 rounded-xl border bg-white p-3.5 ${warn ? 'border-warn/40' : 'border-grey-200'}`}>
              <div className="flex items-center justify-between gap-2">
                <p className="min-w-0 text-[14px] font-semibold">{g.title} <span className="font-normal text-sub tabular-nums">{g.list.length}</span></p>
                <Chip tone={warn ? 'warn' : 'blue'}>{warn ? '확인 필요' : '제안'}</Chip>
              </div>
              {g.about && <p className="-mt-1 text-[12px] text-sub">{g.about}</p>}
              <ul className="grid gap-1.5">
                {g.list.map((s) => (
                  <li key={s.code + (s.field ?? '')} className="flex min-w-0 items-start gap-2 text-[14px] leading-relaxed">
                    <span aria-hidden="true" className={`mt-2 size-1.5 shrink-0 rounded-full ${s.level === 'warn' ? 'bg-warn' : 'bg-primary'}`} />
                    <span className="min-w-0 break-words">{s.message}</span>
                  </li>
                ))}
              </ul>
              {g.action && <button className={`${btn('weak', 'sm')} justify-self-start`} onClick={() => navigate(g.action![1])}>{g.action[0]}</button>}
            </div>
          )
        })}
      </div>
    </section>
  )
}
