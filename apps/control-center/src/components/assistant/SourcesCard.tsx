import { useState } from 'react'
import { type Proposal } from '../../lib/api'
import { Icon } from '../../lib/icons'
import { navigate } from '../../lib/nav'
import { stripEmoji } from '../../lib/rich'
import { btn, Chip } from '../../lib/ui'
import { TAP, Ext } from './Ext'
import { type Draft, type ConnectInput, ConnectionCard } from './ConnectionCard'

// Where each found source comes from, what it holds and where its key is issued. Display only: nothing runs from here.
type SourceItem = { name: string; description: string; preset: string | null; needs_key: boolean; signup_url: string | null; docs_url: string | null; page: string | null; approval: string | null; samples: string[]; format: string | null; host?: string | null; connection_id?: string | null; connect?: ConnectInput | null; draft?: Draft | null }

export function SourcesCard({ p, tenant, edit, onPick }: { p: Proposal; tenant: string; edit: boolean; onPick: (prompt: string) => void }) {
  const items = (p.input as { items: SourceItem[] }).items
  const [opened, setOpened] = useState<number | null>(null)
  return (
    <section aria-label="데이터 출처" className="mt-3 overflow-hidden rounded-2xl border border-grey-200 bg-white">
      <header className="flex items-center justify-between gap-3 border-b border-grey-100 bg-grey-50/60 px-4 py-2.5">
        <h3 className="flex items-center gap-2 text-[13px] font-semibold text-body"><Icon name="db" className="size-4 text-sub" />데이터 출처 {items.length}곳</h3>
        <span className="text-[12px] text-sub">발급 조건은 각 원문 기준</span>
      </header>
      <ul className="divide-y divide-grey-100">
        {items.map((s, n) => {
          // the form this source connects with: its directory preset, or a custom REST draft from research
          const form: ConnectInput | null = s.connect ?? (s.draft ? { preset: 'custom_rest', name: s.draft.name, source_name: s.name, needs_key: true, auth_type: s.draft.auth_type, draft: s.draft, signup_url: s.signup_url, approval: s.approval, key_label: null, note: null } : null)
          return (
          <li key={s.name + (s.page ?? s.preset ?? '')} className="grid gap-2.5 px-4 py-4">
            <div className="grid gap-1">
              <p className="text-[15px] font-semibold leading-snug text-ink">{stripEmoji(s.name)}</p>
              {s.description && <p className="text-[14px] leading-relaxed text-sub">{stripEmoji(s.description)}</p>}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {s.connection_id ? <Chip tone="ok">이미 연결됨</Chip> : <Chip tone={s.needs_key ? 'blue' : 'ok'}>{s.needs_key ? '키 필요' : '키 없이 사용'}</Chip>}
              {s.host && <span className="text-[12px] text-sub">{s.host}</span>}
              {s.format && <Chip>{s.format}</Chip>}
              {s.approval && <Chip>승인 {s.approval}</Chip>}
            </div>
            {s.samples.length > 0 && <p className="text-[13px] text-sub"><span className="font-semibold text-body">제공 항목</span> {s.samples.join(' · ')}</p>}
            <div className="flex flex-wrap items-center gap-2 pt-0.5">
              {s.connection_id ? <>
                {form ? <button type="button" aria-label={`기존 연결 사용: ${s.name}`} aria-expanded={opened === n} className={`${btn('primary', 'sm')} ${TAP}`} onClick={() => setOpened(opened === n ? null : n)}><Icon name="plug" className="size-4" />{opened === n ? '닫기' : '기존 연결 사용'}</button>
                  : <button type="button" aria-label={`기존 연결 사용: ${s.name}`} className={`${btn('primary', 'sm')} ${TAP}`} onClick={() => navigate(`/app/data?connection=${s.connection_id}`)}><Icon name="table" className="size-4" />기존 연결 사용</button>}
                <button type="button" className={`${btn('weak', 'sm')} ${TAP}`} onClick={() => navigate('/app/pipelines')}><Icon name="layers" className="size-4" />데이터 가공</button>
              </> : s.needs_key && <Ext href={s.signup_url} kind="primary"><Icon name="key" className="size-4" />키 발급받기</Ext>}
              <Ext href={s.docs_url}>API 안내</Ext>
              {s.page !== s.signup_url && <Ext href={s.page}>원문 보기</Ext>}
              {!s.connection_id && (form ? <button type="button" aria-label={`연결: ${s.name}`} aria-expanded={opened === n} className={`${btn('weak', 'sm')} ${TAP}`} onClick={() => setOpened(opened === n ? null : n)}><Icon name="plug" className="size-4" />{opened === n ? '연결 닫기' : '연결'}</button>
                : s.preset && <button type="button" aria-label={`이걸로 연결: ${s.name}`} className={`${btn('weak', 'sm')} ${TAP}`} onClick={() => onPick(`${s.name}(${s.preset}) 연결을 제안해 줘`)}><Icon name="plug" className="size-4" />이걸로 연결</button>)}
            </div>
            {opened === n && form && <ConnectionCard i={s.connection_id ? { ...form, connection_id: s.connection_id } : form} id={`${p.id}-${n}`} tenant={tenant} edit={edit} onAsk={onPick} />}
          </li>
          )
        })}
      </ul>
    </section>
  )
}
