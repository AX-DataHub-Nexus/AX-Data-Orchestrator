import { Component, Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { api, type Me, type Membership } from '../lib/api'
import { logout } from '../lib/auth'
import { Icon, Wordmark, type IconName } from '../lib/icons'
import { appUrl, navigate } from '../lib/nav'
import { CONTACT_HREF } from '../lib/operator'
import { Help, LegalNotice, NoticeBanner } from '../components/Help'
import { Consent } from './Consent'
import { btn, Empty, ErrorBox, ROLE_KO, Skeleton, skip } from '../lib/ui'
import { page } from '../lib/lazy'
import { Select } from '../lib/select'
import { AcceptInvite, INVITE_KEY } from './AcceptInvite'
import { Audit } from './Audit'
import { CreateWorkspace } from './CreateWorkspace'
import { Members } from './Members'
import { Overview } from './Overview'
import { Security } from './Security'
import { Tutorial } from './Tutorial'

// Heavy pages load on first visit: React Flow (Pipelines), the chat, the connection dialog, dataset detail and charts.
const Assistant = page(() => import('./Assistant').then((m) => m.Assistant))
const Pipelines = page(() => import('./Pipelines').then((m) => m.Pipelines))
const Sources = page(() => import('./Sources').then((m) => m.Sources))
const Data = page(() => import('./Data').then((m) => m.Data))
const Ontology = page(() => import('./Ontology').then((m) => m.Ontology))
const ApiDocs = page(() => import('./ApiDocs').then((m) => m.ApiDocs))
const Billing = page(() => import('./Billing').then((m) => m.Billing))
const loading = <div role="status" aria-label="불러오는 중이에요" className="grid gap-6"><Skeleton className="h-10 w-48" /><Skeleton className="h-28" count={3} /></div>

const TENANT_KEY = 'udcp.tenant'
// Pages with work in progress (a running chat, an unsaved pipeline) stay mounted once opened, hidden while you are
// elsewhere, so moving between pages never cuts them off. Switching workspace starts them fresh.
const KEEP = ['/app/assistant', '/app/pipelines']
const PATHS = ['/app', '/app/sources', '/app/data', '/app/pipelines', '/app/ontology', '/app/assistant', '/app/members', '/app/audit', '/app/billing', '/app/security', '/app/api-docs']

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
  { to: '/app/billing', icon: 'settings', label: '사용량 · 결제', hint: 'AI 사용 횟수와 크레딧' },
  { to: '/app/security', icon: 'shield', label: '보안 · 기기 관리', hint: '로그인 기기' },
]
// One menu definition drives the sidebar and the first-run tutorial (Tutorial.tsx).
const MENU: Section[] = [
  { title: '시작', purpose: '지금 상태와 아직 끝나지 않은 설정이 보여요.', items: [
    { to: '/app', icon: 'grid', label: '홈', hint: '현황과 할 일' }] },
  { title: '데이터', purpose: 'DB와 외부 서비스를 연결하고, 연결된 표를 열어 보고, 블록으로 이어 가공해요. 표를 고객, 주문처럼 업무에서 쓰는 말로 정리하고, 팀의 API로 내보내요.', items: [
    { to: '/app/sources', icon: 'plug', label: '데이터 연결', hint: 'DB, 저장소, API 추가' },
    { to: '/app/data', icon: 'table', label: '데이터셋', hint: '연결된 표와 파일' },
    { to: '/app/pipelines', icon: 'layers', label: '데이터 가공', hint: '블록을 이어 결과 데이터 만들기' },
    { to: '/app/ontology', icon: 'chain', label: '온톨로지', hint: '표를 고객, 주문 같은 말로 정리' },
    { to: '/app/api-docs', icon: 'code', label: 'API', hint: '데이터셋을 API로 내보내기' }] },
  { title: 'AI 분석', purpose: '연결된 데이터에 대해 물어보면 답하고, 필요한 작업을 제안해요. 매달 AI 사용 횟수가 주어지고, 그 뒤로는 크레딧으로 써요.', items: [
    { to: '/app/assistant', icon: 'spark', label: '에이전트', hint: '데이터에 대해 묻기' }] },
  { title: '관리', purpose: '팀원 권한을 정하고, 누가 무엇을 바꿨는지 확인해요.', items: [
    { to: '/app/members', icon: 'users', label: '멤버', hint: '초대와 역할 관리' },
    { to: '/app/audit', icon: 'log', label: '활동 기록', hint: '변경·접근 감사 기록', managers: true }] },
]

