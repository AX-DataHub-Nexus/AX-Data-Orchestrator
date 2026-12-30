import { useEffect, useRef, useState, type ReactNode } from 'react'
import { api, type Me } from '../lib/api'
import { logout } from '../lib/auth'
import { Icon, type IconName } from '../lib/icons'
import { navigate, usePath } from '../lib/nav'
import { Tabs } from '../lib/tabs'
import { Toaster } from '../lib/toast'
import { STATUS_HREF } from '../lib/operator'
import { btn, Empty, ErrorBox, skip } from '../lib/ui'
import { Dashboard } from './admin/Dashboard'
import { A, Boundary, Loading } from './admin/kit'
import { AuditLog, JobDetailPage, Jobs, MailPage, OperatorLog, SystemPage } from './admin/Ops'
import { Blocks, MemberDetail, Members, SignupPage } from './admin/People'
import { UsagePage, WorkspaceDetail, Workspaces } from './admin/Workspaces'

// Platform operator console (ADR-0017): /admin/..., only for the one UDCP_PLATFORM_ADMINS account. Everyone else sees
// "없는 페이지" (the API answers 404 too). A left sidebar on desktop, a drawer (native dialog: focus trap, Esc) on mobile.
type Item = { to: string; icon: IconName; label: string }
const MENU: { title: string; items: Item[] }[] = [
  { title: '현황', items: [
    { to: '/admin', icon: 'grid', label: '대시보드' }, { to: '/admin/usage', icon: 'layers', label: '사용량' },
    { to: '/admin/system', icon: 'refresh', label: '시스템 상태' }] },
  { title: '고객', items: [
    { to: '/admin/members', icon: 'users', label: '회원' }, { to: '/admin/workspaces', icon: 'box', label: '워크스페이스' }] },
  { title: '기록', items: [
    { to: '/admin/jobs', icon: 'clock', label: '작업' }, { to: '/admin/audit', icon: 'log', label: '워크스페이스 활동' },
    { to: '/admin/operator-log', icon: 'shield', label: '내 조치 기록' }] },
]
const ITEMS = MENU.flatMap((g) => g.items)
// Menu entries with tabs; every tab keeps its own address.
const TABS: Record<string, [string, string][]> = {
  '/admin/system': [['/admin/system', '상태'], ['/admin/mail', '메일']],
  '/admin/members': [['/admin/members', '회원 목록'], ['/admin/blocks', '차단 목록']],
}
const PARENT: Record<string, string> = { mail: 'system', signup: 'system', blocks: 'members' }

// a broken escape in the address (/admin/members/%E0) is an address nobody has, not a crash
const decode = (s: string) => { try { return decodeURIComponent(s) } catch { return null } }

type Route = { section: Item; here: string; sub?: string; tabs?: [string, string][]; page: ReactNode }
function route(path: string): Route | null {
  const [, , sec = '', id] = path.replace(/\/+$/, '').split('/')
  const section = ITEMS.find((i) => i.to === (sec ? `/admin/${PARENT[sec] ?? sec}` : '/admin'))
  if (!section) return null
  const d = id ? decode(id) : undefined
  if (d === null) return null
  const pages: Record<string, ReactNode> = {
    '': <Dashboard />, usage: <UsagePage />, mail: <MailPage />, system: <SystemPage />, blocks: <Blocks />, signup: <SignupPage />,
    members: d ? <MemberDetail key={d} sub={d} /> : <Members />, workspaces: d ? <WorkspaceDetail key={d} id={d} /> : <Workspaces />,
    jobs: d ? <JobDetailPage key={d} id={d} /> : <Jobs />, audit: <AuditLog />, 'operator-log': <OperatorLog />,
  }
  if (d && !['members', 'workspaces', 'jobs'].includes(sec)) return null
  const sub = d ? '상세' : sec === 'signup' ? '가입 관리' : undefined
  return { section, here: `/admin/${sec}`, sub, tabs: sub ? undefined : TABS[section.to], page: pages[sec] }
}

