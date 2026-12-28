import { useCallback, useEffect, useRef, useState } from 'react'
import { api, ApiError, stream, type Conversation, type ConversationDetail, type AiModels, type ChatReply, type ChatTurn, type Proposal, type Role, type Workspace } from '../lib/api'
import { BrandMark, Icon } from '../lib/icons'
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
import { AiKeys } from '../components/assistant/AiKeys'

// Gemini only (the server enforces it): a monthly free allowance, then credits; a workspace's own Gemini key costs no credits.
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
  const [cid, setCid] = useState<string | null>(null)  // saved on the server: follow-ups send only this, not the history
  // the open conversation survives a reload or a trip to another page (this tab only); the server keeps the messages
  const chatKey = `nexus.chat.${tenant}`
  const remember = useCallback((id: string | null) => { try { if (id) sessionStorage.setItem(chatKey, id); else sessionStorage.removeItem(chatKey) } catch { /* storage blocked: chat still works, just not restored */ } }, [chatKey])
  const recall = useCallback(() => { try { return sessionStorage.getItem(chatKey) } catch { return null } }, [chatKey])
  const [status, setStatus] = useState<string | null>(null)
  const [convs, setConvs] = useState<Conversation[] | 'loading' | null>(null)  // null: dialog closed
  const live = useRef<AbortController | null>(null)  // the answer being streamed; leaving or starting over closes it
  useEffect(() => () => live.current?.abort(), [])
  const manager = role === 'owner' || role === 'admin'
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => { api<Workspace>('/tenants/current', { tenant }).then(setWs, setError) }, [tenant])
  // analysis failed: still offer the questions that need no connection data
  useEffect(() => { if (active) starters(tenant).then(setTips, () => setTips([{ title: '데이터셋 품질 점검', prompt: '지금 가진 데이터셋의 품질을 점검하고 개선점을 알려 줘', why: '연결 분석을 못 해서 기본 질문을 보여 드려요' }])) }, [tenant, active])
  useEffect(() => { end.current?.scrollIntoView({ block: 'end', behavior: 'smooth' }) }, [msgs, busy])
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
  // the server answers on its default (Gemini) only, so there is nothing to pick
  const fp = models?.providers.find((p) => models.default.startsWith(`${p.id}:`))
  const ready = !!fp?.configured && !fp.failed

  const send = async (message: string) => {
    if (!message.trim() || busy || !ready) return
    setBusy(true)
    setError(null)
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
    } catch (err) {
      if (ctl.signal.aborted) return  // closed on purpose (new conversation or another one opened)
      setError(err)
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
    } finally { setConvs(null) }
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
    <section aria-label="에이전트" className="-my-8 flex h-[calc(100dvh-109px)] flex-col md:-my-12 md:h-dvh">
      <header className="mx-auto flex w-full max-w-[760px] items-center justify-between gap-2 pt-4 md:pt-6">
        <span className="inline-flex min-h-8 items-center gap-2 text-[13px] text-sub">
          {fp && <>{fp.source === 'workspace' ? <BrandMark name={AI_BRAND[fp.id]} className="size-5 rounded-md" /> : <Icon name="spark" className="size-4 text-primary" />}{hint(fp, models!.default.slice(fp.id.length + 1), models?.free)}</>}
        </span>
        <div className="flex items-center gap-1">
          {manager && <button type="button" className={btn('grey', 'sm')} onClick={() => setKeysOpen(true)}><Icon name="key" />AI 키 연결</button>}
          <button type="button" className={btn('grey', 'sm')} disabled={busy} onClick={showHistory}><Icon name="log" />지난 대화</button>
          {msgs.length > 0 && <button type="button" className={btn('grey', 'sm')} disabled={busy} onClick={fresh}><Icon name="plus" />새 대화</button>}
        </div>
      </header>
      {/* announce start and end only: a live region over the streamed text would read every fragment */}
      <p className="sr-only" aria-live="polite">{busy ? '답을 만드는 중이에요' : msgs.at(-1)?.role === 'assistant' ? '답이 도착했어요' : ''}</p>
      <div className="no-scrollbar min-h-0 flex-1 overflow-y-auto pt-4">
        {msgs.length === 0 ? (
          <div className="mx-auto grid max-w-[720px] gap-8 pt-[7vh]">
            <div className="rise grid justify-items-center gap-4 text-center">
              <span className="grid size-12 place-items-center rounded-xl border border-grey-200 bg-white text-primary shadow-sm"><Icon name="spark" className="size-6" /></span>
              <div className="grid gap-2">
                <h1 className="text-[26px] font-bold tracking-tight text-ink">Nexus 데이터 에이전트</h1>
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
              <div className="grid w-full gap-2 sm:grid-cols-2">
                {tips === null && [0, 1, 2, 3].map((i) => <div key={i} className="h-[72px] animate-pulse rounded-xl bg-grey-50" />)}
                {tips?.map((t, i) => (
                  <button key={t.title} disabled={!ready} onClick={() => void send(t.prompt)} style={{ '--i': i + 2 } as React.CSSProperties}
                    className="rise group flex items-center gap-3 rounded-xl border border-grey-200 bg-white px-4 py-3.5 text-left transition-[border-color,box-shadow] hover:border-primary/40 hover:shadow-sm focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-primary/15 disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:border-grey-200 disabled:hover:shadow-none">
                    <span className="grid min-w-0 flex-1 gap-0.5">
                      <span className="text-[15px] font-semibold text-ink">{t.title}</span>
                      <span className="truncate text-[13px] text-sub">{t.why}</span>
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
                  <p className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-primary-weak px-4 py-2.5 text-[15px] leading-[1.7] text-ink sm:max-w-[560px]">{m.text}</p>
                </div>
              )
              if (!m.text && !m.proposals && !streaming) return null
              return (
                // eslint-disable-next-line react/no-array-index-key -- chat turns are append-only
                <div key={i} className="rise min-w-0 max-w-[680px]">
                  <article className="rounded-2xl rounded-tl-md border border-grey-200 bg-white px-5 py-4 shadow-[0_1px_2px_rgb(0_0_0/0.03)]">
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
                    : p.type === 'connection' ? <ConnectionCard key={p.id} i={p.input as ConnectInput} id={p.id} tenant={tenant} edit={role !== 'viewer'} onAsk={(t) => void sendRef.current(t)} />
                    : p.type === 'sources' ? <SourcesCard key={p.id} p={p} tenant={tenant} edit={role !== 'viewer'} onPick={(t) => void sendRef.current(t)} />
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
      <div className="mx-auto w-full max-w-[760px] pb-5 pt-2">
        <ErrorBox error={error} />
        <form className="flex items-end gap-2 rounded-2xl border border-grey-200 bg-white p-2 pl-4 shadow-[0_2px_8px_rgb(0_0_0/0.04)] transition-[border-color,box-shadow] focus-within:border-primary focus-within:ring-4 focus-within:ring-primary/15" onSubmit={(e) => { e.preventDefault(); void send(text) }}>
          <label htmlFor="ask" className="sr-only">메시지</label>
          <textarea id="ask" rows={1} maxLength={8000} value={text} disabled={!ready} onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(text) } }}
            placeholder={ready ? '필요한 데이터와 쓰려는 곳을 적어 주세요' : models ? '쓸 수 있는 AI가 없어요. AI 키를 넣거나 다음 달 무료 사용량을 기다려 주세요' : 'AI를 준비하고 있어요'} className="field-sizing-content max-h-40 min-h-10 flex-1 resize-none bg-transparent py-2 text-[16px] focus:outline-none disabled:cursor-not-allowed" />
          <button aria-label="보내기" className="grid size-11 shrink-0 place-items-center rounded-xl bg-primary text-white transition-colors hover:bg-primary-press focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-primary/25 disabled:bg-grey-200" disabled={busy || !text.trim() || !ready}>
            <Icon name="arrow" className="size-5 -rotate-90" />
          </button>
        </form>
        <div className="mt-2 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-[12px] text-sub">
          <span className="inline-flex items-center gap-1"><Icon name="shield" className="size-3.5" />제안은 승인한 뒤에만 실행돼요</span><span aria-hidden="true" className="text-grey-300">|</span><span>비밀번호와 키는 대화에 적지 말고 연결 카드에 넣어 주세요</span><span aria-hidden="true" className="max-sm:hidden text-grey-300">|</span><span className="max-sm:hidden">Enter 보내기 · Shift+Enter 줄바꿈</span>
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
        {manager && <AiKeys tenant={tenant} open={keysOpen} onClose={() => setKeysOpen(false)} onChanged={loadModels} />}
      </div>
    </section>
  )
}
