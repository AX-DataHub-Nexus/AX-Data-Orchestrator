import { useCallback, useEffect, useRef, useState } from 'react'
import { api, stream, type Conversation, type ConversationDetail, type AiKey, type AiModels, type SqlResult, type Catalog, type ChatReply, type ChatTurn, type Connection, type Proposal, type Role, type TestResult, type Workspace } from '../lib/api'
import { BrandMark, Icon } from '../lib/icons'
import { AI_BRAND, hint, RESULT_TEXT, STATE } from '../lib/labels'
import { navigate } from '../lib/nav'
import { Dialog } from '../lib/dialog'
import { btn, Chip, Empty, ErrorBox, input } from '../lib/ui'

// Gemini only (the server enforces it): a monthly free allowance, then credits; a workspace's own Gemini key costs no credits.
// The AI proposes; a person approves through the normal endpoints.
type Msg = ChatTurn & { proposals?: Proposal[] }
type Starter = { title: string; prompt: string; why: string }

// Starter prompts from what is actually connected: connection states and the table purposes in each saved catalog.
const BY_PURPOSE: Record<string, (where: string) => Omit<Starter, 'why'>> = {
  order: (w) => ({ title: '월별 매출 추이 보기', prompt: `${w}의 주문 데이터로 월별 매출과 주문 수 추이를 보고 싶어요` }),
  user: (w) => ({ title: '가입자·활성 사용자 분석', prompt: `${w}의 사용자 데이터로 가입 추이와 활성 사용자를 정리해 줘` }),
  event: (w) => ({ title: '사용 패턴 정리', prompt: `${w}의 이벤트·로그로 사용 패턴과 이상 징후를 정리해 줘` }),
  product: (w) => ({ title: '상품 데이터 정리', prompt: `${w}의 상품 데이터로 카테고리별 현황을 정리해 줘` }),
  analytics: (w) => ({ title: '리포트 테이블 요약', prompt: `${w}의 집계·리포트 테이블이 무엇을 보여 주는지 요약해 줘` }),
}

async function starters(tenant: string): Promise<Starter[]> {
  const conns = await api<Connection[]>('/connections', { tenant })
  if (conns.length === 0) return [
    { title: '무엇부터 연결할까요', prompt: '우리 회사에서 먼저 연결하면 좋은 데이터 소스를 추천해 줘', why: '아직 연결이 없어요' },
    { title: '공개 API로 데이터 모으기', prompt: '날씨 공개 API로 지역별 기온 데이터를 모으고 싶어요', why: '연결 없이 시작할 수 있어요' },
  ]
  const out: Starter[] = []
  const broken = conns.filter((c) => ['DEGRADED', 'AUTH_FAILED', 'CONNECTION_FAILED'].includes(c.state))
  if (broken.length) out.push({ title: '연결 문제 진단', prompt: `${broken.map((c) => c.name).join(', ')} 연결이 왜 실패하는지 점검해 줘`, why: `문제 있는 연결 ${broken.length}개` })
  // shortcut: reads at most 4 saved catalogs, enough for starter chips; move server-side if workspaces grow large
  const cats = await Promise.all(conns.slice(0, 4).map((c) => api<Catalog>(`/connections/${c.id}/catalog`, { tenant }).then((cat) => ({ c, cat }), () => null)))
  let pii = 0
  for (const x of cats) {
    if (!x) continue
    const items = x.cat.groups.flatMap((g) => g.items)
    pii += items.filter((i) => i.purpose?.traits.includes('개인정보 가능')).length
    const seen = new Set(items.map((i) => i.purpose?.key).filter(Boolean))
    for (const key of Object.keys(BY_PURPOSE)) {
      if (seen.has(key) && !out.some((o) => o.title === BY_PURPOSE[key](x.c.name).title)) out.push({ ...BY_PURPOSE[key](x.c.name), why: `${x.c.name}에서 찾았어요` })
    }
    if (x.cat.kind === 'postgres' && items.length) out.push({ title: `${x.c.name} 실제 숫자 보기`, prompt: `${x.c.name}에서 행이 가장 많은 표 5개를 조회하고 각각 무엇을 기록하는지 알려 줘`, why: '읽기 전용으로 직접 조회해요' })
    if (items.length) out.push({ title: `${x.c.name} 한눈에 요약`, prompt: `${x.c.name}에 어떤 데이터가 있고 무엇에 쓰는지 요약해 줘`, why: `항목 ${items.length}개` })
  }
  if (pii) out.push({ title: '개인정보 열 점검', prompt: '개인정보가 들어 있을 수 있는 열과 보호 방법을 정리해 줘', why: `의심 표 ${pii}개` })
  out.push({ title: '데이터셋 품질 점검', prompt: '지금 가진 데이터셋의 품질을 점검하고 개선점을 알려 줘', why: '가져온 데이터 기준' })
  return out.slice(0, 6)
}