// Another tab is a new history entry, but unlike navigate() the focus stays on the tab (arrow keys move between tabs).
const openTab = (to: string) => { window.history.pushState(null, '', to); window.dispatchEvent(new PopStateEvent('popstate')) }

function Nav({ here, onGo }: { here: string; onGo?: () => void }) {
  return (
    <nav aria-label="운영자 메뉴" className="grid content-start gap-5 px-3 py-3">
      {MENU.map((g) => (
        <div key={g.title}>
          <p className="px-3 pb-1.5 text-[12px] font-semibold text-sub">{g.title}</p>
          <ul className="grid gap-0.5">
            {g.items.map((n) => {
              const active = here === n.to
              return (
                <li key={n.to}>
                  <a href={n.to} aria-current={active ? 'page' : undefined} onClick={(e) => { e.preventDefault(); onGo?.(); navigate(n.to) }}
                    className={`relative flex h-11 items-center gap-3 rounded-lg px-3 text-[14px] transition-colors ${active ? 'bg-grey-100 font-semibold text-ink' : 'font-medium text-body hover:bg-grey-50 hover:text-ink'}`}>
                    {active && <span aria-hidden="true" className="absolute inset-y-2.5 left-0 w-[3px] rounded-full bg-primary" />}
                    <Icon name={n.icon} className={`size-[18px] ${active ? 'text-primary' : 'text-sub'}`} />{n.label}
                  </a>
                </li>
              )
            })}
          </ul>
        </div>
      ))}
    </nav>
  )
}

