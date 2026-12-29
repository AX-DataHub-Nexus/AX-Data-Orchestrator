import { memo, type ReactNode } from 'react'

// A small, safe markdown subset for AI replies. Builds React elements only (no HTML strings), so model text can never inject markup.
export type Block =
  | { t: 'h'; level: number; text: string }
  | { t: 'hr' }
  | { t: 'p'; text: string }
  | { t: 'ul' | 'ol'; items: { depth: number; n: string; text: string }[] }

const EMOJI = /\p{Extended_Pictographic}|[\u{1F1E6}-\u{1F1FF}]|[\u{1F3FB}-\u{1F3FF}]|\u{FE0E}|\u{FE0F}|\u{200D}|\u{20E3}/gu
export const stripEmoji = (s: string) => s.replace(EMOJI, '').replace(/(\S)[ \t]{2,}/g, '$1 ') // keep leading indent: it marks list nesting

export function parseBlocks(text: string): Block[] {
  const out: Block[] = []
  let para: string[] = []
  const flush = () => { if (para.length) out.push({ t: 'p', text: para.join('\n') }); para = [] }
  for (const raw of stripEmoji(text).split('\n')) {
    const line = raw.replace(/\s+$/, '')
    if (!line.trim()) { flush(); continue }
    if (/^\s{0,3}([-*_])(\s*\1){2,}$/.test(line)) { flush(); out.push({ t: 'hr' }); continue }
    const h = /^\s{0,3}(#{1,6})\s+(.*)$/.exec(line)
    if (h) { flush(); out.push({ t: 'h', level: Math.min(h[1].length, 4), text: h[2].replace(/\s#+$/, '') }); continue }
    const prev = out[out.length - 1]
    const list = prev && (prev.t === 'ul' || prev.t === 'ol') ? prev : null
    const li = /^(\s*)([-*+]|\d{1,3}[.)])\s+(.*)$/.exec(line)
    if (li) {
      flush()
      const kind = /\d/.test(li[2]) ? 'ol' : 'ul'
      const item = { depth: Math.min(Math.floor(li[1].replace(/\t/g, '  ').length / 2), 3), n: li[2].replace(')', '.'), text: li[3] }
      // a nested item of the other kind still belongs to the open list
      if (list && !para.length && (list.t === kind || item.depth > 0)) list.items.push(item)
      else out.push({ t: kind, items: [item] })
      continue
    }
    // an indented line right after a list item continues that item
    if (list && !para.length && /^\s/.test(line)) { list.items[list.items.length - 1].text += ' ' + line.trim(); continue }
    para.push(line.trim())
  }
  flush()
  return out
}

// A bare URL stops at the first non-ASCII character, so 'https://x.kr에서' links only 'https://x.kr' (the Korean particle stays text).
export type Span = { k: 'text' | 'b' | 'i' | 'code'; text: string } | { k: 'a'; text: string; href: string }
const INLINE = /\*\*([^*\n]+?)\*\*|`([^`\n]+)`|\[([^\]\n]+)\]\(([^)\s]+)\)|(https:\/\/[^\s<>()[\]\u0080-\uffff]+)|(?<![\w*])\*([^*\s](?:[^*\n]*[^*\s])?)\*(?!\*)|(?<!\w)_([^_\s](?:[^_\n]*[^_\s])?)_(?!\w)/g

export function parseInline(s: string): Span[] {
  const out: Span[] = []
  let at = 0
  for (const m of s.matchAll(INLINE)) {
    if (m.index < at) continue
    let end = m.index + m[0].length
    let bare = m[5]
    if (bare) { const t = bare.replace(/[.,;:!?'"]+$/, ''); end -= bare.length - t.length; bare = t }
    if (m.index > at) out.push({ k: 'text', text: s.slice(at, m.index) })
    if (m[1]) out.push({ k: 'b', text: m[1] })
    else if (m[2]) out.push({ k: 'code', text: m[2] })
    else if (m[3]) out.push(/^https:\/\/\S+$/i.test(m[4]) ? { k: 'a', text: m[3], href: m[4] } : { k: 'text', text: m[3] }) // https only
    else if (bare) out.push({ k: 'a', text: bare, href: bare })
    else out.push({ k: 'i', text: m[6] ?? m[7] })
    at = end
  }
  if (at < s.length) out.push({ k: 'text', text: s.slice(at) })
  return out
}

function Inline({ text }: { text: string }) {
  return <>{parseInline(text).map((s, i): ReactNode => {
    if (s.k === 'b') return <strong key={i} className="font-semibold text-ink">{s.text}</strong>
    if (s.k === 'i') return <em key={i}>{s.text}</em>
    if (s.k === 'code') return <code key={i} className="rounded-md bg-grey-100 px-1.5 py-0.5 font-mono text-[0.88em] text-ink">{s.text}</code>
    if (s.k === 'a') return <a key={i} href={s.href} target="_blank" rel="noopener noreferrer" className="break-all font-medium text-primary-text underline decoration-primary/30 underline-offset-2 hover:decoration-primary">{s.text}</a>
    return s.text
  })}</>
}

const PAD = ['pl-5', 'pl-10', 'pl-15', 'pl-20']
const MARK = ['left-0', 'left-5', 'left-10', 'left-15']
// memo: a chat re-renders on every keystroke; the markdown of earlier answers must not be parsed again
export const RichText = memo(function RichText({ text }: { text: string }) {
  return (
    <div className="grid gap-3 break-words">
      {parseBlocks(text).map((b, i) => {
        if (b.t === 'hr') return <hr key={i} className="my-1 border-grey-100" />
        if (b.t === 'h') return b.level <= 2
          ? <h3 key={i} className="mt-2 text-[17px] font-bold leading-snug text-ink first:mt-0"><Inline text={b.text} /></h3>
          : <h4 key={i} className="mt-1.5 text-[15px] font-semibold leading-snug text-ink first:mt-0"><Inline text={b.text} /></h4>
        if (b.t === 'p') return <p key={i} className="whitespace-pre-line"><Inline text={b.text} /></p>
        const Tag = b.t
        return (
          <Tag key={i} className="grid gap-1.5">
            {b.items.map((it, j) => (
              <li key={j} className={`relative ${PAD[it.depth]}`}>
                {b.t === 'ol' && it.depth === 0
                  ? <span aria-hidden="true" className="absolute left-0 top-0 text-[13px] font-semibold leading-[inherit] tabular-nums text-sub">{it.n}</span>
                  : <span aria-hidden="true" className={`absolute top-[0.7em] size-1.5 rounded-full ${MARK[it.depth]} ${it.depth ? 'bg-grey-300' : 'bg-grey-400'}`} />}
                <Inline text={it.text} />
              </li>
            ))}
          </Tag>
        )
      })}
    </div>
  )
})
