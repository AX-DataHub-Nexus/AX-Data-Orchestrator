import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, ApiError, stream, type Conversation, type ConversationDetail, type AiModels, type ChatReply, type ChatTurn, type Proposal, type Role, type Workspace } from '../lib/api'
import { Icon } from '../lib/icons'
import { BrandMark } from '../lib/brandmark'
import { AI_BRAND, hint } from '../lib/labels'
import { Dialog, useConfirm } from '../lib/dialog'
import { reducedMotion } from '../lib/motion'
import { navigate } from '../lib/nav'
import { RichText, stripEmoji } from '../lib/rich'
import { btn, Empty, ErrorBox, Skeleton } from '../lib/ui'
import { type Starter, starters } from '../components/assistant/starters'
import { SqlCard } from '../components/assistant/SqlCard'
import { ProposalCard } from '../components/assistant/ProposalCard'
import { PipelineCard } from '../components/assistant/PipelineCard'
import { ChoicesCard } from '../components/assistant/ChoicesCard'
import { SourcesCard } from '../components/assistant/SourcesCard'
import { type ConnectInput, ConnectionCard } from '../components/assistant/ConnectionCard'
import { mergeCards } from '../components/assistant/form'
import { UploadCard } from '../components/assistant/UploadCard'
import { TAP } from '../components/assistant/Ext'
import { page } from '../lib/lazy'

const AiKeys = page(() => import('../components/assistant/AiKeys').then((m) => m.AiKeys))  // managers only, on demand
// a pasted string that looks like a key: the only time the composer repeats the key warning
const KEYISH = /\b(sk-|sk_live_|AIza|github_pat_|ghp_|hf_|xox[abp]-)|[A-Za-z0-9_-]{32,}/

// phone toolbar under the composer: icon over label, thumb-sized
const TOOL = 'flex h-14 flex-col items-center justify-center gap-0.5 rounded-xl text-[12px] font-semibold text-body transition-colors active:bg-grey-100 disabled:text-grey-400'

// The server's free model only (free:auto, the free-provider chain, when its keys are set, else Gemini; the server enforces it): a monthly free allowance, then credits; a workspace's own Gemini key costs no credits.
// The AI proposes; a person approves through the normal endpoints.
// error, stopped: how this answer ended; expired: its cards are a day old and gone; upload: not a turn but the file panel, in its place in the thread
type Msg = ChatTurn & { key: string; proposals?: Proposal[]; error?: unknown; stopped?: boolean; expired?: boolean; upload?: boolean }
const newKey = () => crypto.randomUUID()

// What happens now and for how long. The seconds are for the eye only: a live region would read every one of them.
function Progress({ text }: { text: string }) {
  const [sec, setSec] = useState(0)
  useEffect(() => { const t = setInterval(() => setSec((n) => n + 1), 1000); return () => clearInterval(t) }, [])
  return (
    <div className="flex items-center gap-2 rounded-lg bg-grey-50 px-3 py-2 text-[13px] text-sub">
      <span aria-hidden="true" className="size-3.5 shrink-0 animate-spin rounded-full border-2 border-primary/25 border-t-primary" />
      <p role="status" className="min-w-0 flex-1">{text}</p>
      <span aria-hidden="true" className="shrink-0 tabular-nums">{sec}초</span>
    </div>
  )
}

// A failed answer: what went wrong and the one thing that helps, not only "try again".
const NO_RETRY = /^(AI\.(CONTENT_FILTERED|CONVERSATION_CLOSED|KEY_BILLING_INACTIVE|NOT_CONFIGURED|AUTH_FAILED)|BILLING|PERM|AUTH|VAL)\b/
function Failure({ error, manager, onRetry, onFresh, onKeys }: { error: unknown; manager: boolean; onRetry: () => void; onFresh: () => void; onKeys: () => void }) {
  const p = error instanceof ApiError ? error.problem : null
  const code = p?.error_code ?? ''
  const next: [string, () => void] | null = code === 'AI.CONVERSATION_CLOSED' ? ['새 대화 시작', onFresh]
    : code.startsWith('BILLING.') ? ['사용량 보기', () => navigate('/app/billing')]
    : manager && /^AI\.(KEY_BILLING_INACTIVE|NOT_CONFIGURED|AUTH_FAILED)/.test(code) ? ['AI 키 확인', onKeys] : null
  // the catalog's text for this code is about a budget to approve; here it is only the hourly limit on questions
  const shown = p && code === 'AI.BUDGET_EXCEEDED' ? new ApiError({ ...p, error_message: '한 시간에 물어볼 수 있는 횟수를 다 썼어요. 조금 뒤에 다시 물어봐 주세요.' }) : error
  return <ErrorBox error={shown} onRetry={NO_RETRY.test(code) ? undefined : onRetry} action={next && <button type="button" className={`${btn('grey', 'sm')} ${TAP}`} onClick={next[1]}>{next[0]}</button>} />
}

