import { useState } from 'react'
import { type Proposal } from '../../lib/api'
import { Icon } from '../../lib/icons'
import { navigate } from '../../lib/nav'
import { stripEmoji } from '../../lib/rich'
import { btn, Chip } from '../../lib/ui'
import { TAP, Ext } from './Ext'
import { type ConnectInput, ConnectionCard } from './ConnectionCard'

// What the research found for the need (server: assistant._find_data): at most three, best first, each with why it fits
// and what is missing. Cards saved before that have no kind, why, missing or searched.
type Kind = 'dataset' | 'import' | 'reuse' | 'key' | 'guide' | 'link'
type SourceItem = { id?: string; name: string; description: string; kind?: Kind; why?: string; missing?: string[]; preset: string | null; needs_key: boolean | null; signup_url: string | null; docs_url: string | null; page: string | null; approval: string | null; cost?: string | null; host?: string | null; connection_id?: string | null; dataset_id?: string | null; connect?: ConnectInput | null }
type Input = { items: SourceItem[]; query?: string; understood?: string; searched?: { queries: string[]; places: string[]; pages: number; partial: boolean } }

const CHIP: Record<Kind, [string, 'ok' | 'blue' | 'warn' | undefined]> = { dataset: ['이미 가진 데이터', 'ok'], import: ['키 없이 바로', 'ok'], reuse: ['이미 연결됨', 'ok'], key: ['키 필요', 'blue'], guide: ['직접 내려받기', 'warn'], link: ['공식 페이지에서 확인', undefined] }
const kindOf = (s: SourceItem): Kind => s.kind ?? (!s.connect ? 'link' : s.connection_id ? 'reuse' : s.connect.form?.access === 'guide' ? 'guide' : s.needs_key ? 'key' : 'import')

export function SourcesCard({ p, tenant, edit, results, onPick, onEdit }: { p: Proposal; tenant: string; edit: boolean; results?: Record<string, string | null>; onPick: (prompt: string) => void; onEdit: (text: string) => void }) {
  const { items, understood, searched } = p.input as Input
  const [opened, setOpened] = useState<number | null>(0)  // the best match is ready to use; the others open on demand
  return (
    <section aria-label="데이터 출처" className="overflow-hidden rounded-2xl border border-grey-200 bg-white">
      <header className="border-b border-grey-100 bg-grey-50/60 px-4 py-3">
        <h3 className="flex items-center gap-2 text-[13px] font-semibold text-body"><Icon name="db" className="size-4 text-sub" />{items.length ? `조건에 맞는 데이터 ${items.length}개` : '조건에 맞는 데이터를 찾지 못했어요'}</h3>
      </header>
      <ul className="divide-y divide-grey-100">
        {items.map((s, n) => {
          const kind = kindOf(s)
          const card = s.connect && { ...s.connect, connection_id: s.connection_id, cost: s.cost }
          const direct = kind === 'import' || kind === 'reuse'  // one button, nothing to open first
          const form = card && (direct || opened === n) && <ConnectionCard i={card} id={`${p.id}-${n}`} pid={s.id} done={s.id ? results?.[s.id] : undefined} tenant={tenant} edit={edit} onAsk={onPick} quiet={n > 0 && direct} bare />
          return (
            <li key={s.name + (s.page ?? s.preset ?? s.dataset_id ?? '')} className="grid gap-2.5 px-4 py-4">
              <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[15px] font-semibold leading-snug text-ink"><span className="min-w-0 break-words">{stripEmoji(s.name)}</span><Chip tone={CHIP[kind][1]}>{CHIP[kind][0]}</Chip></p>
              {/* what can be pressed at once comes before the reasons; a form comes after them */}
              {direct && form}
              {kind === 'dataset' && <button type="button" className={`${btn(n ? 'weak' : 'primary', 'sm')} ${TAP} justify-self-start`} onClick={() => navigate(`/app/data?dataset=${s.dataset_id}`)}><Icon name="table" className="size-4" />데이터 보기</button>}
              <div className="grid gap-1 text-[13px] leading-relaxed text-sub">
                {s.why ? <p><span className="font-semibold">왜 맞는지:</span> {stripEmoji(s.why)}</p> : s.description && <p>{stripEmoji(s.description)}</p>}
                {!!s.missing?.length && <p><span className="font-semibold">알아 둘 점:</span> {s.missing.map(stripEmoji).join(' · ')}</p>}
                {s.why && s.connect?.form?.access === 'crawl' && s.description && <p className="break-words">{stripEmoji(s.description)}</p>}
              </div>
              {!direct && form}
              <div className="flex flex-wrap items-center gap-2">
                {card && !direct && opened !== n && <button type="button" aria-label={`${kind === 'key' ? '키 넣고 가져오기' : '받는 방법 보기'}: ${s.name}`} className={`${btn('weak', 'sm')} ${TAP}`} onClick={() => setOpened(n)}>{kind === 'key' ? '키 넣고 가져오기' : '받는 방법 보기'}</button>}
                {kind === 'link' && s.signup_url !== s.page && <Ext href={s.signup_url} kind="weak"><Icon name="key" className="size-4" />키 발급 안내</Ext>}
                <Ext href={s.page ?? s.docs_url}>{kind === 'link' ? '공식 페이지 열기' : '원문 보기'}</Ext>
              </div>
            </li>
          )
        })}
      </ul>
      {(understood || searched) && (
        <footer className={`grid gap-1.5 px-4 py-3 ${items.length ? 'border-t border-grey-100' : ''}`}>
          {understood && (
            <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] text-sub">
              <span className="min-w-0 break-words"><span className="font-semibold text-body">이렇게 이해했어요:</span> {stripEmoji(understood)}</span>
              <button type="button" className={`${btn('grey', 'sm')} ${TAP}`} onClick={() => onEdit(`조건을 이렇게 바꿔 줘: ${understood}`)}>조건 고치기</button>
            </p>
          )}
          {searched && (
            <p className="text-[12px] leading-relaxed text-sub">
              찾아본 곳: {searched.places.join(', ')}{searched.pages > 0 && ` · 페이지 ${searched.pages}곳`}{searched.queries.length > 0 && ` · 검색어: ${searched.queries.join(', ')}`}
              {searched.partial && ' · 시간 안에 답하지 않은 곳은 빠졌어요'}
            </p>
          )}
        </footer>
      )}
    </section>
  )
}
