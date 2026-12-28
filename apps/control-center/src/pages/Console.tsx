import { Component, useCallback, useEffect, useState, type ReactNode } from 'react'
import { api, type Me, type Membership } from '../lib/api'
import { logout } from '../lib/auth'
import { Icon, Wordmark, type IconName } from '../lib/icons'
import { navigate } from '../lib/nav'
import { btn, Empty, ErrorBox, ROLE_KO, Skeleton } from '../lib/ui'
import { AcceptInvite, INVITE_KEY } from './AcceptInvite'
import { Assistant } from './Assistant'
import { Audit } from './Audit'
import { Billing } from './Billing'
import { CreateWorkspace } from './CreateWorkspace'
import { Data } from './Data'
import { ApiDocs } from './ApiDocs'
import { Members } from './Members'
import { Overview } from './Overview'
import { Pipelines } from './Pipelines'
import { Security } from './Security'
import { Sources } from './Sources'
import { Tutorial, TUTORIAL_KEY } from './Tutorial'
import { Select } from '../lib/select'

const TENANT_KEY = 'udcp.tenant'
// Pages with work in progress (a running chat, an unsaved pipeline) stay mounted once opened, hidden while you are
// elsewhere, so moving between pages never cuts them off. Switching workspace starts them fresh.
const KEEP = ['/app/assistant', '/app/pipelines']
const PATHS = ['/app', '/app/sources', '/app/data', '/app/pipelines', '/app/assistant', '/app/members', '/app/audit', '/app/billing', '/app/security', '/app/api-docs']

// A render error in one page must not blank the whole console. Keyed by path, so moving to another page resets it.
class PageGuard extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  componentDidCatch(error: unknown) { console.error('page crashed', error) } // no user data: the error object only
  render() {
    if (!this.state.failed) return this.props.children
    return (
      <Empty icon="x" title="이 화면을 여는 중에 문제가 생겼어요" body="다른 화면은 그대로 쓸 수 있어요. 다시 시도해도 같으면 새로고침해 주세요."
        action={<><button className={btn()} onClick={() => this.setState({ failed: false })}>다시 시도</button>
          <button className={btn('grey')} onClick={() => navigate('/app')}>홈으로</button></>} />
    )
  }
}
export type Item = { to?: string; icon: IconName; label: string; hint: string; managers?: boolean }
export type Section = { title: string; purpose: string; items: Item[] }
const ACCOUNT: Item[] = [
  { to: '/app/billing', icon: 'settings', label: '설정', hint: '크레딧과 사용 내역' },
  { to: '/app/security', icon: 'shield', label: '보안 · 기기 관리', hint: '로그인 기기' },
]
// One menu definition drives the sidebar and the first-run tutorial (Tutorial.tsx).
const MENU: Section[] = [
  { title: '시작', purpose: '지금 상태와 아직 끝나지 않은 설정이 보여요.', items: [
    { to: '/app', icon: 'grid', label: '홈', hint: '현황과 할 일' }] },
  { title: '데이터', purpose: 'DB와 외부 서비스를 연결하고, 연결된 표를 열어 보고, 블록으로 이어 원하는 데이터로 가공해요.', items: [
    { to: '/app/sources', icon: 'plug', label: '데이터 연결', hint: 'DB, 저장소, API 추가' },
    { to: '/app/data', icon: 'table', label: '데이터셋', hint: '연결된 표와 파일' },
    { to: '/app/pipelines', icon: 'layers', label: '데이터 가공', hint: '블록을 이어 결과 데이터 만들기' }] },
  { title: 'AI 분석', purpose: '연결된 데이터에 대해 물어보면 답하고, 필요한 작업을 제안해요. 매달 무료 사용량이 있고, 그 뒤로는 크레딧으로 써요.', items: [
    { to: '/app/assistant', icon: 'spark', label: '에이전트', hint: '데이터에 대해 묻기' }] },
  { title: '관리', purpose: '팀원 권한을 정하고, 누가 무엇을 바꿨는지 확인해요.', items: [
    { to: '/app/members', icon: 'users', label: '멤버', hint: '초대와 역할 관리' },
    { to: '/app/audit', icon: 'log', label: '활동 기록', hint: '변경·접근 감사 기록', managers: true }] },
]

