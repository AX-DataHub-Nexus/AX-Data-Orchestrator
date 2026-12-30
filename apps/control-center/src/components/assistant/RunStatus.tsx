import { useEffect, useState } from 'react'
import { api, type Dataset, type DatasetRun } from '../../lib/api'
import { Icon } from '../../lib/icons'
import { navigate } from '../../lib/nav'
import { btn, Chip, CopyButton, ErrorBox } from '../../lib/ui'
import { ValueCell } from '../data/ValueCell'
import { TAP } from './Ext'

const DONE = ['COMPLETED', 'FAILED', 'CANCELLED']
// What the worker does for an import, in order (worker ingest → profile.analyze). Decorative pacing only: the real
// state is the job_state chip, and the report below comes from the stored profile.
const STEPS = ['응답 받기', '열 구조 읽기', '형식 판별', '개인정보 검사', '품질 점검']
const PCT = (n: number | undefined) => `${Math.round((n ?? 0) * 100)}%`
const TYPE_KO: Record<string, string> = { string: '글자', integer: '정수', number: '숫자', boolean: '참/거짓', array: '목록', object: '객체', null: '비어 있음' }

function Analyzing({ state }: { state: string }) {
  const [step, setStep] = useState(0)
  useEffect(() => {
    const t = setInterval(() => setStep((s) => Math.min(s + 1, STEPS.length - 1)), 1400)
    return () => clearInterval(t)
  }, [])
  return (
    <div className="grid gap-2.5">
      <p role="status" className="flex items-center gap-2 text-sub"><Chip>{state === 'RUNNING' ? '가져오는 중' : '차례를 기다리는 중'}</Chip>데이터를 가져오고 있어요</p>
      <ol aria-hidden="true" className="flex flex-wrap gap-1.5">
        {STEPS.map((s, n) => (
          <li key={s} className={`flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[12px] transition-colors duration-500 ${n < step ? 'bg-primary/10 text-primary-text' : n === step ? 'bg-white text-ink ring-1 ring-primary/40' : 'bg-white text-sub'}`}>
            <span className={`size-1.5 rounded-full ${n < step ? 'bg-primary' : n === step ? 'animate-pulse bg-primary' : 'bg-grey-300'}`} />{s}
          </li>
        ))}
      </ol>
      <div className="h-1 overflow-hidden rounded-full bg-grey-200"><div className="h-full origin-left rounded-full bg-primary/60 transition-transform duration-700" style={{ transform: `scaleX(${((step + 1) / STEPS.length) * 0.9})` }} /></div>
    </div>
  )
}

