import { useEffect, useId, useRef, useState, type CSSProperties, type KeyboardEvent } from 'react'
import { Icon } from './icons'

// Custom dropdown (WAI-ARIA select-only combobox): a button that opens a listbox. Keyboard: arrows, Home/End,
// Enter/Space to pick, Esc to close, letters jump to the next match. A visually hidden input keeps native
// `required` form validation working. The list is position: fixed at the button (so a dialog's or card's scroller
// never clips it or grows a scrollbar), opens upward when there is no room below, and closes on outside scroll.
export type Option = { value: string; label: string; hint?: string; disabled?: boolean; icon?: React.ReactNode }
const SIZE = {
  lg: 'h-12 rounded-xl px-3.5 text-base',
  md: 'h-10 rounded-xl px-3 text-[15px] max-md:h-11',
  sm: 'h-9 rounded-lg px-2.5 text-[14px] pointer-coarse:h-11',
}

export function Select({ value, onChange, options, placeholder = '고르세요', size = 'md', id, label, required, disabled, tone = 'outline', className = '', ...aria }: {
  value: string; onChange: (v: string) => void; options: Option[]; placeholder?: string; size?: keyof typeof SIZE
  id?: string; label: string; required?: boolean; disabled?: boolean; tone?: 'outline' | 'filled'; className?: string
  'aria-describedby'?: string; 'aria-invalid'?: boolean  // from Field
}) {
  const auto = useId()
  const btnId = id ?? auto
  const listId = `${btnId}-list`
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)
  const root = useRef<HTMLDivElement>(null)
  const list = useRef<HTMLUListElement>(null)
  const typed = useRef({ text: '', at: 0 })
  const [pos, setPos] = useState<CSSProperties & { side?: 'top' | 'bottom' }>({})
  const current = options.find((o) => o.value === value)

  useEffect(() => {
    if (!open) return
    const away = (e: PointerEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false) }
    const close = (e: Event) => { if (!list.current?.contains(e.target as Node)) setOpen(false) }  // the list's own scroll stays
    document.addEventListener('pointerdown', away)
    window.addEventListener('scroll', close, true)
    window.addEventListener('resize', close)
    return () => {
      document.removeEventListener('pointerdown', away)
      window.removeEventListener('scroll', close, true)
      window.removeEventListener('resize', close)
    }
  }, [open])
  useEffect(() => {
    if (open) root.current?.querySelector(`[data-index="${active}"]`)?.scrollIntoView({ block: 'nearest' })
  }, [open, active])

  const place = () => {
    const r = root.current!.getBoundingClientRect()
    const below = innerHeight - r.bottom
    const up = below < 300 && r.top > below
    const left = Math.max(16, Math.min(r.left, innerWidth - 16 - Math.min(360, innerWidth - 32)))
    setPos(up ? { left, bottom: innerHeight - r.top + 6, minWidth: r.width, side: 'top' }
      : { left, top: r.bottom + 6, minWidth: r.width, side: 'bottom' })
  }
  const show = () => {
    const at = options.findIndex((o) => o.value === value)
    setActive(at >= 0 ? at : step(-1, 1))  // never start on a disabled option
    place()
    setOpen(true)
  }
  const pick = (i: number) => {
    const o = options[i]
    if (!o || o.disabled) return
    onChange(o.value)
    setOpen(false)
  }
  const step = (from: number, dir: 1 | -1) => {
    for (let i = from + dir; i >= 0 && i < options.length; i += dir) if (!options[i].disabled) return i
    return from
  }
  const onKey = (e: KeyboardEvent) => {
    if (disabled) return
    const k = e.key
    if (!open && ['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(k)) { e.preventDefault(); show(); return }
    if (!open) return
    if (k === 'ArrowDown') { e.preventDefault(); setActive((a) => step(a, 1)) }
    else if (k === 'ArrowUp') { e.preventDefault(); setActive((a) => step(a, -1)) }
    else if (k === 'Home') { e.preventDefault(); setActive(step(-1, 1)) }
    else if (k === 'End') { e.preventDefault(); setActive(step(options.length, -1)) }
    else if (k === 'Enter' || k === ' ') { e.preventDefault(); pick(active) }
    else if (k === 'Escape' || k === 'Tab') { if (k === 'Escape') { e.preventDefault(); e.stopPropagation() } setOpen(false) }
    else if (k.length === 1) {
      const now = Date.now()
      typed.current = { text: (now - typed.current.at < 600 ? typed.current.text : '') + k.toLowerCase(), at: now }
      const i = options.findIndex((o) => !o.disabled && o.label.toLowerCase().startsWith(typed.current.text))
      if (i >= 0) setActive(i)
    }
  }

  return (
    <div ref={root} className={`relative ${className}`}>
      <button type="button" {...aria} id={btnId} role="combobox" aria-haspopup="listbox" aria-expanded={open} aria-controls={listId}
        aria-label={label} aria-activedescendant={open && options.length ? `${listId}-${active}` : undefined} disabled={disabled}
        onClick={() => (open ? setOpen(false) : show())} onKeyDown={onKey}
        className={`flex w-full items-center justify-between gap-2 text-left text-ink transition-[border-color,box-shadow,background-color] disabled:opacity-50 ${SIZE[size]} ${
          tone === 'filled' ? 'bg-grey-100 font-semibold hover:bg-grey-200' : `border bg-white ${open ? 'border-primary ring-4 ring-primary/15' : 'border-field hover:border-body'}`}`}>
        <span className={`flex min-w-0 items-center gap-2 ${current ? '' : 'text-sub'}`}>{current?.icon}<span className="truncate">{current?.label ?? placeholder}</span></span>
        <Icon name="chevron" className={`size-4 shrink-0 text-sub transition-transform duration-200 ${open ? '-rotate-90' : 'rotate-90'}`} />
      </button>
      {required && <input tabIndex={-1} aria-hidden="true" required value={value} onChange={() => {}} className="pointer-events-none absolute inset-x-0 bottom-0 h-px opacity-0" />}
      <ul ref={list} id={listId} role="listbox" aria-labelledby={btnId} data-open={open || undefined} data-side={pos.side}
        style={{ left: pos.left, top: pos.top, bottom: pos.bottom, minWidth: pos.minWidth }}
        onMouseDown={(e) => e.preventDefault()}  // a mouse pick keeps focus on the button
        className="select-pop no-scrollbar fixed z-50 w-max max-w-[min(360px,calc(100vw-32px))] max-h-72 overflow-y-auto rounded-2xl bg-white p-1.5 shadow-[0_12px_32px_rgba(0,23,51,0.14)] ring-1 ring-grey-200">
        {options.map((o, i) => (
          <li key={o.value} id={`${listId}-${i}`} data-index={i} role="option" aria-selected={o.value === value} aria-disabled={o.disabled || undefined}
            onPointerEnter={() => !o.disabled && setActive(i)} onClick={() => pick(i)}
            className={`flex cursor-pointer items-center gap-2 rounded-xl px-3 py-2.5 text-[15px] ${o.disabled ? 'cursor-default text-grey-400' : ''} ${i === active && !o.disabled ? 'bg-grey-100' : ''}`}>
            {o.icon}
            <span className="min-w-0 flex-1">
              <span title={o.label} className={`block truncate ${o.value === value ? 'font-semibold text-ink' : 'text-body'}`}>{o.label}</span>
              {o.hint && <span className="block truncate text-[13px] text-sub">{o.hint}</span>}
            </span>
            {o.value === value && <Icon name="check" className="size-4 shrink-0 text-primary" />}
          </li>
        ))}
        {options.length === 0 && <li role="presentation" className="px-3 py-2.5 text-[14px] text-sub">고를 수 있는 항목이 없어요</li>}
      </ul>
    </div>
  )
}
