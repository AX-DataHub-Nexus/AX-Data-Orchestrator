import { useEffect, useState } from 'react'
import { STATUS_PARTS as NAMES } from '../../lib/labels'
import { Chip } from '../../lib/ui'
import { SiteShell, type SiteProps } from './Shell'

// Public status: what GET /api/v1/status says right now (cached 15 s on the server). One word per part, no detail.
type Status = { status: 'UP' | 'DEGRADED'; components: Record<string, 'UP' | 'DOWN'>; at: string }

export function Status(p: SiteProps) {
  const [s, setS] = useState<Status | null>(null)
  const [down, setDown] = useState(false)
  useEffect(() => {
    let live = true
    const load = () => fetch('/api/v1/status').then((r) => r.ok ? r.json() : Promise.reject(new Error(String(r.status))))
      .then((b: Status) => { if (live) { setS(b); setDown(false) } }, () => { if (live) setDown(true) })
    void load()
    const t = setInterval(load, 120_000)  // ADR-0016 §3: lets Neon scale to zero while the page stays open
    return () => { live = false; clearInterval(t) }
  }, [])
  const ok = !down && s?.status === 'UP'
  return (
    <SiteShell {...p} title="서비스 상태">
      <section className="mx-auto max-w-[800px] px-6 pb-24 pt-16">
        <h1 className="text-[32px] font-bold leading-tight md:text-[40px]">서비스 상태</h1>
        <p role="status" className={`mt-6 rounded-2xl px-5 py-4 text-[17px] font-semibold ${ok ? 'bg-ok-weak text-ok' : s || down ? 'bg-err-weak text-err' : 'bg-grey-50 text-sub'}`}>
          {down ? '상태를 불러오지 못했어요. 서비스에 문제가 있을 수 있어요.' : !s ? '확인하는 중…' : ok ? '모든 서비스가 정상이에요.' : '일부 서비스에 문제가 있어요. 살펴보고 있어요.'}
        </p>
        <ul className="mt-8 divide-y divide-grey-100 rounded-2xl border border-grey-100">
          {Object.entries(NAMES).map(([k, [name, what]]) => {
            const v = down ? undefined : s?.components[k]
            return (
              <li key={k} className="flex items-center gap-4 px-5 py-4">
                <span className="min-w-0 flex-1">
                  <span className="block text-[16px] font-semibold">{name}</span>
                  <span className="block text-[14px] text-sub">{what}</span>
                </span>
                <Chip tone={v === 'UP' ? 'ok' : v === 'DOWN' ? 'err' : 'grey'}>{v === 'UP' ? '정상' : v === 'DOWN' ? '문제 있음' : '알 수 없음'}</Chip>
              </li>
            )
          })}
        </ul>
        {s && !down && <p className="mt-4 text-[13px] text-sub">{new Date(s.at).toLocaleString('ko-KR')} 기준 · 2분마다 새로 고쳐요</p>}
      </section>
    </SiteShell>
  )
}
