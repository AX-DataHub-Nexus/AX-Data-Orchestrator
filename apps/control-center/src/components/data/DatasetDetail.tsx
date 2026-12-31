import { useCallback, useEffect, useState } from 'react'
import { api, curlExample, download, errorCode, type Dataset, type DatasetRun } from '../../lib/api'
import { Icon } from '../../lib/icons'
import { ago, JOB, toNum } from '../../lib/labels'
import { appUrl, navigate } from '../../lib/nav'
import { Select } from '../../lib/select'
import { useConfirm } from '../../lib/dialog'
import { btn, Chip, Empty, ErrorBox, inputSm, Skeleton } from '../../lib/ui'
import type { FlowNode } from '../../lib/flow'
import { DatasetChart } from '../../pages/Chart'
import { ValueCell } from './ValueCell'

const TERMINAL = new Set(['COMPLETED', 'FAILED', 'CANCELLED'])
const PREVIEW = 20
const MAX_COLS = 12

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

// Where this dataset comes from and what uses it, one step each way (lib/flow.ts). unread: the pipeline list failed.
export type Path = { nodes: FlowNode[]; unread: boolean; file?: string }
function Lineage({ id, path }: { id: string; path: Path }) {
  const self = path.nodes.find((n) => n.id === id)
  const from = path.nodes.filter((n) => self?.from.includes(n.id)), to = path.nodes.filter((n) => n.from.includes(id))
  const links = (list: FlowNode[], none: string) => list.length === 0 ? <p className="py-0.5 text-[14px] text-sub">{none}</p> : (
    <ul>{list.map((n) => (
      <li key={n.id}><a href={appUrl(n.to)} onClick={(e) => { e.preventDefault(); navigate(n.to) }} title={n.name}
        className="block truncate py-0.5 text-[14px] font-semibold text-primary-text hover:underline pointer-coarse:py-2.5">{n.name}</a></li>
    ))}</ul>
  )
  const box = 'min-w-0 rounded-2xl border border-grey-200 bg-white px-4 py-2.5', head = 'text-[12px] font-semibold text-sub'
  const arrow = 'size-4 self-center justify-self-center text-grey-400'
  return (
    <section aria-label="데이터가 지나온 길" className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_16px_minmax(0,1fr)_16px_minmax(0,1fr)]">
      <div className={box}><h3 className={head}>가져온 곳</h3>{links(from, path.file ? `올린 파일 ${path.file}` : '지금은 없는 연결이나 가공')}</div>
      <Icon name="arrow" className={`${arrow} max-sm:rotate-90`} />
      <div className={`${box} max-sm:hidden`}><h3 className={head}>이 데이터셋</h3><p className="truncate py-0.5 text-[14px] font-semibold text-ink">{self?.name}</p></div>
      <Icon name="arrow" className={`${arrow} max-sm:hidden`} />
      <div className={box}><h3 className={head}>쓰는 곳</h3>{links(to, path.unread ? '불러오지 못했어요' : '아직 쓰는 가공이 없어요')}</div>
    </section>
  )
}

const MAX_WHERE = 10

