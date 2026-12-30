import { useEffect, useState } from 'react'

const wideQuery = '(min-width: 1024px)'
export function useWide() {
  const [wide, setWide] = useState(() => matchMedia(wideQuery).matches)
  useEffect(() => {
    const m = matchMedia(wideQuery)
    const on = () => setWide(m.matches)
    m.addEventListener('change', on)
    return () => m.removeEventListener('change', on)
  }, [])
  return wide
}
