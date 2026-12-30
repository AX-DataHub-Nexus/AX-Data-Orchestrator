import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Icon } from './icons'
import { btn } from './ui'

// Footer row for dialog actions: stays at the bottom of the scrolling body, so the buttons are always in view.
export const dialogFooter = 'sticky bottom-0 z-10 -mx-6 -mb-6 mt-6 grid grid-cols-2 gap-2 border-t border-grey-200 bg-white px-6 py-4'

// Native <dialog>: focus trap, Esc to close and inert background come from the platform.
// On phones it is a bottom sheet, within reach of the thumb. The header stays put; only the body scrolls (wheel/touch, no visible bar); put actions in a dialogFooter row.
export function Dialog({ open, onClose, title, children, size = 'md' }:
  { open: boolean; onClose: () => void; title: string; children: ReactNode; size?: 'md' | 'lg' }) {
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
  }, [open])
  // A dialog taken off the page while open: close it first, so the browser gives focus back to the button that opened it.
  useLayoutEffect(() => { const d = ref.current; return () => d?.close() }, [])
  return (
    <dialog ref={ref} onClose={onClose} aria-labelledby={titleId}
      className={`sheet m-auto max-h-[calc(100dvh-32px)] overflow-hidden rounded-3xl bg-white p-0 text-ink shadow-[0_20px_60px_rgba(0,23,51,0.18)] backdrop:bg-[rgba(0,23,51,0.35)] open:flex open:flex-col ${
        size === 'lg' ? 'sm:w-[min(960px,calc(100vw-32px))]' : 'sm:w-[min(520px,calc(100vw-32px))]'
      } max-sm:mx-0 max-sm:mb-0 max-sm:w-full max-sm:max-w-none max-sm:rounded-b-none`}>
      {open && (
        <>
          <div className="flex shrink-0 items-start justify-between gap-4 px-6 pb-3 pt-6">
            <h2 id={titleId} className="min-w-0 break-words text-[19px] font-bold leading-snug">{title}</h2>
            <button onClick={onClose} aria-label="닫기" className="-m-2.5 grid size-11 shrink-0 place-items-center rounded-full text-sub hover:bg-grey-100">
              <Icon name="x" className="size-5" />
            </button>
          </div>
          {/* padding sits inside the scroller: sticky footers then pin to its real bottom edge */}
          <div className="no-scrollbar min-h-0 flex-1 scroll-pb-28 overflow-y-auto overscroll-contain"><div className="px-6 pb-6 pt-2">{children}</div></div>
        </>
      )}
    </dialog>
  )
}

type Ask = { title: string; body?: ReactNode; ok: string; tone?: 'danger' | 'primary' }
// Brand confirm instead of window.confirm: `if (!(await ask({ title, ok: '삭제', tone: 'danger' }))) return`.
// Render the returned element once in the component. Esc, 닫기 and 취소 all answer false.
export function useConfirm(): [(a: Ask) => Promise<boolean>, ReactNode] {
  const [cur, setCur] = useState<(Ask & { done: (v: boolean) => void }) | null>(null)
  const ask = useCallback((a: Ask) => new Promise<boolean>((done) => setCur({ ...a, done })), [])
  const answer = (v: boolean) => { cur?.done(v); setCur(null) }
  const el = (
    <Dialog open={!!cur} onClose={() => answer(false)} title={cur?.title ?? ''}>
      {cur?.body && <div className="text-[16px] leading-relaxed text-body">{cur.body}</div>}
      <div className={dialogFooter}>
        <button type="button" className={btn('grey', 'lg')} onClick={() => answer(false)}>취소</button>
        <button type="button" className={btn(cur?.tone === 'primary' ? 'primary' : 'danger', 'lg')} onClick={() => answer(true)}>{cur?.ok}</button>
      </div>
    </Dialog>
  )
  return [ask, el]
}