// The analysis report: real profile output of the stored version (rows, columns, types, missing values, PII, issues).
function Report({ d }: { d: Dataset }) {
  const l = d.latest
  if (!l) return null
  const sugg = l.suggestions ?? []
  const key = sugg.find((s) => s.code === 'KEY')?.field
  const issues = sugg.filter((s) => s.code !== 'KEY')
  return (
    <div className="grid gap-2.5">
      {l.fields.length > 0 && (
        <div className="max-h-56 overflow-auto rounded-lg bg-white">
          <table className="w-full text-left text-[13px]">
            <caption className="sr-only">열별 형식과 빈 값 비율</caption>
            <thead className="sticky top-0 bg-white text-[12px] text-sub"><tr><th scope="col" className="px-2.5 py-1.5 font-semibold">열</th><th scope="col" className="px-2.5 py-1.5 font-semibold">형식</th><th scope="col" className="px-2.5 py-1.5 text-right font-semibold">빈 값</th></tr></thead>
            <tbody className="divide-y divide-grey-100">
              {l.fields.slice(0, 50).map((f) => (
                <tr key={f.name}>
                  <td className="max-w-[14rem] truncate px-2.5 py-1.5 font-mono text-[12.5px] text-body" title={f.name}>{f.name}{f.name === key && <Chip tone="ok">키 후보</Chip>}{f.pii && <Chip tone="warn">개인정보</Chip>}</td>
                  <td className="px-2.5 py-1.5 text-sub">{f.format === 'date' ? '날짜' : TYPE_KO[f.type ?? ''] ?? f.type}</td>
                  <td className={`px-2.5 py-1.5 text-right tabular-nums ${(f.null_rate ?? 0) >= 0.5 ? 'text-err' : 'text-sub'}`}>{PCT(f.null_rate)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {issues.length > 0 && (
        <ul className="grid gap-1 text-[13px]">
          {issues.slice(0, 8).map((s, n) => <li key={n} className="flex gap-2"><Chip tone={s.level === 'warn' ? 'warn' : 'blue'}>{s.level === 'warn' ? '확인' : '참고'}</Chip><span className="text-body">{s.message}</span></li>)}
        </ul>
      )}
    </div>
  )
}

const FIRST = 5, COLS = 12
// One cell for a spreadsheet: no tabs or line breaks, and no text that would run as a formula (same rule as the CSV export)
const cell = (v: unknown) => {
  const s = (v == null ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v)).replace(/[\t\r\n]+/g, ' ')
  return typeof v === 'string' && /^[=+\-@]/.test(s) ? `'${s}` : s
}

// The first rows as they are stored, so the person sees the data itself before any figures about it.
function FirstRows({ tenant, d }: { tenant: string; d: Dataset }) {
  const [rows, setRows] = useState<Record<string, unknown>[] | null>(null)
  const [error, setError] = useState<unknown>(null)
  useEffect(() => { api<{ rows: Record<string, unknown>[] }>(`/datasets/${d.id}/rows?limit=${FIRST}`, { tenant }).then((r) => setRows(r.rows), setError) }, [tenant, d.id, d.version_id])
  if (error) return <ErrorBox error={error} />
  if (!rows) return <div aria-hidden="true" className="h-40 animate-pulse rounded-lg bg-white" />
  if (!rows.length) return null
  const all = d.latest?.fields.length ? d.latest.fields.map((f) => f.name) : Object.keys(rows[0])
  const cols = all.slice(0, COLS)
  return (
    <div className="grid gap-1.5">
      {/* tabIndex: a keyboard user can scroll the wide table */}
      <div tabIndex={0} role="group" aria-label="가져온 데이터의 처음 몇 행" className="overflow-x-auto rounded-lg bg-white">
        <table className="w-full text-left text-[13px]">
          <caption className="sr-only">처음 {rows.length}행</caption>
          <thead><tr>{cols.map((c) => <th key={c} scope="col" className="whitespace-nowrap border-b border-grey-100 px-2.5 py-1.5 font-semibold">{c}</th>)}</tr></thead>
          <tbody>{rows.map((r, n) => <tr key={n}>{cols.map((c) => <td key={c} className="max-w-[200px] truncate border-b border-grey-50 px-2.5 py-1.5 tabular-nums"><ValueCell v={r[c]} /></td>)}</tr>)}</tbody>
        </table>
      </div>
      <p className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-sub">
        처음 {rows.length}행{all.length > COLS ? ` · 열 ${all.length}개 중 ${COLS}개` : ''}
        <CopyButton size="sm" label="이 표 복사" text={[cols, ...rows.map((r) => cols.map((c) => r[c]))].map((r) => r.map(cell).join('\t')).join('\n')} />
      </p>
    </div>
  )
}

// One import run in the chat: progress while the job runs (polls briefly, no endless polling), then the first rows,
// the next steps, and the report for who wants it.
export function RunStatus({ tenant, id, onAsk }: { tenant: string; id: string; onAsk?: (t: string) => void }) {
  const [d, setD] = useState<Dataset | null>(null)
  const [late, setLate] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [round, setRound] = useState(0)  // bumped by "다시 가져오기": polls the new run
  const [retrying, setRetrying] = useState(false)
  const [dailyOn, setDailyOn] = useState(false)
  const [cut, setCut] = useState(false)  // the source had more than was brought in
  useEffect(() => {
    let n = 0, stop = false, t: ReturnType<typeof setTimeout>
    const tick = async () => {
      try {
        const x = await api<Dataset>(`/datasets/${id}`, { tenant, poll: n > 0 })
        if (stop) return
        setD(x)
        if (x.job_state && DONE.includes(x.job_state) && (round === 0 || n > 0)) return
      } catch (err) { if (!stop) setError(err); return }
      if (++n >= 45) { setLate(true); return }  // about 90 seconds; the data page keeps tracking it
      t = setTimeout(() => void tick(), 2000)
    }
    void tick()
    return () => { stop = true; clearTimeout(t) }
  }, [tenant, id, round])
  const ready = d?.job_state === 'COMPLETED' ? d.version_id : null
  useEffect(() => {
    if (ready) api<DatasetRun[]>(`/datasets/${id}/runs`, { tenant }).then((r) => setCut(!!r[0]?.truncated), () => setCut(false))  // only a note: nothing to report when it fails
  }, [tenant, id, ready])
  const retry = async () => {
    setRetrying(true); setError(null)
    try { await api(`/datasets/${id}/refresh`, { tenant, method: 'POST' }); setLate(false); setD(null); setRound((r) => r + 1) } catch (err) { setError(err) } finally { setRetrying(false) }
  }
  const daily = async () => {
    setRetrying(true); setError(null)
    try {
      await api(`/datasets/${id}/schedule`, { tenant, method: 'PUT', body: JSON.stringify({ every_hours: 24 }) })
      setD((x) => x && { ...x, sync_every_hours: 24 })
      setDailyOn(true)
    } catch (err) { setError(err) } finally { setRetrying(false) }
  }
  const st = d?.job_state ?? 'QUEUED'
  const failed = st === 'FAILED' || st === 'CANCELLED'
  return (
    <div className="grid gap-2.5 rounded-xl bg-grey-50 px-3 py-3 text-[14px]">
      <div role="status">{st === 'COMPLETED' ? <p className="flex flex-wrap items-center gap-2"><Chip tone="ok">가져왔어요</Chip><span className="font-semibold tabular-nums text-ink">{(d?.row_count ?? 0).toLocaleString()}행{cut && <span className="font-normal text-sub"> · 원본의 일부만 가져왔어요</span>}</span></p>
        : failed ? <p className="text-err">가져오지 못했어요{d?.job_error_message || d?.job_error ? `: ${d.job_error_message ?? d.job_error}` : ''}</p>
        : late ? <p className="text-sub">아직 가져오는 중이에요. 데이터 화면에서 이어서 볼 수 있어요.</p> : null}</div>
      {st === 'COMPLETED' ? d?.version_id && <FirstRows tenant={tenant} d={d} /> : !failed && !late && <Analyzing state={st} />}
      <ErrorBox error={error} />
      <div className="flex flex-wrap gap-2">
        {st === 'COMPLETED' && <button type="button" className={`${btn('primary', 'sm')} ${TAP}`} onClick={() => navigate(`/app/data?dataset=${id}`)}><Icon name="table" className="size-4" />데이터 보기</button>}
        {/* an upload or a processed result has no source to fetch again; only people who can edit get to run an import here */}
        {st === 'COMPLETED' && d?.connection_id && !d.sync_every_hours && <button type="button" className={`${btn('weak', 'sm')} ${TAP}`} disabled={retrying} onClick={() => void daily()}><Icon name="refresh" className="size-4" />매일 새로 가져오기</button>}
        {failed && <button type="button" className={`${btn('primary', 'sm')} ${TAP}`} disabled={retrying} onClick={() => void retry()}>{retrying ? '다시 요청하는 중…' : '다시 가져오기'}</button>}
        {st === 'COMPLETED' && <>
          <button type="button" className={`${btn('weak', 'sm')} ${TAP}`} onClick={() => onAsk ? onAsk(`데이터셋 ${id}의 분석 리포트를 보고 가공 파이프라인을 제안해 줘.`) : navigate(`/app/pipelines?dataset=${id}`)}><Icon name="layers" className="size-4" />깔끔하게 정리하기</button>
          <button type="button" className={`${btn('weak', 'sm')} ${TAP}`} onClick={() => navigate(`/app/api-docs?dataset=${id}`)}><Icon name="code" className="size-4" />API로 쓰기</button>
        </>}
        {late && <button type="button" className={`${btn('grey', 'sm')} ${TAP}`} onClick={() => navigate(`/app/data?dataset=${id}`)}>데이터 화면에서 보기</button>}
      </div>
      {dailyOn && <p role="status" className="text-[13px] text-sub">매일 자동으로 새로 가져와요. 끄려면 데이터 화면에서 이 데이터를 열고 '자동 새로고침'을 끔으로 바꿔 주세요.</p>}
      {st === 'COMPLETED' && !!d?.latest?.fields.length && (
        <details className="group text-[13px]">
          <summary className={`inline-flex min-h-8 cursor-pointer items-center gap-1 font-semibold text-sub ${TAP}`}>열과 품질 살펴보기{d.warnings > 0 && ` · 확인할 것 ${d.warnings}개`}<Icon name="chevron" className="size-3.5 transition-transform group-open:rotate-90" /></summary>
          <div className="pt-2"><Report d={d} /></div>
        </details>
      )}
    </div>
  )
}
