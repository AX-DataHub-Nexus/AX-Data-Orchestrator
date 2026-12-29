import { useEffect, useState } from 'react'
import { api, type AiKey } from '../../lib/api'
import { BrandMark } from '../../lib/brandmark'
import { AI_BRAND } from '../../lib/labels'
import { Dialog } from '../../lib/dialog'
import { btn, Chip, ErrorBox, input } from '../../lib/ui'
import { Ext } from './Ext'

const KEY_URL: Record<string, string> = {
  anthropic: 'https://platform.claude.com/settings/keys', openai: 'https://platform.openai.com/api-keys',
  gemini: 'https://aistudio.google.com/apikey', xai: 'https://console.x.ai', perplexity: 'https://www.perplexity.ai/account/api/keys',
}

// Workspace AI keys (owner/admin): checked live by the server, stored encrypted, only the last 4 characters come back.
export function AiKeys({ tenant, open, onClose, onChanged }: { tenant: string; open: boolean; onClose: () => void; onChanged: () => void }) {
  const [keys, setKeys] = useState<AiKey[] | null>(null)
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  useEffect(() => { if (open) api<AiKey[]>('/assistant/keys', { tenant }).then(setKeys, setError) }, [open, tenant])
  const run = async (provider: string, method: 'PUT' | 'DELETE') => {
    setBusy(provider)
    setError(null)
    try {
      await api(`/assistant/keys/${provider}`, { tenant, method, body: method === 'PUT' ? JSON.stringify({ key: draft[provider] }) : undefined })
      setKeys(await api<AiKey[]>('/assistant/keys', { tenant }))
      onChanged()
    } catch (err) { setError(err) } finally {
      setBusy(null)
      setDraft((d) => ({ ...d, [provider]: '' }))  // a typed key never lingers in memory, saved or not
    }
  }
  const close = () => { setDraft({}); setError(null); onClose() }
  return (
    <Dialog open={open} onClose={close} title="AI 키 연결">
      <div className="grid gap-4">
        <ol className="grid gap-2 rounded-2xl bg-grey-50 p-3 text-[13px] text-body sm:grid-cols-3" aria-label="연결 순서">
          {['발급처에서 키 만들기', '아래 칸에 붙여 넣기', '실시간 확인 후 암호화 보관'].map((t, n) => (
            <li key={t} className="flex items-center gap-2"><span className="grid size-6 shrink-0 place-items-center rounded-full bg-white text-[12px] font-semibold tabular-nums text-primary-text ring-1 ring-grey-200">{n + 1}</span>{t}</li>
          ))}
        </ol>
        <p className="text-[13px] leading-relaxed text-sub">이 워크스페이스의 에이전트가 쓸 키예요. 사용 요금은 그 키의 계정에 청구되고, 저장 뒤에는 끝 4자리만 보여요.</p>
        <ErrorBox error={error} />
        {!keys && !error && <div className="h-40 animate-pulse rounded-2xl bg-grey-50" />}
        <ul className="grid gap-2">
          {keys?.map((k) => (
            <li key={k.provider} className="grid gap-3 rounded-2xl border border-grey-200 p-4">
              <div className="flex flex-wrap items-center gap-2">
                <BrandMark name={AI_BRAND[k.provider] ?? k.name} className="size-7 rounded-lg" />
                <span className="min-w-0 flex-1 text-[15px] font-semibold text-ink">{k.name}</span>
                {k.set ? <Chip tone="ok">연결됨 · {k.hint}</Chip> : <Chip>미연결</Chip>}
                <Ext href={KEY_URL[k.provider] ?? null}>키 발급받기</Ext>
              </div>
              <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); void run(k.provider, 'PUT') }}>
                <label htmlFor={`key-${k.provider}`} className="sr-only">{k.name} 키</label>
                <input id={`key-${k.provider}`} type="password" autoComplete="off" spellCheck={false} className={`${input} h-11 min-w-0 flex-1 basis-56 font-mono text-[15px]`}
                  placeholder={k.set ? '새 키로 바꾸기' : '발급받은 키 붙여 넣기'} value={draft[k.provider] ?? ''} onChange={(e) => setDraft((d) => ({ ...d, [k.provider]: e.target.value }))} />
                <button className={`${btn('primary', 'sm')} h-11 w-[120px] justify-center`} disabled={busy !== null || (draft[k.provider] ?? '').trim().length < 8}>{busy === k.provider ? '확인 중…' : '확인하고 저장'}</button>
                {k.set && <button type="button" className={`${btn('grey', 'sm')} h-11 w-[120px] justify-center`} disabled={busy !== null} onClick={() => void run(k.provider, 'DELETE')}>삭제</button>}
              </form>
            </li>
          ))}
        </ul>
      </div>
    </Dialog>
  )
}