export function Admin() {
  const path = usePath()
  const [me, setMe] = useState<Me | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [drawer, setDrawer] = useState(false)
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { api<Me>('/me').then(setMe, setError) }, [])
  useEffect(() => {
    const d = ref.current
    if (drawer && d && !d.open) d.showModal()
    if (!drawer && d?.open) d.close()
  }, [drawer])
  useEffect(() => setDrawer(false), [path])  // the back button leaves the drawer's page: close it too
  const r = route(path)
  const title = !r ? '없는 화면' : r.sub === '상세' ? `${r.section.label} 상세` : r.sub ?? r.section.label
  const tab = r?.tabs?.find(([to]) => to === r.here)?.[1]
  useEffect(() => { document.title = `${tab ? `${tab} · ` : ''}${title} — Nexus 운영자 콘솔` }, [title, tab])

  if (me && !me.platform_admin) {
    return (
      <main id="main" className="grid min-h-screen place-items-center px-4">
        <Empty icon="lock" title="없는 페이지예요" body="주소를 다시 확인해 주세요." action={<button className={btn('grey')} onClick={() => navigate('/app')}>콘솔로 가기</button>} />
      </main>
    )
  }
  const account = (
    <div className="border-t border-grey-100 p-3">
      <p className="truncate px-3 py-1.5 text-[12px] text-sub" title={me?.email ?? ''}>{me?.email}</p>
      <a href="/app" onClick={(e) => { e.preventDefault(); navigate('/app') }} className="flex h-10 items-center gap-3 rounded-lg px-3 text-[14px] font-medium text-body hover:bg-grey-50"><Icon name="arrow" className="size-[18px] text-sub" />콘솔로</a>
      <button className="flex h-10 w-full items-center gap-3 rounded-lg px-3 text-[14px] font-medium text-body hover:bg-grey-50" onClick={() => void logout()}><Icon name="logout" className="size-[18px] text-sub" />로그아웃</button>
    </div>
  )
  return (
    <div className="flex min-h-screen bg-grey-50">
      <a href="#main" className={skip}>본문으로 건너뛰기</a>
      <aside className="sticky top-0 hidden h-screen w-[240px] shrink-0 flex-col border-r border-grey-200 bg-white md:flex">
        <p className="flex h-16 items-center border-b border-grey-100 px-6 text-[15px] font-bold">Nexus 운영자 콘솔</p>
        <div className="no-scrollbar flex-1 overflow-y-auto"><Nav here={r?.section.to ?? ''} /></div>
        {account}
      </aside>
      <dialog ref={ref} onClose={() => setDrawer(false)} onClick={(e) => { if (e.target === e.currentTarget) setDrawer(false) }} aria-label="운영자 메뉴"
        className="m-0 h-dvh max-h-none w-[min(300px,85vw)] bg-white p-0 backdrop:bg-[rgba(0,23,51,0.35)] open:flex open:flex-col md:hidden">
        <div className="flex h-14 items-center justify-between border-b border-grey-100 px-4">
          <span className="text-[15px] font-bold">운영자 콘솔</span>
          <button onClick={() => setDrawer(false)} aria-label="메뉴 닫기" className="grid size-11 place-items-center rounded-full text-sub hover:bg-grey-100"><Icon name="x" className="size-5" /></button>
        </div>
        <div className="flex-1 overflow-y-auto"><Nav here={r?.section.to ?? ''} onGo={() => setDrawer(false)} /></div>
        {account}
      </dialog>

      <div className="min-w-0 flex-1">
        <header className="sticky top-0 z-10 flex h-14 items-center gap-2 border-b border-grey-200 bg-white/95 px-2 backdrop-blur md:hidden">
          <button onClick={() => setDrawer(true)} aria-label="메뉴 열기" aria-expanded={drawer} className="grid size-11 place-items-center rounded-lg text-body active:bg-grey-100"><Icon name="menu" className="size-5" /></button>
          <span className="truncate text-[15px] font-bold">{title}</span>
        </header>
        <main id="main" tabIndex={-1} className="mx-auto grid max-w-[1280px] grid-cols-[minmax(0,1fr)] content-start gap-4 px-4 py-4 outline-none sm:px-5 md:px-8 md:py-6">
          <nav aria-label="현재 위치" className={`text-[13px] text-sub ${r?.sub ? '' : 'max-md:hidden'}`}>
            <ol className="flex flex-wrap items-center gap-1">
              <li><A to="/admin" className="hover:underline">운영자 콘솔</A></li>
              {r && r.section.to !== '/admin' && <li className="flex items-center gap-1"><Icon name="chevron" className="size-3" />{r.sub ? <A to={r.section.to} className="hover:underline">{r.section.label}</A> : <span aria-current="page">{r.section.label}</span>}</li>}
              {r?.sub && <li className="flex items-center gap-1"><Icon name="chevron" className="size-3" /><span aria-current="page">{r.sub}</span></li>}
            </ol>
          </nav>
          {error ? <ErrorBox error={error} onRetry={() => { setError(null); api<Me>('/me').then(setMe, setError) }} action={<a href={STATUS_HREF} className={btn('grey', 'sm')}>공개 상태 페이지</a>} />
            : !me ? <Loading />
            : r?.tabs ? (
              <>
                <h1 className="text-[26px] font-bold leading-tight tracking-tight max-md:sr-only">{r.section.label}</h1>
                <Tabs label={r.section.label} tabs={r.tabs} value={r.here} onChange={openTab} panelClassName="grid grid-cols-[minmax(0,1fr)] gap-4"><Boundary key={r.here}>{r.page}</Boundary></Tabs>
              </>
            ) : r ? <Boundary key={path}>{r.page}</Boundary>
            : <Empty icon="x" title="없는 화면이에요" body="주소가 바뀌었거나 잘못 입력됐어요." action={<button className={btn()} onClick={() => navigate('/admin')}>대시보드로</button>} />}
          <p className="text-[12px] text-sub">시각은 모두 한국 시간(KST)이에요. UTC라고 적힌 것만 세계 표준시예요.</p>
        </main>
      </div>
      <Toaster />
    </div>
  )
}
