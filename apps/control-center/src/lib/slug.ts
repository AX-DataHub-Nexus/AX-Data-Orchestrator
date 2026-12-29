// Workspace address from its name: Hangul is romanized syllable by syllable (Revised Romanization, without the
// sound-change rules), other letters and digits are kept, everything else becomes "_". Must match the API's
// ^[a-z][a-z0-9_]{1,40}$. shortcut: no assimilation rules (신라 -> sinra, not silla); fine for a draft the user can edit.
const L = ['g', 'kk', 'n', 'd', 'tt', 'r', 'm', 'b', 'pp', 's', 'ss', '', 'j', 'jj', 'ch', 'k', 't', 'p', 'h']
const V = ['a', 'ae', 'ya', 'yae', 'eo', 'e', 'yeo', 'ye', 'o', 'wa', 'wae', 'oe', 'yo', 'u', 'wo', 'we', 'wi', 'yu', 'eu', 'ui', 'i']
const T = ['', 'k', 'k', 'k', 'n', 'n', 'n', 't', 'l', 'k', 'm', 'l', 'l', 'l', 'p', 'l', 'm', 'p', 'p', 't', 't', 'ng', 't', 't', 'k', 't', 'p', 't']

export const SLUG_RE = /^[a-z][a-z0-9_]{1,40}$/

function romanize(s: string) {
  return [...s].map((c) => {
    const n = c.charCodeAt(0) - 0xac00
    if (n < 0 || n > 11171) return c
    return L[Math.floor(n / 588)] + V[Math.floor((n % 588) / 28)] + T[n % 28]
  }).join('')
}

export function slugFrom(name: string, random = () => Math.random().toString(36).slice(2, 6)) {
  let s = romanize(name.normalize('NFC')).toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '')
  if (s && !/^[a-z]/.test(s)) s = `ws_${s}`
  s = s.slice(0, 41).replace(/_+$/, '')
  return SLUG_RE.test(s) ? s : `ws_${random()}`
}
