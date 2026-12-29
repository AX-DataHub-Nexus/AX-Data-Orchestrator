import { useCallback, useEffect, useState } from 'react'
import { api, type Connection, type Preset, type Role, type TestResult } from '../lib/api'
import { Dialog, dialogFooter } from '../lib/dialog'
import { Icon } from '../lib/icons'
import { ago, RESULT_TEXT, STATE } from '../lib/labels'
import { btn, Card, Chip, Empty, ErrorBox, PageTitle, Skeleton } from '../lib/ui'
import { type Secret, wire } from '../lib/secret'
import { SecretFields } from '../components/sources/SecretFields'
import { Mark } from '../components/sources/Mark'
import { AddDialog } from '../components/sources/AddDialog'
import { HookPanel, SshPanel } from '../components/sources/ConnectionPanels'

export function Sources({ tenant, role }: { tenant: string; role: Role }) {
  const [list, setList] = useState<Connection[] | null>(null)
  const [presets, setPresets] = useState<Preset[]>([])
  const [error, setError] = useState<unknown>(null)
  const [adding, setAdding] = useState(false)
  const [open, setOpen] = useState<string | null>(null)
  const [rotating, setRotating] = useState<Connection | null>(null)
  const [deleting, setDeleting] = useState<Connection | null>(null)
  const [delBusy, setDelBusy] = useState(false)
  const [delErr, setDelErr] = useState<unknown>(null)
  const [testing, setTesting] = useState<string | null>(null)
  const [results, setResults] = useState<Record<string, TestResult>>({})
  const canEdit = role !== 'viewer'
  const [now] = useState(() => Date.now())

  const load = useCallback(() => api<Connection[]>('/connections', { tenant }).then(setList, setError), [tenant])
  useEffect(() => {
    void load()
    api<Preset[]>('/connection-presets').then(setPresets, setError)
  }, [load])

  const presetName = (k: string) => presets.find((p) => p.key === k)?.name ?? k

  async function check(c: Connection) {
    setTesting(c.id)
    setError(null)
    try {
      const r = await api<TestResult>(`/connections/${c.id}/test`, { tenant, method: 'POST' })
      setResults((m) => ({ ...m, [c.id]: r }))
      await load()
    } catch (e) {
      setError(e)
    } finally {
      setTesting(null)
    }
  }

  return (
    <>
      <PageTitle title="데이터 연결" sub={<>연결에 쓴 키는 암호화해서 보관하고, 다시 보여 주지 않아요. <a href="/docs" target="_blank" rel="noreferrer" className="font-semibold text-primary-text underline underline-offset-2">연결 방법 보기</a></>}
        action={canEdit && <button className={btn('primary', 'md')} onClick={() => setAdding(true)}><Icon name="plus" className="size-5" />데이터 연결</button>} />
      <ErrorBox error={error} onRetry={list ? undefined : () => { setError(null); void load() }} />

      {!list ? (!error && <Card className="p-4 md:p-4"><Skeleton className="h-[72px]" count={3} /></Card>)
      : list.length === 0 ? (
        <Empty icon="plug" title="아직 연결한 데이터가 없어요"
          body={canEdit ? '처음이라면 지금 쓰는 DB나 OpenAPI 문서가 있는 서비스부터 연결해 보세요. 읽기 전용 계정이면 충분해요.' : '편집자 이상이 데이터를 연결하면 여기에 보여요.'}
          action={<>{canEdit && <button className={btn()} onClick={() => setAdding(true)}>첫 데이터 연결하기</button>}
            <a className={btn('grey')} href="/docs" target="_blank" rel="noreferrer">연결 가이드 보기</a></>} />
      ) : (
        <Card className="p-0 md:p-0">
          <ul className="divide-y divide-grey-100">
            {(list ?? []).map((c) => {
              const [label, tone] = STATE[c.state]
              const expanded = open === c.id
              const r = results[c.id]
              return (
                <li key={c.id} className="transition-colors first:rounded-t-[var(--radius-card)] last:rounded-b-[var(--radius-card)] hover:bg-grey-50/70">
                  <button className="flex min-h-16 w-full items-center gap-4 rounded-[inherit] px-5 py-3.5 text-left" aria-expanded={expanded}
                    onClick={() => setOpen(expanded ? null : c.id)}>
                    <Mark name={presetName(c.preset)} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[15px] font-semibold">{c.name}</span>
                      <span className="block truncate text-[13px] tabular-nums text-sub">
                        {presetName(c.preset)}{c.secret_hint && ` · ${c.secret_hint}`}
                        {c.secret_expires_at && ` · ${expiryText(c.secret_expires_at, now)}`}
                        {c.last_test && ` · ${ago(c.last_test.at)} 확인`}
                      </span>
                    </span>
                    <Chip tone={tone}>{label}</Chip>
                    <Icon name="chevron" className={`size-5 text-grey-400 transition-transform ${expanded ? 'rotate-90' : ''}`} />
                  </button>
                  {!expanded && tone === 'err' && (
                    <div className="-mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 px-5 pb-3.5 md:pl-[76px]">
                      <span className="text-[14px] text-err">{RESULT_TEXT[c.state]}</span>
                      {canEdit && <button className={btn('grey', 'sm')} disabled={testing === c.id} onClick={() => void check(c)}>
                        {testing === c.id ? '확인하는 중…' : '다시 확인'}</button>}
                    </div>
                  )}
                  {expanded && (
                    <div className="px-5 pb-5 md:pl-[76px]">
                      <p role="status" className={`text-[15px] font-medium ${r ? 'mb-4' : ''} ${r?.result === 'CONNECTED' ? 'text-ok' : 'text-err'}`}>
                        {r && (r.superseded ? '확인하는 동안 키가 바뀌었어요. 다시 확인해 주세요.' : RESULT_TEXT[r.result])}
                        {r?.result === 'CONNECTED' && ` · ${r.latency_ms}ms`}
                      </p>
                      <SshPanel c={c} r={r ?? c.last_test} canEdit={canEdit} tenant={tenant} onPinned={() => void check(c)} onError={setError} />
                      {c.preset === 'webhook' && <HookPanel id={c.id} waiting={(r ?? c.last_test)?.error_code === 'NET.NO_EVENTS'} />}
                      {canEdit ? (
                        <div className="flex flex-wrap gap-2">
                          <button className={btn('weak', 'sm')} disabled={testing === c.id || c.state === 'NOT_CONFIGURED'} onClick={() => void check(c)}>
                            {testing === c.id ? '확인하는 중…' : '연결 확인'}
                          </button>
                          {c.auth_type !== 'none' && <button className={btn('grey', 'sm')} onClick={() => setRotating(c)}>키 바꾸기</button>}
                          <button className={btn('danger', 'sm')} onClick={() => setDeleting(c)}>삭제</button>
                        </div>
                      ) : <p className="text-[14px] text-sub">뷰어는 연결을 볼 수만 있어요.</p>}
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        </Card>
      )}

      <AddDialog open={adding} presets={presets} tenant={tenant} conns={list ?? []} onClose={() => setAdding(false)}
        onDone={(id, r) => { setAdding(false); setOpen(id); setResults((m) => ({ ...m, [id]: r })); void load() }}
        />
      <RotateDialog conn={rotating} tenant={tenant} onClose={() => setRotating(null)}
        onDone={() => { const id = rotating?.id; setRotating(null); setResults((m) => { const { [id ?? '']: _, ...rest } = m; return rest }); void load() }} />
      <Dialog open={!!deleting} onClose={() => { if (!delBusy) { setDeleting(null); setDelErr(null) } }} title={`${deleting?.name ?? ''} 연결을 삭제할까요?`}>
        <p className="text-[16px] leading-relaxed text-body">저장된 키를 바로 파기해요. 되돌릴 수 없어요.</p>
        <div className="mt-4"><ErrorBox error={delErr} /></div>
        <div className={dialogFooter}>
          <button className={btn('grey', 'lg')} disabled={delBusy} onClick={() => { setDeleting(null); setDelErr(null) }}>취소</button>
          <button className={btn('danger', 'lg')} disabled={delBusy} onClick={async () => {
            setDelBusy(true)
            setDelErr(null)
            try {
              await api(`/connections/${deleting!.id}`, { tenant, method: 'DELETE' })
              setDeleting(null)
              void load()
            } catch (e) { setDelErr(e) } finally { setDelBusy(false) }
          }}>{delBusy ? '삭제하는 중…' : '삭제하기'}</button>
        </div>
      </Dialog>
    </>
  )
}

function expiryText(iso: string, now: number) {
  const days = Math.ceil((new Date(iso).getTime() - now) / 86_400_000)
  return days <= 0 ? '키 만료됨' : `키 만료 D-${days}`
}

function RotateDialog({ conn, tenant, onClose, onDone }: { conn: Connection | null; tenant: string; onClose: () => void; onDone: () => void }) {
  const [secret, setSecret] = useState<Secret>({})
  const [error, setError] = useState<unknown>(null)
  const close = () => { setSecret({}); setError(null); onClose() }
  return (
    <Dialog open={!!conn} onClose={close} title="새 키로 바꿀까요?">
      {conn && (
        <form className="grid gap-5" onSubmit={async (e) => {
          e.preventDefault()
          try {
            await api(`/connections/${conn.id}/secret`, { tenant, method: 'PUT', body: JSON.stringify({ secret: wire(secret) }) })
            setSecret({})
            onDone()
          } catch (err) { setError(err) }
        }}>
          <p className="text-[15px] leading-relaxed text-body">새 키를 저장하면 이전 키는 더 이상 쓰지 않아요. 저장한 뒤 연결을 다시 확인해 주세요.</p>
          <SecretFields auth={conn.auth_type} label="새 키" placeholder="" value={secret} onChange={setSecret} />
          <ErrorBox error={error} />
          <div className={dialogFooter}>
            <button type="button" className={btn('grey', 'lg')} onClick={close}>취소</button>
            <button className={btn('primary', 'lg')}>저장하기</button>
          </div>
        </form>
      )}
    </Dialog>
  )
}
