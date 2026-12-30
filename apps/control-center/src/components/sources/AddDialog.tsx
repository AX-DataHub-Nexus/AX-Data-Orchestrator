import { useState } from 'react'
import { api, type AuthType, type Connection, type Preset, type Research, type TestResult } from '../../lib/api'
import { connectionFor, freeName, oneClick } from '../../lib/connect'
import { Dialog, dialogFooter } from '../../lib/dialog'
import { btn, Chip, EgressNote, Empty, ErrorBox, Field, input, inputMd } from '../../lib/ui'
import { usage } from '../../lib/labels'
import { Select } from '../../lib/select'
import { type Secret, wire } from '../../lib/secret'
import { SecretFields } from './SecretFields'
import { Mark } from './Mark'

const AUTH_KO: Record<AuthType, string> = { api_key: 'API 키 (헤더)', bearer: 'Bearer 토큰', basic: '아이디와 비밀번호', oauth2: 'OAuth 2.0 (클라이언트 자격 증명)', none: '키 없이 사용' }

// a dataset can be made from it, or only its list can be seen: the server decides (presets.py dataset_from)
const Kind = ({ p }: { p: Preset }) => <Chip tone={p.dataset ? 'blue' : 'grey'}>{usage(p)}</Chip>

export function AddDialog({ open, presets, tenant, conns, onClose, onDone }:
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
  const [going, setGoing] = useState<string | null>(null)  // the one-press source being connected
  const [error, setError] = useState<unknown>(null)
  const [made, setMade] = useState<string | null>(null)  // saved, but its test call failed: only the test is tried again
  const [q, setQ] = useState('')

  function reset() { setPreset(null); setSecret({}); setError(null); setBusy(false); setGoing(null); setMade(null); setQ('') }
  function pick(p: Preset) {
    const d = p.defaults ?? {}
    setPreset(p); setName(p.name); setAuth(p.auth[0]); setSecret({})
    setDb({ host: '', port: d.port ? String(d.port) : '', database: '', sslmode: d.sslmode ?? 'verify-full', ca_pem: '', srv: !!d.srv })
    setSsh({ host: '', port: '22', user: '' })
    setS3({ endpoint: d.endpoint ?? '', bucket: '', region: d.region ?? 'us-east-1' })
  }

  // a public source: nothing to fill in, so the press is the whole job. Already connected: the same one is checked again.
  async function connectNow(p: Preset) {
    if (going) return
    setGoing(p.key); setError(null)
    let id: string | null = null
    try {
      const c = await connectionFor(tenant, { preset: p.key, name: p.name, auth_type: 'none', config: {} }, true)
      id = c.id
      const t = await api<TestResult>(`/connections/${id}/test`, { tenant, method: 'POST' })
      reset()
      onDone(id, t)
    } catch (err) {
      if (id) { pick(p); setMade(id) }
      setGoing(null)
      setError(err)
    }
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!preset) return
    setBusy(true)
    setError(null)
    let id = made
    try {
      const config = ['webhook', 'sample'].includes(preset.kind) ? {}
        : preset.kind === 's3'
        ? { bucket: s3.bucket, region: s3.region, ...(s3.endpoint ? { endpoint: s3.endpoint } : {}) }
        : preset.kind !== 'http'
        ? { host: db.host, ...(db.srv ? {} : { port: Number(db.port) }), sslmode: db.sslmode, ...(preset.kind === 'mongodb' ? { srv: db.srv } : {}), ...(preset.kind !== 'redis' && db.database ? { database: db.database } : {}), ...(db.ca_pem.trim() ? { ca_pem: db.ca_pem } : {}), ...(preset.kind === 'postgres' && ssh.host ? { ssh: { host: ssh.host, port: Number(ssh.port), user: ssh.user } } : {}) }
        : preset.custom
          ? { endpoint: cfg.endpoint, test_path: cfg.test_path, ...(auth === 'api_key' ? { header_name: cfg.header_name } : {}), ...(auth === 'oauth2' ? { token_url: cfg.token_url, scope: cfg.scope } : {}) }
          : preset.endpoint_only ? { endpoint: cfg.endpoint } : {}
      id ??= (await api<Connection>('/connections', { tenant, method: 'POST', body: JSON.stringify({
        preset: preset.key, name: freeName(name.trim() || preset.name, conns.map((c) => c.name)), auth_type: auth, config, ...(auth !== 'none' ? { secret: wire(secret) } : {}) }) })).id
      setSecret({})
      const r = await api<TestResult>(`/connections/${id}/test`, { tenant, method: 'POST' })
      reset()
      onDone(id, r)
    } catch (err) {
      setMade(id)
      setError(err)
      setBusy(false)
    }
  }

  const word = q.trim().toLowerCase()
  const found = presets.filter((p) => `${p.name} ${p.category} ${p.description ?? ''}`.toLowerCase().includes(word))
  const quick = found.filter(oneClick), shown = found.filter((p) => !oneClick(p))
  const groups = [...new Set(shown.map((p) => p.category))]
  // what the service works without: asked only when opened
  const dbOptional = !!preset && ['clickhouse', 'mongodb', 'sqlserver'].includes(preset.kind)
  const dbName = (
    <Field label={preset?.kind === 'mongodb' ? '인증 데이터베이스' : preset?.kind === 'oracle' ? '서비스 이름' : '데이터베이스 이름'}
      hint={preset?.kind === 'mongodb' ? '사용자를 만든 데이터베이스예요. 비워 두면 admin으로 확인해요.' : preset?.kind === 'clickhouse' ? '비워 두면 default 데이터베이스로 확인해요.' : preset?.kind === 'sqlserver' ? '비워 두면 master로 확인해요. Azure SQL은 데이터베이스 이름을 넣어 주세요.' : undefined}>
      <input className={input} value={db.database} spellCheck={false} placeholder={preset?.kind === 'mongodb' ? 'admin' : preset?.kind === 'clickhouse' ? 'default' : preset?.kind === 'sqlserver' ? 'master' : undefined}
        onChange={(e) => setDb({ ...db, database: e.target.value })} required={!dbOptional} maxLength={63} />
    </Field>
  )
  const endpoint = (
    <Field label="엔드포인트" hint="AWS S3면 비워 두세요. 다른 S3 호환 서비스는 기본 주소를 적어 주세요.">
      <input className={input} type="url" placeholder={preset?.hints?.endpoint || 'https://s3.example.com'} value={s3.endpoint} onChange={(e) => setS3({ ...s3, endpoint: e.target.value })} />
    </Field>
  )
  return (
    <Dialog open={open} onClose={() => { reset(); onClose() }} title={preset ? `${preset.name} 연결` : '어떤 서비스를 연결할까요?'}>
      {!preset ? (
        <div className="-mx-3">
          <div className="mb-4 grid gap-2 px-3">
            <input className={inputMd} type="search" aria-label="서비스 찾기" placeholder="서비스 이름으로 찾기" value={q} onChange={(e) => setQ(e.target.value)} />
            <p className="text-[13px] leading-relaxed text-sub">'데이터셋 가능'은 데이터를 가져와 가공할 수 있어요. '목록만'은 연결을 확인하고 무엇이 있는지만 봐요.</p>
          </div>
          {presets.length > 0 && !found.length && <Empty icon="plug" title="찾는 서비스가 없어요" body="찾기 칸을 비우고 맨 위의 REST API를 고르면 주소를 직접 넣어 연결할 수 있어요." />}
          {!!error && <div className="mb-3 px-3"><ErrorBox error={error} /></div>}
          {quick.length > 0 && (
            <div className="mb-3">
              <p className="px-3 pb-1 text-[13px] font-semibold text-sub">키 없이 바로 연결 · 누르면 끝나요</p>
              {quick.map((p) => (
                <button key={p.key} disabled={!!going} aria-busy={going === p.key} onClick={() => void connectNow(p)} className="flex w-full items-center gap-3.5 rounded-2xl px-3 py-3 text-left hover:bg-grey-50 disabled:opacity-60">
                  <Mark name={p.name} />
                  <span className="min-w-0 flex-1">
                    <span className="block text-[16px] font-semibold">{p.name}</span>
                    {p.description && <span className="line-clamp-1 text-[13px] text-sub">{p.description}</span>}
                  </span>
                  <Chip tone="ok">{going === p.key ? '연결하는 중…' : '바로 연결'}</Chip>
                </button>
              ))}
            </div>
          )}
          {shown.filter((p) => p.custom).map((p) => (
            <div key={p.key} className="mb-3">
              <p className="px-3 pb-1 text-[13px] font-semibold text-sub">REST API</p>
              <button onClick={() => pick(p)} className="flex w-full items-center gap-3.5 rounded-2xl px-3 py-3 text-left hover:bg-grey-50">
                <Mark name={p.name} />
                <span className="min-w-0 flex-1">
                  <span className="block text-[16px] font-semibold">{p.name}</span>
                  <span className="block text-[13px] text-sub">주소와 인증 키로 어떤 REST API든 연결해요. OpenAPI(Swagger) 문서가 있으면 자동으로 채워요.</span>
                </span>
                <Kind p={p} />
              </button>
            </div>
          ))}
          {groups.filter((g) => shown.some((p) => p.category === g && !p.custom)).map((g) => (
            <div key={g} className="mb-3">
              <p className="px-3 pb-1 text-[13px] font-semibold text-sub">{g}</p>
              {shown.filter((p) => p.category === g && !p.custom).map((p) => (
                <button key={p.key} onClick={() => pick(p)} className="flex w-full items-center gap-3.5 rounded-2xl px-3 py-3 text-left hover:bg-grey-50">
                  <Mark name={p.name} /><span className="min-w-0 flex-1 text-[16px] font-semibold">{p.name}</span>
                  <Kind p={p} />
                </button>
              ))}
            </div>
          ))}
        </div>
      ) : made ? (
        <form onSubmit={submit} className="grid gap-5">
          <p className="text-[16px] leading-relaxed text-body">'{name}' 연결은 저장했어요. 연결 확인만 끝나지 않았으니 다시 확인해 주세요.</p>
          <ErrorBox error={error} />
          <div className={dialogFooter}>
            <button type="button" className={btn('grey', 'lg')} disabled={busy} onClick={() => { reset(); onClose() }}>나중에</button>
            <button className={btn('primary', 'lg')} disabled={busy}>{busy ? '연결 확인 중…' : '다시 확인'}</button>
          </div>
        </form>
      ) : (
        <form onSubmit={submit} className="grid gap-5">
          {preset.custom && (
            <>
              <Field label="이름" hint="워크스페이스 안에서 이 연결을 부를 이름이에요.">
                <input className={input} value={name} onChange={(e) => setName(e.target.value)} maxLength={100} />
              </Field>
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
              {preset.hints?.endpoint && endpoint}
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
              {preset.kind !== 'redis' && !dbOptional && dbName}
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
          {(!preset.custom || auth === 'oauth2') && (
            <details className="rounded-2xl bg-grey-50 px-4 py-3">
              <summary className="cursor-pointer text-[15px] font-semibold text-body">선택 항목</summary>
              <div className="mt-3 grid gap-4">
                {!preset.custom && (
                  <Field label="이름" hint="워크스페이스 안에서 이 연결을 부를 이름이에요.">
                    <input className={input} value={name} onChange={(e) => setName(e.target.value)} maxLength={100} />
                  </Field>
                )}
                {dbOptional && dbName}
                {preset.kind === 's3' && !preset.hints?.endpoint && endpoint}
                {preset.custom && auth === 'oauth2' && (
                  <Field label="범위" hint="공백으로 구분해요. 비우면 보내지 않아요.">
                    <input className={input} value={cfg.scope} onChange={(e) => setCfg({ ...cfg, scope: e.target.value })} pattern="^[A-Za-z0-9_.:/ -]*$" />
                  </Field>
                )}
              </div>
            </details>
          )}
          {preset.signup_url && (
            <p className="text-[14px]">
              <a href={preset.signup_url} target="_blank" rel="noopener noreferrer" className="font-semibold text-primary-text hover:underline">키 발급받기 ↗</a>
              {preset.approval && <span className="ml-2 text-[13px] text-sub">승인: {preset.approval}</span>}
            </p>
          )}
          {preset.docs_url && !(preset.kind === 'http' && auth === 'none') && (
            <a href={preset.docs_url} target="_blank" rel="noreferrer" className="w-fit text-[14px] font-semibold text-primary-text hover:underline">
              {preset.kind !== 'http' ? '연결 설정 안내' : '키는 어디서 받나요?'}
            </a>
          )}
          <ErrorBox error={error} />
          <div className={dialogFooter}>
            <button type="button" className={btn('grey', 'lg')} onClick={() => setPreset(null)}>이전</button>
            <button className={btn('primary', 'lg')} disabled={busy}>{busy ? '연결 확인 중…' : auth === 'none' ? '연결하기' : '저장하고 연결 확인'}</button>
          </div>
        </form>
      )}
    </Dialog>
  )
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
          {draft ? <p className="text-[13px] text-sub">{already ? '이 주소는 이미 연결돼 있어요.' : draft.auth_type === 'none' ? '아래 칸을 채웠어요. 키가 필요 없으니 연결하기만 누르면 돼요.' : '아래 칸을 채웠어요. 키를 넣고 저장하면 바로 연결을 확인해요.'}</p>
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