const SQL_FAIL: Record<string, string> = {
  'PERM.DENIED': '연결 계정에 이 작업 권한이 없어요. 데이터 연결 화면에서 쓰기 권한이 있는 계정으로 키를 바꿔 주세요.',
  'VAL.INVALID_INPUT': 'DB가 문장을 받아들이지 않았어요(문법, 없는 표나 열, 중복, 제약 조건). 바뀐 것은 없어요.',
  'TIMEOUT.READ': '표가 사용 중이라 기다리다 멈췄어요. 바뀐 것은 없어요.',
}

// The exact statement the server will run; the AI's own words never stand in for it.
function SqlCard({ p, tenant, manager }: { p: Proposal; tenant: string; manager: boolean }) {
  const i = p.input as { connection_id: string; connection_name: string; sql: string; summary: string; danger: boolean }
  const [typed, setTyped] = useState('')
  const word = i.danger ? i.connection_name : '실행'  // a risky statement needs the target typed, not a habit word
  const [res, setRes] = useState<SqlResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const run = async () => {
    setBusy(true); setError(null)
    try { setRes(await api<SqlResult>(`/connections/${i.connection_id}/sql`, { tenant, method: 'POST', body: JSON.stringify({ sql: i.sql, confirm: '실행', proposal_id: p.id }) })) }
    catch (err) { setError(err) } finally { setBusy(false) }
  }
  return (
    <div className="mt-3 rounded-2xl border border-grey-200 bg-white p-4">
      <p className="mb-1 flex flex-wrap items-center gap-2 text-[14px] font-semibold"><Chip tone={i.danger ? 'err' : 'blue'}>DB 변경 제안</Chip>{i.connection_name}</p>
      {i.summary && <p className="mb-2 text-[14px] text-body"><span className="text-[12px] font-semibold text-sub">AI 설명 · 검증되지 않음 </span>{i.summary}</p>}
      <code className="block whitespace-pre-wrap break-all rounded-lg bg-grey-50 px-3 py-2 text-[13px] text-grey-800">{i.sql}</code>
      {i.danger && <p className="mt-2 rounded-xl bg-err-weak px-3 py-2 text-[13px] text-err">지우기, 조건 없는 수정·삭제, 권한·함수 변경처럼 되돌리기 어려울 수 있는 문장이에요. 백업을 확인하고, 실행하려면 연결 이름 <b>{i.connection_name}</b>을 입력하세요.</p>}
      <ErrorBox error={error} />
      {res ? (
        res.ok ? <p className="mt-3 text-[14px]"><Chip tone="ok">실행했어요</Chip> <span className="ml-1 text-sub">{res.status}{res.rowcount != null && res.rowcount >= 0 ? ` · ${res.rowcount}행` : ''}</span></p>
          : <p className="mt-3 text-[14px] text-err">{SQL_FAIL[res.error_code ?? ''] ?? '실행 중 오류가 났어요. 바뀐 것은 없어요.'}</p>
      ) : manager ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <label className="sr-only" htmlFor={`c-${p.id}`}>확인 문구</label>
          <input id={`c-${p.id}`} className={`${input} h-9 w-40`} placeholder={`${word} 입력`} value={typed} onChange={(e) => setTyped(e.target.value)} />
          <button className={btn(i.danger ? 'danger' : 'primary', 'sm')} disabled={typed !== word || busy} onClick={() => void run()}>{busy ? '실행 중…' : '원본 DB에 실행'}</button>
        </div>
      ) : <p className="mt-3 text-[13px] text-sub">소유자·관리자만 실행할 수 있어요.</p>}
    </div>
  )
}

