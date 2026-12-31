import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { api, ApiError } from '../../lib/api'
import { Icon } from '../../lib/icons'
import { appUrl } from '../../lib/nav'
import { Select } from '../../lib/select'
import { btn, Card, Chip, Empty, ErrorBox, inputMd, Skeleton } from '../../lib/ui'
import { ValueCell } from '../data/ValueCell'
import { Health } from './Health'
import { go, num, SEVERITY, titleOf, type LinkedPage, type LinkRef, type Obj, type ObjDetail, type ObjectType, type ObjPage, type Property, type Published, type usePlace } from './model'

const PAGE = 20
const path = (type: string, key?: string) => `/ontology/objects/${type}${key === undefined ? '' : `/${encodeURIComponent(key)}`}`

function Val({ p, v, id }: { p: Property; v: unknown; id: boolean }) {
  if (v == null || v === '') return <span className="text-sub">비어 있음</span>
  if (typeof v === 'boolean') return v ? '예' : '아니요'
  // thousands separators only where they help: not on ids, years or phone numbers
  return <><ValueCell v={v} num={!id && !p.pii && (!!p.unit || Math.abs(Number(v)) >= 10_000)} />{p.unit && ` ${p.unit}`}</>
}
const isKey = (o: ObjectType, p: Property) => !!p.source_column && o.key.includes(p.source_column)

/** Rows of the object store as things people know: pick a kind, find one, follow what it is linked to. */
export function Explore({ tenant, onto, place, edit, reload }: { tenant: string; onto: Published; place: ReturnType<typeof usePlace>; edit: boolean; reload: () => Promise<void> }) {
  const kinds = onto.definition!.object_types
  const o = kinds.find((k) => k.api_name === place.type) ?? (place.type ? undefined : kinds[0])
  const bound = onto.bindings.find((b) => b.object_type_id === o?.id)
  if (place.type && !o) return <Empty icon="search" title="없는 객체 종류예요" body="이름이 바뀌었거나 온톨로지에서 빠졌어요." action={<button className={btn('grey')} onClick={() => go({})}>전체 보기</button>} />
  if (o && place.key !== null) return <Detail key={`${o.id}:${place.key}`} tenant={tenant} o={o} objKey={place.key} kinds={kinds} />
  return (
    <>
      <ul aria-label="객체 종류" className="no-scrollbar -mx-4 flex snap-x scroll-px-4 gap-2 overflow-x-auto px-4 py-1 sm:mx-0 sm:flex-wrap sm:px-1">
        {kinds.map((k) => {
          const b = onto.bindings.find((x) => x.object_type_id === k.id)
          return (
            <li key={k.id} className="shrink-0 snap-start">
              <button aria-pressed={k === o} onClick={() => go({ type: k.api_name })} className={`grid min-h-14 min-w-28 max-w-64 content-center rounded-2xl border px-4 py-2 text-left transition-colors ${k === o ? 'border-primary bg-primary-weak' : 'border-grey-200 bg-white hover:bg-grey-50'}`}>
                <span className="truncate text-[15px] font-semibold">{k.label}</span>
                {b && <span className="text-[13px] tabular-nums text-sub">{num(b.row_count)}개{b.truncated ? ' · 일부' : ''}</span>}
              </button>
            </li>
          )
        })}
      </ul>
      {o && <>
        {bound && <Health tenant={tenant} o={o} bound={bound} definition={onto.definition!} edit={edit} issue={place.issue} reload={reload} />}
        <List key={`${o.id}:${place.by}:${place.q}:${place.issue}`} tenant={tenant} o={o} by={place.by} q={place.q ?? ''} issue={place.issue} />
      </>}
    </>
  )
}

/** A list that grows with '더 보기'. A cursor the data outran (409) starts over from the first page. */
function usePages<P extends ObjPage>(tenant: string, url: string) {
  const [page, setPage] = useState<P | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const load = useCallback(async (cursor?: string) => {
    setBusy(true); setError(null)
    try {
      const next = await api<P>(cursor ? `${url}&cursor=${encodeURIComponent(cursor)}` : url, { tenant })
      setPage((p) => (cursor && p ? { ...next, items: [...p.items, ...next.items] } : next))
    } catch (e) { setError(e) } finally { setBusy(false) }
  }, [tenant, url])
  useEffect(() => { void load() }, [load])
  const expired = error instanceof ApiError && error.problem.error_code === 'CONFLICT.CURSOR_EXPIRED'
  const more = page?.next_cursor
  return { page, busy, box: <ErrorBox error={error} onRetry={() => void load(expired || !more ? undefined : more)} />, failed: !!error, more: more && !error ? () => void load(more) : undefined }
}

