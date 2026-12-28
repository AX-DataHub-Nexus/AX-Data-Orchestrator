import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type AiModels, type ApiToken, type Billing as B, type Role, type TopupStart } from '../lib/api'
import { Dialog, dialogFooter } from '../lib/dialog'
import { Select } from '../lib/select'
import { Tabs } from '../lib/tabs'
import { btn, Card, Chip, Empty, ErrorBox, Field, input, PageTitle, Skeleton } from '../lib/ui'

const won = (n: number) => `${n.toLocaleString('ko-KR')}원`
const num = (n: number) => n.toLocaleString('ko-KR')
const day = (s: string) => new Date(s).toLocaleDateString('ko-KR', { year: 'numeric', month: 'long', day: 'numeric' })
const REASON: Record<string, string> = { topup: '충전', ai_message: 'AI 사용', grant: '지급', refund: '환불' }
const TABS = [['credits', '크레딧'], ['prices', 'AI 가격'], ['topups', '충전 내역'], ['ledger', '사용 내역'], ['tokens', 'API 토큰']] as const

// Workspace API tokens for scripts and servers (owners and admins). The token itself is shown once, right after making it.
const SCOPE_KO: Record<string, string> = { datasets: '데이터셋', pipelines: '가공', connections: '연결', briefs: '니즈', assistant: '에이전트' }

