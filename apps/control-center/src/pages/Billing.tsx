import { AI_BRAND, day } from '../lib/labels'
import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type AiModels, type Billing as B, type Role, type TopupStart } from '../lib/api'
import { Dialog, dialogFooter } from '../lib/dialog'
import { Tabs } from '../lib/tabs'
import { btn, Card, Chip, Empty, ErrorBox, PageTitle, Skeleton } from '../lib/ui'

const won = (n: number) => `${n.toLocaleString('ko-KR')}원`

const num = (n: number) => n.toLocaleString('ko-KR')

const REASON: Record<string, string> = { topup: '충전', ai_message: 'AI 사용', grant: '지급', refund: '환불' }
const reason = (l: { reason: string; delta: number }) => l.reason === 'grant' && l.delta < 0 ? '조정' : REASON[l.reason] ?? l.reason // an operator's negative grant is an adjustment

const TABS = [['credits', '사용량'], ['prices', 'AI 가격'], ['topups', '충전 내역'], ['ledger', '사용 내역']] as const
const TITLE = '사용량 · 결제'
// a usage row's ref is a model id (provider:model): shown as the provider's name, never the internal id
const refLabel = (ref: string) => AI_BRAND[ref.split(':')[0]] ?? 'AI'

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
  const [tab, setTab] = useState<(typeof TABS)[number][0]>('credits')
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
    window.history.replaceState(null, '', window.location.pathname) // paymentKey is single-use; keep it out of history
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

  if (!b) return <><PageTitle title={TITLE} /><ErrorBox error={error} onRetry={() => { setError(null); void load() }} />{!error && <Skeleton className="h-80" count={1} />}</>
  const freeLeft = Math.max(0, b.free.quota - b.free.used)
  const unitPrice = b.prices.find((p) => p.model === defModel)?.credits ?? null  // after the month's AI uses: the default model's price per use
  const paid = b.billing_enabled === true
  const pct = b.free.quota ? Math.min(100, Math.round((b.free.used / b.free.quota) * 100)) : 0
  return (
    <>
      <PageTitle title={TITLE} sub={paid ? 'AI를 쓸 때만 크레딧이 빠져요. 1 크레딧은 1원이고, 구독료는 없어요.' : '베타 기간 동안 무료예요. AI는 매달 정해진 사용 횟수 안에서 써요.'} />
      <ErrorBox error={error} />
      <Tabs label={TITLE} tabs={TABS.filter(([k]) => paid || k !== 'topups')} value={tab} onChange={setTab}>
      <div role="status">{notice && <p className="rise rounded-xl border border-primary/15 bg-primary-weak px-4 py-3 text-[14px] text-primary-text">{notice}</p>}</div>
      {paid && b.checkout.provider === 'mock' && (
        <p className="rounded-xl border border-warn/20 bg-warn-weak px-4 py-3 text-[14px] text-warn">개발 환경이라 결제사 키가 없어요. 충전은 실제 돈이 오가지 않는 모의 결제로 처리돼요.</p>
      )}

      {tab === 'credits' && <>
      <div className={`grid gap-4 ${paid ? 'md:grid-cols-2' : ''}`}>
        <Card title="이번 달 AI 사용 횟수">
          <div className="grid gap-2">
            <p className="text-[15px] tabular-nums"><b className="text-[24px] tracking-tight">{num(b.free.used)}</b>회 사용 <span className="text-sub">/ {num(b.free.quota)}회 · {num(freeLeft)}회 남음</span></p>
            <div className="h-2 overflow-hidden rounded-full bg-grey-100" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="이번 달 AI 사용 횟수">
              <div className={`h-full rounded-full transition-[width] duration-500 ${pct >= 90 ? 'bg-warn' : 'bg-primary'}`} style={{ width: `${pct}%` }} />
            </div>
            <p className="text-[13px] text-sub">에이전트에 한 번 묻거나 가공의 AI 단계를 한 번 실행하면 1회가 쓰여요. 매달 1일에 다시 채워지고, 내 AI 키로 쓰면 빠지지 않아요.</p>
          </div>
        </Card>
        {paid && <Card title="남은 크레딧">
          <p className="text-[32px] font-bold tracking-tight tabular-nums">{num(b.credits)}<span className="ml-1 text-[15px] font-medium text-sub">크레딧</span></p>
          <p className="mt-1 text-[13px] text-sub">워크스페이스 AI 키를 등록하면 그 키로 쓰는 AI는 크레딧이 빠지지 않아요.</p>
        </Card>}
      </div>

      {paid && <Card title="충전하기">
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {b.packs.map((p) => (
            <div key={p.amount} className="grid content-start gap-2 rounded-xl border border-grey-200 p-3 sm:p-4 transition-colors hover:border-grey-300">
              <p className="text-[20px] font-bold tabular-nums">{num(p.credits)}<span className="ml-1 text-[13px] font-medium text-sub">크레딧</span></p>
              <p className="flex flex-wrap items-center gap-2 text-[14px] tabular-nums text-sub">{won(p.amount)}</p>
              {manager && <button className={btn()} disabled={busy || !b.checkout.provider} onClick={() => void topup(p.amount)}>{b.checkout.provider ? '충전' : '결제 준비 중'}</button>}
            </div>
          ))}
        </div>
        {!manager && <p className="mt-3 text-[13px] text-sub">충전은 워크스페이스 소유자와 관리자만 할 수 있어요.</p>}
      </Card>}
      </>}

      {tab === 'prices' && <Card title="AI 사용 요금">
        {/* priced by what people do, not by the model behind it: one ask or one AI step = one AI use */}
        <div className="overflow-x-auto">
          <table className="w-full min-w-[520px] text-left text-[14px]">
            <caption className="sr-only">AI 사용 요금</caption>
            <thead className="text-[12px] text-sub"><tr><th scope="col" className="py-2 font-semibold">쓰는 곳</th><th scope="col" className="font-semibold">1회 기준</th><th scope="col" className="text-right font-semibold">이번 달 횟수 안에서</th><th scope="col" className="text-right font-semibold">횟수를 다 쓴 뒤</th></tr></thead>
            <tbody className="divide-y divide-grey-100">
              {[['에이전트 대화', '질문 한 번(답과 출처 조사 포함)'], ['데이터 가공 AI 단계', 'AI 단계 실행 한 번'], ['내 AI 키로 쓸 때', '에이전트 대화·가공 모두']].map(([where, unit], i) => (
                <tr key={where}><th scope="row" className="py-2.5 font-semibold">{where}</th><td className="text-sub">{unit}</td>
                  <td className="text-right tabular-nums">{i === 2 ? '차감 없음' : '1회'}</td>
                  <td className="text-right tabular-nums">{i === 2 ? '차감 없음' : !paid ? '베타 기간엔 다음 달까지 대기' : unitPrice != null ? `${num(unitPrice)} 크레딧` : '-'}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-[13px] text-sub">AI 사용 횟수는 매달 {num(b.free.quota)}회이고 매달 1일에 다시 채워져요. 내 AI 키를 연결하면 그 AI로 쓰고 횟수와 크레딧이 빠지지 않아요(요금은 그 AI 회사에서 청구돼요).</p>
      </Card>}

      {tab === 'topups' && (b.topups.length === 0
        ? <Empty icon="layers" title="아직 충전 내역이 없어요" body={paid ? '크레딧 탭에서 묶음을 골라 충전하면 여기에 결제와 영수증이 남아요.' : '무료 베타 기간에는 유료 충전을 받지 않아요.'} action={paid ? <button className={btn()} onClick={() => setTab('credits')}>충전하러 가기</button> : undefined} />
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
        ? <Empty icon="layers" title="아직 사용 내역이 없어요" body="크레딧이 빠지거나 지급되면 여기에 남아요. 베타 기간의 AI 사용 횟수는 '사용량' 탭에서 봐요." />
        : <Card title="최근 사용 내역">
          <ul className="divide-y divide-grey-100">
            {b.ledger.map((l, i) => (
              <li key={i} className="grid grid-cols-[1fr_7rem] items-center gap-2 py-2.5 text-[15px]">
                <span className="min-w-0 tabular-nums">{day(l.created_at)}<span className="ml-2 text-[13px] text-sub">{reason(l)}{l.ref && l.reason === 'ai_message' ? ` · ${refLabel(l.ref)}` : ''}</span></span>
                <b className={`text-right tabular-nums ${l.delta > 0 ? 'text-primary-text' : ''}`}>{l.delta > 0 ? '+' : ''}{num(l.delta)}</b>
              </li>
            ))}
          </ul>
      </Card>)}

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