function List({ tenant, o, by, q, issue }: { tenant: string; o: ObjectType; by: string | null; q: string; issue: string | null }) {
  const first = o.title_property ?? o.properties.find((p) => isKey(o, p))?.api_name ?? o.properties[0].api_name
  const [field, setField] = useState(o.properties.some((p) => p.api_name === by) ? by! : first)
  const [text, setText] = useState(q)
  const where = q ? `&where=${encodeURIComponent(`${field}:contains:${q}`)}` : ''
  // the field picked but not searched yet must not reload the list: it is read from the address (by), not the picker
  const [url] = useState(`${path(o.api_name)}?limit=${PAGE}${where}${issue ? `&issue=${encodeURIComponent(issue)}` : ''}`)
  const { page, busy, box, failed, more } = usePages<ObjPage>(tenant, url)
  const find = (e: FormEvent) => { e.preventDefault(); go(text.trim() ? { type: o.api_name, by: field, q: text.trim() } : { type: o.api_name }) }
  return (
    <Card title={o.label}>
      <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
        {o.description && <p className="-mt-2 text-[14px] leading-relaxed text-body">{o.description}</p>}
        <form role="search" onSubmit={find} className="grid grid-cols-[minmax(0,1fr)_auto] gap-2 sm:grid-cols-[200px_minmax(0,1fr)_auto]">
          <Select className="max-sm:col-span-2" label="어디에서 찾을까요" value={field} onChange={setField} options={o.properties.map((p) => ({ value: p.api_name, label: p.label }))} />
          <input className={inputMd} type="search" maxLength={200} value={text} onChange={(e) => setText(e.target.value)} placeholder="일부 글자로 찾기" aria-label={`${o.label} 찾기`} />
          <button className={btn('grey')}>찾기</button>
        </form>
        {issue && <p className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-warn-weak px-4 py-2.5 text-[14px] text-body">확인할 점이 있는 {o.label}만 보고 있어요.<button className={btn('grey', 'sm')} onClick={() => go({ type: o.api_name })}>전체 보기</button></p>}
        {box}
        {!page && !failed && <div role="status" aria-label="불러오는 중이에요"><Skeleton count={4} /></div>}
        {page && <p role="status" className="text-[13px] tabular-nums text-sub">{q ? `'${q}'(으)로 찾은 ` : ''}{num(page.total)}개{page.truncated ? ' · 원본의 일부만 가져와서 빠진 것이 있어요' : page.truncated === null ? ' · 원본을 전부 가져왔는지는 확인되지 않았어요' : ''}</p>}
        {page?.total === 0 && <Empty icon="search" title={q ? '맞는 것이 없어요' : '객체가 없어요'} body={q ? '다른 글자로 찾거나, 찾을 곳을 바꿔 보세요.' : undefined}
          action={q && <button className={btn('grey')} onClick={() => go({ type: o.api_name })}>전체 보기</button>} />}
        {page && page.items.length > 0 && <Objects items={page.items} o={o} />}
        {more && <button className={btn('grey')} disabled={busy} onClick={more}>{busy ? '불러오는 중…' : '더 보기'}</button>}
      </div>
    </Card>
  )
}

function Objects({ items, o }: { items: Obj[]; o: ObjectType }) {
  const about = o.properties.filter((p) => p.api_name !== o.title_property && (o.title_property || !isKey(o, p)) && p.type !== 'json').slice(0, 3)
  return (
    <ul className="grid grid-cols-[minmax(0,1fr)] gap-2">
      {items.map((x) => {
        const to = { type: o.api_name, key: x.key }
        return (
          <li key={x.key}>
            <a href={appUrl(`/app/ontology?${new URLSearchParams(to)}`)} onClick={(e) => { if (!e.metaKey && !e.ctrlKey) { e.preventDefault(); go(to) } }}
              className="flex min-h-14 items-center gap-3 rounded-2xl border border-grey-100 px-4 py-2.5 hover:bg-grey-50">
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[16px] font-semibold">{titleOf(x)}</span>
                <span className="block truncate text-[13px] text-sub">{about.filter((p) => x.properties[p.api_name] != null).map((p, i) => <span key={p.id}>{i > 0 && ' · '}{p.label} <Val p={p} v={x.properties[p.api_name]} id={isKey(o, p)} /></span>)}</span>
              </span>
              {x.violations.length > 0 && <Chip tone="warn">확인 {x.violations.length}</Chip>}
              <Icon name="chevron" className="size-5 shrink-0 text-grey-400" />
            </a>
          </li>
        )
      })}
    </ul>
  )
}

function Detail({ tenant, o, objKey, kinds }: { tenant: string; o: ObjectType; objKey: string; kinds: ObjectType[] }) {
  const [x, setX] = useState<ObjDetail | null>(null)
  const [error, setError] = useState<unknown>(null)
  const head = useRef<HTMLHeadingElement>(null)
  const load = useCallback(() => { setError(null); api<ObjDetail>(path(o.api_name, objKey), { tenant }).then(setX, setError) }, [tenant, o.api_name, objKey])
  useEffect(load, [load])
  useEffect(() => { if (x) { window.scrollTo({ top: 0 }); head.current?.focus({ preventScroll: true }) } }, [x])
  const missing = error instanceof ApiError && error.problem.error_code === 'VAL.NOT_FOUND'
  return (
    <>
      <div><button className={btn('grey', 'sm')} onClick={() => go({ type: o.api_name })}><Icon name="arrow" className="size-4 rotate-180" />{o.label} 목록</button></div>
      {missing ? <Empty icon="search" title={`이 ${o.label}을(를) 찾을 수 없어요`} body="데이터가 새로 바뀌면서 없어졌을 수 있어요." /> : <ErrorBox error={error} onRetry={load} />}
      {!x && !error && <div role="status" aria-label="불러오는 중이에요"><Skeleton className="h-40" count={2} /></div>}
      {x && <>
        <Card>
          <p className="text-[14px] font-semibold text-primary-text">{o.label}</p>
          <h2 ref={head} tabIndex={-1} className="break-words text-[22px] font-bold outline-none">{titleOf(x)}</h2>
          {x.violations.length > 0 && <div className="mt-3 rounded-xl bg-warn-weak px-4 py-3"><p className="text-[14px] font-semibold text-warn">규칙과 맞지 않는 점</p>
            <ul className="mt-1.5 grid gap-1.5 text-[14px]">{x.violations.map((r) => <li key={r.rule_id} className="flex flex-wrap items-center gap-2"><Chip tone={SEVERITY[r.severity][1]}>{SEVERITY[r.severity][0]}</Chip>{r.label}</li>)}</ul></div>}
          <dl className="mt-4 grid gap-x-8 sm:grid-cols-2">
            {o.properties.map((p) => (
              <div key={p.id} className="grid min-w-0 grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-3 border-t border-grey-100 py-2.5 text-[15px]">
                <dt className="min-w-0 break-words text-sub" title={p.description || undefined}>{p.label}</dt>
                <dd className="min-w-0 break-words"><Val p={p} v={x.properties[p.api_name]} id={isKey(o, p)} /></dd>
              </div>
            ))}
          </dl>
        </Card>
        {x.links.map((l) => <Linked key={`${l.link}:${l.direction}`} tenant={tenant} o={o} objKey={objKey} link={l} other={kinds.find((k) => k.api_name === l.object_type)!} />)}
        {x.links.length === 0 && <p className="text-[14px] text-sub">{o.label}에는 이어진 관계가 없어요.</p>}
      </>}
    </>
  )
}

function Linked({ tenant, o, objKey, link, other }: { tenant: string; o: ObjectType; objKey: string; link: LinkRef; other: ObjectType }) {
  const { page, busy, box, failed, more } = usePages<LinkedPage>(tenant, `${path(o.api_name, objKey)}/links/${link.link}?direction=${link.direction}&limit=5`)
  return (
    <Card title={`${other.label}${page && link.many ? ` ${num(page.total)}개` : ''}`} action={page && !page.verified && <Chip tone="warn">미검증</Chip>}>
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
        <p className="-mt-3 text-[13px] leading-relaxed text-sub">{link.label}{other === o ? (link.direction === 'to' ? ' · 여기서 가리키는 것' : ' · 여기를 가리키는 것') : ''}{page && !page.verified && ' · 원본을 전부 가져왔는지 확인되지 않아 빠진 것이 있을 수 있어요'}</p>
        {box}
        {!page && !failed && <Skeleton />}
        {page?.total === 0 && <p className="text-[14px] text-sub">이어진 {other.label}이(가) 없어요.</p>}
        {page && page.items.length > 0 && <Objects items={page.items} o={other} />}
        {more && <button className={btn('grey', 'sm')} disabled={busy} onClick={more}>{busy ? '불러오는 중…' : '더 보기'}</button>}
      </div>
    </Card>
  )
}
