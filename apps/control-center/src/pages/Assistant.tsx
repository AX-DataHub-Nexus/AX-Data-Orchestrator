import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, ApiError, stream, type Conversation, type ConversationDetail, type AiModels, type ChatReply, type ChatTurn, type Proposal, type Role, type Workspace } from '../lib/api'
import { Icon } from '../lib/icons'
import { BrandMark } from '../lib/brandmark'
import { AI_BRAND, hint } from '../lib/labels'
import { Dialog } from '../lib/dialog'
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
import { page } from '../lib/lazy'

const AiKeys = page(() => import('../components/assistant/AiKeys').then((m) => m.AiKeys))  // managers only, on demand
// a pasted string that looks like a key: the only time the composer repeats the key warning
const KEYISH = /\b(sk-|sk_live_|AIza|github_pat_|ghp_|hf_|xox[abp]-)|[A-Za-z0-9_-]{32,}/

// phone toolbar under the composer: icon over label, thumb-sized
const TOOL = 'flex h-14 flex-col items-center justify-center gap-0.5 rounded-xl text-[12px] font-semibold text-body transition-colors active:bg-grey-100 disabled:text-grey-400'

// The server's free model only (free:auto, the free-provider chain, when its keys are set, else Gemini; the server enforces it): a monthly free allowance, then credits; a workspace's own Gemini key costs no credits.
// The AI proposes; a person approves through the normal endpoints.
type Msg = ChatTurn & { proposals?: Proposal[] }