// Plain names for the proposal's fields; the values stay exactly as they will be sent.
const FIELD_KO: Record<string, string> = {
  title: '제목', goal: '목표', summary: '요약', fields: '필요한 항목', name: '이름', connection_id: '연결 ID', path: '가져올 경로',
  records_path: '목록 위치', page_param: '페이지 파라미터', next_path: '다음 커서 위치', max_pages: '최대 페이지 수', page_size: '페이지당 행 수',
  sql: '조회 SQL', brief_id: '니즈 명세 ID', dataset_id: '데이터셋 ID',
}
const EMPTY_OK = new Set(['records_path', 'page_param', 'next_path']) // blank means "auto" or "no paging": not worth a row

function ProposalCard({ p, tenant, edit }: { p: Proposal; tenant: string; edit: boolean }) {
  const [done, setDone] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const i = p.input as Record<string, string | string[]>
  const approve = async () => {
    if (busy) return // a double click must not create two datasets
    setBusy(true); setError(null)
    try {
      await api(p.type === 'brief' ? '/briefs' : '/datasets', { tenant, method: 'POST', body: JSON.stringify(p.input) })
      setDone(true)
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  return (
    <div className="mt-3 rounded-2xl border border-grey-200 bg-white p-4">
      <p className="mb-2 flex items-center gap-2 text-[14px] font-semibold"><Chip tone="blue">{p.type === 'brief' ? '니즈 명세 제안' : '데이터셋 제안'}</Chip>승인하면 실행돼요</p>
      {/* show exactly what will run: the AI's text never replaces these fields */}
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[14px]">
        {Object.entries(i).filter(([k, v]) => !(EMPTY_OK.has(k) && v === '') && !(k === 'max_pages' && String(v) === '1')).map(([k, v]) => (
          <div key={k} className="contents"><dt className="text-sub" title={k}>{FIELD_KO[k] ?? k}</dt><dd className={k === 'sql' || k === 'path' ? 'break-all font-mono text-[13px]' : 'break-all'}>{Array.isArray(v) ? v.join(', ') : String(v)}</dd></div>
        ))}
      </dl>
      <ErrorBox error={error} />
      <div className="mt-3">
        {done ? <Chip tone="ok">승인했어요</Chip>
          : edit ? <button className={btn('primary', 'sm')} disabled={busy} aria-busy={busy} onClick={() => void approve()}>{busy ? '만드는 중…' : '승인하고 만들기'}</button>
          : <span className="text-[13px] text-sub">편집자 이상만 승인할 수 있어요.</span>}
        {done && <button className="ml-2 text-[14px] font-semibold text-primary-text" onClick={() => navigate('/app/data')}>데이터셋에서 보기</button>}
      </div>
    </div>
  )
}

// The one thing the assistant asks of the user: a key for a public API. It goes from this field to the vault, never into the chat.
function ConnectionCard({ p, tenant, edit, onConnected }: { p: Proposal; tenant: string; edit: boolean; onConnected: (name: string) => void }) {
  const i = p.input as { preset: string; name: string; why: string; source_name: string; needs_key: boolean; signup_url: string | null; approval: string | null; key_label: string | null; note: string | null }
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [test, setTest] = useState<TestResult | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [connId, setConnId] = useState<string | null>(null) // created once: a retry replaces the key, never adds a second connection
  const connect = async () => {
    setBusy(true); setError(null)
    try {
      let id = connId
      if (!id) {
        id = (await api<Connection>('/connections', { tenant, method: 'POST', body: JSON.stringify({ preset: i.preset, name: i.name, ...(i.needs_key ? { secret: { value: key.trim() } } : {}) }) })).id
        setConnId(id)
      } else if (i.needs_key && key.trim()) { // empty: just test again (an approval that was pending)
        await api(`/connections/${id}/secret`, { tenant, method: 'PUT', body: JSON.stringify({ secret: { value: key.trim() } }) })
      }
      setKey('')
      const r = await api<TestResult>(`/connections/${id}/test`, { tenant, method: 'POST' })
      setTest(r)
      if (r.result === 'CONNECTED') onConnected(i.source_name)
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  return (
    <div className="mt-3 rounded-2xl border border-grey-200 bg-white p-4">
      <p className="mb-1 flex flex-wrap items-center gap-2 text-[14px] font-semibold"><Chip tone="blue">연결 제안</Chip>{i.source_name}</p>
      <p className="text-[14px] text-sub">{i.why}</p>
      {i.note && <p className="mt-1 text-[13px] text-sub">{i.note}</p>}
      {test && (
        <p className="mt-3 flex items-center gap-2 text-[14px]"><Chip tone={STATE[test.result][1]}>{STATE[test.result][0]}</Chip>{RESULT_TEXT[test.result]}</p>
      )}
      {test?.result === 'CONNECTED' ? null : !edit ? <p className="mt-3 text-[13px] text-sub">편집자 이상만 연결할 수 있어요.</p> : (
        <form className="mt-3 space-y-2" onSubmit={(e) => { e.preventDefault(); void connect() }}>
          {i.needs_key && (
            <>
              <p className="text-[14px]">
                {i.signup_url && <a className="font-semibold text-primary-text underline-offset-2 hover:underline" href={i.signup_url} target="_blank" rel="noopener noreferrer">1. 키 발급받기 ↗</a>}
                {i.approval && <span className="ml-2 text-[13px] text-sub">승인: {i.approval}</span>}
              </p>
              <label className="block text-[14px]" htmlFor={`key-${p.id}`}>2. {i.key_label || 'API 키'} 붙여넣기</label>
              <input id={`key-${p.id}`} className={input} type="password" autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} />
            </>
          )}
          <button className={btn('primary', 'sm')} disabled={busy || (i.needs_key && !key.trim() && !connId)}>{busy ? '연결하는 중…' : test ? '다시 시험하기' : i.needs_key ? '연결하고 시험하기' : '연결하기'}</button>
          <p className="text-[12px] text-sub">키는 암호화해 보관하고 AI에게 보이지 않아요.</p>
        </form>
      )}
      <ErrorBox error={error} />
    </div>
  )
}

const KEY_URL: Record<string, string> = {
  anthropic: 'https://platform.claude.com/settings/keys', openai: 'https://platform.openai.com/api-keys',
  gemini: 'https://aistudio.google.com/apikey', xai: 'https://console.x.ai', perplexity: 'https://www.perplexity.ai/account/api/keys',
}

// Workspace AI keys (owner/admin): checked live by the server, stored encrypted, only the last 4 characters come back.
function AiKeys({ tenant, open, onClose, onChanged }: { tenant: string; open: boolean; onClose: () => void; onChanged: () => void }) {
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
    <Dialog open={open} onClose={close} title="AI 키">
      <div className="grid gap-4">
        <p className="text-[14px] text-sub">이 워크스페이스가 쓸 AI 서비스의 키를 넣어요. 넣을 때 실제로 확인하고, 암호화해서 보관해요. 사용 요금은 그 키의 계정에 청구돼요.</p>
        <ErrorBox error={error} />
        {!keys && !error && <div className="h-40 animate-pulse rounded-2xl bg-grey-50" />}
        {keys?.map((k) => (
          <div key={k.provider} className="grid gap-2 rounded-2xl border border-grey-100 p-4">
            <div className="flex items-center gap-2">
              <span className="flex-1 text-[15px] font-semibold">{k.name}</span>
              {k.set ? <Chip tone="ok">등록됨 {k.hint}</Chip> : <Chip tone="grey">없음</Chip>}
            </div>
            <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void run(k.provider, 'PUT') }}>
              <label htmlFor={`key-${k.provider}`} className="sr-only">{k.name} 키</label>
              <input id={`key-${k.provider}`} type="password" autoComplete="off" spellCheck={false} className={`${input} h-11 flex-1 text-[15px]`}
                placeholder={k.set ? '새 키로 바꾸기' : '키 붙여 넣기'} value={draft[k.provider] ?? ''} onChange={(e) => setDraft((d) => ({ ...d, [k.provider]: e.target.value }))} />
              <button className={btn('primary', 'sm')} disabled={busy !== null || (draft[k.provider] ?? '').trim().length < 8}>{busy === k.provider ? '확인 중…' : '저장'}</button>
              {k.set && <button type="button" className={btn('grey', 'sm')} disabled={busy !== null} onClick={() => void run(k.provider, 'DELETE')}>삭제</button>}
            </form>
            <a className="justify-self-start text-[13px] font-semibold text-primary-text" href={KEY_URL[k.provider]} target="_blank" rel="noreferrer">키 발급받기</a>
          </div>
        ))}
      </div>
    </Dialog>
  )
}

