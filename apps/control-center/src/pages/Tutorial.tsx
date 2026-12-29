import { useState } from 'react'
import { Dialog, dialogFooter } from '../lib/dialog'
import { Icon } from '../lib/icons'
import { navigate } from '../lib/nav'
import { btn } from '../lib/ui'
import type { Section } from './Console'

// Guide: one step per menu category, built from the same menu as the sidebar. Opened from the home page on request.

export function Tutorial({ open, sections, onClose }: { open: boolean; sections: Section[]; onClose: () => void }) {
  const [i, setI] = useState(0)
  const close = () => {
    setI(0)
    onClose()
  }
  const s = sections[i]
  if (!s) return null
  return (
    <Dialog open={open} onClose={close} title="Nexus는 이렇게 나뉘어 있어요">
      <ol className="mb-5 flex gap-1.5" aria-hidden="true">
        {sections.map((x, n) => <li key={x.title} className={`h-1.5 flex-1 rounded-full transition-colors duration-300 ${n <= i ? 'bg-primary' : 'bg-grey-100'}`} />)}
      </ol>
      <div aria-live="polite"><div key={s.title} className="rise grid gap-2">
        <p className="text-[14px] font-semibold text-primary-text">{i + 1} / {sections.length}</p>
        <h3 className="text-[22px] font-bold">{s.title}</h3>
        <p className="text-[16px] leading-relaxed text-body">{s.purpose}</p>
        <ul className="mt-3 grid gap-2">
          {s.items.map((n, k) => (
            <li key={n.label} className="rise" style={{ '--i': k + 1 } as React.CSSProperties}>
              <button type="button" onClick={() => { close(); if (n.to) navigate(n.to) }}
                className="flex w-full items-center gap-3 rounded-2xl bg-grey-50 px-4 py-3 text-left transition-colors hover:bg-grey-100">
                <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-primary-weak text-primary"><Icon name={n.icon} className="size-5" /></span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[16px] font-semibold text-ink">{n.label}</span>
                  <span className="block text-[14px] text-sub">{n.hint}</span>
                </span>
                <Icon name="arrow" className="size-4 text-grey-400" />
              </button>
            </li>
          ))}
        </ul>
      </div></div>
      <div className={`${dialogFooter} flex! items-center`}>
        <button className={btn('grey', 'md')} onClick={close}>건너뛰기</button>
        <span className="flex-1" />
        <button className={btn('grey', 'md')} disabled={i === 0} onClick={() => setI(i - 1)}>이전</button>
        {i < sections.length - 1
          ? <button className={btn()} onClick={() => setI(i + 1)}>다음</button>
          : <button className={btn()} onClick={close}>시작하기</button>}
      </div>
    </Dialog>
  )
}
