import { useSyncExternalStore } from 'react'

// One switch for all motion: <html data-motion="reduce"> follows the device's prefers-reduced-motion setting unless the
// visitor opted in on this browser. index.css and every script check read it, never the media query. main.tsx imports
// this before the app renders, so it is set before the first paint without an inline script (blocked by the CSP).
const KEY = 'udcp.motion'
const device = matchMedia('(prefers-reduced-motion: reduce)')
const watchers = new Set<() => void>()
let optedIn = false
try { optedIn = localStorage.getItem(KEY) === 'on' } catch { /* storage blocked: the choice lasts until reload */ }

function apply() {
  if (device.matches && !optedIn) document.documentElement.dataset.motion = 'reduce'
  else delete document.documentElement.dataset.motion
  watchers.forEach((w) => w())
}
device.addEventListener('change', apply)
apply()

export const reducedMotion = () => document.documentElement.dataset.motion === 'reduce'

export function setMotion(on: boolean) {
  optedIn = on
  try { if (on) localStorage.setItem(KEY, 'on'); else localStorage.removeItem(KEY) } catch { /* as above */ }
  apply()
}

const watch = (f: () => void) => { watchers.add(f); return () => { watchers.delete(f) } }
export const useReducedMotion = () => useSyncExternalStore(watch, reducedMotion)
export const useDeviceReduces = () => useSyncExternalStore(watch, () => device.matches)
