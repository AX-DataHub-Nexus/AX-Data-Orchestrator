import { useState } from 'react'
import { api, ApiError } from '../lib/api'
import { logout } from '../lib/auth'
import { BrandMark } from '../lib/brandmark'
import { Icon } from '../lib/icons'
import { btn, ErrorBox } from '../lib/ui'

type Doc = 'terms' | 'privacy' | 'age14'
// Summaries mirror pages/site/Legal.tsx; the full text there is the source of truth.
const DOCS: { key: Doc; label: string; href?: string; points: string[] }[] = [
  { key: 'terms', label: '이용약관', href: '/terms', points: ['접근 권한이 있는 데이터만 연결해 주세요(읽기 전용 계정 권장)', '약관이 바뀌면 시행 7일 전(불리한 변경은 30일 전)에 알려 드려요'] },
  { key: 'privacy', label: '개인정보 수집·이용', href: '/privacy',
    points: ['Google 계정의 이메일·이름·식별자로 본인을 확인해요', '접속 기록은 3개월 이상, 활동 기록은 2년 보관해요', '탈퇴하면 계정 정보를 지워요'] },
  { key: 'age14', label: '만 14세 이상이에요', points: [] },
]

// Setup flow shown on Consent and CreateWorkspace: 로그인 -> 약관 동의 -> 도메인 설정 -> 서비스.
const STEPS = ['약관 동의', '도메인 설정', '시작']
export function SetupSteps({ at }: { at: 0 | 1 }) {
  return (
    <ol aria-label={`시작 준비 ${STEPS.length}단계 중 ${at + 1}단계`} className="mx-auto flex w-full max-w-[360px] items-center">
      {STEPS.map((label, i) => (
        <li key={label} aria-current={i === at ? 'step' : undefined} className="flex flex-1 items-center last:flex-none">
          <span className="grid justify-items-center gap-1.5">
            <span className={`grid size-7 place-items-center rounded-full text-[13px] font-bold ${i < at ? 'bg-primary text-white' : i === at ? 'bg-primary text-white ring-4 ring-primary-weak' : 'bg-grey-100 text-sub'}`}>
              {i < at ? <Icon name="check" className="size-3.5" /> : i + 1}
            </span>
            <span className={`whitespace-nowrap text-[12px] font-semibold ${i === at ? 'text-ink' : 'text-sub'}`}>{label}</span>
          </span>
          {i < STEPS.length - 1 && <span aria-hidden className={`mx-2 mb-5 h-0.5 flex-1 rounded-full ${i < at ? 'bg-primary' : 'bg-grey-200'}`} />}
        </li>
      ))}
    </ol>
  )
}

const box = 'grid size-6 shrink-0 place-items-center rounded-full border-2 transition-colors'
function Check({ on }: { on: boolean }) {
  return (
    <span aria-hidden className={`${box} ${on ? 'border-primary bg-primary text-white' : 'border-grey-300 bg-white text-transparent'}`}>
      <Icon name="check" className="size-3.5" />
    </span>
  )
}

// M1: every signed-in person accepts the current terms (GET /me consent_required) before the console opens.
export function Consent({ version, onDone }: { version: string; onDone: () => void }) {
  const [on, setOn] = useState<Record<Doc, boolean>>({ terms: false, privacy: false, age14: false })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const all = DOCS.every((d) => on[d.key])
  const left = DOCS.filter((d) => !on[d.key]).length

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
    <section aria-labelledby="consent-title" className="mx-auto grid w-full max-w-[520px] gap-6 py-2 md:py-6">
      <SetupSteps at={0} />
      <header className="grid justify-items-center gap-4 text-center">
        <BrandMark name="Nexus" className="size-12 rounded-2xl" />
        <div className="grid gap-2">
          <h1 id="consent-title" className="text-[26px] font-bold leading-tight tracking-[-0.02em] text-ink text-balance">시작하기 전에 확인해 주세요</h1>
          <p className="text-[15px] leading-relaxed text-sub text-pretty">
            Nexus를 쓰려면 아래 내용에 동의해야 해요. <span className="whitespace-nowrap">{version} 시행본이에요.</span>
          </p>
        </div>
      </header>

      <form className="grid gap-3" onSubmit={(e) => { e.preventDefault(); if (all && !busy) void submit() }}>
        <label className={`flex min-h-16 cursor-pointer items-center gap-3 rounded-2xl border-2 px-5 transition-colors has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-primary/40 ${all ? 'border-primary bg-primary-weak' : 'border-grey-200 bg-white hover:border-grey-300'}`}>
          <input type="checkbox" className="sr-only" checked={all}
            onChange={(e) => setOn({ terms: e.target.checked, privacy: e.target.checked, age14: e.target.checked })} />
          <Check on={all} />
          <span className="text-[17px] font-bold text-ink">모두 동의해요</span>
        </label>

        <ul className="grid divide-y divide-grey-100 rounded-2xl border border-grey-200 bg-white">
          {DOCS.map((d) => (
            <li key={d.key} className="grid gap-2 px-5 py-4">
              <div className="flex items-center gap-3">
                <label className="flex min-h-11 flex-1 cursor-pointer items-center gap-3 rounded-lg has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-primary/40">
                  <input type="checkbox" className="sr-only" checked={on[d.key]}
                    onChange={(e) => setOn((o) => ({ ...o, [d.key]: e.target.checked }))} />
                  <Check on={on[d.key]} />
                  <span className="text-[15px] font-semibold text-ink">
                    <span className="mr-1.5 text-primary-text">필수</span>{d.label}{d.href && '에 동의해요'}
                  </span>
                </label>
                {d.href && (
                  <a href={d.href} target="_blank" rel="noreferrer" aria-label={`${d.label} 전문 보기 (새 창)`}
                    className="inline-flex min-h-11 shrink-0 items-center gap-0.5 rounded-lg px-2 text-[14px] font-semibold text-sub hover:bg-grey-50 hover:text-ink">
                    전문<Icon name="chevron-right" className="size-4" />
                  </a>
                )}
              </div>
              {d.points.length > 0 && (
                <ul className="grid gap-1 pl-9 text-[14px] leading-relaxed text-body">
                  {d.points.map((p) => <li key={p} className="relative pl-3 before:absolute before:left-0 before:top-[0.7em] before:size-1 before:rounded-full before:bg-grey-400">{p}</li>)}
                </ul>
              )}
            </li>
          ))}
        </ul>

        <ErrorBox error={error} />

        <div className="grid gap-2 pt-2">
          <button type="submit" className={`${btn('primary', 'lg')} w-full`} disabled={!all || busy} aria-describedby="consent-left">
            {busy ? '저장하는 중…' : '동의하고 다음'}
          </button>
          <p id="consent-left" aria-live="polite" className="min-h-5 text-center text-[13px] text-sub">
            {all ? '다음은 워크스페이스 도메인(주소) 설정이에요.' : `${left}개 항목이 남았어요.`}
          </p>
          <button type="button" className="mx-auto min-h-11 rounded-lg px-3 text-[14px] font-semibold text-sub hover:text-ink" onClick={() => void logout()}>
            다른 계정으로 로그인
          </button>
        </div>
      </form>
    </section>
  )
}