export function Assistant({ tenant, role }: { tenant: string; role: Role }) {
  const [ws, setWs] = useState<Workspace | null>(null)
  const [tips, setTips] = useState<Starter[] | null>(null)
  const [msgs, setMsgs] = useState<Msg[]>([])
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [models, setModels] = useState<AiModels | null>(null)
  const [keysOpen, setKeysOpen] = useState(false)
  const [cid, setCid] = useState<string | null>(null)  // saved on the server: follow-ups send only this, not the history
  const [status, setStatus] = useState<string | null>(null)
  const [convs, setConvs] = useState<Conversation[] | null>(null)
  const live = useRef<AbortController | null>(null)  // the answer being streamed; leaving or starting over closes it
  useEffect(() => () => live.current?.abort(), [])
  const manager = role === 'owner' || role === 'admin'
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => { api<Workspace>('/tenants/current', { tenant }).then(setWs, setError) }, [tenant])
  // analysis failed: still offer the questions that need no connection data
  useEffect(() => { starters(tenant).then(setTips, () => setTips([{ title: '데이터셋 품질 점검', prompt: '지금 가진 데이터셋의 품질을 점검하고 개선점을 알려 줘', why: '연결 분석을 못 해서 기본 질문을 보여 드려요' }])) }, [tenant])
  useEffect(() => { end.current?.scrollIntoView({ block: 'end', behavior: 'smooth' }) }, [msgs, busy])
  const loadModels = useCallback(() => { api<AiModels>('/assistant/models', { tenant }).then(setModels, () => setModels(null)) }, [tenant])
  useEffect(() => { if (ws) loadModels() }, [ws, loadModels])
  // the server answers on its default (Gemini) only, so there is nothing to pick
  const fp = models?.providers.find((p) => models.default.startsWith(`${p.id}:`))
  const ready = !!fp?.configured && !fp.failed

  const send = async (message: string) => {
    if (!message.trim() || busy || !ready) return
    setBusy(true)
    setError(null)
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
    } catch (err) {
      if (ctl.signal.aborted) return  // closed on purpose (new conversation or another one opened)
      setError(err)
      setMsgs((m) => m.slice(0, -2))
      setText(message)
    } finally { setBusy(false); setStatus(null) }
  }
  const sendRef = useRef(send)  // a card calls back after its own await: it must reach the latest send (cid, busy)
  sendRef.current = send
  const fresh = () => { live.current?.abort(); setMsgs([]); setCid(null); setError(null) }
  const showHistory = () => { setConvs([]); api<Conversation[]>('/assistant/conversations', { tenant }).then(setConvs, (e) => { setConvs(null); setError(e) }) }
  const open = async (id: string) => {
    try {
      const c = await api<ConversationDetail>(`/assistant/conversations/${id}`, { tenant })
      setMsgs(c.messages.map((m) => ({ role: m.role, text: m.text, proposals: m.proposals ?? undefined })))
      setCid(c.id)
      setError(null)
    } catch (err) { setError(err) } finally { setConvs(null) }
  }
  const forget = async (id: string) => {
    try {
      await api(`/assistant/conversations/${id}`, { tenant, method: 'DELETE' })
      setConvs((cs) => cs?.filter((c) => c.id !== id) ?? null)
      if (id === cid) fresh()
    } catch (err) { setError(err); setConvs(null) }
  }

  return (
    <section aria-label="에이전트" className="-my-8 flex h-[calc(100dvh-109px)] flex-col md:-my-12 md:h-dvh">
      <header className="mx-auto flex w-full max-w-[760px] items-center justify-between gap-2 pt-4 md:pt-6">
        <span className="inline-flex min-h-8 items-center gap-2 text-[13px] text-sub">
          {fp && <><BrandMark name={AI_BRAND[fp.id]} className="size-5 rounded-md" />{hint(fp, models!.default.slice(fp.id.length + 1), models?.free)}</>}
        </span>
        <div className="flex items-center gap-1">
          {manager && <button type="button" className={btn('grey', 'sm')} onClick={() => setKeysOpen(true)}><Icon name="key" />AI 키</button>}
          <button type="button" className={btn('grey', 'sm')} disabled={busy} onClick={showHistory}><Icon name="log" />지난 대화</button>
          {msgs.length > 0 && <button type="button" className={btn('grey', 'sm')} disabled={busy} onClick={fresh}><Icon name="plus" />새 대화</button>}
        </div>
      </header>
      {/* announce start and end only: a live region over the streamed text would read every fragment */}
      <p className="sr-only" aria-live="polite">{busy ? '답을 만드는 중이에요' : msgs.at(-1)?.role === 'assistant' ? '답이 도착했어요' : ''}</p>
      <div className="no-scrollbar min-h-0 flex-1 overflow-y-auto pt-4">
        {msgs.length === 0 ? (
          <div className="mx-auto grid max-w-[720px] justify-items-center gap-6 pt-[8vh] text-center">
            <span className="rise grid size-14 place-items-center rounded-2xl bg-primary/10 text-primary"><Icon name="spark" className="size-7" /></span>
            <div className="rise grid gap-2" style={{ '--i': 1 } as React.CSSProperties}>
              <h1 className="text-[28px] font-bold tracking-tight">무엇을 알아볼까요?</h1>
              <p className="text-[15px] text-sub">연결된 데이터를 보고 골라 둔 질문이에요.</p>
            </div>
            <div className="grid w-full gap-2 sm:grid-cols-2">
              {tips === null && [0, 1, 2, 3].map((i) => <div key={i} className="h-[76px] animate-pulse rounded-2xl bg-grey-50" />)}
              {tips?.map((t, i) => (
                <button key={t.title} disabled={!ready} onClick={() => void send(t.prompt)} style={{ '--i': i + 2 } as React.CSSProperties}
                  className="rise grid gap-1 rounded-2xl border border-grey-200 bg-white px-4 py-3 text-left transition hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-sm disabled:cursor-default disabled:hover:translate-y-0 disabled:hover:shadow-none">
                  <span className="text-[15px] font-semibold">{t.title}</span>
                  <span className="text-[13px] text-sub">{t.why}</span>
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="mx-auto grid max-w-[760px] gap-5 pb-4">
            {msgs.filter((m) => m.role === 'user' || m.text || m.proposals).map((m, i) => (
              // eslint-disable-next-line react/no-array-index-key -- chat turns are append-only
              <div key={i} className={`rise flex gap-3 ${m.role === 'user' ? 'justify-end' : ''}`}>
                {m.role === 'assistant' && <span className="mt-1 grid size-8 shrink-0 place-items-center rounded-full bg-primary/10 text-primary"><Icon name="spark" className="size-4" /></span>}
                <div className="min-w-0 max-w-[85%]">
                  <p className={`whitespace-pre-wrap text-[15px] leading-relaxed ${m.role === 'user' ? 'rounded-3xl bg-grey-100 px-4 py-2.5' : 'pt-1.5'}`}>{m.text}</p>
                  {m.proposals?.map((p) => p.type === 'sql' ? <SqlCard key={p.id} p={p} tenant={tenant} manager={role === 'owner' || role === 'admin'} />
                    : p.type === 'connection' ? <ConnectionCard key={p.id} p={p} tenant={tenant} edit={role !== 'viewer'} onConnected={(n) => void sendRef.current(`'${n}' 연결을 마쳤어요. 이어서 진행해 줘.`)} />
                    : <ProposalCard key={p.id} p={p} tenant={tenant} edit={role !== 'viewer'} />)}
                </div>
              </div>
            ))}
            {busy && !msgs[msgs.length - 1]?.text && (
              <div role="status" className="rise flex items-center gap-3">
                <span className="grid size-8 place-items-center rounded-full bg-primary/10 text-primary"><Icon name="spark" className="size-4 animate-pulse" /></span>
                {status ? <span className="text-[14px] text-sub">{status}</span>
                  : <span className="flex gap-1" aria-label="답을 만드는 중">{[0, 1, 2].map((d) => <i key={d} className="size-1.5 animate-bounce rounded-full bg-grey-400" style={{ animationDelay: `${d * 120}ms` }} />)}</span>}
              </div>
            )}
          </div>
        )}
        <div ref={end} />
      </div>
      <div className="mx-auto w-full max-w-[760px] pb-5 pt-2">
        <ErrorBox error={error} />
        <form className="flex items-end gap-2 rounded-3xl border border-grey-200 bg-white p-2 pl-4 shadow-sm focus-within:border-primary focus-within:ring-4 focus-within:ring-primary/15" onSubmit={(e) => { e.preventDefault(); void send(text) }}>
          <label htmlFor="ask" className="sr-only">메시지</label>
          <textarea id="ask" rows={1} maxLength={8000} value={text} disabled={!ready} onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(text) } }}
            placeholder={ready ? '원하는 데이터를 말해 주세요' : models ? '쓸 수 있는 AI가 없어요. AI 키를 넣거나 크레딧을 충전해 주세요' : 'AI를 준비하고 있어요'} className="field-sizing-content max-h-40 min-h-10 flex-1 resize-none bg-transparent py-2 text-[16px] focus:outline-none disabled:cursor-not-allowed" />
          <button aria-label="보내기" className="grid size-10 shrink-0 place-items-center rounded-full bg-primary text-white transition disabled:bg-grey-200" disabled={busy || !text.trim() || !ready}>
            <Icon name="arrow" className="size-5 -rotate-90" />
          </button>
        </form>
        <div className="mt-2 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-[12px] text-sub">
          <span>제안은 승인해야 실행돼요. 비밀번호나 키는 대화에 적지 마세요.</span>
        </div>
        <Dialog open={convs !== null} onClose={() => setConvs(null)} title="지난 대화">
          {convs?.length === 0 ? <Empty icon="log" title="저장된 대화가 없어요" body="에이전트와 나눈 대화는 여기에 남아요. 나만 볼 수 있어요." /> : (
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
