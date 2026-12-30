import { BrandMark } from '../../lib/brandmark'
import { Icon } from '../../lib/icons'

// The service's real logo where we have one (lib/brands.ts), otherwise the plain initial.
export function Mark({ name }: { name: string }) {
  if (name === 'REST API') return <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-primary-weak text-primary"><Icon name="code" className="size-5" /></span>
  return <BrandMark name={name} />
}