function ApiTokens({ tenant }: { tenant: string }) {
  const [list, setList] = useState<ApiToken[] | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [form, setForm] = useState<{ name: string; role: string; days: string; scope: string } | null>(null)
  const [made, setMade] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const [busy, setBusy] = useState(false)
  const load = useCallback(() => api<ApiToken[]>('/api-tokens', { tenant }).then(setList, setError), [tenant])
  useEffect(() => { void load() }, [load])
  const create = async () => {
    if (busy) return // two tokens from one double click: the second secret would never be shown
    setBusy(true); setError(null)
    try {
      const t = await api<ApiToken & { token: string }>('/api-tokens', { tenant, method: 'POST', body: JSON.stringify({ name: form!.name, role: form!.role, days: Number(form!.days), scopes: form!.scope ? form!.scope.split(',') : [] }) })
      setForm(null)
      setCopied(false)
      setMade(t.token)
      void load()
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  const revoke = async (id: string, name: string) => {
    if (!window.confirm(`'${name}' 토큰을 폐기할까요? 이 토큰을 쓰는 스크립트는 바로 멈춰요.`)) return
    try { await api(`/api-tokens/${id}`, { tenant, method: 'DELETE' }); void load() } catch (err) { setError(err) }
  }
  const live = list?.filter((t) => !t.revoked_at && new Date(t.expires_at) > new Date()) ?? []
  const newBtn = <button className={btn()} onClick={() => setForm({ name: '', role: 'viewer', days: '90', scope: '' })}>토큰 만들기</button>
  return (
    <>
      <ErrorBox error={error} />
      {list === null ? <Skeleton className="h-40" count={1} /> : live.length === 0
        ? <Empty icon="key" title="API 토큰이 없어요" body="스크립트나 다른 서버가 이 워크스페이스의 API를 부를 때 써요. 토큰은 편집자나 보기 전용 권한만 가질 수 있어요." action={newBtn} />
        : <Card title="API 토큰" action={newBtn}>
          <ul className="divide-y divide-grey-100">
            {live.map((t) => (
              <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 py-3 text-[15px]">
                <span className="min-w-0"><b>{t.name}</b><span className="ml-2 font-mono text-[13px] text-sub">{t.prefix}…</span>
                  <span className="block text-[13px] text-sub">{day(t.expires_at)}까지 · {t.last_used_at ? `마지막 사용 ${day(t.last_used_at)}` : '아직 안 씀'}</span></span>
                <span className="flex items-center gap-2">
                  <Chip tone="grey">{t.role === 'editor' ? '편집자' : '보기 전용'}</Chip>
                  {t.scopes && <Chip tone="blue">{t.scopes.map((x) => SCOPE_KO[x] ?? x).join('·')}만</Chip>}
                  <button className={btn('grey', 'sm')} onClick={() => void revoke(t.id, t.name)}>폐기</button>
                </span>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-[13px] text-sub">요청 헤더에 <code className="font-mono">Authorization: Bearer 토큰</code>을 넣어요. 만든 사람이 워크스페이스를 나가면 그 토큰도 멈춰요.</p>
        </Card>}
      <Dialog open={!!form} onClose={() => setForm(null)} title="API 토큰 만들기">
        {form && <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); void create() }}>
          <Field label="이름" hint="어디에 쓰는 토큰인지 알아보기 쉽게 적어요.">
            <input className={input} required maxLength={60} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="예: 매일 밤 적재 스크립트" />
          </Field>
          <Select label="권한" value={form.role} onChange={(v) => setForm({ ...form, role: v })}
            options={[{ value: 'viewer', label: '보기 전용', hint: '읽기만 해요' }, { value: 'editor', label: '편집자', hint: '연결·데이터셋을 만들고 바꿔요' }]} />
          <Select label="쓸 수 있는 곳" value={form.scope} onChange={(v) => setForm({ ...form, scope: v })}
            options={[{ value: '', label: '워크스페이스 API 전체' }, { value: 'datasets', label: '데이터셋만', hint: '목록·행·내보내기' },
              { value: 'datasets,pipelines', label: '데이터셋과 데이터 가공' }, { value: 'connections', label: '연결만' }]} />
          <Select label="유효 기간" value={form.days} onChange={(v) => setForm({ ...form, days: v })}
            options={[['30', '30일'], ['90', '90일'], ['365', '1년']].map(([value, label]) => ({ value, label }))} />
          <div className={dialogFooter}>
            <button type="button" className={btn('grey')} onClick={() => setForm(null)}>취소</button>
            <button className={btn()} disabled={busy || !form.name.trim()}>만들기</button>
          </div>
          <ErrorBox error={error} />
        </form>}
      </Dialog>
      <Dialog open={!!made} onClose={() => setMade(null)} title="토큰을 복사해 두세요">
        <p className="text-[15px] text-body">이 창을 닫으면 다시 볼 수 없어요. 비밀번호처럼 안전한 곳에 보관하세요.</p>
        <code className="mt-3 block break-all rounded-xl border border-grey-200 bg-grey-50 p-4 font-mono text-[14px]">{made}</code>
        <div className={dialogFooter}>
          <button className={btn('grey')} onClick={() => { void navigator.clipboard.writeText(made!); setCopied(true) }}>{copied ? '복사됨' : '복사'}</button>
          <button className={btn()} onClick={() => setMade(null)}>다 했어요</button>
        </div>
      </Dialog>
    </>
  )
}

// Toss Payments one-time payment (SDK v2). The page leaves for Toss and comes back with paymentKey.
type TossWindow = { TossPayments?: (key: string) => { payment: (o: { customerKey: string }) => {
  requestPayment: (o: { method: 'CARD'; amount: { currency: 'KRW'; value: number }; orderId: string; orderName: string; successUrl: string; failUrl: string }) => Promise<void> } } }
async function openToss(t: TopupStart) {
  const w = window as unknown as TossWindow
  if (!w.TossPayments) {
    await new Promise<void>((ok, fail) => {
      const s = document.createElement('script')
      s.src = 'https://js.tosspayments.com/v2/standard'
      s.onload = () => ok()
      s.onerror = () => fail(new Error('결제창을 불러오지 못했어요. 잠시 후 다시 시도해 주세요.'))
      document.head.append(s)
    })
  }
  await w.TossPayments!(t.client_key!).payment({ customerKey: t.customer_key }).requestPayment({
    method: 'CARD', amount: { currency: 'KRW', value: t.amount }, orderId: t.order_id, orderName: t.order_name, successUrl: t.success_url, failUrl: t.fail_url,
  })
}

export function Billing({ tenant, role }: { tenant: string; role: Role }) {
  const [b, setB] = useState<B | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [mock, setMock] = useState<TopupStart | null>(null)
  const [notice, setNotice] = useState('')
  const [defModel, setDefModel] = useState<string | null>(null)
  useEffect(() => { api<AiModels>('/assistant/models', { tenant }).then((m) => setDefModel(m.default), () => setDefModel(null)) }, [tenant])
  const [tab, setTab] = useState<(typeof TABS)[number][0]>(() => (new URLSearchParams(window.location.search).get('tab') === 'tokens' ? 'tokens' : 'credits'))
  const manager = role === 'owner' || role === 'admin'
  const handled = useRef(false)
  const load = useCallback(() => api<B>('/billing', { tenant }).then(setB, setError), [tenant])

  const confirm = useCallback(async (order_id: string, payment_key: string, amount: number) => {
    setBusy(true)
    setError(null)
    try {
      await api('/billing/topups/confirm', { tenant, method: 'POST', body: JSON.stringify({ order_id, payment_key, amount }) })
      setNotice('충전이 끝났어요. 바로 쓸 수 있어요.')
    } catch (err) { setError(err) } finally { setBusy(false); void load() }
  }, [tenant, load])

  useEffect(() => {
    void load()
    if (handled.current) return
    handled.current = true
    const q = new URLSearchParams(window.location.search)
    if (!q.get('topup')) return
    window.history.replaceState(null, '', '/app/billing') // paymentKey is single-use; keep it out of history
    const [order, key, amount] = [q.get('orderId'), q.get('paymentKey'), Number(q.get('amount'))]
    if (q.get('topup') === 'success' && order && key && amount > 0) void confirm(order, key, amount)
    else setNotice('결제를 마치지 않았어요. 다시 시도할 수 있어요.')
  }, [load, confirm])

  const topup = async (amount: number) => {
    setBusy(true)
    setError(null)
    try {
      const t = await api<TopupStart>('/billing/topups', { tenant, method: 'POST', body: JSON.stringify({ amount }) })
      if (t.mock) setMock(t)
      else await openToss(t)
    } catch (err) {
      // closing the Toss window is a choice, not an error
      if ((err as { code?: string }).code === 'USER_CANCEL') setNotice('결제를 취소했어요. 크레딧은 충전되지 않았어요.')
      else setError(err)
    } finally { setBusy(false) }
  }

  if (!b) return <><PageTitle title="설정" /><ErrorBox error={error} onRetry={() => { setError(null); void load() }} />{!error && <Skeleton className="h-80" count={1} />}</>
  const freeLeft = Math.max(0, b.free.quota - b.free.used)
  const unitPrice = b.prices.find((p) => p.model === defModel)?.credits ?? null  // after the month's tokens: the default model's price per use
  const pct = b.free.quota ? Math.min(100, Math.round((b.free.used / b.free.quota) * 100)) : 0
  return (
    <>
      <PageTitle title="설정" sub="AI를 쓸 때만 크레딧이 빠져요. 1 크레딧은 1원이고, 구독료는 없어요." />
      <ErrorBox error={error} />
      <Tabs label="설정" tabs={TABS.filter(([k]) => manager || k !== 'tokens')} value={tab} onChange={setTab}>
      {notice && <p role="status" className="rise rounded-xl border border-primary/15 bg-primary-weak px-4 py-3 text-[14px] text-primary-text">{notice}</p>}
      {b.checkout.provider === 'mock' && (
        <p className="rounded-xl border border-warn/20 bg-warn-weak px-4 py-3 text-[14px] text-warn">개발 환경이라 결제사 키가 없어요. 충전은 실제 돈이 오가지 않는 모의 결제로 처리돼요.</p>
      )}

      {tab === 'credits' && <>
      <div className="grid gap-4 md:grid-cols-2">
        <Card title="남은 크레딧">
          <p className="text-[32px] font-bold tracking-tight tabular-nums">{num(b.credits)}<span className="ml-1 text-[15px] font-medium text-sub">크레딧</span></p>
          <p className="mt-1 text-[13px] text-sub">워크스페이스 AI 키를 등록하면 그 키로 쓰는 AI는 크레딧이 빠지지 않아요.</p>
        </Card>
        <Card title="이번 달 Nexus 에이전트 토큰">
          <div className="grid gap-2">
            <p className="text-[15px] tabular-nums"><b className="text-[20px]">{num(freeLeft)}</b>개 남음 <span className="text-sub">/ {num(b.free.quota)}개</span></p>
            <div className="h-2 overflow-hidden rounded-full bg-grey-100" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="무료 사용량">
              <div className={`h-full rounded-full transition-[width] duration-500 ${pct >= 90 ? 'bg-warn' : 'bg-primary'}`} style={{ width: `${pct}%` }} />
            </div>
            <p className="text-[13px] text-sub">에이전트에 한 번 물을 때마다 토큰 1개가 쓰여요. 매달 1일에 다시 채워져요.</p>
          </div>
        </Card>
      </div>

      <Card title="충전하기">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {b.packs.map((p) => (
            <div key={p.amount} className="grid content-start gap-2 rounded-xl border border-grey-200 p-4 transition-colors hover:border-grey-300">
              <p className="text-[20px] font-bold tabular-nums">{num(p.credits)}<span className="ml-1 text-[13px] font-medium text-sub">크레딧</span></p>
              <p className="flex flex-wrap items-center gap-2 text-[14px] tabular-nums text-sub">{won(p.amount)}</p>
              {manager && <button className={btn()} disabled={busy || !b.checkout.provider} onClick={() => void topup(p.amount)}>{b.checkout.provider ? '충전' : '결제 준비 중'}</button>}
            </div>
          ))}
        </div>
        {!manager && <p className="mt-3 text-[13px] text-sub">충전은 워크스페이스 소유자와 관리자만 할 수 있어요.</p>}
      </Card>
      </>}

      {tab === 'prices' && <Card title="Nexus 에이전트 사용 요금">
        {/* priced by what people do, not by the model behind it: one ask or one AI step = one Nexus agent token */}
        <div className="overflow-x-auto">
          <table className="w-full min-w-[520px] text-left text-[14px]">
            <thead className="text-[12px] text-sub"><tr><th className="py-2 font-semibold">쓰는 곳</th><th className="font-semibold">1회 기준</th><th className="text-right font-semibold">이번 달 토큰 안에서</th><th className="text-right font-semibold">토큰을 다 쓴 뒤</th></tr></thead>
            <tbody className="divide-y divide-grey-100">
              {[['에이전트 대화', '질문 한 번(답과 출처 조사 포함)'], ['데이터 가공 AI 단계', 'AI 단계 실행 한 번'], ['내 AI 키로 쓸 때', '에이전트 대화·가공 모두']].map(([where, unit], i) => (
                <tr key={where}><td className="py-2.5 font-semibold">{where}</td><td className="text-sub">{unit}</td>
                  <td className="text-right tabular-nums">{i === 2 ? '차감 없음' : '토큰 1개'}</td>
                  <td className="text-right tabular-nums">{i === 2 ? '차감 없음' : unitPrice != null ? `${num(unitPrice)} 크레딧` : '-'}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-[13px] text-sub">이번 달 토큰은 {num(b.free.quota)}개이고 매달 1일에 다시 채워져요. 내 AI 키를 연결하면 그 AI로 대화하고 토큰과 크레딧이 빠지지 않아요(요금은 그 AI 회사에서 청구돼요).</p>
      </Card>}

      {tab === 'topups' && (b.topups.length === 0
        ? <Empty icon="layers" title="아직 충전 내역이 없어요" body="크레딧 탭에서 묶음을 골라 충전하면 여기에 결제와 영수증이 남아요." action={<button className={btn()} onClick={() => setTab('credits')}>충전하러 가기</button>} />
        : <Card title="충전 내역">
          <ul className="divide-y divide-grey-100">
            {b.topups.map((t) => (
              <li key={t.order_id} className="flex flex-wrap items-center justify-between gap-2 py-3 text-[15px]">
                <span className="min-w-0 tabular-nums">{day(t.created_at)}<span className="ml-2 text-[13px] text-sub">{t.state === 'DONE' ? `${num(t.credits)} 크레딧` : t.failure_code ?? ''}</span></span>
                <span className="flex items-center gap-2">
                  {t.mock && <Chip tone="warn">모의</Chip>}
                  <Chip tone={t.state === 'DONE' ? 'ok' : 'err'}>{t.state === 'DONE' ? '충전 완료' : '실패'}</Chip>
                  {t.receipt_url && <a className="text-[13px] font-medium text-primary-text underline-offset-2 hover:underline" href={t.receipt_url} target="_blank" rel="noreferrer noopener">영수증</a>}
                  <b className="min-w-[6.5rem] text-right tabular-nums">{won(t.amount)}</b>
                </span>
              </li>
            ))}
          </ul>
      </Card>)}

      {tab === 'ledger' && (b.ledger.length === 0
        ? <Empty icon="layers" title="아직 사용 내역이 없어요" body="AI에 물어보거나 데이터 가공에서 AI 단계를 실행하면 빠진 크레딧이 여기에 남아요." />
        : <Card title="최근 사용 내역">
          <ul className="divide-y divide-grey-100">
            {b.ledger.map((l, i) => (
              <li key={i} className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-[15px]">
                <span className="min-w-0 tabular-nums">{day(l.created_at)}<span className="ml-2 text-[13px] text-sub">{REASON[l.reason]}{l.ref && l.reason === 'ai_message' ? ` · ${l.ref}` : ''}</span></span>
                <b className={`text-right tabular-nums ${l.delta > 0 ? 'text-primary-text' : ''}`}>{l.delta > 0 ? '+' : ''}{num(l.delta)}</b>
              </li>
            ))}
          </ul>
      </Card>)}

      {tab === 'tokens' && manager && <ApiTokens tenant={tenant} />}
      </Tabs>

      <Dialog open={!!mock} onClose={() => setMock(null)} title="모의 충전">
        <p className="text-[15px] text-body">결제사 키가 없는 개발 환경이에요. {mock && <>{won(mock.amount)} 결제와 {num(mock.credits)} 크레딧 충전을 모의로 처리해요.</>} 실제 돈은 오가지 않고, 내역에도 '모의'로 표시돼요.</p>
        <div className={dialogFooter}>
          <button className={btn('grey')} onClick={() => setMock(null)}>닫기</button>
          <button className={btn()} disabled={busy} onClick={() => { const t = mock!; setMock(null); void confirm(t.order_id, 'mock', t.amount) }}>모의 충전하기</button>
        </div>
      </Dialog>
    </>
  )
}