function NavLink({ item, path }: { item: Item; path: string }) {
  const active = path === item.to
  if (!item.to) {
    return (
      <span aria-disabled="true" className="flex h-11 items-center gap-3 rounded-xl px-3 text-[15px] font-semibold text-grey-400">
        <Icon name={item.icon} className="size-5" />{item.label}<span className="ml-auto text-[12px] font-medium">곧 열려요</span>
      </span>
    )
  }
  return (
    <a href={appUrl(item.to)} aria-current={active ? 'page' : undefined} onClick={(e) => { e.preventDefault(); navigate(item.to!) }}
      className={`relative flex min-h-11 shrink-0 items-center gap-3 rounded-lg px-3 py-1.5 transition-colors duration-150 ${
        active ? 'bg-grey-100 text-ink' : 'text-body hover:bg-grey-50 hover:text-ink active:bg-grey-100'}`}>
      {active && <span aria-hidden="true" className="absolute inset-y-2.5 left-0 w-[3px] rounded-full bg-primary" />}
      <Icon name={item.icon} className={`size-[18px] shrink-0 ${active ? 'text-primary' : 'text-sub'}`} />
      <span className="min-w-0">
        <span className={`block whitespace-nowrap text-[14px] ${active ? 'font-semibold' : 'font-medium'}`}>{item.label}</span>
        <span className="block truncate text-[12px] text-sub max-md:hidden">{item.hint}</span>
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

// A suspended workspace is closed server-side (TENANT.SUSPENDED, 403) until the operator lifts it.
function Suspended({ m }: { m: Membership }) {
  return (
    <Empty icon="lock" title={`${m.name} 워크스페이스는 이용이 정지됐어요`}
      body="정지된 동안에는 데이터 연결, 데이터셋, 에이전트를 쓸 수 없어요. 데이터는 지워지지 않고 그대로 있어요. 정지 사유나 해제는 운영자에게 문의해 주세요."
      action={<a className={btn()} href={CONTACT_HREF}>운영자에게 문의</a>} />
  )
}
const wsOptions = (ms: Membership[]) => ms.map((m) => m.state === 'SUSPENDED'
  ? { value: m.tenant_id, label: m.name, hint: '정지됨', disabled: true }
  : { value: m.tenant_id, label: m.name, hint: ROLE_KO[m.role] })

// The address names a workspace the user is not a member of (or that does not exist). The API would refuse it too.
function NoWorkspace({ ms, onPick }: { ms: Membership[]; onPick: (tid: string) => void }) {
  return (
    <Empty icon="lock" title="워크스페이스를 찾을 수 없거나 접근 권한이 없어요"
      body="주소가 잘못됐거나 이 워크스페이스의 구성원이 아니에요. 초대를 받았다면 초대 메일의 링크로 다시 들어와 주세요."
      action={<Select label="내 워크스페이스로 가기" className="w-[min(320px,80vw)] text-left" value="" placeholder="워크스페이스 고르기" onChange={onPick} options={wsOptions(ms)} />} />
  )
}

export function Console({ path }: { path: string }) {
  const [me, setMe] = useState<Me | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [inviting, setInviting] = useState(() => Boolean(sessionStorage.getItem(INVITE_KEY)))
  const [drawer, setDrawer] = useState(false)  // the phone menu
  const drawerRef = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const d = drawerRef.current
    if (drawer && d && !d.open) d.showModal()
    if (!drawer && d?.open) d.close()
  }, [drawer])
  const [guide, setGuide] = useState(false)  // opened from the home page's 'Nexus 둘러보기', never on its own
  // /app/w/<slug>/<page>: the workspace is in the address. here is the page as /app/<page>, the same for every workspace.
  const ws = /^\/app\/w(?:\/([^/]*))?(\/.*)?$/.exec(path)
  const slug = ws ? ws[1] ?? '' : null
  const here = ('/app' + (ws ? ws[2] ?? '' : path.slice(4))).replace(/\/+$/, '') || '/app'
  const [kept, setKept] = useState<string[]>([])
  if (KEEP.includes(here) && !kept.includes(here)) setKept([...kept, here])  // first visit mounts it for good

  const refresh = useCallback(async (select?: string) => {
    setError(null)
    try {
      const m = await api<Me>('/me')
      setMe(m)
      const to = select && m.memberships.find((x) => x.tenant_id === select)
      if (to) navigate(`/app/w/${to.slug}`)
    } catch (err) {
      setError(err)
    }
  }, [])
  useEffect(() => { if (!inviting) void refresh() }, [inviting, refresh])

  const stopInviting = useCallback(() => setInviting(false), [])
  const joined = useCallback((tid: string) => { setInviting(false); void refresh(tid) }, [refresh])
  // A path without a workspace (/app, old /app/<page> links): open the last used workspace, keeping page, query and hash.
  useEffect(() => {
    if (slug !== null || !me || inviting) return
    const live = me.memberships.filter((x) => x.state !== 'SUSPENDED')
    const last = localStorage.getItem(TENANT_KEY)
    const m = live.find((x) => x.tenant_id === last) ?? live[0] ?? me.memberships[0]
    if (m) navigate(`/app/w/${m.slug}${path.slice(4)}${window.location.search}${window.location.hash}`, true)
  }, [slug, me, inviting, path])
  // An unknown slug never falls back to another workspace: it shows NoWorkspace instead.
  const membership = slug ? me?.memberships.find((m) => m.slug === slug) : undefined
  useEffect(() => { if (membership) localStorage.setItem(TENANT_KEY, membership.tenant_id) }, [membership]) // id only, not a secret
  const switchTo = (tid: string) => {
    const m = me?.memberships.find((x) => x.tenant_id === tid)
    if (m) navigate(`/app/w/${m.slug}${membership ? here.slice(4) : ''}`) // the query held the old workspace's ids
  }
  const manager = membership?.role === 'owner' || membership?.role === 'admin'
  const menu = MENU.map((g) => ({ ...g, items: g.items.filter((n) => !n.managers || manager) })).filter((g) => g.items.length > 0)
  const pageName = [...MENU.flatMap((g) => g.items), ...ACCOUNT].find((n) => n.to === here)?.label ?? '콘솔'
  const wsName = membership?.name
  useEffect(() => { document.title = `${pageName}${wsName ? ` · ${wsName}` : ''} — Nexus` }, [pageName, wsName])

  // Sign-up steps (terms -> domain) stand alone: no sidebar or console header until a workspace exists.
  if (me && !inviting && (me.consent_required || me.memberships.length === 0)) {
    return (
      <div className="flex min-h-screen flex-col bg-white">
        <a href="#main" className={skip}>본문으로 건너뛰기</a>
        <header className="flex h-16 items-center justify-between gap-4 px-5 md:px-8">
          <a href="/" aria-label="Nexus 홈"><Wordmark /></a>
          <span className="truncate text-[13px] text-sub">{me.email}</span>
        </header>
        <main id="main" tabIndex={-1} className="flex flex-1 justify-center px-4 pb-16 pt-4 outline-none sm:px-5 md:pt-10">
          <div className="grid w-full max-w-[560px] content-start gap-6">
            <ErrorBox error={error} />
            {me.consent_required ? <Consent version={me.legal_version ?? ''} onDone={() => void refresh()} />
              : <CreateWorkspace onCreated={(id) => void refresh(id)} />}
          </div>
        </main>
      </div>
    )
  }

  // the same menu in both places: the desktop sidebar and the phone drawer
  const side = (
    <>
      {me && me.memberships.length > 0 && (
        <div className="px-4 pb-2 pt-4">
          <Select label="워크스페이스" tone="filled" value={membership?.tenant_id ?? ''} onChange={(t) => { setDrawer(false); switchTo(t) }}
            options={wsOptions(me.memberships)} />
          {membership && <p className="mt-2 px-1 text-[12px] text-sub">내 역할 · <span className="font-semibold text-body">{ROLE_KO[membership.role]}</span></p>}
        </div>
      )}
      <nav aria-label="콘솔 메뉴" className="no-scrollbar grid flex-1 content-start gap-2 overflow-y-auto px-3 py-2 md:gap-5 md:py-3">
        {menu.map((g) => (
          <div key={g.title}>
            <p className="px-3 pb-1.5 text-[12px] font-semibold tracking-normal text-sub">{g.title}</p>
            <ul className="grid gap-0.5">{g.items.map((n) => <li key={n.label}><NavLink item={n} path={here} /></li>)}</ul>
          </div>
        ))}
      </nav>
      <div className="border-t border-grey-100 p-3 max-md:grid max-md:grid-cols-2">
        <p className="col-span-2 truncate px-3 py-2 text-[12px] text-sub" title={me?.email ?? ''}>{me?.email}</p>
        {ACCOUNT.map((n) => (
          <a key={n.to} data-go href={appUrl(n.to!)} aria-current={here === n.to ? 'page' : undefined} onClick={(e) => { e.preventDefault(); navigate(n.to!) }}
            className={`flex h-11 md:h-10 items-center gap-3 rounded-lg px-3 text-[14px] font-medium transition-colors ${here === n.to ? 'bg-grey-100 text-ink' : 'text-body hover:bg-grey-50 hover:text-ink'}`}>
            <Icon name={n.icon} className={`size-[18px] ${here === n.to ? 'text-primary' : 'text-sub'}`} />{n.label}
          </a>
        ))}
        {me?.platform_admin && (
          <a href="/admin" onClick={(e) => { e.preventDefault(); navigate('/admin') }}
            className="flex h-11 md:h-10 items-center gap-3 rounded-lg px-3 text-[14px] font-medium text-body transition-colors hover:bg-grey-50 hover:text-ink">
            <Icon name="shield" className="size-[18px] text-sub" />운영자 콘솔
          </a>
        )}
        <button className="flex h-11 md:h-10 w-full items-center gap-3 rounded-lg px-3 text-[14px] font-medium text-body transition-colors hover:bg-grey-50 hover:text-ink" onClick={() => void logout()}>
          <Icon name="logout" className="size-[18px] text-sub" />로그아웃
        </button>
        <Help onTour={membership ? () => { setDrawer(false); setGuide(true) } : undefined} label={<><Icon name="search" className="size-[18px] text-sub" />도움말 · 문의</>}
          className="flex h-11 md:h-10 w-full items-center gap-3 rounded-lg px-3 text-[14px] font-medium text-body transition-colors hover:bg-grey-50 hover:text-ink" />
      </div>
    </>
  )
  const chat = here === '/app/assistant' && !inviting && !!membership && (membership.state ?? 'ACTIVE') === 'ACTIVE'
  return (
    <div className="flex min-h-screen bg-grey-50">
      <a href="#main" className={skip}>본문으로 건너뛰기</a>
      <aside className="sticky top-0 hidden h-screen w-[256px] shrink-0 flex-col border-r border-grey-200 bg-white md:flex">
        <a href="/" className="flex h-16 items-center border-b border-grey-100 px-6" aria-label="Nexus 홈"><Wordmark /></a>
        {side}
      </aside>
      <dialog ref={drawerRef} onClose={() => setDrawer(false)} aria-label="메뉴"
        onClick={(e) => { if (e.target === e.currentTarget || (e.target as Element).closest('nav a, [data-go]')) setDrawer(false) }}
        className="drawer m-0 h-dvh max-h-none w-[min(320px,86vw)] overflow-hidden rounded-r-3xl bg-white p-0 backdrop:bg-[rgba(0,23,51,0.35)] open:flex open:flex-col">
        {drawer && <>
          <div className="flex h-14 shrink-0 items-center justify-between border-b border-grey-100 pl-6 pr-2">
            <a href="/" aria-label="Nexus 홈"><Wordmark /></a>
            <button type="button" onClick={() => setDrawer(false)} aria-label="메뉴 닫기" className="grid size-11 place-items-center rounded-full text-sub active:bg-grey-100"><Icon name="x" className="size-5" /></button>
          </div>
          {side}
        </>}
      </dialog>

      <div className="min-w-0 flex-1">
        <header className="sticky top-0 z-10 flex h-14 items-center gap-1 border-b border-grey-200 bg-white/95 px-2 backdrop-blur md:hidden">
          <button type="button" onClick={() => setDrawer(true)} aria-label="메뉴 열기" aria-haspopup="dialog" aria-expanded={drawer} className="grid size-11 shrink-0 place-items-center rounded-lg text-body active:bg-grey-100"><Icon name="menu" className="size-5" /></button>
          <p className="min-w-0 flex-1 leading-tight">
            <span className="block truncate text-[15px] font-bold text-ink">{pageName}</span>
            {wsName && <span className="block truncate text-[12px] text-sub">{wsName}</span>}
          </p>
        </header>
        <main id="main" tabIndex={-1} className={`mx-auto px-4 outline-none sm:px-5 md:px-8 ${
          // the chat fills exactly what is left under the header, notices included, so its composer stays at the bottom
          chat ? 'flex h-[calc(100dvh-56px)] max-w-[960px] flex-col gap-3 pt-3 md:h-dvh md:min-h-[32rem]'
            : `grid grid-cols-[minmax(0,1fr)] gap-6 py-6 md:py-10 ${here === '/app/pipelines' ? 'max-w-[1360px]' : 'max-w-[960px]'}`}`}>
          {me && <ErrorBox error={error} />}
          {me && !me.consent_required && <NoticeBanner />}
          {me?.legal_updated && <LegalNotice version={me.legal_version ?? ''} onDone={() => void refresh()} />}
          {inviting ? <AcceptInvite onJoined={joined} onCancel={stopInviting} />
            : !me ? (error ? <ErrorBox error={error} onRetry={() => void refresh()} /> : loading)
            : me.consent_required ? <Consent version={me.legal_version ?? ''} onDone={() => void refresh()} />
            : me.memberships.length === 0 ? <CreateWorkspace onCreated={(id) => void refresh(id)} />
            : slug === null ? <div role="status" aria-label="워크스페이스를 여는 중이에요" className="grid gap-6"><Skeleton className="h-10 w-48" /><Skeleton className="h-28" count={3} /></div>
            : !membership ? <NoWorkspace ms={me.memberships} onPick={switchTo} />
            : membership?.state === 'DELETION_SCHEDULED' ? <Scheduled m={membership} onRestored={() => void refresh()} />
            : membership?.state === 'SUSPENDED' ? <Suspended m={membership} />
            : membership && <Suspense fallback={loading}>{!KEEP.includes(here) && <PageGuard key={`${membership.tenant_id}:${here}`}>{(
              !PATHS.includes(here) ? <Empty icon="x" title="없는 화면이에요" body="주소가 바뀌었거나 잘못 입력됐어요." action={<button className={btn()} onClick={() => navigate('/app')}>홈으로</button>} />
              : here === '/app/audit' && !manager ? <Empty icon="lock" title="관리자만 볼 수 있어요" body="활동 기록은 소유자와 관리자에게만 보여요. 필요하면 워크스페이스 소유자에게 역할 변경을 요청하세요." action={<button className={btn('grey')} onClick={() => navigate('/app')}>홈으로</button>} />
              : here === '/app/sources' ? <Sources tenant={membership.tenant_id} role={membership.role} />
              : here === '/app/data' ? <Data tenant={membership.tenant_id} role={membership.role} />
              : here === '/app/ontology' ? <Ontology tenant={membership.tenant_id} role={membership.role} />
              : here === '/app/api-docs' ? <ApiDocs key={window.location.search} tenant={membership.tenant_id} role={membership.role} />
              : here === '/app/members' ? <Members tenant={membership.tenant_id} role={membership.role} me={me.sub} slug={membership.slug} onChanged={() => void refresh()} />
              : here === '/app/audit' && manager ? <Audit tenant={membership.tenant_id} />
              : here === '/app/billing' ? <Billing tenant={membership.tenant_id} role={membership.role} />
              : here === '/app/security' ? <Security tenant={membership.tenant_id} wsName={membership.name} />
              : <Overview tenant={membership.tenant_id} name={membership.name} manager={manager} canEdit={membership.role !== 'viewer'} onTour={() => setGuide(true)} />
            )}</PageGuard>}
              {kept.map((p) => (
                <div key={membership.tenant_id + p} hidden={p !== here} className="min-h-0 flex-1">
                  <PageGuard>{p === '/app/assistant' ? <Assistant tenant={membership.tenant_id} role={membership.role} active={p === here} />
                    : <Pipelines tenant={membership.tenant_id} role={membership.role} active={p === here} />}</PageGuard>
                </div>
              ))}</Suspense>}
        </main>
        <Tutorial open={guide && !inviting && !!membership} sections={menu} onClose={() => setGuide(false)} />
      </div>
    </div>
  )
}
