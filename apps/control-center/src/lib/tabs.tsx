import { useId, type KeyboardEvent, type ReactNode } from 'react'

// WAI-ARIA tabs (automatic activation): one tab stop, arrows/Home/End move and select. Only the active panel is rendered.
const LOOK = {
  segment: {
    list: 'no-scrollbar inline-flex max-w-full gap-1 justify-self-start overflow-x-auto rounded-2xl bg-grey-100 p-1',
    tab: 'h-8 shrink-0 rounded-lg px-3.5 text-[14px] max-md:h-10 font-semibold transition-[background-color,color,box-shadow] duration-200',
    on: 'bg-white text-ink ring-1 ring-grey-200', off: 'text-sub hover:text-ink',
  },
  pill: {
    list: 'no-scrollbar -mx-6 mb-8 flex gap-2 overflow-x-auto px-6 md:mx-0 md:flex-wrap md:overflow-visible md:px-0',
    tab: 'h-9 shrink-0 rounded-full px-4 text-[14px] font-semibold transition-colors',
    on: 'bg-ink text-white', off: 'bg-grey-100 text-body hover:bg-grey-200',
  },
}

export function Tabs<K extends string>({ label, tabs, value, onChange, look = 'segment', panelClassName = 'grid grid-cols-[minmax(0,1fr)] gap-6', children }: {
  label: string; tabs: readonly (readonly [K, ReactNode])[]; value: K; onChange: (k: K) => void
  look?: keyof typeof LOOK; panelClassName?: string; children: ReactNode
}) {
  const id = useId()
  const s = LOOK[look]
  const keys = tabs.map(([k]) => k)
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const i = keys.indexOf(value)
    const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: keys.length - 1 }[e.key]
    if (next === undefined || !keys.length) return
    e.preventDefault()
    const j = (next + keys.length) % keys.length
    onChange(keys[j])
    e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]')[j]?.focus()
  }
  return (
    <>
      <div role="tablist" aria-label={label} aria-orientation="horizontal" className={s.list} onKeyDown={onKey}>
        {tabs.map(([k, text]) => (
          <button key={k} id={`${id}-tab-${k}`} role="tab" type="button" aria-selected={k === value} aria-controls={k === value ? `${id}-panel` : undefined}
            tabIndex={k === value ? 0 : -1} onClick={() => onChange(k)} className={`${s.tab} ${k === value ? s.on : s.off}`}>{text}</button>
        ))}
      </div>
      <div role="tabpanel" id={`${id}-panel`} aria-labelledby={`${id}-tab-${value}`} className={panelClassName}>{children}</div>
    </>
  )
}
