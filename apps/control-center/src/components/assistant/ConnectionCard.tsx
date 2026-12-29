import { useState } from 'react'
import { api, type Connection, type AuthType, type TestResult } from '../../lib/api'
import { Icon } from '../../lib/icons'
import { RESULT_TEXT, STATE } from '../../lib/labels'
import { stripEmoji } from '../../lib/rich'
import { btn, Chip, ErrorBox, input } from '../../lib/ui'
import { TAP, Ext } from './Ext'
import { FormFields, GuideSteps } from './ConnectForm'
import { buildPath, formErrors, pathForm, useLiveValues, type Form } from './form'
import { UploadCard } from './UploadCard'
import { RunStatus } from './RunStatus'

function Step({ n, title, done, children }: { n: number; title: string; done: boolean; children?: React.ReactNode }) {
  return (
    <li className="relative grid grid-cols-[28px_1fr] gap-3 pb-5 last:pb-0 before:absolute before:bottom-1 before:left-[13.5px] before:top-9 before:w-px before:bg-grey-200 last:before:hidden">
      <span className={`grid size-7 place-items-center rounded-full text-[13px] font-semibold tabular-nums ${done ? 'bg-primary text-white' : 'border border-grey-200 bg-white text-body'}`}>
        {done ? <><Icon name="check" className="size-4" /><span className="sr-only">완료</span></> : n}
      </span>
      <div className="grid min-w-0 gap-2 pt-0.5"><p className="text-[14px] font-semibold text-ink">{title}</p>{children}</div>
    </li>
  )
}

type Sample = { title: string; path: string; records_path: string; page_param: string } // older saved cards only

export type Draft = { preset: string; name: string; auth_type: AuthType; config: { endpoint?: string; test_path?: string; header_name?: string } }

// What the inline form needs (server: assistant._connect / research draft). Older saved cards lack the newer fields.
export type ConnectInput = {
  preset: string; name: string; why?: string; source_name: string; needs_key: boolean; auth_type?: AuthType; signup_url: string | null
  approval: string | null; key_label: string | null; user_label?: string | null; key_placeholder?: string | null; note: string | null
  draft?: Draft | null; form?: Form | null; sample?: Sample | null
  connection_id?: string | null // the workspace already has this source connected (key in the vault): reuse it, ask for no key
}