function NavLink({ item, path, compact = false }: { item: Item; path: string; compact?: boolean }) {
  const active = path === item.to
  if (!item.to) {
    return (
      <span aria-disabled="true" className="flex h-11 items-center gap-3 rounded-xl px-3 text-[15px] font-semibold text-grey-400">
        <Icon name={item.icon} className="size-5" />{item.label}<span className="ml-auto text-[12px] font-medium">곧 열려요</span>
      </span>
    )
  }
  return (
    <a href={item.to} aria-current={active ? 'page' : undefined} onClick={(e) => { e.preventDefault(); navigate(item.to!) }}
      className={`relative flex shrink-0 items-center gap-3 rounded-lg px-3 transition-colors duration-150 ${compact ? 'h-11' : 'min-h-11 py-1.5'} ${
        active ? 'bg-grey-100 text-ink' : 'text-body hover:bg-grey-50 hover:text-ink active:bg-grey-100'}`}>
      {active && <span aria-hidden="true" className={`absolute rounded-full bg-primary ${compact ? 'inset-x-3 bottom-0 h-0.5' : 'inset-y-2.5 left-0 w-[3px]'}`} />}
      <Icon name={item.icon} className={`size-[18px] shrink-0 ${active ? 'text-primary' : 'text-sub'}`} />
      <span className="min-w-0">
        <span className={`block whitespace-nowrap text-[14px] ${active ? 'font-semibold' : 'font-medium'}`}>{item.label}</span>
        {!compact && <span className="block truncate text-[12px] text-sub">{item.hint}</span>}
      </span>
    </a>
  )
}

// A workspace waiting for deletion is closed server-side (TENANT.DELETION_SCHEDULED); an owner can restore it here.
function Scheduled({ m, onRestored }: { m: Membership; onRestored: () => void }) {
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const day = m.delete_after ? new Date(m.delete_after).toLocaleDateString('ko-KR', { month: 'long', day: 'numeric', weekday: 'short' }) : '곧'
  const restore = async () => {
    setBusy(true); setError(null)
    try { await api('/tenants/current/restore', { tenant: m.tenant_id, method: 'POST' }); onRestored() }
    catch (e) { setError(e) } finally { setBusy(false) }
  }
  return (
    <Empty icon="lock" title={`${m.name} 워크스페이스는 삭제 예정이에요`}
      body={`${day}에 데이터가 모두 지워져요. ${m.role === 'owner' ? '그 전에 복구하면 그대로 다시 쓸 수 있어요.' : '복구는 소유자만 할 수 있어요.'}`}
      action={<div className="grid justify-items-center gap-3">
        {m.role === 'owner' && <button className={btn()} disabled={busy} onClick={() => void restore()}>{busy ? '복구하는 중…' : '워크스페이스 복구'}</button>}
        <ErrorBox error={error} />
      </div>} />
  )
}

