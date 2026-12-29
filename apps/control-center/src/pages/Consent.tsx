import { useState } from 'react'
import { api, ApiError } from '../lib/api'
import { logout } from '../lib/auth'
import { btn, Card, ErrorBox, PageTitle } from '../lib/ui'

type Doc = 'terms' | 'privacy' | 'age14'
const DOCS: { key: Doc; label: string; href?: string }[] = [
  { key: 'terms', label: '이용약관에 동의해요', href: '/terms' },
  { key: 'privacy', label: '개인정보 수집·이용에 동의해요', href: '/privacy' },
  { key: 'age14', label: '만 14세 이상이에요' },
]

// M1: every signed-in person accepts the current terms (GET /me consent_required) before the console opens.
export function Consent({ version, onDone }: { version: string; onDone: () => void }) {
  const [on, setOn] = useState<Record<Doc, boolean>>({ terms: false, privacy: false, age14: false })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const all = DOCS.every((d) => on[d.key])

  const submit = async () => {
    setBusy(true)
    setError(null)
    try {
      await api('/me/consents', { method: 'POST', body: JSON.stringify({ version, terms: true, privacy: true, age14: true }) })
      onDone()
    } catch (e) {
      // a newer text went live while this screen was open: reload /me to show its version
      if (e instanceof ApiError && e.problem.error_code === 'VAL.INVALID_INPUT') onDone()
      else setError(e)
    } finally { setBusy(false) }
  }

  return (
    <>
      <PageTitle title="약관을 확인해 주세요" sub={`Nexus를 쓰려면 ${version} 시행 약관과 개인정보처리방침에 동의해야 해요.`} />
      <Card>
        <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); if (all) void submit() }}>
          <label className="flex min-h-11 items-center gap-3 rounded-xl bg-grey-50 px-4 text-[16px] font-bold text-ink">
            <input type="checkbox" className="size-5 accent-primary" checked={all}
              onChange={(e) => setOn({ terms: e.target.checked, privacy: e.target.checked, age14: e.target.checked })} />
            모두 동의해요
          </label>
          <ul className="grid gap-1 px-1">
            {DOCS.map((d) => (
              <li key={d.key} className="flex min-h-11 flex-wrap items-center gap-x-3 gap-y-1">
                <label className="flex flex-1 items-center gap-3 text-[15px] text-body">
                  <input type="checkbox" className="size-5 accent-primary" checked={on[d.key]}
                    onChange={(e) => setOn((o) => ({ ...o, [d.key]: e.target.checked }))} />
                  <span>(필수) {d.label}</span>
                </label>
                {d.href && <a href={d.href} target="_blank" rel="noreferrer" className="text-[14px] font-semibold text-primary-text underline underline-offset-2">전문 보기</a>}
              </li>
            ))}
          </ul>
          <ErrorBox error={error} />
          <div className="flex flex-wrap gap-2 pt-1">
            <button type="submit" className={btn('primary', 'lg')} disabled={!all || busy}>{busy ? '저장하는 중…' : '동의하고 시작하기'}</button>
            <button type="button" className={btn('grey', 'lg')} onClick={() => void logout()}>로그아웃</button>
          </div>
          {!all && <p className="text-[14px] text-sub">세 항목에 모두 동의해야 시작할 수 있어요.</p>}
        </form>
      </Card>
    </>
  )
}
