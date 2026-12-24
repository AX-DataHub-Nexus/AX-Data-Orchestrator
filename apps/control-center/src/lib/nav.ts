import { useEffect, useState } from 'react'

// Minimal pathname router: deep links and the back button work without a router dependency.
// A new page starts at the top, like a full page load; replace (redirects, URL cleanup) keeps the position.
export function navigate(to: string, replace = false) {
  const moved = to.split('?')[0] !== window.location.pathname
  window.history[replace ? 'replaceState' : 'pushState'](null, '', to)
  window.dispatchEvent(new PopStateEvent('popstate'))
  if (moved && !replace) window.scrollTo({ top: 0 })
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
