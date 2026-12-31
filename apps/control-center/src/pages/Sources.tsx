import { useCallback, useEffect, useState } from 'react'
import { api, type Connection, type Preset, type Role, type TestResult } from '../lib/api'
import { Dialog, dialogFooter } from '../lib/dialog'
import { Icon } from '../lib/icons'
import { ago, resultText, STATE, usage } from '../lib/labels'
import { navigate } from '../lib/nav'
import { btn, Card, Chip, Empty, ErrorBox, Field, input, PageTitle, Skeleton } from '../lib/ui'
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
  const [open, setOpen] = useState<string | null>(() => new URLSearchParams(window.location.search).get('connection'))  // ?connection=: opened from the home map
  const [rotating, setRotating] = useState<Connection | null>(null)
  const [editing, setEditing] = useState<Connection | null>(null)
  const [deleting, setDeleting] = useState<Connection | null>(null)
  const [delBusy, setDelBusy] = useState(false)
  const [delErr, setDelErr] = useState<unknown>(null)
  const [testing, setTesting] = useState<string | null>(null)
  const [results, setResults] = useState<Record<string, TestResult>>({})
  const canEdit = role !== 'viewer'
  const [now] = useState(() => Date.now())

  const load = useCallback(() => api<Connection[]>('/connections', { tenant }).then(setList, setError), [tenant])
  const loadPresets = useCallback(() => api<Preset[]>('/connection-presets').then(setPresets, setError), [])
  useEffect(() => { void load(); void loadPresets() }, [load, loadPresets])

  const preset = (k: string) => presets.find((p) => p.key === k)
  const presetName = (k: string) => preset(k)?.name ?? k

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
      <ErrorBox error={error} onRetry={list && presets.length ? undefined : () => { setError(null); void load(); void loadPresets() }} />

      {!list ? (!error && <Card className="p-4 md:p-4"><Skeleton className="h-[72px]" count={3} /></Card>)
      : list.length === 0 ? (
        <Empty icon="plug" title="아직 연결한 데이터가 없어요"
          body={canEdit ? '환율 같은 공개 데이터는 키 없이 한 번 눌러 연결돼요. 쓰는 DB나 서비스는 읽기 전용 계정이면 충분해요.' : '편집자 이상이 데이터를 연결하면 여기에 보여요.'}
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
                  <button className="flex min-h-16 w-full items-center gap-4 rounded-[inherit] px-5 py-3 text-left max-sm:gap-3 max-sm:px-4" aria-expanded={expanded}
                    onClick={() => setOpen(expanded ? null : c.id)}>
                    <Mark name={presetName(c.preset)} />
                    <span className="min-w-0 flex-1">
                      <span className="line-clamp-2 text-[15px] font-semibold" title={c.name}>{c.name}</span>
                      <span className="block truncate text-[13px] tabular-nums text-sub max-sm:whitespace-normal">
                        {[usage(preset(c.preset)), presetName(c.preset)].filter(Boolean).join(' · ')}{c.secret_hint && ` · ${c.secret_hint}`}
                        {c.secret_expires_at && ` · ${expiryText(c.secret_expires_at, now)}`}
                        {c.last_test && ` · ${ago(c.last_test.at)} 확인`}
                      </span>
                    </span>
                    <span className="shrink-0"><Chip tone={tone}>{label}</Chip></span>
                    <Icon name="chevron" className={`size-5 shrink-0 text-grey-400 transition-transform ${expanded ? 'rotate-90' : ''}`} />
                  </button>
                  {!expanded && tone === 'err' && (
                    <div className="-mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 px-5 pb-3.5 md:pl-[76px]">
                      <span className="text-[14px] text-err">{c.preset === 'webhook_out' && c.state === 'CONNECTION_FAILED' && !c.last_test?.error_code  // its last test passed: notify.py paused it
                        ? '전송이 계속 실패해 멈췄어요. 받는 주소를 확인하고 다시 확인을 눌러 주세요.' : resultText(c.state, c.last_test?.error_code)}</span>
                      {canEdit && <button className={btn('grey', 'sm')} disabled={testing === c.id} onClick={() => void check(c)}>
                        {testing === c.id ? '확인하는 중…' : '다시 확인'}</button>}
                    </div>
                  )}
                  {expanded && (
                    <div className="px-5 pb-5 md:pl-[76px]">
                      <p role="status" className={`text-[15px] font-medium ${r ? 'mb-4' : ''} ${r?.result === 'CONNECTED' ? 'text-ok' : 'text-err'}`}>
                        {r && (r.superseded ? '확인하는 동안 키가 바뀌었어요. 다시 확인해 주세요.' : resultText(r.result, r.error_code))}
                        {r?.result === 'CONNECTED' && ` · ${r.latency_ms}ms`}
                      </p>
                      <SshPanel c={c} r={r ?? c.last_test} canEdit={canEdit} tenant={tenant} onPinned={() => void check(c)} onError={setError} />
                      {c.preset === 'webhook' && <HookPanel id={c.id} waiting={(r ?? c.last_test)?.error_code === 'NET.NO_EVENTS'} />}
                      {/* phones: one row to swipe instead of three lines of buttons */}
                      <div className="-mx-5 flex items-center gap-2 overflow-x-auto px-5 py-1 sm:mx-0 sm:flex-wrap sm:px-0">
                        {c.state === 'CONNECTED' && preset(c.preset)?.kind !== 'webhook_out' && (
                          <button className={btn('primary', 'sm')} onClick={() => navigate(`/app/data?connection=${c.id}`)}>데이터 보기</button>
                        )}
                        {canEdit ? (
                          <>
                            <button className={btn('weak', 'sm')} disabled={testing === c.id || c.state === 'NOT_CONFIGURED'} onClick={() => void check(c)}>
                              {testing === c.id ? '확인하는 중…' : '연결 확인'}
                            </button>
                            <button className={btn('grey', 'sm')} onClick={() => setEditing(c)}>정보 고치기</button>
                            {c.auth_type !== 'none' && <button className={btn('grey', 'sm')} onClick={() => setRotating(c)}>키 바꾸기</button>}
                            <button className={btn('danger', 'sm')} onClick={() => setDeleting(c)}>삭제</button>
                          </>
                        ) : <p className="text-[14px] text-sub">뷰어는 연결을 볼 수만 있어요.</p>}
                      </div>
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        </Card>
      )}

      <AddDialog open={adding} presets={presets} tenant={tenant} conns={list ?? []} onClose={() => { setAdding(false); void load() }}
        onDone={(id, r) => { setAdding(false); setOpen(id); setResults((m) => ({ ...m, [id]: r })); void load() }}
        />
      <EditDialog key={editing?.id} conn={editing} tenant={tenant} onClose={() => setEditing(null)}
        onDone={(c, moved) => {
          setEditing(null)
          if (!moved) { void load(); return }
          setResults((m) => { const { [c.id]: _, ...rest } = m; return rest })
          void load()
          if (c.state === 'NOT_CONFIGURED') setRotating(c)
          else void check(c)
        }} />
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

// The address part of a connection's config. Everything else (login, database, TLS) is set when the connection is made.
const ADDRESS: { key: string; label: string; pattern?: string }[] = [
  { key: 'endpoint', label: '주소' },
  { key: 'host', label: '호스트', pattern: '^[A-Za-z0-9](?:[A-Za-z0-9.\\-]*[A-Za-z0-9])?$' },
  { key: 'port', label: '포트', pattern: '^[0-9]{1,5}$' },
  { key: 'bucket', label: '버킷 이름', pattern: '^[a-z0-9][a-z0-9.\\-]{1,61}[a-z0-9]$' },
  { key: 'region', label: '리전', pattern: '^[a-z0-9\\-]{2,30}$' },
]

function EditDialog({ conn, tenant, onClose, onDone }: { conn: Connection | null; tenant: string; onClose: () => void; onDone: (c: Connection, moved: boolean) => void }) {
  const config = conn?.config ?? {}
  const fields = ADDRESS.filter((f) => config[f.key] != null && !(f.key === 'port' && config.srv))
  const [name, setName] = useState(conn?.name ?? '')
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(fields.map((f) => [f.key, String(config[f.key])])))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const changed = fields.filter((f) => values[f.key].trim() !== String(config[f.key]))
  // same rule as the server's: the key goes when it would be sent somewhere else. With its own endpoint, a bucket is not an address.
  const needsKey = conn?.auth_type !== 'none' && changed.some((f) => !(['bucket', 'region'].includes(f.key) && config.endpoint))
  return (
    <Dialog open={!!conn} onClose={onClose} title="연결 정보 고치기">
      {conn && (
        <form className="grid gap-5" onSubmit={async (e) => {
          e.preventDefault()
          setBusy(true); setError(null)
          try {
            const { port, ...rest } = config
            const next = { ...rest, ...(port != null && !config.srv ? { port } : {}), ...Object.fromEntries(changed.map((f) => [f.key, f.key === 'port' ? Number(values.port) : values[f.key].trim()])) }
            const c = await api<Connection>(`/connections/${conn.id}`, { tenant, method: 'PATCH', body: JSON.stringify({ name: name.trim(), ...(changed.length ? { config: next } : {}) }) })
            onDone(c, changed.length > 0)
          } catch (err) { setError(err); setBusy(false) }
        }}>
          <Field label="이름"><input className={input} value={name} onChange={(e) => setName(e.target.value)} required maxLength={100} /></Field>
          {fields.map((f) => (
            <Field key={f.key} label={f.label}>
              <input className={input} type={f.key === 'endpoint' ? 'url' : 'text'} inputMode={f.key === 'port' ? 'numeric' : undefined} spellCheck={false} required pattern={f.pattern}
                value={values[f.key]} onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))} />
            </Field>
          ))}
          {fields.length > 0 && conn.auth_type !== 'none' && (
            <p role="status" className={`rounded-2xl px-4 py-3 text-[14px] leading-relaxed ${needsKey ? 'bg-warn-weak font-medium text-warn' : 'bg-grey-50 text-body'}`}>
              {needsKey ? '저장하면 지금 키를 바로 파기해요. 키가 새 주소로 새어 나가지 않게 하려는 거예요. 저장한 다음 키를 다시 넣어 주세요.'
                : '주소를 바꾸면 키를 다시 넣어야 해요. 이름만 바꾸면 키는 그대로예요.'}
            </p>
          )}
          <ErrorBox error={error} />
          <div className={dialogFooter}>
            <button type="button" className={btn('grey', 'lg')} disabled={busy} onClick={onClose}>취소</button>
            <button className={btn('primary', 'lg')} disabled={busy || !name.trim() || (name.trim() === conn.name && !changed.length)}>{busy ? '저장하는 중…' : '저장하기'}</button>
          </div>
        </form>
      )}
    </Dialog>
  )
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
