import { useRef, useState } from 'react'
import { api, ApiError, type AuthType, type TestResult } from '../../lib/api'
import { connectionFor, importData } from '../../lib/connect'
import { Icon } from '../../lib/icons'
import { APPROVALS, codeText, RESULT_TEXT, STATE } from '../../lib/labels'
import { stripEmoji } from '../../lib/rich'
import { btn, Chip, ErrorBox, input } from '../../lib/ui'
import { TAP, Ext } from './Ext'
import { FormFields, GuideSteps } from './ConnectForm'
import { buildPath, datasetName, fieldError, formErrors, pathForm, useLiveValues, type Form } from './form'
import { UploadCard } from './UploadCard'
import { RunStatus } from './RunStatus'

// What to do next, per test result: the person cannot act on a status name. key is empty for a source without one.
const NEXT: Partial<Record<TestResult['result'], (key: string, approval: boolean) => string>> = {
  AUTH_FAILED: (key, approval) => `${key}가 맞지 않는다고 해요. 발급 페이지에서 값을 다시 복사해 빈칸 없이 붙여 넣어 주세요.${approval ? ' 방금 발급받았다면 쓸 수 있을 때까지 시간이 걸릴 수 있어요.' : ''}`,
  PERMISSION_DENIED: (key) => `이 키로는 아직 이 데이터를 열 수 없다고 해요. 발급 페이지에서 이용 신청을 했는지, 승인이 났는지 확인해 주세요. 승인된 뒤에는 키 칸을 비워 둔 채 다시 시험하면 돼요. 이미 승인됐다면 ${key}를 다시 복사해 넣어 주세요.`,
  RATE_LIMITED: (key) => !key ? '지금은 이 출처가 요청을 더 받지 않는다고 해요. 몇 분 뒤 다시 시도해 주세요.' : '이 키로 쓸 수 있는 횟수를 다 썼다고 해요. 키는 다시 넣지 않아도 돼요. 잠시 뒤, 하루 한도라면 내일 다시 시험해 주세요.',
  TIMEOUT: (key) => `제공 기관이 응답하지 않아요. ${key && '키 문제는 아니에요. '}몇 분 뒤 다시 시도해 주세요.`,
  CONNECTION_FAILED: () => '제공 기관이 요청을 받지 않았어요. 잠시 뒤 다시 시험하고, 계속 안 되면 공식 안내에서 서비스 상태를 확인해 주세요.',
}

type Sample = { title: string; path: string; records_path: string; page_param: string } // older saved cards only

export type Draft = { preset: string; name: string; auth_type: AuthType; config: { endpoint?: string; test_path?: string; header_name?: string } }

// What the inline form needs (server: assistant._connect / research draft). Older saved cards lack the newer fields.
export type ConnectInput = {
  preset: string; name: string; why?: string; source_name: string; needs_key: boolean; auth_type?: AuthType; signup_url: string | null
  approval: string | null; key_label: string | null; user_label?: string | null; key_placeholder?: string | null; note: string | null
  draft?: Draft | null; form?: Form | null; sample?: Sample | null
  steps?: string[]; docs_url?: string | null; cost?: string | null // how to get the key, as the source states it
  connection_id?: string | null // the workspace already has this source connected (key in the vault): reuse it, ask for no key
}

