import { memo, useEffect, useMemo, useState } from 'react'
import { api, type Catalog, type Dataset, type FieldSpec } from '../../lib/api'
import { Select } from '../../lib/select'
import { btn, ErrorBox } from '../../lib/ui'
import { type Cfg, type AiPlan, type Step, KINDS, OPS, list } from './model'
import { suggest } from './suggest'

const EXAMPLES = ['지역별 매출 합계를 큰 순으로', '최근 30일 주문만 남겨 줘', '이메일·전화번호 열은 빼 줘', '상위 10개만 보여 줘']

const AGG = [['count', '개수'], ['sum', '합계'], ['avg', '평균'], ['min', '최솟값'], ['max', '최댓값']] as const

export const field = 'h-10 rounded-[12px] border border-grey-200 bg-white px-3 text-[14px] text-ink focus:border-primary focus:outline-none focus:ring-4 focus:ring-primary/15'

const small = `${field} w-full`

const labelCls = 'grid gap-1 text-[13px] font-semibold text-body'

// memo: takes the step's id and data (not the node), so dragging a block, which only moves its position, skips this panel
export const Config = memo(function Config({ id, data, tenant, columns, disabled, onSet, source }: { id: string; data: Step['data']; tenant: string; columns: string[]; disabled: boolean; onSet: (id: string, p: Cfg) => void; source: Step['data'] | null }) {
  const step = { id, data }
  const onChange = (p: Cfg) => onSet(id, p)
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
})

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
