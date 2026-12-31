import { Suspense, useState } from 'react'
import { page } from '../../lib/lazy'
import { Icon } from '../../lib/icons'
import { useWide } from '../../lib/media'
import { btn, Skeleton } from '../../lib/ui'
import { go, swipe, type Definition } from './model'

const Graph = page(() => import('./Graph').then((m) => m.Graph))  // React Flow: on a phone only when asked for

/** Kinds and how they are linked: a drawing where there is room for one, and always as cards (phones, keyboard, screen readers). */
export function ObjectMap({ definition: d }: { definition: Definition }) {
  const wide = useWide()
  const [drawn, setDrawn] = useState(false)
  const name = (id: string) => d.object_types.find((o) => o.id === id)?.label
  return (
    <>
      {!wide && !drawn && d.link_types.length > 0 && <div><button className={btn('grey')} onClick={() => setDrawn(true)}>관계를 그림으로 보기</button></div>}
      {(wide || drawn) && d.link_types.length > 0 && <Suspense fallback={<Skeleton className="h-[420px]" />}><Graph definition={d} /></Suspense>}
      <ul aria-label="객체 종류와 관계" className={`${swipe} sm:grid-cols-2`}>
        {d.object_types.map((o) => {
          const links = d.link_types.flatMap((l) => [
            ...(l.from_id === o.id ? [{ id: `${l.id}>`, label: l.label, to: name(l.to_id), many: false }] : []),
            ...(l.to_id === o.id ? [{ id: `${l.id}<`, label: l.label, to: name(l.from_id), many: l.cardinality === 'N:1' }] : [])])
          return (
            <li key={o.id} className="grid min-w-0 content-start gap-3 rounded-[var(--radius-card)] border border-grey-200 bg-white p-5">
              <div><h2 className="break-words text-[17px] font-bold">{o.label}</h2>{o.description && <p className="mt-0.5 text-[14px] leading-relaxed text-body">{o.description}</p>}</div>
              {links.length ? <ul className="grid gap-2">{links.map((l) => (
                <li key={l.id} className="flex items-start gap-2 text-[14px]"><Icon name="link" className="mt-0.5 size-4 shrink-0 text-sub" />
                  <span className="min-w-0"><b className="font-semibold">{l.to}</b> {l.many ? '여러 개' : '하나'}<span className="block text-[13px] text-sub">{l.label}</span></span></li>))}</ul>
                : <p className="text-[14px] text-sub">이어진 객체가 없어요.</p>}
              <div><button className={btn('grey', 'sm')} aria-label={`${o.label} 찾아보기`} onClick={() => go({ type: o.api_name })}>찾아보기</button></div>
            </li>
          )
        })}
      </ul>
    </>
  )
}