// One card from the first word about a source to its data: the source's own fields (filled live from the chat), the
// key, then on submit: connect, test, and on a passing test the first import, with the values already entered.
// The key goes from these inputs to the vault, never into the chat.
export function ConnectionCard({ i, id, tenant, edit, onAsk }: { i: ConnectInput; id: string; tenant: string; edit: boolean; onAsk: (t: string) => void }) {
  const draft = i.draft ?? null
  const crawl = draft?.preset === 'web_page'
  const [auth, setAuth] = useState<AuthType>(draft?.auth_type ?? i.auth_type ?? (i.needs_key ? 'api_key' : 'none'))
  const [endpoint, setEndpoint] = useState(draft?.config.endpoint ?? '')
  const [testPath, setTestPath] = useState(draft?.config.test_path ?? '/')
  const [header, setHeader] = useState(draft?.config.header_name ?? 'X-API-Key')
  const [user, setUser] = useState('')
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [tried, setTried] = useState(false)
  const [test, setTest] = useState<TestResult | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [connId, setConnId] = useState<string | null>(null) // created once: a retry replaces the key, never adds a second connection
  const [dataset, setDataset] = useState<string | null>(null)  // made once: a double click never makes two
  // the source's form: derived by the server, else an older card's tested sample or the draft's test path
  const form: Form | null = i.form ?? (i.sample ? pathForm(i.sample.path, i.sample.records_path, i.sample.page_param ?? '') : draft ? pathForm(draft.config.test_path ?? '/') : null)
  const [vals, setVals] = useLiveValues(form)
  const reuse = !connId && i.connection_id ? i.connection_id : null
  const pair = auth === 'basic'
  const keyed = auth !== 'none' && !reuse
  const filled = !keyed || !!(key.trim() && (!pair || user.trim()))
  const ok = test?.result === 'CONNECTED'
  const secret = () => auth === 'none' ? undefined : pair ? { username: user.trim(), password: key.trim() } : { value: key.trim() }
  const badEndpoint = !!draft && !connId && !endpoint.trim().startsWith('https://')
  const run = async () => {
    setTried(true)
    if (busy || dataset || (form && formErrors(form, vals)) || badEndpoint || (!connId && !filled)) return
    setBusy(true); setError(null)
    try {
      let cid = reuse ?? connId
      let passed = !!reuse || ok
      if (!cid) {
        const body = crawl
          ? { preset: 'web_page', name: i.name, config: { endpoint: endpoint.trim() } }
          : draft
          ? { preset: 'custom_rest', name: i.name, auth_type: auth, secret: secret(),
              config: { endpoint: endpoint.trim(), test_path: testPath.trim(), ...(auth === 'api_key' ? { header_name: header.trim() } : {}) } }
          : { preset: i.preset, name: i.name, secret: secret() }
        cid = (await api<Connection>('/connections', { tenant, method: 'POST', body: JSON.stringify(body) })).id
        setConnId(cid)
        passed = false
      } else if (keyed && key.trim()) { // a new key for the same connection; empty: test again (an approval that was pending)
        await api(`/connections/${cid}/secret`, { tenant, method: 'PUT', body: JSON.stringify({ secret: secret() }) })
        passed = false
      }
      setKey(''); setUser('')
      if (!passed) {
        const t = await api<TestResult>(`/connections/${cid}/test`, { tenant, method: 'POST' })
        setTest(t)
        if (t.result !== 'CONNECTED') return
      }
      if (!form) return
      const r = await api<{ id: string }>('/datasets', { tenant, method: 'POST', body: JSON.stringify({
        connection_id: cid, name: (form.source && form.source !== i.name ? `${i.name} · ${form.source}` : i.name).slice(0, 100),
        path: buildPath(form, vals), records_path: (vals.records_path ?? '').trim(), page_param: form.page_param, next_path: '',
        max_pages: form.page_param ? 5 : 1 }) })
      setDataset(r.id)
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  const keyName = i.key_label || (auth === 'bearer' ? '토큰' : 'API 키')
  if (form?.access === 'guide') return (
    <section aria-label={`${i.source_name} 안내`} className="mt-3 overflow-hidden rounded-2xl border border-grey-200 bg-white">
      <header className="grid gap-1 border-b border-grey-100 px-4 py-3.5">
        <p className="flex flex-wrap items-center gap-2 text-[15px] font-semibold text-ink"><Chip tone="warn">직접 내려받기</Chip>{stripEmoji(i.source_name)}</p>
        {i.why && <p className="text-[14px] leading-relaxed text-sub">{stripEmoji(i.why)}</p>}
        <p className="text-[13px] text-sub">{stripEmoji(form.note)}</p>
      </header>
      <div className="grid gap-4 px-4 py-4">
        <GuideSteps form={form} vals={vals} setVals={setVals} id={id} signup={i.signup_url} approval={i.approval} />
        <div className="grid gap-2 border-t border-grey-100 pt-3">
          <p className="text-[14px] font-semibold text-ink">내려받은 파일 올리기</p>
          <UploadCard tenant={tenant} edit={edit} name={i.name} onAsk={onAsk} />
        </div>
      </div>
    </section>
  )
  const pw = (v: string, set: (s: string) => void, label: string, n: string, secretField: boolean, ph?: string | null) => (
    <div className="grid gap-1">
      <label className="text-[12px] font-semibold text-sub" htmlFor={`${n}-${id}`}>{label}</label>
      <input id={`${n}-${id}`} className={`${input} h-11 font-mono text-[15px]`} type={secretField ? 'password' : 'text'} autoComplete="off" spellCheck={false}
        aria-invalid={tried && !connId && !v.trim()} aria-describedby={`${n}-${id}-h`}
        placeholder={connId ? '바꿀 때만 새 값 입력' : ph || '발급받은 값을 붙여 넣으세요'} value={v} onChange={(e) => set(e.target.value)} />
      <p id={`${n}-${id}-h`} className="text-[12px] text-err">{tried && !connId && !v.trim() ? `${label}을(를) 넣어 주세요.` : ''}</p>
    </div>
  )
  let n = 0
  return (
    <section aria-label={`${i.source_name} 연결`} className="mt-3 overflow-hidden rounded-2xl border border-grey-200 bg-white">
      <header className="grid gap-1 border-b border-grey-100 px-4 py-3.5">
        <p className="flex flex-wrap items-center gap-2 text-[15px] font-semibold text-ink"><Chip tone={reuse ? 'ok' : 'blue'}>{reuse ? '기존 연결 사용' : crawl ? '웹 페이지 수집' : draft ? '직접 연결 (REST)' : '연결'}</Chip>{stripEmoji(i.source_name)}</p>
        {i.why && <p className="text-[14px] leading-relaxed text-sub">{stripEmoji(i.why)}</p>}
        {(form?.note || i.note) && <p className="text-[13px] text-sub">{stripEmoji(form?.note || i.note || '')}</p>}
        {reuse && <p className="text-[13px] text-sub">이 워크스페이스에 키가 들어 있는 연결이 이미 있어요. 키를 다시 넣지 않고 그 연결로 가져와요.</p>}
        {!reuse && draft && !crawl && <p className="text-[13px] text-sub">조사 결과로 채운 초안이에요. 주소와 인증 방식을 원문 문서와 맞춰 확인해 주세요.</p>}
      </header>
      <div className="grid gap-3 px-4 py-4">
        {dataset ? <RunStatus tenant={tenant} id={dataset} onAsk={onAsk} /> : !edit ? <p className="text-[13px] text-sub">편집자 이상만 연결할 수 있어요.</p> : (
          <form noValidate onSubmit={(e) => { e.preventDefault(); void run() }}>
            <ol className="grid">
              {draft && !connId && (
                <Step n={++n} title={crawl ? '사이트 주소' : 'API 주소와 인증 방식'} done={false}>
                  {crawl ? <input aria-label="사이트 주소 (https)" className={`${input} h-10 font-mono text-[13px]`} spellCheck={false} value={endpoint} onChange={(e) => setEndpoint(e.target.value)} /> : <div className="grid gap-2 sm:grid-cols-2">
                    <label className="grid gap-1 text-[12px] font-semibold text-sub sm:col-span-2">기본 주소 (https)
                      <input className={`${input} h-10 font-mono text-[13px]`} spellCheck={false} value={endpoint} onChange={(e) => setEndpoint(e.target.value)} />
                    </label>
                    <label className="grid gap-1 text-[12px] font-semibold text-sub">시험할 경로
                      <input className={`${input} h-10 font-mono text-[13px]`} spellCheck={false} value={testPath} onChange={(e) => setTestPath(e.target.value)} />
                    </label>
                    <label className="grid gap-1 text-[12px] font-semibold text-sub">인증 방식
                      <select className={`${input} h-10 text-[14px]`} value={auth} onChange={(e) => setAuth(e.target.value as AuthType)}>
                        <option value="api_key">API 키 (헤더)</option><option value="bearer">Bearer 토큰</option><option value="basic">아이디 + 비밀번호</option><option value="none">인증 없음</option>
                      </select>
                    </label>
                    {auth === 'api_key' && <label className="grid gap-1 text-[12px] font-semibold text-sub">키를 넣을 헤더
                      <input className={`${input} h-10 font-mono text-[13px]`} spellCheck={false} value={header} onChange={(e) => setHeader(e.target.value)} />
                    </label>}
                  </div>}
                  {tried && badEndpoint && <p role="alert" className="text-[12px] text-err">https:// 로 시작하는 주소를 넣어 주세요.</p>}
                </Step>
              )}
              {form && (
                <Step n={++n} title={crawl ? '가져올 페이지와 표' : `${stripEmoji(form.source || i.source_name)} 요청 규격`} done={false}>
                  <FormFields form={form} vals={vals} setVals={setVals} id={id} tried={tried} />
                  {/\{(today|yesterday|hour_ago)[a-z_\-0-9]*\}/.test(buildPath(form, vals)) && <p className="text-[12px] text-sub">{'{yesterday}'} 같은 자리표시는 요청할 때 한국 시간 기준 날짜로 채워져요.</p>}
                </Step>
              )}
              {keyed && (
                <Step n={++n} title={pair ? `${i.user_label || '아이디'}와 ${keyName}` : keyName} done={!!connId && !key}>
                  {!draft && <div className="flex flex-wrap items-center gap-2">
                    <Ext href={i.signup_url} kind="weak"><Icon name="key" className="size-4" />키 발급받기</Ext>
                    {i.approval && <span className="text-[13px] text-sub">승인 {stripEmoji(i.approval)}</span>}
                  </div>}
                  <div className="grid gap-1">
                    {pair && pw(user, setUser, i.user_label || '아이디', 'user', false)}
                    {pw(key, setKey, keyName, 'key', true, i.key_placeholder)}
                  </div>
                </Step>
              )}
              <Step n={++n} title={form ? '연결하고 가져오기' : '연결하고 시험하기'} done={false}>
                <button className={`${btn('primary', 'sm')} ${TAP} justify-self-start`} disabled={busy}>
                  {busy ? '진행하는 중…' : test && !ok ? '다시 시험하기' : reuse ? '가져오기' : form ? (keyed ? '연결 시험 후 가져오기' : '연결하고 가져오기') : '연결하기'}
                </button>
                <p className="text-[12px] text-sub">키 시험이 통과하면 위 값으로 바로 데이터를 가져와 분석해요.</p>
              </Step>
            </ol>
            {keyed && <p className="mt-3 flex items-center gap-1.5 text-[12px] text-sub"><Icon name="lock" className="size-3.5" />키는 암호화해 보관하고 AI와 대화 기록에 남지 않아요.</p>}
          </form>
        )}
        {test && (
          <p role="status" className={`flex flex-wrap items-center gap-2 rounded-xl px-3 py-2.5 text-[14px] ${ok ? 'bg-ok-weak/60' : 'bg-grey-50'}`}><Chip tone={STATE[test.result][1]}>{STATE[test.result][0]}</Chip><span className="text-body">{RESULT_TEXT[test.result]}</span></p>
        )}
        {test && !ok && <p className="text-[13px] text-sub">키·승인 상태를 확인한 뒤 '다시 시험하기'를 눌러 주세요. 승인 대기 중이면 승인 후 다시 시험하면 돼요.</p>}
        {ok && !dataset && !form && <p className="text-[13px] text-sub">연결됐어요. 가져올 경로는 AI에게 물어보세요.</p>}
        <ErrorBox error={error} />
      </div>
    </section>
  )
}