export function Assistant({ tenant, role, active = true }: { tenant: string; role: Role; active?: boolean }) {
  const [ws, setWs] = useState<Workspace | null>(null)
  const [tips, setTips] = useState<Starter[] | null>(null)
  const [msgs, setMsgs] = useState<Msg[]>([])
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [models, setModels] = useState<AiModels | null>(null)
  const [keysOpen, setKeysOpen] = useState(false)
  const [results, setResults] = useState<Record<string, string | null>>({})  // what the cards of a reopened chat already made
  const [ask, confirmEl] = useConfirm()
  const [cid, setCid] = useState<string | null>(null)  // saved on the server: follow-ups send only this, not the history
  // the open conversation survives a reload or a trip to another page (this tab only); the server keeps the messages
  const chatKey = `nexus.chat.${tenant}`
  const remember = useCallback((id: string | null) => { try { if (id) sessionStorage.setItem(chatKey, id); else sessionStorage.removeItem(chatKey) } catch { /* storage blocked: chat still works, just not restored */ } }, [chatKey])
  const recall = useCallback(() => { try { return sessionStorage.getItem(chatKey) } catch { return null } }, [chatKey])
  const [status, setStatus] = useState<string | null>(null)
  const [said, setSaid] = useState('')  // screen readers: set when a send finishes, not when an old conversation opens
  const [convs, setConvs] = useState<Conversation[] | 'loading' | null>(null)  // null: dialog closed
  const live = useRef<AbortController | null>(null)  // the answer being streamed; leaving or starting over closes it
  useEffect(() => () => live.current?.abort(), [])
  const manager = role === 'owner' || role === 'admin'
  // one connection card per source: a later proposal for it fills the earlier card in place
  const cards = useMemo(() => mergeCards<ConnectInput>(msgs.flatMap((m) => m.proposals ?? [])), [msgs])
  const box = useRef<HTMLDivElement>(null)
  const follow = useRef(true)  // the reader is at the end: new text keeps it in view; scrolled up to read, nothing moves
  const jump = useRef<string | null>(null)  // a finished answer with cards starts at its question, so the best match and its button are in view
  useEffect(() => { api<Workspace>('/tenants/current', { tenant }).then(setWs, setError) }, [tenant])
  // starters read the connections and up to four catalogs: only for an empty chat, once per workspace, not on every return to it
  const [restoring, setRestoring] = useState(() => !!recall())
  const tipsFor = useRef<string | null>(null)
  const blank = active && !restoring && msgs.length === 0
  useEffect(() => {
    if (!blank || tipsFor.current === tenant) return
    tipsFor.current = tenant
    void starters(tenant, role !== 'viewer').then(setTips)
  }, [tenant, role, blank])
  useEffect(() => {
    const el = box.current
    if (!el || !msgs.length || !follow.current) return
    const q = jump.current && el.querySelector(`[data-turn="${jump.current}"]`)
    jump.current = null
    if (q) { follow.current = false; q.scrollIntoView({ block: 'start', behavior: reducedMotion() ? 'auto' : 'smooth' }) } else el.scrollTop = el.scrollHeight
  }, [msgs])
  // the free allowance changes with every message: refetch after each one and when the tab comes back, newest request wins
  const modelsReq = useRef<AbortController | null>(null)
  const [modelsError, setModelsError] = useState<unknown>(null)
  const [lost, setLost] = useState<{ id: string; error: unknown } | null>(null)  // a chat that could not be restored
  const loadModels = useCallback(() => {
    modelsReq.current?.abort()
    const ctl = new AbortController()
    modelsReq.current = ctl
    api<AiModels>('/assistant/models', { tenant, signal: ctl.signal }).then(
      (m) => { if (!ctl.signal.aborted) { setModels(m); setModelsError(null) } },
      (e) => { if (!ctl.signal.aborted) setModelsError(e) },  // the last answer stays: one blip must not lock the chat
    )
  }, [tenant])
  useEffect(() => { if (ws) loadModels() }, [ws, loadModels])
  useEffect(() => {
    if (!ws) return
    const onShow = () => { if (document.visibilityState === 'visible') loadModels() }
    document.addEventListener('visibilitychange', onShow)
    return () => { document.removeEventListener('visibilitychange', onShow); modelsReq.current?.abort() }
  }, [ws, loadModels])
  // the server answers on its default (free model) only, so there is nothing to pick
  const fp = models?.providers.find((p) => models.default.startsWith(`${p.id}:`))
  const ready = !!fp?.configured && !fp.failed

  const send = async (message: string, before = msgs) => {
    if (!message.trim() || busy || !ready) return
    setBusy(true)
    setError(null)
    setLost(null)
    setSaid('답을 만드는 중이에요')
    // optimistic: this message spends one free answer; loadModels() in finally brings the server's number
    if (fp?.source !== 'workspace') setModels((m) => m && m.free.model === m.default && m.free.left > 0 ? { ...m, free: { ...m.free, left: m.free.left - 1 } } : m)
    const q = newKey(), a = newKey()
    follow.current = true
    setMsgs((m) => [...m, { key: q, role: 'user', text: message }, { key: a, role: 'assistant', text: '' }])
    const answer = (f: (m: Msg) => Partial<Msg>) => setMsgs((ms) => ms.map((m) => m.key === a ? { ...m, ...f(m) } : m))
    const ctl = new AbortController()
    live.current = ctl
    // no saved conversation yet (the first answer was stopped or failed): the turns on screen are the context
    const history = cid ? undefined : before.filter((m) => m.text.trim() && !m.upload).slice(-20).map((m) => ({ role: m.role, text: m.text.slice(0, 8000) }))
    try {
      const r = await stream<ChatReply>('/assistant/messages/stream', tenant, { message, conversation_id: cid, history }, (event, d) => {
        if (event === 'status') setStatus(d.text ?? null)
        if (event === 'delta') { setStatus(null); answer((m) => ({ text: m.text + (d.text ?? '') })) }
      }, ctl.signal)
      const cards = r.proposals.some((p) => p.type !== 'choices')
      if (cards) jump.current = q
      answer(() => ({ text: r.reply || (cards ? '' : '(답이 비어 있어요)'), proposals: r.proposals }))
      setCid(r.conversation_id)
      remember(r.conversation_id)
      setSaid(cards ? '답이 도착했어요. 질문 바로 아래 카드에서 이어서 할 수 있어요' : '답이 도착했어요')
    } catch (err) {
      if (ctl.signal.aborted && ctl.signal.reason !== 'stop') return  // closed on purpose (new conversation or another one opened)
      answer(() => ctl.signal.aborted ? { stopped: true } : { error: err })
      setSaid(ctl.signal.aborted ? '답을 멈췄어요' : '')
    } finally { setBusy(false); setStatus(null); loadModels() }
  }
  const compose = (t: string) => { setText(t); document.getElementById('ask')?.focus() }
  // asks again in place of the failed or stopped turn
  const again = (q: Msg, a: Msg) => { if (busy || !ready) return; const rest = msgs.filter((m) => m !== q && m !== a); setMsgs(rest); void send(q.text, rest) }
  // A card asks for the person. It may call back after its own await, so it must reach the latest state; while another
  // answer is being written the question waits in the composer instead of getting lost.
  const pickRef = useRef<(t: string) => void>(() => {})
  pickRef.current = (t) => { if (busy) compose(text.trim() ? `${text}\n${t}` : t); else void send(t) }
  const pick = useCallback((t: string) => pickRef.current(t), [])
  const submit = () => { if (busy || !ready || !text.trim()) return; const t = text; setText(''); void send(t) }
  const attach = () => {
    follow.current = true
    setMsgs((ms) => [...ms, { key: newKey(), role: 'assistant', text: '', upload: true }])
  }
  const fresh = () => { live.current?.abort(); setMsgs([]); setCid(null); setError(null); setLost(null); setResults({}); remember(null) }
  const showHistory = () => { setConvs('loading'); api<Conversation[]>('/assistant/conversations', { tenant }).then(setConvs, (e) => { setConvs(null); setError(e) }) }
  // quiet: restoring after a reload; a conversation that expired (30 days) or was deleted just starts a fresh chat
  const open = useCallback(async (id: string, quiet = false) => {
    try {
      const c = await api<ConversationDetail>(`/assistant/conversations/${id}`, { tenant })
      follow.current = true
      setResults(c.results ?? {})
      setMsgs(c.messages.map((m) => ({ key: newKey(), role: m.role, text: m.text, proposals: m.proposals ?? undefined, expired: m.expired })))
      setCid(c.id)
      remember(c.id)
      setError(null)
      setLost(null)
    } catch (err) {
      const gone = err instanceof ApiError && err.problem.error_code === 'VAL.NOT_FOUND'
      if (gone) remember(null)
      if (!quiet) setError(err)
      else if (!gone) setLost({ id, error: err })
    } finally { setConvs(null); setRestoring(false) }
  }, [tenant, remember])
  useEffect(() => { const id = recall(); if (id) void open(id, true) }, [recall, open])
  const forget = async ({ id, title }: Conversation) => {
    if (!(await ask({ title: '이 대화를 지울까요?', body: `'${title}' 대화를 되돌릴 수 없게 지워요. 가져온 데이터는 그대로 남아요.`, ok: '지우기' }))) return
    try {
      await api(`/assistant/conversations/${id}`, { tenant, method: 'DELETE' })
      setConvs((cs) => Array.isArray(cs) ? cs.filter((c) => c.id !== id) : null)
      if (id === cid) fresh()
    } catch (err) { setError(err); setConvs(null) }
  }

  const edit = role !== 'viewer'
  const lastAsked = msgs.findLast((m) => m.role === 'user')?.key
  return (
    <section aria-labelledby="assistant-h" className="flex h-full flex-col">
      <h1 id="assistant-h" className="sr-only">에이전트</h1>
      <header className="mx-auto flex w-full max-w-[760px] items-center justify-between gap-2 md:pt-3">
        <span className="inline-flex min-h-8 items-center gap-2 text-[13px] text-sub">
          {fp && <>{fp.source === 'workspace' ? <BrandMark name={AI_BRAND[fp.id]} className="size-5 rounded-md" /> : <Icon name="spark" className="size-4 text-primary" />}{hint(fp, models!.default.slice(fp.id.length + 1), models?.free)}</>}
        </span>
        <div className="flex items-center gap-1 max-md:hidden">
          {manager && <button type="button" className={btn('grey', 'sm')} onClick={() => setKeysOpen(true)}><Icon name="key" />AI 키 연결</button>}
          <button type="button" className={btn('grey', 'sm')} disabled={busy} onClick={showHistory}><Icon name="log" />지난 대화</button>
          {msgs.length > 0 && <button type="button" className={btn('grey', 'sm')} disabled={busy} onClick={fresh}><Icon name="plus" />새 대화</button>}
        </div>
      </header>
      {/* announce start and end only: a live region over the streamed text would read every fragment */}
      <p className="sr-only" aria-live="polite">{said}</p>
      <div ref={box} onScroll={(e) => { const b = e.currentTarget; follow.current = b.scrollHeight - b.scrollTop - b.clientHeight < 80 }} className="no-scrollbar min-h-0 flex-1 overflow-y-auto pt-4 max-md:-mx-4 max-md:px-4 sm:max-md:-mx-5 sm:max-md:px-5">
        {msgs.length === 0 ? (
          <div className="mx-auto grid max-w-[720px] gap-6 pt-2 md:gap-8 md:pt-[7vh]">
            <div className="rise grid justify-items-center gap-3 text-center md:gap-4">
              <span className="grid size-12 place-items-center rounded-xl border border-grey-200 bg-white text-primary"><Icon name="spark" className="size-6" /></span>
              <div className="grid gap-2">
                <h2 className="text-[22px] font-bold tracking-tight text-ink md:text-[26px]">어떤 데이터가 필요하세요?</h2>
                <p className="mx-auto max-w-[520px] text-[15px] leading-relaxed text-sub">평소 말하듯 적어 주세요. 맞는 데이터를 찾아 표로 가져와 드려요. 버튼을 누르기 전에는 아무것도 가져오거나 바꾸지 않아요.</p>
              </div>
            </div>
            <div className="grid gap-2.5" style={{ '--i': 1 } as React.CSSProperties}>
              <p className="rise text-[13px] font-semibold text-sub">이렇게 시작해 보세요</p>
              <div className="grid gap-2 sm:grid-cols-2">
                {tips === null && [0, 1, 2, 3].map((i) => <div key={i} className="h-[72px] animate-pulse rounded-xl bg-grey-50" />)}
                {tips?.map((t, i) => (
                  <button key={t.title} type="button" disabled={!ready && !t.upload} onClick={() => t.upload ? attach() : void send(t.prompt)} style={{ '--i': i + 2 } as React.CSSProperties}
                    className="rise group flex items-center gap-3 rounded-xl border border-grey-200 bg-white px-4 py-3 text-left transition-colors hover:border-grey-300 disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:border-grey-200">
                    <span className="grid min-w-0 flex-1 gap-0.5">
                      <span className="text-[15px] font-semibold text-ink">{t.title}</span>
                      <span className="line-clamp-2 text-[13px] text-sub">{t.why}</span>
                    </span>
                    <Icon name={t.upload ? 'plus' : 'arrow'} className="size-4 shrink-0 text-grey-300 transition-colors group-hover:text-primary" />
                  </button>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <div className="mx-auto grid max-w-[760px] gap-5 pb-4">
            {msgs.map((m, i) => {
              const streaming = busy && i === msgs.length - 1 && m.role === 'assistant' && !m.upload
              if (m.upload) return (
                <section key={m.key} aria-label="파일 올리기" className="rise grid max-w-[680px] gap-2 rounded-2xl border border-grey-200 bg-white p-4">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-[15px] font-semibold text-ink">파일로 데이터 만들기</h3>
                    <button type="button" aria-label="파일 올리기 닫기" className="grid size-11 place-items-center rounded-xl text-sub hover:bg-grey-50" onClick={() => { setMsgs((ms) => ms.filter((x) => x !== m)); document.getElementById('ask')?.focus() }}><Icon name="x" /></button>
                  </div>
                  <UploadCard tenant={tenant} edit={edit} onAsk={pick} />
                </section>
              )
              if (m.role === 'user') return (
                <div key={m.key} data-turn={m.key} className="rise -mb-2 grid scroll-mt-1 justify-items-end gap-1">
                  <p className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-primary-weak px-4 py-2.5 text-[15px] leading-[1.7] text-ink sm:max-w-[560px]"><span className="sr-only">나: </span>{m.text}</p>
                  {!busy && m.key === lastAsked && <button type="button" className="min-h-8 rounded-lg px-2 text-[13px] font-semibold text-sub hover:text-ink max-sm:min-h-11" onClick={() => compose(m.text)}>질문 고치기</button>}
                </div>
              )
              const q = msgs.slice(0, i).findLast((x) => x.role === 'user')
              const cardOf = (p: Proposal) => p.type === 'sql' ? <SqlCard key={p.id} p={p} tenant={tenant} manager={manager} />
                : p.type === 'connection' ? (cards.get(p.id) ? <ConnectionCard key={p.id} i={cards.get(p.id)!} id={p.id} pid={p.id} done={results[p.id]} tenant={tenant} edit={edit} onAsk={pick} /> : null)
                : p.type === 'sources' ? <SourcesCard key={p.id} p={p} tenant={tenant} edit={edit} results={results} onPick={pick} onEdit={compose} />
                : p.type === 'pipeline' ? <PipelineCard key={p.id} p={p} tenant={tenant} edit={edit} done={results[p.id]} />
                : p.type === 'choices' ? <ChoicesCard key={p.id} p={p} busy={busy} onAsk={pick} />
                : <ProposalCard key={p.id} p={p} tenant={tenant} edit={edit} made={results[p.id]} onAsk={pick} />
              // the result and its button first, the explanation after it, then what to do next
              return (
                <div key={m.key} className="rise grid min-w-0 max-w-[680px] grid-cols-[minmax(0,1fr)] gap-3">
                  {m.proposals?.filter((p) => p.type !== 'choices').map(cardOf)}
                  {(m.text || streaming) && (
                    <article className="rounded-2xl rounded-tl-md border border-grey-200 bg-white px-5 py-4">
                      <header className="mb-2.5 flex items-center gap-2 text-[13px] font-semibold text-sub">
                        <span className="grid size-6 place-items-center rounded-full bg-primary/10 text-primary"><Icon name="spark" className={`size-3.5 ${streaming ? 'animate-pulse' : ''}`} /></span>
                        Nexus 에이전트
                      </header>
                      {m.text && <div className="text-[15px] leading-[1.7] text-body"><RichText text={m.text} /></div>}
                      {streaming && (status || !m.text ? <div className={m.text ? 'mt-3' : ''}><Progress text={status ? stripEmoji(status) : '답을 만들고 있어요'} /></div>
                        : <span aria-hidden="true" className="mt-1 inline-block h-4 w-0.5 animate-pulse bg-primary align-middle" />)}
                    </article>
                  )}
                  {m.proposals?.filter((p) => p.type === 'choices').map(cardOf)}
                  {!!m.error && q && <Failure error={m.error} manager={manager} onRetry={() => again(q, m)} onFresh={fresh} onKeys={() => setKeysOpen(true)} />}
                  {(m.stopped || m.expired) && q && (
                    <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-sub">
                      {m.stopped ? '답을 멈췄어요.' : '하루가 지나 이 답의 버튼은 닫혔어요.'}
                      <button type="button" className={`${btn('grey', 'sm')} ${TAP}`} disabled={busy} onClick={() => m.stopped ? again(q, m) : pick(q.text)}>{m.stopped ? '다시 묻기' : '다시 찾기'}</button>
                    </p>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>
      <div className="mx-auto w-full max-w-[760px] pt-2 max-md:-mx-4 max-md:w-auto max-md:max-w-none max-md:border-t max-md:border-grey-200 max-md:bg-white max-md:px-3 max-md:pb-[env(safe-area-inset-bottom)] sm:max-md:-mx-5 md:pb-5">
        <ErrorBox error={error} />
        {lost && <ErrorBox error={lost.error} onRetry={() => void open(lost.id, true)} />}
        {!models && <ErrorBox error={modelsError} onRetry={loadModels} />}
        {models && !ready && (
          <div role="status" className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-grey-200 bg-grey-50 px-3 py-2.5 text-[13px] text-body">
            <span>지금 쓸 수 있는 AI가 없어요. {manager ? 'AI 키를 넣으면 바로 쓸 수 있어요.' : '관리자에게 AI 키 연결을 요청하거나 다음 달 무료 사용량을 기다려 주세요.'}</span>
            {manager && <button type="button" className={btn('primary', 'sm')} onClick={() => setKeysOpen(true)}><Icon name="key" />AI 키 넣기</button>}
          </div>
        )}
        <form className="flex items-end gap-2 rounded-2xl border border-field bg-white p-2 pl-2 transition-colors focus-within:border-primary focus-within:ring-4 focus-within:ring-primary/15" onSubmit={(e) => { e.preventDefault(); submit() }}>
          <button type="button" aria-label="파일 올리기" title="파일 올리기" disabled={busy} className="grid size-11 shrink-0 place-items-center rounded-xl text-sub transition-colors hover:bg-grey-50 hover:text-ink disabled:text-grey-300" onClick={attach}><Icon name="plus" className="size-5" /></button>
          <label htmlFor="ask" className="sr-only">메시지</label>
          <textarea id="ask" rows={1} maxLength={8000} value={text} disabled={!ready} onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit() } }}
            placeholder={ready ? '필요한 데이터를 적어 주세요' : models ? 'AI를 쓸 수 없어요' : 'AI를 준비하고 있어요'} className="field-sizing-content max-h-40 min-h-10 flex-1 resize-none bg-transparent py-2 text-[16px] focus:outline-hidden disabled:cursor-not-allowed" />
          {/* one button for both, so keyboard focus stays on it; preventDefault: it turns into the submit button while the click is handled */}
          <button type={busy ? 'button' : 'submit'} aria-label={busy ? '답 멈추기' : '보내기'} title={busy ? '답 멈추기' : undefined} disabled={!busy && (!text.trim() || !ready)}
            onClick={busy ? (e) => { e.preventDefault(); live.current?.abort('stop') } : undefined}
            className="grid size-11 shrink-0 place-items-center rounded-xl bg-primary text-white transition-colors hover:bg-primary-press disabled:bg-grey-200">
            {busy ? <span aria-hidden="true" className="size-3.5 rounded-[3px] bg-white" /> : <Icon name="arrow" className="size-5 -rotate-90" />}
          </button>
        </form>
        <div className="mt-2 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-[12px] text-sub max-md:mt-0">
          <span className="inline-flex items-center gap-1 max-md:hidden"><Icon name="shield" className="size-3.5" />버튼을 눌러야만 실행돼요</span><span aria-hidden="true" className="text-grey-300 max-md:hidden">|</span><span className="max-md:hidden">Enter 보내기 · Shift+Enter 줄바꿈</span>
          {KEYISH.test(text) && <span role="alert" className="basis-full text-center font-semibold text-err max-md:pt-2">키나 비밀번호처럼 보여요. 대화에 적지 말고 연결 카드의 입력란에 넣어 주세요.</span>}
        </div>
        <div role="group" aria-label="대화 도구" className="grid auto-cols-fr grid-flow-col md:hidden">
          <button type="button" className={TOOL} disabled={busy || msgs.length === 0} onClick={fresh}><Icon name="plus" className="size-5" />새 대화</button>
          <button type="button" className={TOOL} disabled={busy} onClick={showHistory}><Icon name="log" className="size-5" />지난 대화</button>
          {manager && <button type="button" className={TOOL} onClick={() => setKeysOpen(true)}><Icon name="key" className="size-5" />AI 키</button>}
        </div>
        <Dialog open={convs !== null} onClose={() => setConvs(null)} title="지난 대화">
          <p className="mb-3 flex items-center gap-1.5 text-[13px] text-sub"><Icon name="clock" className="size-3.5" />대화는 마지막 메시지 후 30일이 지나면 자동으로 지워져요.</p>
          {convs === 'loading' ? <div role="status" aria-label="불러오는 중이에요"><Skeleton className="h-11" count={4} /></div>
            : convs?.length === 0 ? <Empty icon="log" title="저장된 대화가 없어요" body="에이전트와 나눈 대화는 여기에 남아요. 나만 볼 수 있어요." /> : (
            <ul className="grid gap-1">
              {convs?.map((c) => (
                <li key={c.id} className="flex items-center gap-2 rounded-xl px-2 hover:bg-grey-50">
                  <button type="button" className="min-h-11 min-w-0 flex-1 truncate py-2.5 text-left text-[15px]" onClick={() => void open(c.id)}>{c.title}</button>
                  <span className="shrink-0 text-[12px] text-sub">{new Date(c.updated_at).toLocaleDateString('ko-KR')}</span>
                  <button type="button" aria-label={`${c.title} 지우기`} className={`${btn('grey', 'sm')} ${TAP}`} onClick={() => void forget(c)}>지우기</button>
                </li>
              ))}
            </ul>
          )}
        </Dialog>
        {confirmEl}
        {manager && keysOpen && <Suspense fallback={null}><AiKeys tenant={tenant} open={keysOpen} onClose={() => setKeysOpen(false)} onChanged={loadModels} /></Suspense>}
      </div>
    </section>
  )
}