// From a source to its data with as little to fill in as it allows: no key and nothing missing is one button; a key is
// the source's own named value and how to get it. Address, header and request are the server's (they are shown under
// 자세히, not asked). On submit: connect, test with the import's own request, then import.
// The key goes from these inputs to the vault, never into the chat. bare: inside a source's row, without a header.
// pid: the import is approved under it, once. done: what it made when the chat is opened again (null: deleted since).
export function ConnectionCard({ i, id, tenant, edit, onAsk, bare, quiet, pid, done }: { i: ConnectInput; id: string; tenant: string; edit: boolean; onAsk: (t: string) => void; bare?: boolean; quiet?: boolean; pid?: string; done?: string | null }) {
  const draft = i.draft ?? null
  const crawl = draft?.preset === 'web_page'
  const auth: AuthType = draft?.auth_type ?? i.auth_type ?? (i.needs_key ? 'api_key' : 'none')
  const [user, setUser] = useState('')
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState<string | null>(null) // what is happening now
  const [tried, setTried] = useState(false)
  const [test, setTest] = useState<TestResult | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [connId, setConnId] = useState<string | null>(null) // created once: a retry replaces the key, never adds a second connection
  const [dataset, setDataset] = useState<string | null>(done ?? null)  // made once: a double click never makes two
  const pressed = useRef(false)
  // the source's form: derived by the server, else an older card's tested sample or the draft's test path
  const form: Form | null = i.form ?? (i.sample ? pathForm(i.sample.path, i.sample.records_path, i.sample.page_param ?? '') : draft ? pathForm(draft.config.test_path ?? '/') : null)
  const [vals, setVals] = useLiveValues(form)
  const [named, setNamed] = useState<string | null>(null)  // the person's own name; until then it follows the region and month
  const name = named ?? datasetName(form?.source && form.source !== i.name ? `${i.name} · ${form.source}` : i.name, form, vals)
  const [taken, setTaken] = useState<string | null>(null)  // the name the workspace already has
  const reuse = !connId && i.connection_id ? i.connection_id : null
  const pair = auth === 'basic'
  const keyed = auth !== 'none' && !reuse
  const filled = !keyed || !!(key.trim() && (!pair || user.trim()))
  const ok = test?.result === 'CONNECTED'
  const secret = () => auth === 'none' ? undefined : pair ? { username: user.trim(), password: key.trim() } : { value: key.trim() }
  // an older card's draft address was a guess: a key goes only to an address the server read in the source's own document
  const unproven = keyed && !!draft && !i.docs_url
  // asked in sight: what the source needs and nobody could fill in. The rest is ready and stays under 자세히.
  const ask = form?.fields.filter((f) => f.required && !f.value) ?? []
  const rest = form?.fields.filter((f) => !ask.includes(f)) ?? []
  const run = async () => {
    setTried(true)
    if (busy || dataset || (form && (formErrors(form, vals) || !name.trim())) || (!connId && !filled)) return
    setBusy('연결하는 중…'); setError(null)
    try {
      let cid = reuse ?? connId
      let passed = !!reuse || ok
      if (!cid) {
        const body = crawl
          ? { preset: 'web_page', name: i.name, config: draft.config }
          : draft
          ? { preset: 'custom_rest', name: i.name, auth_type: auth, secret: secret(),
              config: { ...draft.config, ...(form ? { test_path: buildPath(form, vals) } : {}) } }
          : { preset: i.preset, name: i.name, secret: secret() }
        const c = await connectionFor(tenant, body, !keyed)
        cid = c.id
        setConnId(cid)
        passed = c.state === 'CONNECTED'
      } else if (keyed && key.trim()) { // a new key for the same connection; empty: test again (an approval that was pending)
        await api(`/connections/${cid}/secret`, { tenant, method: 'PUT', body: JSON.stringify({ secret: secret() }) })
        passed = false
      }
      setKey(''); setUser('')
      if (!passed) {
        setBusy('확인하는 중…')
        const t = await api<TestResult>(`/connections/${cid}/test${form ? `?path=${encodeURIComponent(buildPath(form, vals))}` : ''}`, { tenant, method: 'POST' })
        setTest(t)
        if (t.result !== 'CONNECTED') return
      }
      if (!form) return
      setBusy('가져오는 중…')
      const made = await importData(tenant, {
        connection_id: cid, name: name.trim(),
        path: buildPath(form, vals), records_path: (vals.records_path ?? '').trim(), page_param: form.page_param, next_path: '',
        max_pages: form.page_param ? 5 : 1, ...(pid && done !== null ? { proposal_id: pid } : {}) }, nameInSight || named !== null).catch((err) => {
        if (err instanceof ApiError && err.problem.error_code === 'CONFLICT.ALREADY_EXISTS') { setTaken(name.trim()); return null }
        throw err
      })
      if (!made) return
      pressed.current = true
      setDataset(made)
    } catch (err) { setError(err) } finally { setBusy(null) }
  }
  const keyName = i.key_label || (auth === 'bearer' ? '토큰' : 'API 키')
  if (form?.access === 'guide') return (
    <section aria-label={`${i.source_name} 안내`} className="overflow-hidden rounded-2xl border border-grey-200 bg-white">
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
  const nameError = !name.trim() ? (tried ? '데이터 이름을 적어 주세요.' : null) : name.trim() === taken ? '같은 이름의 데이터가 이미 있어요. 다른 이름으로 바꿔 주세요.' : null
  // nothing to choose is one button, whatever the source could vary by: the name then waits under 자세히
  const nameInSight = (!!form?.name_by?.length && ask.length > 0) || !!taken
  const nameField = form && (
    <div className="grid gap-1">
      <label htmlFor={`name-${id}`} className="text-[12px] font-semibold text-sub">데이터 이름</label>
      <input id={`name-${id}`} className={`${input} h-11 text-[14px] ${nameError ? 'border-err' : ''}`} maxLength={100} autoComplete="off" value={name}
        aria-invalid={!!nameError} aria-describedby={`name-${id}-h`} onChange={(e) => setNamed(e.target.value)} />
      <p id={`name-${id}-h`} className={`text-[12px] ${nameError ? 'text-err' : 'text-sub'}`} role={nameError ? 'alert' : undefined}>{nameError ?? '워크스페이스에 이 이름으로 저장돼요.'}</p>
    </div>
  )
  const label = busy ?? (test && !ok ? (keyed ? '다시 시험하기' : '다시 시도') : reuse ? '기존 연결로 가져오기' : !form ? '연결하기' : keyed ? '연결하고 가져오기' : '바로 가져오기')
  const next = test && !ok ? (codeText(test.error_code) ?? (!keyed && /^(AUTH|PERM)/.test(test.result) ? '이 출처가 지금은 키 없이 열리지 않아요. 원문 페이지에서 이용 조건을 확인하거나 다른 출처를 골라 주세요.' : null) ?? NEXT[test.result]?.(keyed ? keyName : '', !!i.approval) ?? RESULT_TEXT[test.result]) : null
  const body = dataset ? (
    // the pressed button is gone: focus goes to what took its place, unless the person is already typing somewhere
    <div tabIndex={-1} className="outline-none" ref={(el) => { if (el && pressed.current) { pressed.current = false; if (document.activeElement === document.body) el.focus({ preventScroll: true }) } }}>
      <RunStatus tenant={tenant} id={dataset} onAsk={onAsk} />
    </div>
  )
    : !edit ? <p className="text-[13px] text-sub">편집자 이상만 연결할 수 있어요.</p>
    : unproven ? <p className="text-[13px] text-sub">이 카드는 예전 방식이라 키를 받을 주소를 확인하지 못했어요. 필요한 데이터를 다시 말해 주시면 새로 찾아 드려요.</p>
    : (
      <form noValidate className="grid gap-3" onSubmit={(e) => { e.preventDefault(); void run() }}>
        {keyed && (
          <div className="grid gap-2.5">
            {!connId && !!i.steps?.length && (
              <ol className="grid gap-1.5 text-[14px] leading-relaxed text-body">
                {i.steps.map((s, n) => <li key={s} className="grid grid-cols-[20px_1fr] gap-2"><span aria-hidden="true" className="font-semibold tabular-nums text-primary-text">{n + 1}</span><span className="min-w-0">{stripEmoji(s)}</span></li>)}
              </ol>
            )}
            <div className="flex flex-wrap items-center gap-2">
              <Ext href={i.signup_url} kind="weak"><Icon name="key" className="size-4" />키 발급받기</Ext>
              {!i.signup_url && <Ext href={i.docs_url ?? null}>공식 문서</Ext>}
              {(i.approval || i.cost) && <span className="text-[13px] text-sub">{[i.approval && `승인: ${stripEmoji(i.approval)}`, i.cost && `비용: ${stripEmoji(i.cost)}`].filter(Boolean).join(' · ')}</span>}
            </div>
          </div>
        )}
        {form && ask.length > 0 && <FormFields form={{ ...form, fields: ask }} vals={vals} setVals={setVals} id={id} tried={tried} />}
        {nameInSight && nameField}
        {keyed && (
          <div className="grid gap-1">
            {pair && pw(user, setUser, i.user_label || '아이디', 'user', false)}
            {pw(key, setKey, keyName, 'key', true, i.key_placeholder)}
            <p className="flex items-center gap-1.5 text-[12px] text-sub"><Icon name="lock" className="size-3.5 shrink-0" />암호화해 보관하고 AI와 대화 기록에 남지 않아요.</p>
          </div>
        )}
        {reuse && i.preset === 'data_go_kr' && <p className="flex flex-wrap items-center gap-2 text-[13px] text-sub">공공데이터포털은 데이터마다 활용신청이 필요해요. 아직이면 먼저 신청해 주세요.<Ext href={i.signup_url}>활용신청</Ext></p>}
        <button className={`${btn(quiet ? 'weak' : 'primary', 'sm')} ${TAP} justify-self-start`} disabled={!!busy} aria-busy={!!busy}><Icon name={form ? 'table' : 'plug'} className="size-4" />{label}</button>
        {(rest.length > 0 || draft) && (
          <details className="group text-[13px] text-sub" open={(tried && !!form && (!name.trim() || rest.some((f) => fieldError(f, vals[f.name])))) || undefined}>
            <summary className={`inline-flex min-h-8 cursor-pointer items-center gap-1 font-semibold ${TAP}`}>자세히<Icon name="chevron" className="size-3.5 transition-transform group-open:rotate-90" /></summary>
            <div className="grid gap-3 pt-2">
              {draft?.config.endpoint && <p className="break-all">주소 <span className="font-mono text-[12.5px] text-body">{draft.config.endpoint}</span>{auth === 'api_key' && draft.config.header_name && <> · 키를 넣는 헤더 <span className="font-mono text-[12.5px] text-body">{draft.config.header_name}</span></>}</p>}
              {!nameInSight && nameField}
              {form && <FormFields form={{ ...form, fields: rest }} vals={vals} setVals={setVals} id={id} tried={tried} />}
              {form && /\{(today|yesterday|hour_ago|this_month|last_month)[a-z_\-0-9]*\}/.test(buildPath(form, vals)) && <p className="text-[12px]">{'{yesterday}'} 같은 자리표시는 요청할 때 한국 시간 기준 날짜로 채워져요.</p>}
              {(form?.note || i.note) && <p className="text-[12px]">{stripEmoji(form?.note || i.note || '')}</p>}
            </div>
          </details>
        )}
      </form>
    )
  const result = <>
    {next && <p role="alert" className="flex flex-wrap items-center gap-2 rounded-xl bg-grey-50 px-3 py-2.5 text-[14px] text-body"><Chip tone={STATE[test!.result][1]}>{STATE[test!.result][0]}</Chip><span className="min-w-0 basis-full">{next}</span>{(test!.error_code === 'AUTH.KEY_OR_APPROVAL' || test!.error_code === 'PERM.NOT_APPROVED') && <><Ext href={APPROVALS[i.preset] ?? null}>승인 상태 보기</Ext><Ext href={i.signup_url}>활용신청 페이지</Ext></>}</p>}
    {(ok || reuse) && !dataset && !form && <button type="button" className={`${btn('primary', 'sm')} ${TAP} justify-self-start`} onClick={() => onAsk(`${i.source_name}은(는) 연결돼 있어요. 아까 말한 데이터를 여기서 찾아 가져오게 해 줘.`)}><Icon name="spark" className="size-4" />이어서 데이터 찾기</button>}
    <ErrorBox error={error} />
  </>
  // connected, or already so, and nothing to import from here: only the follow-up question is left
  const settled = !form && (ok || reuse)
  if (bare) return <div className="grid gap-3">{!settled && body}{result}</div>
  return (
    <section aria-label={`${i.source_name} 연결`} className="overflow-hidden rounded-2xl border border-grey-200 bg-white">
      <header className="grid gap-1 border-b border-grey-100 px-4 py-3.5">
        <p className="flex flex-wrap items-center gap-2 text-[15px] font-semibold text-ink"><Chip tone={reuse || !keyed ? 'ok' : 'blue'}>{reuse ? '이미 연결됨' : keyed ? '키 필요' : '키 없이 사용'}</Chip>{stripEmoji(i.source_name)}</p>
        {i.why && <p className="text-[14px] leading-relaxed text-sub">{stripEmoji(i.why)}</p>}
      </header>
      <div className="grid gap-3 px-4 py-4">{!settled && body}{result}</div>
    </section>
  )
}
