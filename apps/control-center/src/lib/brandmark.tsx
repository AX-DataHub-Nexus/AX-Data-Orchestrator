import { BRANDS, LOGOS } from './brands'

/** A service's logo on a tile: Simple Icons mark, else the vendor's original file, else the neutral initial. */
export function BrandMark({ name, className = 'size-10 rounded-xl', plain = false }: { name: string; className?: string; plain?: boolean }) {
  const b = BRANDS[name]
  const file = b ? undefined : LOGOS[name]
  return (
    <span aria-hidden="true" className={`grid shrink-0 place-items-center overflow-hidden ${b?.dark ? 'bg-ink' : plain ? 'bg-grey-50' : 'bg-white ring-1 ring-grey-200'} ${className}`}>
      {b
        ? <svg viewBox="0 0 24 24" className="size-[52%]" fill={b.hex}><path d={b.path} /></svg>
        : file ? <img src={file} alt="" className="size-[60%] object-contain" loading="lazy" decoding="async" />
        : <span className="text-[0.95em] font-bold text-sub">{name[0]}</span>}
    </span>
  )
}
