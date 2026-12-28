import { useCallback, useEffect, useState } from 'react'
import { api, type AuthType, type Connection, type Preset, type Research, type Role, type TestResult } from '../lib/api'
import { Dialog, dialogFooter } from '../lib/dialog'
import { BRANDS, LOGOS } from '../lib/brands'
import { BrandMark, Icon } from '../lib/icons'
import { ago, RESULT_TEXT, STATE } from '../lib/labels'
import { Avatar, btn, Card, Chip, EgressNote, Empty, ErrorBox, Field, input, PageTitle, Skeleton } from '../lib/ui'
import { Select } from '../lib/select'

const AUTH_KO: Record<AuthType, string> = { api_key: 'API 키 (헤더)', bearer: 'Bearer 토큰', basic: '아이디와 비밀번호', oauth2: 'OAuth 2.0 (클라이언트 자격 증명)', none: '인증 없음' }

export function Sources({ tenant, role }: { tenant: string; role: Role }) {
  const [list, setList] = useState<Connection[] | null>(null)
  const [presets, setPresets] = useState<Preset[]>([])
  const [error, setError] = useState<unknown>(null)
  const [adding, setAdding] = useState(false)
  const [open, setOpen] = useState<string | null>(null)
  const [rotating, setRotating] = useState<Connection | null>(null)
  const [deleting, setDeleting] = useState<Connection | null>(null)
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
      <PageTitle title="데이터 연결" sub={<>연결에 쓴 키는 암호화해서 보관하고, 다시 보여 주지 않아요. <a href="/docs" target="_blank" rel="noreferrer" className="font-semibold text-primary-text hover:underline">연결 방법 보기</a></>}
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
                  {expanded && (
                    <div className="px-5 pb-5 md:pl-[76px]">
                      {r && (
                        <p role="status" className={`mb-4 text-[15px] font-medium ${r.result === 'CONNECTED' ? 'text-ok' : 'text-err'}`}>
                          {r.superseded ? '확인하는 동안 키가 바뀌었어요. 다시 확인해 주세요.' : RESULT_TEXT[r.result]}
                          {r.result === 'CONNECTED' && ` · ${r.latency_ms}ms`}
                        </p>
                      )}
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
      <Dialog open={!!deleting} onClose={() => setDeleting(null)} title={`${deleting?.name ?? ''} 연결을 삭제할까요?`}>
        <p className="text-[16px] leading-relaxed text-body">저장된 키를 바로 파기해요. 되돌릴 수 없어요.</p>
        <div className={dialogFooter}>
          <button className={btn('grey', 'lg')} onClick={() => setDeleting(null)}>취소</button>
          <button className={btn('primary', 'lg')} onClick={async () => {
            try { await api(`/connections/${deleting!.id}`, { tenant, method: 'DELETE' }) } catch (e) { setError(e) }
            setDeleting(null)
            void load()
          }}>삭제하기</button>
        </div>
      </Dialog>
    </>
  )
}

type Secret = { value?: string; username?: string; password?: string; expires?: string }

// The date input gives a local calendar day; the key counts as valid until the end of that day.
const wire = ({ expires, ...s }: Secret) => ({ ...s, ...(expires ? { expires_at: new Date(`${expires}T23:59:59`).toISOString() } : {}) })

function expiryText(iso: string, now: number) {
  const days = Math.ceil((new Date(iso).getTime() - now) / 86_400_000)
  return days <= 0 ? '키 만료됨' : `키 만료 D-${days}`
}

function ExpiryField({ value, onChange }: { value: Secret; onChange: (s: Secret) => void }) {
  const [today] = useState(() => new Date().toLocaleDateString('sv'))
  return (
    <Field label="키 만료일 (선택)" hint="서비스에서 정한 만료일이 있으면 넣어 주세요. 그날 자정 전까지 쓰고, 지나면 쓰지 않고 파기해요.">
      <input className={input} type="date" min={today} value={value.expires ?? ''}
        onChange={(e) => onChange({ ...value, expires: e.target.value })} />
    </Field>
  )
}

function SecretFields({ auth, label, placeholder, value, onChange, userLabel, userHint }:
  { auth: AuthType; label: string; placeholder: string; value: Secret; onChange: (s: Secret) => void; userLabel?: string | null; userHint?: string }) {
  const common = { className: input, autoComplete: 'off', spellCheck: false, required: true }
  if (auth === 'none') return null
  if (auth === 'oauth2') {  // sent as username/password: the server stores them as client_id/client_secret
    return (
      <>
        <Field label="클라이언트 ID"><input {...common} value={value.username ?? ''} onChange={(e) => onChange({ ...value, username: e.target.value })} /></Field>
        <Field label="클라이언트 시크릿" hint="토큰 발급에만 쓰고, 저장한 뒤에는 다시 보여 드리지 않아요."><input {...common} type="password" autoComplete="new-password" value={value.password ?? ''} onChange={(e) => onChange({ ...value, password: e.target.value })} /></Field>
        <ExpiryField value={value} onChange={onChange} />
      </>
    )
  }
  if (auth === 'basic') {
    return (
      <>
        <Field label={userLabel ?? '아이디'}><input {...common} placeholder={userHint} autoComplete="off" value={value.username ?? ''} onChange={(e) => onChange({ ...value, username: e.target.value })} /></Field>
        <Field label={userLabel ? label : '비밀번호'} hint={userLabel ? '저장한 뒤에는 다시 보여 드리지 않아요.' : undefined}><input {...common} type="password" autoComplete="new-password" value={value.password ?? ''} onChange={(e) => onChange({ ...value, password: e.target.value })} /></Field>
        <ExpiryField value={value} onChange={onChange} />
      </>
    )
  }
  return (
    <>
      <Field label={label} hint="저장한 뒤에는 다시 보여 드리지 않아요.">
        <input {...common} type="password" autoComplete="new-password" placeholder={placeholder}
          value={value.value ?? ''} onChange={(e) => onChange({ ...value, value: e.target.value })} />
      </Field>
      <ExpiryField value={value} onChange={onChange} />
    </>
  )
}

function AddDialog({ open, presets, tenant, conns, onClose, onDone }:
  { open: boolean; presets: Preset[]; tenant: string; conns: Connection[]; onClose: () => void
    onDone: (id: string, r: TestResult) => void }) {
  const [preset, setPreset] = useState<Preset | null>(null)
  const [name, setName] = useState('')
  const [auth, setAuth] = useState<AuthType>('bearer')
  const [secret, setSecret] = useState<Secret>({})
  const [cfg, setCfg] = useState({ endpoint: '', test_path: '/', header_name: 'X-API-Key', token_url: '', scope: '' })
  const [db, setDb] = useState({ host: '', port: '5432', database: '', sslmode: 'verify-full', ca_pem: '', srv: false })
  const [ssh, setSsh] = useState({ host: '', port: '22', user: '' })
  const [s3, setS3] = useState({ endpoint: '', bucket: '', region: 'ap-northeast-2' })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)

  function reset() { setPreset(null); setSecret({}); setError(null); setBusy(false) }
  function pick(p: Preset) {
    const d = p.defaults ?? {}
    setPreset(p); setName(p.name); setAuth(p.auth[0]); setSecret({})
    setDb({ host: '', port: d.port ? String(d.port) : '', database: '', sslmode: d.sslmode ?? 'verify-full', ca_pem: '', srv: !!d.srv })
    setSsh({ host: '', port: '22', user: '' })
    setS3({ endpoint: d.endpoint ?? '', bucket: '', region: d.region ?? 'us-east-1' })
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!preset) return
    setBusy(true)
    setError(null)
    try {
      const config = ['webhook', 'sample'].includes(preset.kind) ? {}
        : preset.kind === 's3'
        ? { bucket: s3.bucket, region: s3.region, ...(s3.endpoint ? { endpoint: s3.endpoint } : {}) }
        : preset.kind !== 'http'
        ? { host: db.host, ...(db.srv ? {} : { port: Number(db.port) }), sslmode: db.sslmode, ...(preset.kind === 'mongodb' ? { srv: db.srv } : {}), ...(preset.kind !== 'redis' && db.database ? { database: db.database } : {}), ...(db.ca_pem.trim() ? { ca_pem: db.ca_pem } : {}), ...(preset.kind === 'postgres' && ssh.host ? { ssh: { host: ssh.host, port: Number(ssh.port), user: ssh.user } } : {}) }
        : preset.custom
          ? { endpoint: cfg.endpoint, test_path: cfg.test_path, ...(auth === 'api_key' ? { header_name: cfg.header_name } : {}), ...(auth === 'oauth2' ? { token_url: cfg.token_url, scope: cfg.scope } : {}) }
          : preset.endpoint_only ? { endpoint: cfg.endpoint } : {}
      const c = await api<Connection>('/connections', { tenant, method: 'POST', body: JSON.stringify({
        preset: preset.key, name, auth_type: auth, config, ...(auth !== 'none' ? { secret: wire(secret) } : {}) }) })
      setSecret({})
      const r = await api<TestResult>(`/connections/${c.id}/test`, { tenant, method: 'POST' })
      reset()
      onDone(c.id, r)
    } catch (err) {
      setError(err)
      setBusy(false)
    }
  }

  const groups = [...new Set(presets.map((p) => p.category))]
  return (
    <Dialog open={open} onClose={() => { reset(); onClose() }} title={preset ? `${preset.name} 연결` : '어떤 서비스를 연결할까요?'}>
      {!preset ? (
        <div className="-mx-3">
          {presets.filter((p) => p.custom).map((p) => (
            <div key={p.key} className="mb-3">
              <p className="px-3 pb-1 text-[13px] font-semibold text-sub">REST API</p>
              <button onClick={() => pick(p)} className="flex w-full items-center gap-3.5 rounded-2xl px-3 py-3 text-left hover:bg-grey-50">
                <Mark name={p.name} />
                <span className="min-w-0 flex-1">
                  <span className="block text-[16px] font-semibold">{p.name}</span>
                  <span className="block text-[13px] text-sub">주소와 인증 키로 어떤 REST API든 연결해요. OpenAPI(Swagger) 문서가 있으면 자동으로 채워요.</span>
                </span>
                <Icon name="chevron" className="size-5 text-grey-400" />
              </button>
            </div>
          ))}
          {groups.filter((g) => presets.some((p) => p.category === g && !p.custom)).map((g) => (
            <div key={g} className="mb-3">
              <p className="px-3 pb-1 text-[13px] font-semibold text-sub">{g}</p>
              {presets.filter((p) => p.category === g && !p.custom).map((p) => (
                <button key={p.key} onClick={() => pick(p)} className="flex w-full items-center gap-3.5 rounded-2xl px-3 py-3 text-left hover:bg-grey-50">
                  <Mark name={p.name} /><span className="flex-1 text-[16px] font-semibold">{p.name}</span>
                  <Icon name="chevron" className="size-5 text-grey-400" />
                </button>
              ))}
            </div>
          ))}
        </div>
      ) : (
        <form onSubmit={submit} className="grid gap-5">
          <Field label="이름" hint="워크스페이스 안에서 이 연결을 부를 이름이에요.">
            <input className={input} value={name} onChange={(e) => setName(e.target.value)} required maxLength={100} />
          </Field>
          {preset.custom && (
            <>
              <OpenApiFill tenant={tenant} conns={conns} onFill={(d) => {
                const c = d.config as { endpoint: string; test_path: string; header_name?: string }
                setName(d.name)
                if (preset.auth.includes(d.auth_type)) setAuth(d.auth_type)
                setCfg({ ...cfg, endpoint: c.endpoint, test_path: c.test_path, header_name: c.header_name ?? cfg.header_name })
              }} />
              <Field label="API 주소" hint="https로 시작하는 기본 주소예요.">
                <input className={input} type="url" placeholder="https://api.example.com" value={cfg.endpoint}
                  onChange={(e) => setCfg({ ...cfg, endpoint: e.target.value })} required />
              </Field>
              <Field label="연결 확인에 쓸 경로" hint="키가 맞으면 200을 돌려주는 GET 경로를 적어 주세요.">
                <input className={input} value={cfg.test_path} onChange={(e) => setCfg({ ...cfg, test_path: e.target.value })} required pattern="^/.*" />
              </Field>
              <Field label="인증 방식">
                <Select size="lg" label="인증 방식" value={auth} onChange={(v) => { setAuth(v as AuthType); setSecret({}) }}
                  options={preset.auth.map((a) => ({ value: a, label: AUTH_KO[a] }))} />
              </Field>
              {auth === 'oauth2' && (
                <>
                  <Field label="토큰 발급 주소" hint="https로 시작하는 토큰 엔드포인트예요. 발급받은 토큰은 메모리에만 두고 만료 전에 다시 받아요.">
                    <input className={input} type="url" placeholder="https://auth.example.com/oauth/token" value={cfg.token_url} onChange={(e) => setCfg({ ...cfg, token_url: e.target.value })} required />
                  </Field>
                  <Field label="범위 (선택)" hint="공백으로 구분해요. 비우면 보내지 않아요.">
                    <input className={input} value={cfg.scope} onChange={(e) => setCfg({ ...cfg, scope: e.target.value })} pattern="^[A-Za-z0-9_.:/ -]*$" />
                  </Field>
                </>
              )}
              {auth === 'api_key' && (
                <Field label="키를 넣을 헤더 이름">
                  <input className={input} value={cfg.header_name} onChange={(e) => setCfg({ ...cfg, header_name: e.target.value })} required pattern="^[A-Za-z0-9-]+$" />
                </Field>
              )}
            </>
          )}
          {preset.endpoint_only && (
            <>
              <Field label="서비스 주소" hint="https로 시작하는 주소예요. 연결 확인 방법은 정해져 있어요.">
                <input className={input} type="url" placeholder={preset.hints?.endpoint || 'https://api.example.com'} value={cfg.endpoint}
                  onChange={(e) => setCfg({ ...cfg, endpoint: e.target.value })} required />
              </Field>
              {preset.auth.length > 1 && (
                <Field label="인증 방식">
                  <Select size="lg" label="인증 방식" value={auth} onChange={(v) => { setAuth(v as AuthType); setSecret({}) }}
                    options={preset.auth.map((a) => ({ value: a, label: AUTH_KO[a] }))} />
                </Field>
              )}
            </>
          )}
          {preset.kind === 's3' && (
            <>
              <div className="grid gap-2">
                <div className="grid grid-cols-2 gap-3">
                  <Field label="버킷 이름">
                    <input className={input} value={s3.bucket} spellCheck={false} onChange={(e) => setS3({ ...s3, bucket: e.target.value })} required pattern="^[a-z0-9][a-z0-9.\-]{1,61}[a-z0-9]$" />
                  </Field>
                  <Field label="리전">
                    <input className={input} value={s3.region} spellCheck={false} onChange={(e) => setS3({ ...s3, region: e.target.value })} required pattern="^[a-z0-9\-]{2,30}$" />
                  </Field>
                </div>
                <p className="text-[13px] leading-relaxed text-sub">리전은 AWS가 아니면 서비스가 안내한 값을 적어 주세요.</p>
              </div>
              <Field label="엔드포인트 (선택)" hint="AWS S3면 비워 두세요. 다른 S3 호환 서비스는 기본 주소를 적어 주세요.">
                <input className={input} type="url" placeholder={preset.hints?.endpoint || 'https://s3.example.com'} value={s3.endpoint} onChange={(e) => setS3({ ...s3, endpoint: e.target.value })} />
              </Field>
            </>
          )}
          {['postgres', 'mysql', 'redis', 'clickhouse', 'mongodb', 'sqlserver', 'oracle'].includes(preset.kind) && (
            <>
              {preset.kind === 'mongodb' && (
                <label className="flex cursor-pointer items-center gap-3 rounded-2xl bg-grey-50 px-4 py-3 text-[15px] text-body">
                  <input type="checkbox" className="size-5 accent-[var(--color-primary)]" checked={db.srv} onChange={(e) => setDb({ ...db, srv: e.target.checked })} />
                  <span><span className="font-semibold">mongodb+srv 주소</span> · 클러스터 주소만 넣으면 DNS로 서버와 포트를 찾아요.</span>
                </label>
              )}
              <div className="grid gap-2">
              {/* one row, same label and input heights; the hint sits under the whole row so the columns stay aligned */}
              <div className={db.srv ? 'grid' : 'grid grid-cols-[1fr_8rem] gap-3'}>
                <Field label="호스트">
                  <input className={input} placeholder={preset.hints?.host || 'db.example.com'} value={db.host} spellCheck={false}
                    onChange={(e) => setDb({ ...db, host: e.target.value })} required pattern="^[A-Za-z0-9](?:[A-Za-z0-9.\-]*[A-Za-z0-9])?$" />
                </Field>
                {!db.srv && (
                  <Field label="포트">
                    <input className={input} inputMode="numeric" value={db.port} onChange={(e) => setDb({ ...db, port: e.target.value })} required pattern="^[0-9]{1,5}$" />
                  </Field>
                )}
              </div>
              <p className="text-[13px] leading-relaxed text-sub">{db.srv ? '예: cluster0.xxxxx.mongodb.net' : '데이터베이스 서버 주소와 포트예요.'}</p>
              </div>
              {preset.kind !== 'redis' && (
                <Field label={preset.kind === 'mongodb' ? '인증 데이터베이스 (선택)' : ['clickhouse', 'sqlserver'].includes(preset.kind) ? '데이터베이스 이름 (선택)' : preset.kind === 'oracle' ? '서비스 이름' : '데이터베이스 이름'}
                  hint={preset.kind === 'mongodb' ? '사용자를 만든 데이터베이스예요. 비워 두면 admin으로 확인해요.' : preset.kind === 'clickhouse' ? '비워 두면 default 데이터베이스로 확인해요.' : preset.kind === 'sqlserver' ? '비워 두면 master로 확인해요. Azure SQL은 데이터베이스 이름을 넣어 주세요.' : undefined}>
                  <input className={input} value={db.database} spellCheck={false} placeholder={preset.kind === 'mongodb' ? 'admin' : preset.kind === 'clickhouse' ? 'default' : preset.kind === 'sqlserver' ? 'master' : undefined}
                    onChange={(e) => setDb({ ...db, database: e.target.value })} required={!['clickhouse', 'mongodb', 'sqlserver'].includes(preset.kind)} maxLength={63} />
                </Field>
              )}
              <Field label="보안 연결" hint={preset.kind === 'redis' || preset.kind === 'mongodb' ? '로그인과 ping만 보내고, 데이터는 읽거나 바꾸지 않아요.' : preset.kind === 'clickhouse' ? 'SELECT 1만 보내고, 데이터는 읽거나 바꾸지 않아요.' : '읽기 전용으로 로그인만 확인하고, 데이터는 바꾸지 않아요.'}>
                <Select size="lg" label="보안 연결" value={db.sslmode} onChange={(v) => setDb({ ...db, sslmode: v })} options={[
                  { value: 'verify-full', label: '인증서까지 확인 (권장)' },
                  ...(preset.kind === 'postgres' ? [{ value: 'require', label: '암호화만' }] : []),
                  { value: 'disable', label: '암호화 안 함', hint: '허용된 내부 주소만' }]} />
              </Field>
              {preset.kind === 'postgres' && (
                <details className="rounded-2xl bg-grey-50 px-4 py-3" open={!!ssh.host}>
                  <summary className="cursor-pointer text-[15px] font-semibold text-body">사설망 DB라면: SSH 서버(배스천)를 거쳐 연결 (선택)</summary>
                  <p className="mt-2 text-[13px] leading-relaxed text-sub">위 주소는 배스천에서 본 DB 주소예요(예: 10.0.1.5). 저장하면 Nexus 전용 공개키를 보여 드려요. 비밀번호 방식 SSH는 쓰지 않아요.</p>
                  <div className="mt-2 grid gap-2 sm:grid-cols-[1fr_96px_1fr]">
                    <Field label="배스천 주소"><input className={input} value={ssh.host} spellCheck={false} placeholder="bastion.example.com" onChange={(e) => setSsh({ ...ssh, host: e.target.value })} pattern="^[A-Za-z0-9](?:[A-Za-z0-9.\-]*[A-Za-z0-9])?$" /></Field>
                    <Field label="포트"><input className={input} inputMode="numeric" value={ssh.port} onChange={(e) => setSsh({ ...ssh, port: e.target.value })} required={!!ssh.host} pattern="^[0-9]{1,5}$" /></Field>
                    <Field label="SSH 사용자"><input className={input} value={ssh.user} spellCheck={false} placeholder="nexus" onChange={(e) => setSsh({ ...ssh, user: e.target.value })} required={!!ssh.host} pattern="^[a-z_][a-z0-9_.\-]*$" maxLength={32} /></Field>
                  </div>
                </details>
              )}
              {db.sslmode !== 'disable' && preset.kind !== 'clickhouse' && (
                <details className="rounded-2xl bg-grey-50 px-4 py-3">
                  <summary className="cursor-pointer text-[15px] font-semibold text-body">자체 CA 인증서 (선택)</summary>
                  <p className="mt-2 text-[13px] leading-relaxed text-sub">서비스가 자체 CA를 쓰면 콘솔에서 받은 CA 인증서(PEM)를 붙여 넣으세요. 공개 정보라 키처럼 숨기지 않아요.</p>
                  <textarea className={`${input} mt-2 h-28 py-3 font-mono text-[12px]`} spellCheck={false} placeholder="-----BEGIN CERTIFICATE-----"
                    value={db.ca_pem} onChange={(e) => setDb({ ...db, ca_pem: e.target.value })} maxLength={6000} />
                </details>
              )}
            </>
          )}
          {preset.note && <p className="rounded-2xl bg-grey-50 px-4 py-3 text-[14px] leading-relaxed text-body">{preset.note}</p>}
          {!['http', 'webhook', 'sample'].includes(preset.kind) && <p className="rounded-2xl bg-grey-50 px-4 py-3 text-[14px] leading-relaxed text-body"><EgressNote /></p>}
          <SecretFields auth={auth} label={preset.key_label} placeholder={preset.key_placeholder} value={secret} onChange={setSecret} userLabel={preset.user_label} userHint={preset.hints?.user || undefined} />
          {preset.signup_url && (
            <p className="text-[14px]">
              <a href={preset.signup_url} target="_blank" rel="noopener noreferrer" className="font-semibold text-primary-text hover:underline">키 발급받기 ↗</a>
              {preset.approval && <span className="ml-2 text-[13px] text-sub">승인: {preset.approval}</span>}
            </p>
          )}
          {preset.docs_url && (
            <a href={preset.docs_url} target="_blank" rel="noreferrer" className="w-fit text-[14px] font-semibold text-primary-text hover:underline">
              {preset.kind !== 'http' ? '연결 설정 안내' : '키는 어디서 받나요?'}
            </a>
          )}
          <ErrorBox error={error} />
          <div className={dialogFooter}>
            <button type="button" className={btn('grey', 'lg')} onClick={() => setPreset(null)}>이전</button>
            <button className={btn('primary', 'lg')} disabled={busy}>{busy ? '연결 확인 중…' : '저장하고 연결 확인'}</button>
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

// The service's real logo where we have one (lib/brands.ts), otherwise the plain initial.
function Mark({ name }: { name: string }) {
  if (name === 'REST API') return <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-primary-weak text-primary"><Icon name="code" className="size-5" /></span>
  return BRANDS[name] || LOGOS[name] ? <BrandMark name={name} /> : <Avatar text={name} />
}

// OpenAPI research (docs/architecture/12) inside the REST form: read a spec and fill endpoint, test path, auth and name.
function OpenApiFill({ tenant, conns, onFill }: { tenant: string; conns: Connection[]; onFill: (d: NonNullable<Research['connection_draft']>) => void }) {
  const [url, setUrl] = useState('')
  const [result, setResult] = useState<Research | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const run = async () => {
    if (!/^https?:\/\//.test(url)) return
    setBusy(true)
    setError(null)
    try {
      const r = await api<Research>('/research/openapi', { tenant, method: 'POST', body: JSON.stringify({ url }) })
      setResult(r)
      if (r.connection_draft) onFill(r.connection_draft)
    } catch (err) { setError(err); setResult(null) } finally { setBusy(false) }
  }
  const draft = result?.connection_draft
  const already = draft && conns.some((c) => c.config.endpoint === draft.config.endpoint)
  return (
    <details className="rounded-2xl bg-grey-50 px-4 py-3" open={!!result}>
      <summary className="cursor-pointer text-[15px] font-semibold text-body">OpenAPI(Swagger) 문서로 자동 채우기</summary>
      <p className="mt-2 text-[13px] leading-relaxed text-sub">문서 주소를 넣으면 API 주소, 확인 경로, 인증 방식을 채우고 조회할 수 있는 엔드포인트를 보여 드려요.</p>
      <div className="mt-2 flex gap-2">
        <input className={`${input} min-w-0 flex-1`} type="url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://example.com/openapi.json"
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); void run() } }} />
        <button type="button" className={btn('grey', 'lg')} disabled={busy || !url} onClick={() => void run()}>{busy ? '읽는 중…' : '분석'}</button>
      </div>
      <div className="mt-2"><ErrorBox error={error} /></div>
      {result && (
        <div className="mt-3 grid gap-2">
          <p className="text-[15px] font-bold">{result.title || '제목 없음'} <span className="text-[13px] font-medium text-sub">{result.version}</span></p>
          <p className="text-[13px] text-sub">{result.base_url ?? '서버 주소를 찾지 못했어요'} · 조회 엔드포인트 {result.operation_count}개</p>
          {result.auth.schemes.filter((x) => x.note).map((x) => <p key={x.auth_type} className="text-[13px] text-warn">{x.note}</p>)}
          {draft ? <p className="text-[13px] text-sub">{already ? '이 주소는 이미 연결돼 있어요.' : '아래 칸을 채웠어요. 키를 넣고 저장하면 바로 연결을 확인해요.'}</p>
            : <p className="text-[13px] text-warn">자동으로 채울 수 없는 문서예요. 아래 칸을 직접 채워 주세요.</p>}
          <ul className="grid max-h-60 gap-1.5 overflow-y-auto">
            {result.operations.slice(0, 30).map((o) => (
              <li key={o.path} className="rounded-xl bg-white px-3 py-2">
                <p className="flex flex-wrap items-center gap-2">
                  <code className="break-all text-[13px] font-semibold">GET {o.path}</code>
                  {o.path === result.best_for_brief && <Chip tone="ok">니즈에 가장 맞음</Chip>}
                  {!o.ready && <Chip>필수 값 필요</Chip>}
                  {o.pagination.length > 0 && <Chip tone="blue">페이지 나눔</Chip>}
                </p>
                {o.summary && <p className="mt-0.5 text-[13px] text-sub">{o.summary}</p>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </details>
  )
}

// SSH tunnel (ADR-0012 §1): our public key for the bastion, and the bastion fingerprint a person confirms once.
// Inbound webhook: the address the sender posts to (same origin as the console's API).
function HookPanel({ id, waiting }: { id: string; waiting: boolean }) {
  const url = `${location.origin}/api/v1/hooks/${id}`
  const [copied, setCopied] = useState(false)
  return (
    <div className="mb-4 grid gap-1.5 rounded-2xl bg-grey-50 px-4 py-3 text-[14px] leading-relaxed">
      <p className="font-semibold">받는 주소</p>
      <p className="text-sub">보내는 서비스에 이 주소와 서명 비밀값을 넣어 주세요. JSON 본문의 HMAC-SHA256을 <code>X-Hub-Signature-256: sha256=…</code> 헤더로 보내야 받아요.</p>
      <div className="flex items-start gap-2">
        <code className="min-w-0 flex-1 break-all rounded-xl bg-white px-3 py-2 font-mono text-[12px]">{url}</code>
        <button type="button" className={btn('grey', 'sm')} onClick={() => { void navigator.clipboard.writeText(url); setCopied(true) }}>{copied ? '복사됨' : '복사'}</button>
      </div>
      {waiting && <p className="text-sub">아직 받은 이벤트가 없어요. 보내는 쪽에서 테스트 이벤트를 보내 보세요.</p>}
    </div>
  )
}

function SshPanel({ c, r, canEdit, tenant, onPinned, onError }: { c: Connection; r: TestResult | null; canEdit: boolean; tenant: string; onPinned: () => void; onError: (e: unknown) => void }) {
  const ssh = c.config.ssh as { host: string; port: number; user: string; public_key?: string; host_key?: string } | undefined
  const [copied, setCopied] = useState(false)
  if (!ssh) return null
  const seen = r?.ssh_fingerprint
  const changed = r?.error_code === 'NET.SSH_HOST_KEY_CHANGED'
  const pin = async () => {
    try { await api(`/connections/${c.id}/ssh-host-key`, { tenant, method: 'PUT', body: JSON.stringify({ fingerprint: seen, replace: changed }) }); onPinned() } catch (e) { onError(e) }
  }
  return (
    <div className="mb-4 grid gap-3 rounded-2xl bg-grey-50 px-4 py-3 text-[14px] leading-relaxed">
      <p className="font-semibold">SSH 터널 · {ssh.user}@{ssh.host}:{ssh.port}</p>
      {ssh.public_key ? (
        <div className="grid gap-1.5">
          <p className="text-sub">배스천의 <code>/home/{ssh.user}/.ssh/authorized_keys</code>에 이 한 줄을 넣어 주세요. 개인키는 Nexus 밖으로 나가지 않아요.</p>
          <div className="flex items-start gap-2">
            <code className="min-w-0 flex-1 break-all rounded-xl bg-white px-3 py-2 font-mono text-[12px]">{ssh.public_key}</code>
            <button type="button" className={btn('grey', 'sm')} onClick={() => { void navigator.clipboard.writeText(ssh.public_key!); setCopied(true) }}>{copied ? '복사됨' : '복사'}</button>
          </div>
        </div>
      ) : <p className="text-sub">키를 다시 넣으면 새 공개키를 만들어 드려요.</p>}
      {ssh.host_key && !seen && <p className="text-sub">고정한 배스천 지문: <code className="break-all">{ssh.host_key}</code></p>}
      {seen && (
        <div className={`grid gap-2 rounded-xl px-3 py-2 ${changed ? 'bg-err-weak' : 'bg-white'}`}>
          <p>{changed ? '배스천 지문이 고정한 것과 달라요. 서버를 바꾸지 않았다면 연결하지 마세요. 바꾸기는 소유자·관리자만 할 수 있어요.' : '처음 연결하는 배스천이에요. 아래 지문이 서버의 지문과 같은지 확인해 주세요.'}</p>
          <code className="break-all font-mono text-[12px]">{seen}</code>
          <p className="text-[13px] text-sub">배스천에서 <code>ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub</code>로 확인할 수 있어요.</p>
          {canEdit && <button type="button" className={btn(changed ? 'danger' : 'primary', 'sm')} onClick={() => void pin()}>{changed ? '새 지문으로 바꾸기' : '지문이 같아요, 고정하기'}</button>}
        </div>
      )}
    </div>
  )
}