export function Console({ path }: { path: string }) {
  const [me, setMe] = useState<Me | null>(null)
  const [current, setCurrent] = useState<string | null>(localStorage.getItem(TENANT_KEY))
  const [error, setError] = useState<unknown>(null)
  const [inviting, setInviting] = useState(() => Boolean(sessionStorage.getItem(INVITE_KEY)))
  const [guide, setGuide] = useState(() => !localStorage.getItem(TUTORIAL_KEY))
  const here = path.replace(/\/+$/, '')
  const [kept, setKept] = useState<string[]>([])
  if (KEEP.includes(here) && !kept.includes(here)) setKept([...kept, here])  // first visit mounts it for good

  const refresh = useCallback(async (select?: string) => {
    setError(null)
    try {
      const m = await api<Me>('/me')
      setMe(m)
      setCurrent((prev) => {
        const ids = m.memberships.map((x) => x.tenant_id)
        const next = select ?? (prev && ids.includes(prev) ? prev : ids[0] ?? null)
        if (next) localStorage.setItem(TENANT_KEY, next) // workspace id only, not a secret
        return next
      })
    } catch (err) {
      setError(err)
    }
  }, [])
  useEffect(() => { if (!inviting) void refresh() }, [inviting, refresh])

  const stopInviting = useCallback(() => setInviting(false), [])
  const joined = useCallback((tid: string) => { setInviting(false); void refresh(tid); navigate('/app') }, [refresh])
  const membership = me?.memberships.find((m) => m.tenant_id === current)
  const manager = membership?.role === 'owner' || membership?.role === 'admin'
  const menu = MENU.map((g) => ({ ...g, items: g.items.filter((n) => !n.managers || manager) })).filter((g) => g.items.length > 0)

  return (
    <div className="flex min-h-screen bg-grey-50">
      <aside className="sticky top-0 hidden h-screen w-[256px] shrink-0 flex-col border-r border-grey-200 bg-white md:flex">
        <a href="/" className="flex h-16 items-center border-b border-grey-100 px-6" aria-label="Nexus 홈"><Wordmark /></a>
        {me && me.memberships.length > 0 && (
          <div className="px-4 pb-2 pt-4">
            <Select label="워크스페이스" tone="filled" value={current ?? ''} onChange={(v) => { localStorage.setItem(TENANT_KEY, v); setCurrent(v) }}
              options={me.memberships.map((m) => ({ value: m.tenant_id, label: m.name, hint: ROLE_KO[m.role] }))} />
            {membership && <p className="mt-2 px-1 text-[12px] text-sub">내 역할 · <span className="font-semibold text-body">{ROLE_KO[membership.role]}</span></p>}
          </div>
        )}
        <nav aria-label="콘솔 메뉴" className="no-scrollbar grid flex-1 content-start gap-5 overflow-y-auto px-3 py-3">
          {menu.map((g) => (
            <div key={g.title}>
              <p className="px-3 pb-1.5 text-[12px] font-semibold tracking-wide text-sub">{g.title}</p>
              <ul className="grid gap-0.5">{g.items.map((n) => <li key={n.label}><NavLink item={n} path={path} /></li>)}</ul>
            </div>
          ))}
        </nav>
        <div className="border-t border-grey-100 p-3">
          <p className="truncate px-3 py-2 text-[12px] text-sub" title={me?.email ?? ''}>{me?.email}</p>
          {ACCOUNT.map((n) => (
            <a key={n.to} href={n.to} aria-current={path === n.to ? 'page' : undefined} onClick={(e) => { e.preventDefault(); navigate(n.to!) }}
              className={`flex h-10 items-center gap-3 rounded-lg px-3 text-[14px] font-medium transition-colors ${path === n.to ? 'bg-grey-100 text-ink' : 'text-body hover:bg-grey-50 hover:text-ink'}`}>
              <Icon name={n.icon} className={`size-[18px] ${path === n.to ? 'text-primary' : 'text-sub'}`} />{n.label}
            </a>
          ))}
          <button className="flex h-10 w-full items-center gap-3 rounded-lg px-3 text-[14px] font-medium text-body transition-colors hover:bg-grey-50 hover:text-ink" onClick={() => void logout()}>
            <Icon name="logout" className="size-[18px] text-sub" />로그아웃
          </button>
        </div>
      </aside>

      <div className="min-w-0 flex-1">
        <header className="sticky top-0 z-10 border-b border-grey-200 bg-white/95 backdrop-blur md:hidden">
          <div className="flex h-14 items-center justify-between gap-3 px-4">
            <Wordmark />
            {me && me.memberships.length > 1 && (  // the sidebar switcher is desktop-only
              <Select label="워크스페이스" size="sm" tone="filled" className="min-w-0 max-w-[200px] flex-1" value={current ?? ''}
                onChange={(v) => { localStorage.setItem(TENANT_KEY, v); setCurrent(v) }}
                options={me.memberships.map((m) => ({ value: m.tenant_id, label: m.name, hint: ROLE_KO[m.role] }))} />
            )}
            <button className="-mr-2 h-11 shrink-0 rounded-lg px-2 text-[14px] font-semibold text-body active:bg-grey-100" onClick={() => void logout()}>로그아웃</button>
          </div>
          <nav aria-label="콘솔 메뉴 (모바일)" className="no-scrollbar flex gap-1 overflow-x-auto px-3">
            {[...menu.flatMap((g) => g.items), ...ACCOUNT].map((n) => <NavLink key={n.label} item={n} path={path} compact />)}
          </nav>
        </header>
        <main className={`mx-auto grid ${path === '/app/pipelines' ? 'max-w-[1360px]' : 'max-w-[960px]'} grid-cols-[minmax(0,1fr)] gap-6 px-4 py-6 sm:px-5 md:px-8 md:py-10`}>
          {me && <ErrorBox error={error} />}
          {inviting ? <AcceptInvite onJoined={joined} onCancel={stopInviting} />
            : !me ? (error ? <ErrorBox error={error} onRetry={() => void refresh()} /> : <div role="status" aria-label="불러오는 중이에요" className="grid gap-6"><Skeleton className="h-10 w-48" /><Skeleton className="h-28" count={3} /></div>)
            : me.memberships.length === 0 ? <CreateWorkspace onCreated={(id) => void refresh(id)} />
            : membership?.state === 'DELETION_SCHEDULED' ? <Scheduled m={membership} onRestored={() => void refresh()} />
            : membership && <>{!KEEP.includes(here) && <PageGuard key={`${membership.tenant_id}:${path}`}>{(
              !PATHS.includes(path.replace(/\/+$/, '') || '/app') ? <Empty icon="x" title="없는 화면이에요" body="주소가 바뀌었거나 잘못 입력됐어요." action={<button className={btn()} onClick={() => navigate('/app')}>홈으로</button>} />
              : path === '/app/audit' && !manager ? <Empty icon="lock" title="관리자만 볼 수 있어요" body="활동 기록은 소유자와 관리자에게만 보여요. 필요하면 워크스페이스 소유자에게 역할 변경을 요청하세요." action={<button className={btn('grey')} onClick={() => navigate('/app')}>홈으로</button>} />
              : path === '/app/sources' ? <Sources tenant={membership.tenant_id} role={membership.role} />
              : path === '/app/data' ? <Data tenant={membership.tenant_id} role={membership.role} />
              : path === '/app/api-docs' ? <ApiDocs key={window.location.search} tenant={membership.tenant_id} />
              : path === '/app/members' ? <Members tenant={membership.tenant_id} role={membership.role} me={me.sub} slug={membership.slug} onChanged={() => void refresh()} />
              : path === '/app/audit' && manager ? <Audit tenant={membership.tenant_id} />
              : path === '/app/billing' ? <Billing tenant={membership.tenant_id} role={membership.role} />
              : path === '/app/security' ? <Security />
              : <Overview tenant={membership.tenant_id} name={membership.name} manager={manager} />
            )}</PageGuard>}
              {kept.map((p) => (
                <div key={membership.tenant_id + p} hidden={p !== here}>
                  <PageGuard>{p === '/app/assistant' ? <Assistant tenant={membership.tenant_id} role={membership.role} />
                    : <Pipelines tenant={membership.tenant_id} role={membership.role} />}</PageGuard>
                </div>
              ))}</>}
        </main>
        <Tutorial open={guide && !inviting && !!membership} sections={menu} onClose={() => setGuide(false)} />
      </div>
    </div>
  )
}
