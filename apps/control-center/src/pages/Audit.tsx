import { useCallback, useEffect, useState } from 'react'
import { api, type AuditPage } from '../lib/api'
import { Icon } from '../lib/icons'
import { ACTION_KO } from '../lib/labels'
import { Card, Chip, Empty, ErrorBox, PageTitle, Skeleton } from '../lib/ui'

const DETAIL_KO: Record<string, string> = { email: '이메일', role: '역할', name: '이름', preset: '서비스', version: '키 버전' }

export function Audit({ tenant }: { tenant: string }) {
  const [page, setPage] = useState<AuditPage | null>(null)
  const [error, setError] = useState<unknown>(null)
  const load = useCallback(() => { setError(null); api<AuditPage>('/audit-events?limit=200', { tenant }).then(setPage, setError) }, [tenant])
  useEffect(load, [load])

  return (
    <>
      <PageTitle title="활동 기록" sub="누가 언제 무엇을 바꿨는지 기록해요. 기록이 지워지거나 고쳐지면 표시돼요."
        action={page && (page.chain_intact
          ? <Chip tone="ok"><Icon name="check" className="mr-1 size-3.5" />기록이 온전해요</Chip>
          : <span role="alert"><Chip tone="err">{page.first_broken_seq}번째 기록부터 바뀐 흔적이 있어요</Chip></span>)} />
      <ErrorBox error={error} onRetry={page ? undefined : load} />
      <Card className="p-0 md:p-0">
        {!page && !error && <div className="p-4"><Skeleton className="h-12" count={5} /></div>}
        {page && page.events.length === 0 && <div className="p-4"><Empty icon="log" title="아직 기록이 없어요" body="데이터를 연결하거나 멤버를 초대하면 누가 언제 했는지 여기에 남아요." /></div>}
        <ul className="divide-y divide-grey-100">
          {page?.events.map((e) => {
            const detail = Object.entries(e.detail).filter(([k, v]) => DETAIL_KO[k] && v != null)
            return (
              <li key={e.seq} className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 px-5 py-3 transition-colors first:rounded-t-[var(--radius-card)] last:rounded-b-[var(--radius-card)] hover:bg-grey-50">
                <div className="min-w-0">
                  <p className="text-[15px] font-semibold">{ACTION_KO[e.action] ?? e.action}</p>
                  {detail.length > 0 && <p className="mt-0.5 truncate text-[13px] text-sub">{detail.map(([k, v]) => `${DETAIL_KO[k]} ${String(v)}`).join(' · ')}</p>}
                </div>
                <time className="shrink-0 text-[13px] tabular-nums text-sub">{new Date(e.occurred_at).toLocaleString('ko-KR', { dateStyle: 'medium', timeStyle: 'short' })}</time>
              </li>
            )
          })}
        </ul>
      </Card>
    </>
  )
}
