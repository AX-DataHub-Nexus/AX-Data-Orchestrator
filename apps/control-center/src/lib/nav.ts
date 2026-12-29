import { useEffect, useState } from 'react'

// Console pages are addressed per workspace: /app/w/<slug>/<page>. Code names pages as /app/<page>; appUrl puts the
// workspace that is open now in front, so a link or a copied address always opens the same workspace.
const WS = /^\/app\/w\/([^/?#]+)/
export const currentSlug = () => WS.exec(window.location.pathname)?.[1] ?? null
export function appUrl(to: string) {
  const slug = currentSlug()
  return slug && /^\/app(?=[/?#]|$)/.test(to) && !WS.test(to) ? `/app/w/${slug}${to.slice(4)}` : to
}

// Minimal pathname router: deep links and the back button work without a router dependency.
// A new page starts at the top, like a full page load; replace (redirects, URL cleanup) keeps the position.
export function navigate(to: string, replace = false) {
  to = appUrl(to)
  const moved = to.split('?')[0] !== window.location.pathname
  window.history[replace ? 'replaceState' : 'pushState'](null, '', to)
  window.dispatchEvent(new PopStateEvent('popstate'))
  if (moved && !replace) {
    window.scrollTo({ top: 0 })
    // a new page: focus its <main>, so keyboard and screen-reader users start at the content, not on a vanished link
    requestAnimationFrame(() => document.getElementById('main')?.focus({ preventScroll: true }))
  }
}

export function usePath() {
  const [path, setPath] = useState(window.location.pathname)
  useEffect(() => {
    const on = () => setPath(window.location.pathname)
    window.addEventListener('popstate', on)
    return () => window.removeEventListener('popstate', on)
  }, [])
  return path
}
