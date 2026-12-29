import { BRANDS, LOGOS } from '../../lib/brands'
import { BrandMark } from '../../lib/brandmark'
import { Icon } from '../../lib/icons'
import { Avatar } from '../../lib/ui'

// The service's real logo where we have one (lib/brands.ts), otherwise the plain initial.
export function Mark({ name }: { name: string }) {
  if (name === 'REST API') return <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-primary-weak text-primary"><Icon name="code" className="size-5" /></span>
  return BRANDS[name] || LOGOS[name] ? <BrandMark name={name} /> : <Avatar text={name} />
}
