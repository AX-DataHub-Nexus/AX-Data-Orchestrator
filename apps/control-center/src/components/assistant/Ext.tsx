import { Icon } from '../../lib/icons'
import { btn } from '../../lib/ui'

export const TAP = 'max-sm:h-11' // 44px touch targets on phones

// An outside page in a new tab. https only: anything else is not rendered as a link.
export function Ext({ href, kind = 'grey', children }: { href: string | null; kind?: 'primary' | 'weak' | 'grey'; children: React.ReactNode }) {
  if (!href || !/^https:\/\//i.test(href)) return null
  return (
    <a className={`${btn(kind, 'sm')} ${TAP}`} href={href} target="_blank" rel="noopener noreferrer">
      {children}<Icon name="arrow" className="size-3.5 -rotate-45" /><span className="sr-only">(새 탭)</span>
    </a>
  )
}