// The latest version's rows, a page at a time, optionally kept to rows whose column equals a value (rows API where=).
// version is pinned so paging never jumps to a newer version halfway.
function RowsTable({ tenant, id, version, columns, cols }: { tenant: string; id: string; version: string; columns: string[]; cols: string[] }) {
  const [where, setWhere] = useState<[string, string][]>([])
  const [offset, setOffset] = useState(0)
  const [col, setCol] = useState(columns[0] ?? '')
  const [val, setVal] = useState('')
  const [page, setPage] = useState<{ rows: Record<string, unknown>[]; total: number } | null>(null)
  const [error, setError] = useState<unknown>(null)
  useEffect(() => {
    const q = new URLSearchParams({ limit: String(PREVIEW), offset: String(offset), version })
    for (const [c, v] of where) q.append('where', `${c}=${v}`)
    api<{ rows: Record<string, unknown>[]; total: number }>(`/datasets/${id}/rows?${q}`, { tenant }).then((r) => { setPage(r); setError(null) }, setError)
  }, [tenant, id, version, where, offset])
  const add = () => {
    if (!col || where.length >= MAX_WHERE) return
    setWhere([...where.filter(([c]) => c !== col), [col, val]]); setOffset(0); setVal('')
  }
  const drop = (c: string) => { setWhere(where.filter(([x]) => x !== c)); setOffset(0) }
  const n = page?.rows.length ?? 0
  const numeric = new Set(cols.filter((c) => page?.rows.some((r) => r[c] != null) && page.rows.every((r) => r[c] == null || toNum(r[c]) !== null)))
  return (
    <div className="grid gap-2">
      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); add() }} aria-label="행 거르기">
        <Select size="sm" label="거를 열" className="w-44" value={col} onChange={setCol} options={columns.map((c) => ({ value: c, label: c }))} />
        <span className="w-48"><input className={inputSm} aria-label="같은 값" placeholder="이 값과 같은 행" maxLength={1000} value={val} onChange={(e) => setVal(e.target.value)} /></span>
        <button className={btn('grey', 'sm')} disabled={!col || where.length >= MAX_WHERE}>조건 추가</button>
        {where.length >= MAX_WHERE && <span className="text-[13px] text-sub">조건은 {MAX_WHERE}개까지예요.</span>}
      </form>
      {where.length > 0 && (
        <ul className="flex flex-wrap gap-1.5" aria-label="적용한 조건">
          {where.map(([c, v]) => (
            <li key={c} className="inline-flex items-center gap-1 rounded-md bg-primary-weak py-0.5 pl-2 pr-0.5 text-[12px] font-semibold text-primary-text">
              <span className="font-mono">{c} = {v === '' ? '(빈 값)' : v}</span>
              <button type="button" className="grid size-6 place-items-center rounded hover:bg-white/60 focus-visible:outline-2 focus-visible:outline-primary" aria-label={`${c} 조건 빼기`} onClick={() => drop(c)}><Icon name="x" className="size-3.5" /></button>
            </li>
          ))}
        </ul>
      )}
      <ErrorBox error={error} />
      {!page && !error && <Skeleton className="h-48" />}
      {page && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 text-[13px] text-sub tabular-nums">
            <span role="status">{where.length ? '조건에 맞는 ' : '전체 '}{page.total.toLocaleString()}행{n ? ` 중 ${(offset + 1).toLocaleString()}–${(offset + n).toLocaleString()}행` : ''}</span>
            <span className="flex gap-2">
              <button type="button" className={btn('grey', 'sm')} disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PREVIEW))}>이전</button>
              <button type="button" className={btn('grey', 'sm')} disabled={offset + n >= page.total} onClick={() => setOffset(offset + PREVIEW)}>다음</button>
            </span>
          </div>
          {n === 0 ? <p className="rounded-xl bg-white px-3 py-6 text-center text-[14px] text-sub">맞는 행이 없어요.</p> : (
            <div tabIndex={0} role="region" aria-label="데이터 행 표" className="overflow-x-auto overscroll-x-contain rounded-2xl border border-grey-200 bg-white">
              <table className="data-table">
                <caption className="sr-only">데이터 행 {(offset + 1).toLocaleString()}–{(offset + n).toLocaleString()}</caption>
                <thead><tr>{cols.map((c) => <th key={c} scope="col" title={c} className={`max-w-[220px] truncate ${numeric.has(c) ? 'num' : ''}`}>{c}</th>)}</tr></thead>
                {/* eslint-disable-next-line react/no-array-index-key -- rows have no id */}
                <tbody>{page.rows.map((r, i) => <tr key={i}>{cols.map((c) => <td key={c} className={`max-w-[220px] truncate ${numeric.has(c) ? 'num' : ''}`}><ValueCell v={r[c]} /></td>)}</tr>)}</tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  )
}

