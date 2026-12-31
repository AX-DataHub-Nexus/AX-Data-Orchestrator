import { type ReactNode, useState } from 'react'
import { api, lastTrace } from '../lib/api'
import { Dialog } from '../lib/dialog'
import { NOTICE } from '../notice'
import { CONTACT_HREF, STATUS_HREF } from '../lib/operator'
import { btn, CopyButton, ErrorBox } from '../lib/ui'

// M6: help and contact. Shows the trace id of the last failed call so a report can point at it.
export function Help({ onTour, className, label = '도움말 · 문의' }: { onTour?: () => void; className: string; label?: ReactNode }) {
  const [open, setOpen] = useState(false)
  const [trace, setTrace] = useState('')
  const link = 'flex min-h-11 items-center rounded-xl px-4 text-[15px] font-semibold text-body hover:bg-grey-50'
  return (
    <>
      <button type="button" className={className} onClick={() => { setTrace(lastTrace()); setOpen(true) }}>{label}</button>
      <Dialog open={open} onClose={() => setOpen(false)} title="도움말 · 문의">
        <ul className="-mx-4 grid">
          {onTour && <li><button type="button" className={`${link} w-full text-left`} onClick={() => { setOpen(false); onTour() }}>Nexus 둘러보기</button></li>}
          <li><a className={link} href="/faq" target="_blank" rel="noreferrer">자주 묻는 질문</a></li>
          <li><a className={link} href="/docs" target="_blank" rel="noreferrer">연결 가이드</a></li>
          <li><a className={link} href={STATUS_HREF} target="_blank" rel="noreferrer">서비스 상태</a></li>
        </ul>
        <div className="mt-4 grid gap-2 rounded-2xl bg-grey-50 p-4">
          <p className="text-[14px] font-semibold text-ink">최근 오류 코드</p>
          {trace
            ? <p className="flex flex-wrap items-center gap-2"><span className="break-all font-mono text-[13px] text-body">{trace}</span><CopyButton text={trace} size="sm" /></p>
            : <p className="text-[14px] text-sub">이번 접속에서 난 오류가 없어요.</p>}
          <p className="text-[13px] text-sub">문의할 때 이 코드를 함께 보내 주시면 빨리 찾을 수 있어요.</p>
        </div>
        <a className={`${btn('primary', 'lg')} mt-5 w-full`} href={CONTACT_HREF}>운영자에게 문의</a>
      </Dialog>
    </>
  )
}

const NOTICE_KEY = 'udcp.notice'

export function NoticeBanner() {
  const [gone, setGone] = useState(() => !NOTICE || localStorage.getItem(NOTICE_KEY) === NOTICE.version)
  const n = NOTICE
  if (gone || !n) return null
  return (
    <div role="region" aria-label="공지" className="flex items-center gap-3 rounded-2xl border border-grey-200 bg-grey-50 py-1.5 pl-4 pr-1.5 text-[13px] text-body">
      <p className="min-w-0 flex-1">{n.text}{n.href && <> <a href={n.href} target="_blank" rel="noreferrer" className="font-semibold text-primary-text underline underline-offset-2">{n.link ?? '자세히'}</a></>}</p>
      <button type="button" className={btn('grey', 'sm')} onClick={() => { localStorage.setItem(NOTICE_KEY, n.version); setGone(true) }}>닫기</button>
    </div>
  )
}

/** Newer terms for someone who already signed up: a notice they can accept here. It never blocks the console. */
export function LegalNotice({ version, onDone }: { version: string; onDone: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const accept = async () => {
    setBusy(true); setError(null)
    try { await api('/me/consents', { method: 'POST', body: JSON.stringify({ version, terms: true, privacy: true, age14: true }) }); onDone() }
    catch (e) { setError(e) } finally { setBusy(false) }
  }
  const link = 'font-semibold text-primary-text underline underline-offset-2'
  return (
    <div role="region" aria-label="약관 변경 안내" className="grid gap-3 rounded-2xl border border-grey-200 bg-grey-50 px-4 py-3 text-[14px] text-body">
      <div className="flex flex-wrap items-center gap-3">
        <p className="min-w-[220px] flex-1">약관이 바뀌었어요({version} 시행). <a href="/terms" target="_blank" rel="noreferrer" className={link}>이용약관</a>과 <a href="/privacy" target="_blank" rel="noreferrer" className={link}>개인정보 처리방침</a>을 확인해 주세요.</p>
        <button type="button" className={btn('grey', 'sm')} disabled={busy} onClick={() => void accept()}>{busy ? '저장하는 중…' : '동의하고 닫기'}</button>
      </div>
      <ErrorBox error={error} />
    </div>
  )
}
