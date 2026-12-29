import { lazy, type ComponentType } from 'react'

// The site and the console load as separate chunks. A chunk missing after a deploy reloads the page once.
export function page<P extends object>(load: () => Promise<ComponentType<P>>) {
  return lazy(() => load().then((c) => { sessionStorage.removeItem('udcp.chunk-reload'); return { default: c } }, (err) => {
    if (sessionStorage.getItem('udcp.chunk-reload')) throw err
    sessionStorage.setItem('udcp.chunk-reload', '1')
    window.location.reload()
    return new Promise<never>(() => {})
  }))
}
