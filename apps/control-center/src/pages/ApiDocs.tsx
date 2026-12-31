import { useEffect, useState } from 'react'
import { ApiTokens } from '../components/ApiTokens'
import { api, curlExample, download, type DatasetSummary, type Role } from '../lib/api'
import { Icon } from '../lib/icons'
import { ago } from '../lib/labels'
import { appUrl, navigate } from '../lib/nav'
import { btn, Card, Chip, Empty, ErrorBox, Field, inputSm, PageTitle, Skeleton } from '../lib/ui'

// Swagger-style reference for one dataset's API, drawn from GET /datasets/{id}/openapi.json. Rendered here instead of
// Swagger UI so no third-party script runs in the console. "실행" calls the same endpoint with the signed-in session.
type Schema = { type?: string | string[]; format?: string; properties?: Record<string, Schema>; maximum?: number; default?: number }
type Param = { name: string; in: string; required?: boolean; schema: Schema }
type Op = { operationId: string; summary: string; parameters: Param[] }
type Spec = { info: { title: string; version: string; description: string }; servers: { url: string }[]; paths: Record<string, { get: Op }>; components: { schemas: { Row: Schema } } }

const typeOf = (s: Schema) => [s.type].flat().filter((t) => t && t !== 'null').join(' | ') + (s.format ? ` (${s.format})` : '')

const MAX_TEXT = 20000

// The API screen: without ?dataset, the datasets that can be read as an API and (owners, admins) the API tokens.
export function ApiDocs({ tenant, role }: { tenant: string; role: Role }) {
  const id = new URLSearchParams(window.location.search).get('dataset') ?? ''
  return id ? <DatasetApi id={id} tenant={tenant} /> : <ApiHome tenant={tenant} manager={role === 'owner' || role === 'admin'} />
}

function ApiHome({ tenant, manager }: { tenant: string; manager: boolean }) {
  const [sets, setSets] = useState<DatasetSummary[] | null>(null)
  const [error, setError] = useState<unknown>(null)
  const load = () => { setError(null); api<DatasetSummary[]>('/datasets', { tenant }).then(setSets, setError) }
  useEffect(load, [tenant])  // eslint-disable-line react-hooks/exhaustive-deps -- load reads tenant only
  useEffect(() => { if (window.location.hash === '#tokens') document.getElementById('tokens')?.scrollIntoView() }, [])
  const ready = sets?.filter((d) => d.version_id) ?? []
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <PageTitle title="API" sub="데이터셋마다 읽기 전용 API가 있어요. API 토큰을 만들어 다른 서비스나 스크립트에서 불러요." />
      <ErrorBox error={error} onRetry={sets ? undefined : load} />
      {!sets ? (!error && <Skeleton className="h-16" count={3} />) : ready.length === 0
        ? <Empty icon="code" title="API로 읽을 데이터셋이 아직 없어요" body="데이터셋을 만들고 데이터를 한 번 가져오면 여기서 API 문서를 열 수 있어요."
            action={<button className={btn('grey')} onClick={() => navigate('/app/data')}>데이터셋으로 가기</button>} />
        : <Card title={`API로 읽을 수 있는 데이터셋 ${ready.length}개`}>
            <ul className="-mx-2 divide-y divide-grey-100">
              {ready.map((d) => (
                <li key={d.id}>
                  <a href={appUrl(`/app/api-docs?dataset=${d.id}`)} onClick={(e) => { e.preventDefault(); navigate(`/app/api-docs?dataset=${d.id}`) }}
                    className="flex min-h-14 items-center gap-3 rounded-lg px-2 py-2.5 transition-colors hover:bg-grey-50">
                    <Icon name="code" className="size-4 shrink-0 text-sub" />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[15px] font-semibold text-ink">{d.name}</span>
                      <span className="block truncate text-[13px] tabular-nums text-sub">{d.row_count != null ? `${d.row_count.toLocaleString('ko-KR')}행 · ` : ''}{d.version_at ? `${ago(d.version_at)} 가져옴` : ''}</span>
                    </span>
                    <span className="shrink-0 text-[13px] font-semibold text-primary-text">API 문서</span>
                  </a>
                </li>
              ))}
            </ul>
          </Card>}
      <div id="tokens" className="scroll-mt-6">
        {manager ? <ApiTokens tenant={tenant} />
          : <p className="rounded-[var(--radius-card)] border border-grey-200 bg-white px-5 py-4 text-[14px] text-sub">API 토큰은 워크스페이스 소유자와 관리자가 만들 수 있어요.</p>}
      </div>
    </div>
  )
}

