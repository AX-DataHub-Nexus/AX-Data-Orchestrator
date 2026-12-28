import { useEffect, useState } from 'react'
import { api, curlExample, download } from '../lib/api'
import { Icon } from '../lib/icons'
import { navigate } from '../lib/nav'
import { btn, Card, Chip, Empty, ErrorBox, input, PageTitle, Skeleton } from '../lib/ui'

// Swagger-style reference for one dataset's API, drawn from GET /datasets/{id}/openapi.json. Rendered here instead of
// Swagger UI so no third-party script runs in the console. "실행" calls the same endpoint with the signed-in session.
type Schema = { type?: string | string[]; format?: string; properties?: Record<string, Schema>; maximum?: number; default?: number }
type Param = { name: string; in: string; required?: boolean; schema: Schema }
type Op = { operationId: string; summary: string; parameters: Param[] }
type Spec = { info: { title: string; version: string; description: string }; servers: { url: string }[]; paths: Record<string, { get: Op }>; components: { schemas: { Row: Schema } } }

const typeOf = (s: Schema) => [s.type].flat().filter((t) => t && t !== 'null').join(' | ') + (s.format ? ` (${s.format})` : '')

export function ApiDocs({ tenant }: { tenant: string }) {
  const id = new URLSearchParams(window.location.search).get('dataset') ?? ''
  const [spec, setSpec] = useState<Spec | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [limit, setLimit] = useState('10')
  const [offset, setOffset] = useState('0')
  const [tried, setTried] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => { if (id) api<Spec>(`/datasets/${id}/openapi.json`, { tenant }).then(setSpec, setError) }, [id, tenant])

  if (!id) return <Empty icon="code" title="API를 볼 데이터셋을 고르세요" body="데이터 화면의 데이터셋에서 'API로 쓰기'를 누르면 여기로 와요." action={<button className={btn('grey')} onClick={() => navigate('/app/data')}>데이터로 가기</button>} />
  const [path, item] = spec ? Object.entries(spec.paths)[0] : ['', null]
  const op = item?.get
  const url = spec ? `${spec.servers[0].url}${path}` : ''
  const n = (v: string, d: number) => (Number.isInteger(Number(v)) && Number(v) >= 0 ? Number(v) : d)
  const curl = curlExample(tenant, `${url}?limit=${n(limit, 10)}&offset=${n(offset, 0)}`)
  const tryIt = async () => {
    setBusy(true); setError(null)
    try {
      const r = await api<unknown>(`/datasets/${id}/rows?limit=${Math.min(Math.max(n(limit, 10), 1), 500)}&offset=${n(offset, 0)}`, { tenant })
      setTried(JSON.stringify(r, null, 2).slice(0, 20000))
    } catch (err) { setTried(null); setError(err) } finally { setBusy(false) }
  }

  return (
    <div className="grid gap-6">
      <PageTitle title={spec?.info.title ?? 'API 문서'} sub={spec?.info.description ?? '데이터셋을 다른 서비스에서 읽는 방법'} />
      <ErrorBox error={error} />
      {!spec ? <Skeleton className="h-64" /> : op && (
        <>
          <Card title="엔드포인트">
            <div className="grid gap-3 text-[14px]">
              <p className="flex flex-wrap items-center gap-2 font-mono text-[13px]"><Chip tone="ok">GET</Chip><span className="break-all">{url}</span></p>
              <p className="text-sub">인증: <span className="font-mono text-[13px] text-ink">Authorization: Bearer &lt;API 토큰&gt;</span> · 버전 {spec.info.version.slice(0, 8)}</p>
              <div className="flex flex-wrap gap-2">
                <button className={btn('grey', 'sm')} onClick={() => void download(`/datasets/${id}/openapi.json`, tenant, 'openapi.json').catch(setError)}><Icon name="download" />OpenAPI JSON</button>
                <button className={btn('weak', 'sm')} onClick={() => navigate('/app/billing?tab=tokens')}><Icon name="key" />API 토큰 만들기</button>
                <button className={btn('weak', 'sm')} onClick={() => void navigator.clipboard.writeText(window.location.href).catch(setError)}><Icon name="link" />이 문서 주소 복사</button>
              </div>
            </div>
          </Card>
          <Card title="요청 파라미터">
            <table className="w-full text-left text-[14px]">
              <thead className="text-[12px] text-sub"><tr><th className="py-2 font-semibold">이름</th><th className="font-semibold">위치</th><th className="font-semibold">형식</th><th className="font-semibold">필수</th></tr></thead>
              <tbody className="divide-y divide-grey-100">
                {op.parameters.map((p) => (
                  <tr key={p.name}><td className="py-2 font-mono text-[13px]">{p.name}</td><td>{p.in === 'header' ? '헤더' : '쿼리'}</td>
                    <td className="tabular-nums text-sub">{typeOf(p.schema)}{p.schema.maximum != null ? ` · 최대 ${p.schema.maximum}` : ''}{p.schema.default != null ? ` · 기본 ${p.schema.default}` : ''}</td>
                    <td>{p.required ? '예' : '아니요'}</td></tr>
                ))}
              </tbody>
            </table>
          </Card>
          <Card title="응답 200 · rows의 한 행">
            <table className="w-full text-left text-[14px]">
              <thead className="text-[12px] text-sub"><tr><th className="py-2 font-semibold">열</th><th className="font-semibold">형식</th></tr></thead>
              <tbody className="divide-y divide-grey-100">
                {Object.entries(spec.components.schemas.Row.properties ?? {}).map(([k, v]) => (
                  <tr key={k}><td className="py-2">{k}</td><td className="font-mono text-[13px] text-sub">{typeOf(v)}</td></tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-[13px] text-sub">{'응답: { rows: 행 목록, total: 전체 행 수, offset, version_id }'} · 여러 페이지를 읽을 땐 첫 응답의 version_id를 <code>&amp;version=</code>으로 넘기면 도중에 새 버전으로 바뀌지 않아요 · 401 토큰 없음 · 403 권한 없음 · 404 데이터 또는 버전 없음</p>
          </Card>
          <Card title="실행해 보기">
            <div className="grid gap-3">
              <div className="flex flex-wrap items-end gap-2">
                <label className="grid gap-1 text-[13px] font-semibold">limit<input className={`${input} w-28`} inputMode="numeric" value={limit} onChange={(e) => setLimit(e.target.value)} /></label>
                <label className="grid gap-1 text-[13px] font-semibold">offset<input className={`${input} w-28`} inputMode="numeric" value={offset} onChange={(e) => setOffset(e.target.value)} /></label>
                <button className={btn('primary', 'sm')} disabled={busy} onClick={() => void tryIt()}>{busy ? '부르는 중…' : '실행'}</button>
              </div>
              <pre className="overflow-x-auto rounded-lg bg-grey-50 p-3 font-mono text-[12px] leading-relaxed">{curl}</pre>
              {tried && <><p className="text-[13px]"><Chip tone="ok">200 OK</Chip> 지금 로그인한 계정 권한으로 부른 결과예요.</p>
                <pre className="max-h-96 overflow-auto rounded-lg bg-grey-50 p-3 font-mono text-[12px] leading-relaxed">{tried}</pre></>}
            </div>
          </Card>
        </>
      )}
    </div>
  )
}
