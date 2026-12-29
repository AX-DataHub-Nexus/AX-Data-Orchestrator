import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { reducedMotion } from '../lib/motion'

// Boot splash: a fixed overlay (no layout shift) shown only while the app is really loading.
// Entrance: tile settles, route draws, nodes pop, letters rise. The line under it follows real boot steps:
// session check running → session known → page rendered, then the overlay lifts away.
export function Splash({ session, done }: { session: boolean; done: boolean }) {
  const [gone, setGone] = useState(false)
  const [long, setLong] = useState(false)  // a sleeping free-tier API can take a while to answer
  useEffect(() => { const t = setTimeout(() => setLong(true), 4000); return () => clearTimeout(t) }, [])
  const root = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!done) return
    const t = setTimeout(() => setGone(true), 320) // matches the .splash exit
    return () => clearTimeout(t)
  }, [done])

  // Pointer parallax: written straight to CSS variables, so moving the mouse never re-renders.
  useEffect(() => {
    const el = root.current
    if (!el || !matchMedia('(pointer: fine)').matches || reducedMotion()) return
    const move = (e: PointerEvent) => {
      el.style.setProperty('--mx', (e.clientX / innerWidth - 0.5).toFixed(3))
      el.style.setProperty('--my', (e.clientY / innerHeight - 0.5).toFixed(3))
    }
    addEventListener('pointermove', move, { passive: true })
    return () => removeEventListener('pointermove', move)
  }, [])

  if (gone) return null
  const progress = done ? 1 : session ? 0.72 : 0.38
  return (
    <div ref={root} role="status" data-done={done || undefined} className="splash fixed inset-0 z-[100] grid place-content-center justify-items-center bg-white">
      <div className="splash-lockup flex items-center gap-3.5">
        <span className="splash-glow" aria-hidden="true" />
        <svg viewBox="0 0 32 32" className="splash-mark relative size-14" aria-hidden="true">
          <rect className="splash-tile" width="32" height="32" rx="8" fill="var(--color-ink)" />
          <path className="splash-route" pathLength={1} d="M10 17.8V9l12 14V14.2" fill="none" stroke="#fff" strokeWidth="3.3" strokeLinecap="round" strokeLinejoin="round" />
          <circle className="splash-node" cx="10" cy="22.8" r="2.35" fill="#fff" style={{ '--i': 0 } as CSSProperties} />
          <circle className="splash-node" cx="22" cy="9.2" r="2.6" fill="var(--color-primary)" style={{ '--i': 1 } as CSSProperties} />
        </svg>
        <span aria-hidden="true" className="flex text-[40px] font-bold leading-none tracking-[-0.04em] text-ink">
          {[...'Nexus'].map((c, n) => <span key={n} aria-hidden="true" className="splash-letter" style={{ '--i': n } as CSSProperties}>{c}</span>)}
        </span>
      </div>
      <span className="splash-bar mt-9" aria-hidden="true"><span style={{ transform: `scaleX(${progress})` }} /></span>
      <span className={long ? 'mt-4 text-[14px] text-sub' : 'sr-only'}>{long ? '서버를 깨우는 중이에요. 조금만 기다려 주세요.' : 'Nexus를 여는 중이에요'}</span>
    </div>
  )
}