function DatasetApi({ id, tenant }: { id: string; tenant: string }) {
  const [spec, setSpec] = useState<Spec | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [limit, setLimit] = useState('10')
  const [offset, setOffset] = useState('0')
  const [tried, setTried] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [cut, setCut] = useState(false)
  useEffect(() => { if (id) api<Spec>(`/datasets/${id}/openapi.json`, { tenant }).then(setSpec, setError) }, [id, tenant])

  const [path, item] = spec ? Object.entries(spec.paths)[0] : ['', null]
  const op = item?.get
  const url = spec ? `${spec.servers[0].url}${path}` : ''
  const int = (v: string) => (/^\d+$/.test(v.trim()) ? Number(v) : NaN)
  const bad = {
    limit: !(int(limit) >= 1 && int(limit) <= 500) ? '1에서 500 사이 정수로 적어 주세요.' : undefined,
    offset: !(int(offset) >= 0) ? '0 이상의 정수로 적어 주세요.' : undefined,
  }
  const curl = curlExample(tenant, `${url}?limit=${bad.limit ? 10 : int(limit)}&offset=${bad.offset ? 0 : int(offset)}`)
  const tryIt = async () => {
    if (bad.limit || bad.offset) return
    setBusy(true); setError(null)
    try {
      const r = JSON.stringify(await api<unknown>(`/datasets/${id}/rows?limit=${int(limit)}&offset=${int(offset)}`, { tenant }), null, 2)
      setCut(r.length > MAX_TEXT); setTried(r.slice(0, MAX_TEXT))
    } catch (err) { setTried(null); setError(err) } finally { setBusy(false) }
  }

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <PageTitle title={spec?.info.title ?? 'API 문서'} sub={spec?.info.description ?? '데이터셋을 다른 서비스에서 읽는 방법'} />
      <ErrorBox error={error} />
      {!spec ? (!error && <Skeleton className="h-64" />) : op && (
        <>
          <Card title="호출 주소 목록">
            <div className="grid gap-3 text-[14px]">
              <p className="flex flex-wrap items-center gap-2 font-mono text-[13px]"><Chip tone="grey"><span className="font-mono">GET</span></Chip><span className="break-all">{url}</span></p>
              <p className="text-sub">인증: <span className="font-mono text-[13px] text-ink">Authorization: Bearer &lt;API 토큰&gt;</span> · 버전 {spec.info.version.slice(0, 8)}</p>
              <div className="flex flex-wrap gap-2">
                <button className={btn('grey', 'sm')} onClick={() => void download(`/datasets/${id}/openapi.json`, tenant, 'openapi.json').catch(setError)}><Icon name="download" />OpenAPI JSON</button>
                <button className={btn('grey', 'sm')} onClick={() => navigate('/app/api-docs#tokens')}><Icon name="key" />API 토큰 만들기</button>
                <button className={btn('grey', 'sm')} onClick={() => void navigator.clipboard.writeText(window.location.href).catch(setError)}><Icon name="link" />이 문서 주소 복사</button>
              </div>
            </div>
          </Card>
          <Card title="요청 파라미터">
            <div className="overflow-x-auto"><table className="w-full min-w-[420px] text-left text-[14px]">
              <caption className="sr-only">요청 파라미터</caption>
              <thead className="text-[12px] text-sub"><tr><th scope="col" className="py-2 font-semibold">이름</th><th scope="col" className="font-semibold">위치</th><th scope="col" className="font-semibold">형식</th><th scope="col" className="font-semibold">필수</th></tr></thead>
              <tbody className="divide-y divide-grey-100">
                {op.parameters.map((p) => (
                  <tr key={p.name}><th scope="row" className="py-2 font-mono text-[13px] font-normal">{p.name}</th><td>{p.in === 'header' ? '헤더' : '쿼리'}</td>
                    <td className="tabular-nums text-sub">{typeOf(p.schema)}{p.schema.maximum != null ? ` · 최대 ${p.schema.maximum}` : ''}{p.schema.default != null ? ` · 기본 ${p.schema.default}` : ''}</td>
                    <td>{p.required ? '예' : '아니요'}</td></tr>
                ))}
              </tbody>
            </table></div>
          </Card>
          <Card title="응답 200 · rows의 한 행">
            <div className="overflow-x-auto"><table className="w-full min-w-[420px] text-left text-[14px]">
              <caption className="sr-only">응답 행의 열과 형식</caption>
              <thead className="text-[12px] text-sub"><tr><th scope="col" className="py-2 font-semibold">열</th><th scope="col" className="font-semibold">형식</th></tr></thead>
              <tbody className="divide-y divide-grey-100">
                {Object.entries(spec.components.schemas.Row.properties ?? {}).map(([k, v]) => (
                  <tr key={k}><th scope="row" className="py-2 font-normal">{k}</th><td className="font-mono text-[13px] text-sub">{typeOf(v)}</td></tr>
                ))}
              </tbody>
            </table></div>
            <p className="mt-2 text-[13px] text-sub">{'응답: { rows: 행 목록, total: 전체 행 수, offset, version_id }'} · 여러 페이지를 읽을 땐 첫 응답의 version_id를 <code>&amp;version=</code>으로 넘기면 도중에 새 버전으로 바뀌지 않아요 · 401 토큰 없음 · 403 권한 없음 · 404 데이터 또는 버전 없음</p>
          </Card>
          <Card title="실행해 보기">
            <div className="grid gap-3">
              <form noValidate className="flex flex-wrap items-start gap-3" onSubmit={(e) => { e.preventDefault(); void tryIt() }}>
                <div className="w-36"><Field label="limit (1~500)" error={bad.limit}><input className={inputSm} type="number" min={1} max={500} inputMode="numeric" value={limit} onChange={(e) => setLimit(e.target.value)} /></Field></div>
                <div className="w-36"><Field label="offset" error={bad.offset}><input className={inputSm} type="number" min={0} inputMode="numeric" value={offset} onChange={(e) => setOffset(e.target.value)} /></Field></div>
                <button className={`${btn('primary', 'sm')} mt-[34px]`} disabled={busy || !!bad.limit || !!bad.offset}>{busy ? '부르는 중…' : '실행'}</button>
              </form>
              <pre className="overflow-x-auto rounded-lg bg-grey-50 p-3 font-mono text-[12px] leading-relaxed">{curl}</pre>
              <div role="status">{tried && <p className="text-[13px]"><Chip tone="ok">200 OK</Chip> 지금 로그인한 계정 권한으로 부른 결과예요.{cut && ' 길어서 앞 20,000자만 보여요.'}</p>}</div>
              {tried && <>
                <pre className="max-h-96 overflow-auto rounded-lg bg-grey-50 p-3 font-mono text-[12px] leading-relaxed">{tried}</pre></>}
            </div>
          </Card>
        </>
      )}
    </div>
  )
}
