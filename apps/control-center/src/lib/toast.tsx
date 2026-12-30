import { useEffect, useState } from 'react'
import { Icon } from './icons'

// Short result notes after an action: `toast('정지했어요')`, `toast('정지하지 못했어요', 'err')`. Render <Toaster /> once
// per page shell. Read out by screen readers (polite for success, assertive for failure); gone after 5 s or on 닫기.
type T = { id: number; text: string; tone: 'ok' | 'err' }
const listeners = new Set<(t: T) => void>()
let seq = 0
export function toast(text: string, tone: T['tone'] = 'ok') {
  const t = { id: ++seq, text, tone }
  listeners.forEach((l) => l(t))
}

export function Toaster() {
  const [items, setItems] = useState<T[]>([])
  useEffect(() => {
    const on = (t: T) => {
      setItems((x) => [...x.slice(-2), t])
      setTimeout(() => setItems((x) => x.filter((y) => y.id !== t.id)), 5000)
    }
    listeners.add(on)
    return () => { listeners.delete(on) }
  }, [])
  const close = (id: number) => setItems((x) => x.filter((y) => y.id !== id))
  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-4 z-[70] grid justify-items-center gap-2 px-4">
      {(['ok', 'err'] as const).map((tone) => (
        <div key={tone} role={tone === 'err' ? 'alert' : 'status'} className="contents">
          {items.filter((t) => t.tone === tone).map((t) => (
            <p key={t.id} className={`rise pointer-events-auto flex w-full max-w-[420px] items-center gap-3 rounded-2xl px-4 py-3 text-[14px] font-semibold text-white shadow-[0_8px_30px_rgba(0,23,51,0.22)] ${tone === 'err' ? 'bg-err' : 'bg-grey-800'}`}>
              <Icon name={tone === 'err' ? 'x' : 'check'} className="size-4 shrink-0" />
              <span className="min-w-0 flex-1">{t.text}</span>
              <button type="button" aria-label="알림 닫기" onClick={() => close(t.id)} className="-m-1 grid size-8 shrink-0 place-items-center rounded-full hover:bg-white/15">
                <Icon name="x" className="size-4" />
              </button>
            </p>
          ))}
        </div>
      ))}
    </div>
  )
}