export function Assistant({ tenant, role, active = true }: { tenant: string; role: Role; active?: boolean }) {
  const [ws, setWs] = useState<Workspace | null>(null)
  const [tips, setTips] = useState<Starter[] | null>(null)
  const [msgs, setMsgs] = useState<Msg[]>([])
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [models, setModels] = useState<AiModels | null>(null)
  const [keysOpen, setKeysOpen] = useState(false)
  const [attach, setAttach] = useState(false)  // the composer's file upload panel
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
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => { api<Workspace>('/tenants/current', { tenant }).then(setWs, setError) }, [tenant])
  // starters read the connections and up to four catalogs: only for an empty chat, once per workspace, not on every return to it
  const [restoring, setRestoring] = useState(() => !!recall())
  const tipsFor = useRef<string | null>(null)
  const blank = active && !restoring && msgs.length === 0
  useEffect(() => {
    if (!blank || tipsFor.current === tenant) return
    tipsFor.current = tenant
    // analysis failed: still offer the questions that need no connection data
    starters(tenant).then(setTips, () => setTips([{ title: '데이터셋 품질 점검', prompt: '지금 가진 데이터셋의 품질을 점검하고 개선점을 알려 줘', why: '연결 분석을 못 해서 기본 질문을 보여 드려요' }]))
  }, [tenant, blank])
  // smooth only between turns: per streamed fragment it queues animations, and reduced motion means none
  useEffect(() => { if (msgs.length) end.current?.scrollIntoView({ block: 'end', behavior: busy || matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }) }, [msgs, busy])
  // the free allowance changes with every message: refetch after each one and when the tab comes back, newest request wins
  const modelsReq = useRef<AbortController | null>(null)
  const loadModels = useCallback(() => {
    modelsReq.current?.abort()
    const ctl = new AbortController()
    modelsReq.current = ctl
    api<AiModels>('/assistant/models', { tenant, signal: ctl.signal }).then(
      (m) => { if (!ctl.signal.aborted) setModels(m) },
      () => { if (!ctl.signal.aborted) setModels(null) },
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

  const send = async (message: string) => {
    if (!message.trim() || busy || !ready) return
    setBusy(true)
    setError(null)
    setSaid('답을 만드는 중이에요')
    // optimistic: this message spends one free answer; loadModels() in finally brings the server's number
    if (fp?.source !== 'workspace') setModels((m) => m && m.free.model === m.default && m.free.left > 0 ? { ...m, free: { ...m.free, left: m.free.left - 1 } } : m)
    setMsgs((m) => [...m, { role: 'user', text: message }, { role: 'assistant', text: '' }])
    setText('')
    const last = (f: (m: Msg) => Msg) => setMsgs((ms) => [...ms.slice(0, -1), f(ms[ms.length - 1])])
    const ctl = new AbortController()
    live.current = ctl
    try {
      const r = await stream<ChatReply>('/assistant/messages/stream', tenant, { message, conversation_id: cid }, (event, d) => {
        if (event === 'status') setStatus(d.text ?? null)
        if (event === 'delta') { setStatus(null); last((m) => ({ ...m, text: m.text + (d.text ?? '') })) }
      }, ctl.signal)
      last((m) => ({ ...m, text: r.reply || '(답이 비어 있어요)', proposals: r.proposals }))
      setCid(r.conversation_id)
      remember(r.conversation_id)
      setSaid('답이 도착했어요')
    } catch (err) {
      if (ctl.signal.aborted) return  // closed on purpose (new conversation or another one opened)
      setError(err)
      setSaid('')
      setMsgs((m) => m.slice(0, -2))
      setText(message)
    } finally { setBusy(false); setStatus(null); loadModels() }
  }
  const sendRef = useRef(send)  // a card calls back after its own await: it must reach the latest send (cid, busy)
  sendRef.current = send
  const fresh = () => { live.current?.abort(); setMsgs([]); setCid(null); setError(null); remember(null) }
  const showHistory = () => { setConvs('loading'); api<Conversation[]>('/assistant/conversations', { tenant }).then(setConvs, (e) => { setConvs(null); setError(e) }) }
  // quiet: restoring after a reload; a conversation that expired (30 days) or was deleted just starts a fresh chat
  const open = useCallback(async (id: string, quiet = false) => {
    try {
      const c = await api<ConversationDetail>(`/assistant/conversations/${id}`, { tenant })
      setMsgs(c.messages.map((m) => ({ role: m.role, text: m.text, proposals: m.proposals ?? undefined })))
      setCid(c.id)
      remember(c.id)
      setError(null)
    } catch (err) {
      if (err instanceof ApiError && err.problem.error_code === 'VAL.NOT_FOUND') remember(null)
      if (!quiet) setError(err)
    } finally { setConvs(null); setRestoring(false) }
  }, [tenant, remember])
  useEffect(() => { const id = recall(); if (id) void open(id, true) }, [recall, open])
  const forget = async (id: string) => {
    try {
      await api(`/assistant/conversations/${id}`, { tenant, method: 'DELETE' })
      setConvs((cs) => Array.isArray(cs) ? cs.filter((c) => c.id !== id) : null)
      if (id === cid) fresh()
    } catch (err) { setError(err); setConvs(null) }
  }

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
      <div className="no-scrollbar min-h-0 flex-1 overflow-y-auto pt-4 max-md:-mx-4 max-md:px-4 sm:max-md:-mx-5 sm:max-md:px-5">
        {msgs.length === 0 ? (
          <div className="mx-auto grid max-w-[720px] gap-6 pt-2 md:gap-8 md:pt-[7vh]">
            <div className="rise grid justify-items-center gap-3 text-center md:gap-4">
              <span className="grid size-12 place-items-center rounded-xl border border-grey-200 bg-white text-primary"><Icon name="spark" className="size-6" /></span>
              <div className="grid gap-2">
                <h2 className="text-[22px] font-bold tracking-tight text-ink md:text-[26px]">Nexus 데이터 에이전트</h2>
                <p className="mx-auto max-w-[520px] text-[15px] leading-relaxed text-sub">필요한 데이터를 말하면 출처 조사, 연결, 가공, API 제공까지 단계별로 제안해요. 모든 실행은 승인한 뒤에만 이뤄져요.</p>
              </div>
              <ol className="flex flex-wrap items-center justify-center gap-x-2 gap-y-1 text-[13px] text-sub" aria-label="진행 단계">
                {['출처 조사', '연결', '가공', 'API 제공'].map((s, n) => (
                  <li key={s} className="flex items-center gap-2">{n > 0 && <Icon name="chevron" className="size-3.5 text-grey-300" />}<span className="font-semibold tabular-nums text-primary-text">{n + 1}</span>{s}</li>
                ))}
              </ol>
            </div>
            <div className="grid gap-2.5" style={{ '--i': 1 } as React.CSSProperties}>
              <p className="rise text-[12px] font-semibold tracking-wide text-sub">지금 워크스페이스 기준 추천 작업</p>
              {/* phones: one row to swipe, bleeding to the screen edge, instead of a tall stack */}
              <div className="no-scrollbar grid w-full gap-2 max-sm:-mx-4 max-sm:w-auto max-sm:snap-x max-sm:snap-mandatory max-sm:scroll-px-4 max-sm:auto-cols-[76%] max-sm:grid-flow-col max-sm:overflow-x-auto max-sm:px-4 sm:grid-cols-2">
                {tips === null && [0, 1, 2, 3].map((i) => <div key={i} className="h-[72px] animate-pulse rounded-xl bg-grey-50" />)}
                {tips?.map((t, i) => (
                  <button key={t.title} disabled={!ready} onClick={() => void send(t.prompt)} style={{ '--i': i + 2 } as React.CSSProperties}
                    className="rise group flex snap-start items-center gap-3 rounded-xl border border-grey-200 bg-white px-4 py-3.5 text-left transition-colors hover:border-grey-300 disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:border-grey-200">
                    <span className="grid min-w-0 flex-1 gap-0.5">
                      <span className="text-[15px] font-semibold text-ink">{t.title}</span>
                      <span className="line-clamp-2 text-[13px] text-sub">{t.why}</span>
                    </span>
                    <Icon name="arrow" className="size-4 shrink-0 text-grey-300 transition-colors group-hover:text-primary" />
                  </button>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <div className="mx-auto grid max-w-[760px] gap-5 pb-4">
            {msgs.map((m, i) => {
              const streaming = busy && i === msgs.length - 1 && m.role === 'assistant'
              if (m.role === 'user') return (
                // eslint-disable-next-line react/no-array-index-key -- chat turns are append-only
                <div key={i} className="rise flex justify-end">
                  <p className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-primary-weak px-4 py-2.5 text-[15px] leading-[1.7] text-ink sm:max-w-[560px]"><span className="sr-only">나: </span>{m.text}</p>
                </div>
              )
              if (!m.text && !m.proposals && !streaming) return null
              return (
                // eslint-disable-next-line react/no-array-index-key -- chat turns are append-only
                <div key={i} className="rise min-w-0 max-w-[680px]">
                  <article className="rounded-2xl rounded-tl-md border border-grey-200 bg-white px-5 py-4">
                    <header className="mb-2.5 flex items-center gap-2 text-[13px] font-semibold text-sub">
                      <span className="grid size-6 place-items-center rounded-full bg-primary/10 text-primary"><Icon name="spark" className={`size-3.5 ${streaming ? 'animate-pulse' : ''}`} /></span>
                      Nexus 에이전트
                    </header>
                    {m.text && <div className="text-[15px] leading-[1.7] text-body"><RichText text={m.text} /></div>}
                    {streaming && (status ? (
                      <p role="status" className={`flex items-center gap-2 rounded-lg bg-grey-50 px-3 py-2 text-[13px] text-sub ${m.text ? 'mt-3' : ''}`}>
                        <span aria-hidden="true" className="size-3.5 shrink-0 animate-spin rounded-full border-2 border-primary/25 border-t-primary" />{stripEmoji(status)}
                      </p>
                    ) : m.text ? <span aria-hidden="true" className="mt-1 inline-block h-4 w-0.5 animate-pulse bg-primary align-middle" />
                      : <span role="status" aria-label="답을 만드는 중" className="flex gap-1 py-1.5">{[0, 1, 2].map((d) => <i key={d} className="size-1.5 animate-bounce rounded-full bg-grey-300" style={{ animationDelay: `${d * 120}ms` }} />)}</span>)}
                  </article>
                  {m.proposals?.map((p) => p.type === 'sql' ? <SqlCard key={p.id} p={p} tenant={tenant} manager={role === 'owner' || role === 'admin'} />
                    : p.type === 'connection' ? (cards.get(p.id) ? <ConnectionCard key={p.id} i={cards.get(p.id)!} id={p.id} tenant={tenant} edit={role !== 'viewer'} onAsk={(t) => void sendRef.current(t)} /> : null)
                    : p.type === 'sources' ? <SourcesCard key={p.id} p={p} tenant={tenant} edit={role !== 'viewer'} onPick={(t) => void sendRef.current(t)} onEdit={(t) => { setText(t); document.getElementById('ask')?.focus() }} />
                    : p.type === 'pipeline' ? <PipelineCard key={p.id} p={p} tenant={tenant} edit={role !== 'viewer'} />
                    : p.type === 'choices' ? <ChoicesCard key={p.id} p={p} busy={busy} onAsk={(t) => void sendRef.current(t)} />
                    : <ProposalCard key={p.id} p={p} tenant={tenant} edit={role !== 'viewer'} />)}
                </div>
              )
            })}
          </div>
        )}
        <div ref={end} />
      </div>
      <div className="mx-auto w-full max-w-[760px] pt-2 max-md:-mx-4 max-md:w-auto max-md:max-w-none max-md:border-t max-md:border-grey-200 max-md:bg-white max-md:px-3 max-md:pb-[env(safe-area-inset-bottom)] sm:max-md:-mx-5 md:pb-5">
        <ErrorBox error={error} />
        {models && !ready && (
          <div role="status" className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-grey-200 bg-grey-50 px-3 py-2.5 text-[13px] text-body">
            <span>지금 쓸 수 있는 AI가 없어요. {manager ? 'AI 키를 넣으면 바로 쓸 수 있어요.' : '관리자에게 AI 키 연결을 요청하거나 다음 달 무료 사용량을 기다려 주세요.'}</span>
            {manager && <button type="button" className={btn('primary', 'sm')} onClick={() => setKeysOpen(true)}><Icon name="key" />AI 키 넣기</button>}
          </div>
        )}
        {attach && (
          <section aria-label="파일 올리기" className="mb-2 grid gap-2 rounded-2xl border border-grey-200 bg-white p-4">
            <div className="flex items-center justify-between gap-2">
              <p className="text-[14px] font-semibold text-ink">파일로 데이터 만들기</p>
              <button type="button" aria-label="파일 올리기 닫기" className={btn('grey', 'sm')} onClick={() => setAttach(false)}><Icon name="x" /></button>
            </div>
            <UploadCard tenant={tenant} edit={role !== 'viewer'} name="업로드" onAsk={(t) => void sendRef.current(t)} />
          </section>
        )}
        <form className="flex items-end gap-2 rounded-2xl border border-field bg-white p-2 pl-2 transition-colors focus-within:border-primary" onSubmit={(e) => { e.preventDefault(); void send(text) }}>
          <button type="button" aria-label="파일 올리기" aria-expanded={attach} className="grid size-11 shrink-0 place-items-center rounded-xl text-sub transition-colors hover:bg-grey-50 hover:text-ink" onClick={() => setAttach((a) => !a)}><Icon name="plus" className="size-5" /></button>
          <label htmlFor="ask" className="sr-only">메시지</label>
          <textarea id="ask" rows={1} maxLength={8000} value={text} disabled={!ready} onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(text) } }}
            placeholder={ready ? '필요한 데이터를 적어 주세요' : models ? 'AI를 쓸 수 없어요' : 'AI를 준비하고 있어요'} className="field-sizing-content max-h-40 min-h-10 flex-1 resize-none bg-transparent py-2 text-[16px] focus:outline-hidden disabled:cursor-not-allowed" />
          <button aria-label="보내기" className="grid size-11 shrink-0 place-items-center rounded-xl bg-primary text-white transition-colors hover:bg-primary-press disabled:bg-grey-200" disabled={busy || !text.trim() || !ready}>
            <Icon name="arrow" className="size-5 -rotate-90" />
          </button>
        </form>
        <div className="mt-2 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-[12px] text-sub max-md:mt-0">
          <span className="inline-flex items-center gap-1 max-md:hidden"><Icon name="shield" className="size-3.5" />제안은 승인한 뒤에만 실행돼요</span><span aria-hidden="true" className="text-grey-300 max-md:hidden">|</span><span className="max-md:hidden">Enter 보내기 · Shift+Enter 줄바꿈</span>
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
                  <button type="button" className="min-w-0 flex-1 truncate py-2.5 text-left text-[15px]" onClick={() => void open(c.id)}>{c.title}</button>
                  <span className="shrink-0 text-[12px] text-sub">{new Date(c.updated_at).toLocaleDateString('ko-KR')}</span>
                  <button type="button" aria-label={`${c.title} 지우기`} className={btn('grey', 'sm')} onClick={() => void forget(c.id)}>지우기</button>
                </li>
              ))}
            </ul>
          )}
        </Dialog>
        {manager && keysOpen && <Suspense fallback={null}><AiKeys tenant={tenant} open={keysOpen} onClose={() => setKeysOpen(false)} onChanged={loadModels} /></Suspense>}
      </div>
    </section>
  )
}
