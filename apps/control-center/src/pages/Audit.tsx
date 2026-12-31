import { useCallback, useEffect, useState } from 'react'
import { api, type AuditPage, type Member, type Role } from '../lib/api'
import { Icon } from '../lib/icons'
import { ACTION_KO } from '../lib/labels'
import { btn, Card, Chip, Empty, ErrorBox, PageTitle, ROLE_KO, Skeleton } from '../lib/ui'

const DETAIL_KO: Record<string, string> = { email: '이메일', role: '역할', name: '이름', version: '키 버전' }
const PAGE = 100

// Who did it. members is null when the list could not be read: then a person is left out rather than called gone.
function who(sub: string | null, members: Member[] | null): string {
  if (!sub || sub.startsWith('system:')) return '자동 작업'
  if (sub.startsWith('token:')) return 'API 토큰'
  if (sub.startsWith('operator:')) return '운영자'
  if (!members) return ''
  const m = members.find((x) => x.user_sub === sub)
  return m ? m.email ?? '이메일 없는 멤버' : '나간 멤버'
}

// 오늘 / 어제 / 12월 26일: the heading each day's events sit under
function dayLabel(iso: string) {
  const d = new Date(iso), now = new Date()
  const days = Math.round((new Date(now.toDateString()).getTime() - new Date(d.toDateString()).getTime()) / 86400000)
  if (days === 0) return '오늘'
  if (days === 1) return '어제'
  return d.toLocaleDateString('ko-KR', d.getFullYear() === now.getFullYear() ? { month: 'long', day: 'numeric' } : { year: 'numeric', month: 'long', day: 'numeric' })
}

export function Audit({ tenant }: { tenant: string }) {
  const [page, setPage] = useState<AuditPage | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [more, setMore] = useState(false)
  const [members, setMembers] = useState<Member[] | null>(null)
  // the list shows at once; the chain check re-hashes every kept event, so it is a second request
  const load = useCallback(() => {
    setError(null)
    api<AuditPage>(`/audit-events?limit=${PAGE}`, { tenant }).then((list) => {
      setPage(list)
      api<AuditPage>('/audit-events?limit=1&verify=true', { tenant })
        .then((v) => setPage((p) => p && { ...p, chain_intact: v.chain_intact, first_broken_seq: v.first_broken_seq }), setError)
    }, setError)
  }, [tenant])
  useEffect(load, [load])
  useEffect(() => { api<Member[]>('/members', { tenant }).then(setMembers, () => setMembers(null)) }, [tenant])
  const loadMore = async () => {
    if (!page?.next_before_seq) return
    setMore(true); setError(null)
    try {
      const next = await api<AuditPage>(`/audit-events?limit=${PAGE}&before_seq=${page.next_before_seq}`, { tenant })
      setPage((p) => p && { ...p, events: [...p.events, ...next.events], next_before_seq: next.next_before_seq })
    } catch (err) { setError(err) } finally { setMore(false) }
  }
  const groups = (page?.events ?? []).reduce<[string, AuditPage['events']][]>((acc, e) => {
    const label = dayLabel(e.occurred_at)
    if (acc.at(-1)?.[0] === label) acc.at(-1)![1].push(e)
    else acc.push([label, [e]])
    return acc
  }, [])

  return (
    <>
      <PageTitle title="활동 기록" sub="누가 언제 무엇을 바꿨는지 기록해요. 기록이 지워지거나 고쳐지면 표시돼요."
        action={page && page.chain_intact !== null && (page.chain_intact
          ? <Chip tone="ok"><Icon name="check" className="mr-1 size-3.5" />기록이 온전해요</Chip>
          : <span role="alert"><Chip tone="err">{page.first_broken_seq}번째 기록부터 바뀐 흔적이 있어요</Chip></span>)} />
      <ErrorBox error={error} onRetry={page ? undefined : load} />
      {!page && !error && <Card><Skeleton className="h-12" count={5} /></Card>}
      {page && page.events.length === 0 && <Empty icon="log" title="아직 기록이 없어요" body="데이터를 연결하거나 멤버를 초대하면 누가 언제 했는지 여기에 남아요." />}
      {groups.map(([label, events]) => (
        <section key={label} aria-label={label} className="grid gap-2">
          <h2 className="px-1 text-[13px] font-semibold text-sub">{label}</h2>
          <Card className="p-0 md:p-0">
            <ul className="divide-y divide-grey-100">
              {events.map((e) => {
                const detail = Object.entries(e.detail).map(([k, v]) => [k, k === 'role' ? ROLE_KO[v as Role] ?? v : v] as const).filter(([k, v]) => DETAIL_KO[k] && v != null && (k !== 'version' || typeof v === 'number'))  // a dataset's version is an id, not a key's number
                return (
                  <li key={e.seq} className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 px-5 py-3">
                    <div className="min-w-0">
                      <p className="text-[15px] font-semibold">{ACTION_KO[e.action] ?? '기타 작업을 했어요'}</p>
                      <p className="break-all text-[13px] text-body">{who(e.actor_sub, members)}</p>
                      {detail.length > 0 && <p className="mt-0.5 line-clamp-2 text-[13px] text-sub">{detail.map(([k, v]) => `${DETAIL_KO[k]} ${String(v)}`).join(' · ')}</p>}
                    </div>
                    <time dateTime={e.occurred_at} className="shrink-0 text-[13px] tabular-nums text-sub">{new Date(e.occurred_at).toLocaleTimeString('ko-KR', { timeStyle: 'short' })}</time>
                  </li>
                )
              })}
            </ul>
          </Card>
        </section>
      ))}
      {page?.next_before_seq != null && (
        <button className={`${btn('grey')} justify-self-center`} disabled={more} onClick={() => void loadMore()}>{more ? '불러오는 중…' : '더 보기'}</button>
      )}
    </>
  )
}