export function Detail({ tenant, id, edit, jobState, onRefreshed, path }: { tenant: string; id: string; edit: boolean; jobState: string | null; onRefreshed: () => void; path: Path }) {
  const [d, setD] = useState<Dataset | null>(null)
  const [allCols, setAllCols] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [ask, confirmEl] = useConfirm()
  // only a finished run brings a new version: in-flight state changes (QUEUED -> RUNNING ...) share one key
  const settled = jobState && !TERMINAL.has(jobState) ? 'busy' : jobState
  useEffect(() => {
    api<Dataset>(`/datasets/${id}`, { tenant }).then(setD, setError)
  }, [tenant, id, settled])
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
    if (!d || !(await ask({ title: `'${d.name}' 데이터셋을 지울까요?`, body: '모든 버전이 함께 지워지고 되돌릴 수 없어요. 연결과 원본은 그대로예요.', ok: '삭제', tone: 'danger' }))) return
    try { await api(`/datasets/${id}`, { tenant, method: 'DELETE' }); onRefreshed() } catch (err) { setError(err) }
  }
  const csv = () => { setError(null); if (d) void download(`/datasets/${id}/export.csv`, tenant, `${d.name}.csv`).catch(setError) }
  const fieldNames = d?.latest?.fields.map((f) => f.name) ?? []
  const upload = !!d?.source.upload  // a file has nowhere to be read from again
  const cols = allCols ? fieldNames : fieldNames.slice(0, MAX_COLS)
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-4 border-t border-grey-200 bg-grey-50 p-4">
      {confirmEl}
      <Lineage id={id} path={path} />
      {!d && !error && <div role="status" aria-label="불러오는 중이에요"><Skeleton className="h-24" count={2} /></div>}
      <ErrorBox error={error} action={errorCode(error) === 'VAL.EXPORT_TOO_LARGE' && <button className={btn('grey', 'sm')} onClick={csv}>CSV로 받기</button>} />
      {d && !d.latest && <Empty icon="table" title="아직 가져온 데이터가 없어요" body="가져오기를 실행하면 최신 버전과 행 수가 여기에 보여요." />}
      {d?.latest && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <p className="flex-1 text-[14px] tabular-nums text-body">{d.latest.row_count.toLocaleString()}행 · 열 {d.latest.fields.length}개 · 버전 {d.versions.length}개</p>
            <button className={btn('grey', 'sm')} onClick={csv}>CSV 받기</button>
            <button className={btn('grey', 'sm')} onClick={() => { setError(null); void download(`/datasets/${id}/export.xlsx`, tenant, `${d.name}.xlsx`).catch(setError) }}>Excel 받기</button>
            <button className={btn('grey', 'sm')} title="분석 도구용 파일이에요. 엑셀로는 열 수 없어요." onClick={() => { setError(null); void download(`/datasets/${id}/export.parquet`, tenant, `${d.name}.parquet`).catch(setError) }}>Parquet 받기</button>
            {edit && !upload && <button className={btn('grey', 'sm')} onClick={() => void refresh()}><Icon name="refresh" className="size-4" />새로 가져오기</button>}
            {edit && (!upload || d.sync_every_hours) && <Select size="sm" label="자동 새로고침" className="w-36" value={String(d.sync_every_hours ?? '')} onChange={(v) => void schedule(v)}
              options={[{ value: '', label: '자동 새로고침 끔' }, { value: '1', label: '1시간마다' }, { value: '6', label: '6시간마다' }, { value: '24', label: '매일' }]} />}
          </div>
          {d.latest.truncated && <p className="rounded-xl border border-grey-200 bg-white px-4 py-3 text-[14px] text-body"><b className="font-semibold text-ink">원본의 일부만 가져왔어요.</b> 행 수와 합계는 전체 데이터의 값이 아닐 수 있어요.</p>}
          {d.next_sync_at && <p className="-mt-2 text-[13px] text-sub">다음 자동 새로고침: {new Date(d.next_sync_at).toLocaleString('ko-KR')}</p>}
          {d.latest.suggestions.length > 0 && <Advice id={id} items={d.latest.suggestions} />}
          {d.latest.row_count > 0 && (
            <div className="grid gap-1.5">
            {fieldNames.length > MAX_COLS && (
              <p className="text-[13px] text-sub tabular-nums">{fieldNames.length}개 열 중 {cols.length}개 표시 <button className="font-semibold text-primary-text hover:underline" onClick={() => setAllCols((v) => !v)}>{allCols ? `${MAX_COLS}개만 보기` : '모든 열 보기'}</button></p>
            )}
            <RowsTable key={d.latest.id} tenant={tenant} id={id} version={d.latest.id} columns={fieldNames} cols={cols} />
            </div>
          )}
          {d.latest.row_count > 0 && <ChartBox key={d.latest.id} tenant={tenant} id={id} latest={d.latest} />}
          <details className="rounded-xl border border-grey-200 bg-white px-4 py-3">
            <summary className="cursor-pointer text-[14px] font-semibold">API로 쓰기 <span className="font-normal text-sub">· OpenAPI 3.1</span></summary>
            <div className="mt-3 grid gap-2 text-[13px]">
              <p className="text-sub">이 데이터셋의 최신 버전을 다른 서비스에서 바로 읽을 수 있어요. 데이터셋 권한이 있는 API 토큰을 만들어 Authorization 헤더에 넣으세요.</p>
              <pre className="overflow-x-auto rounded-lg bg-grey-50 p-3 font-mono text-[12px] leading-relaxed">{curlExample(tenant, `${window.location.origin}/api/v1/datasets/${id}/rows?limit=100&offset=0`)}</pre>
              <div className="flex flex-wrap gap-2">
                <button className={btn('primary', 'sm')} onClick={() => navigate(`/app/api-docs?dataset=${id}`)}>API 문서 열기</button>
                <button className={btn('grey', 'sm')} onClick={() => void download(`/datasets/${id}/openapi.json`, tenant, `${d.name}.openapi.json`).catch(setError)}>OpenAPI 문서 받기</button>
                <button className={btn('grey', 'sm')} onClick={() => navigate('/app/api-docs#tokens')}>API 토큰 만들기</button>
              </div>
            </div>
          </details>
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

// The chart needs up to 500 rows, so they are read only once it is opened.
function ChartBox({ tenant, id, latest }: { tenant: string; id: string; latest: NonNullable<Dataset['latest']> }) {
  const [rows, setRows] = useState<Record<string, unknown>[] | null>(null)
  const [error, setError] = useState<unknown>(null)
  const load = () => {
    setError(null)
    api<{ rows: Record<string, unknown>[] }>(`/datasets/${id}/rows?limit=500&version=${latest.id}`, { tenant }).then((r) => setRows(r.rows), setError)
  }
  return (
    <details className="rounded-xl border border-grey-200 bg-white px-4 py-3" onToggle={(e) => { if (e.currentTarget.open && !rows) load() }}>
      <summary className="cursor-pointer text-[14px] font-semibold">차트로 보기</summary>
      <div className="mt-3">
        <ErrorBox error={error} onRetry={load} />
        {rows ? <DatasetChart rows={rows} fields={latest.fields} /> : !error && <Skeleton className="h-64" />}
      </div>
    </details>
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

function Advice({ id, items }: { id: string; items: { level: string; code: string; message: string; field?: string | null }[] }) {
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
              {g.action && <button className={`${btn('weak', 'sm')} justify-self-start`} onClick={() => navigate(`${g.action![1]}?dataset=${id}`)}>{g.action[0]}</button>}
            </div>
          )
        })}
      </div>
    </section>
  )
}
