import { day } from '../lib/labels'
import { useCallback, useEffect, useState } from 'react'
import { api, type ApiToken, type DatasetSummary } from '../lib/api'
import { Dialog, dialogFooter, useConfirm } from '../lib/dialog'
import { Select } from '../lib/select'
import { btn, CopyButton, Card, Chip, Empty, ErrorBox, Field, input, ROLE_KO, Skeleton } from '../lib/ui'

// Workspace API tokens for scripts and servers (owners and admins). The token itself is shown once, right after making it.
const SCOPE_KO: Record<string, string> = { datasets: '데이터셋', pipelines: '가공', connections: '연결', briefs: '니즈', assistant: '에이전트', ontology: '온톨로지' }

export function ApiTokens({ tenant }: { tenant: string }) {
  const [list, setList] = useState<ApiToken[] | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [form, setForm] = useState<{ name: string; role: string; days: string; scope: string; ids: string[] } | null>(null)
  const [datasets, setDatasets] = useState<DatasetSummary[]>([])
  const [made, setMade] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [ask, confirmEl] = useConfirm()
  const load = useCallback(() => api<ApiToken[]>('/api-tokens', { tenant }).then(setList, setError), [tenant])
  useEffect(() => { void load() }, [load])
  // names for 'datasets/<id>' scopes and the picker; a failure only leaves ids unnamed
  useEffect(() => { api<DatasetSummary[]>('/datasets', { tenant }).then(setDatasets, () => setDatasets([])) }, [tenant])
  const scopeLabel = (x: string) => x.startsWith('datasets/') ? (datasets.find((d) => `datasets/${d.id}` === x)?.name ?? '지운 데이터셋') : SCOPE_KO[x] ?? x
  const toggleId = (id: string) => form && setForm({ ...form, ids: form.ids.includes(id) ? form.ids.filter((x) => x !== id) : [...form.ids, id] })
  const allDatasets = !!form?.scope.split(',').includes('datasets')
  const create = async () => {
    if (busy) return // two tokens from one double click: the second secret would never be shown
    setBusy(true); setError(null)
    try {
      const t = await api<ApiToken & { token: string }>('/api-tokens', { tenant, method: 'POST', body: JSON.stringify({ name: form!.name, role: form!.role, days: Number(form!.days), scopes: form!.scope ? form!.scope.split(',') : [], dataset_ids: form!.ids }) })
      setForm(null)
      setMade(t.token)
      void load()
    } catch (err) { setError(err) } finally { setBusy(false) }
  }
  const revoke = async (id: string, name: string) => {
    if (!(await ask({ title: `'${name}' 토큰을 폐기할까요?`, body: '이 토큰을 쓰는 스크립트는 바로 멈추고, 되돌릴 수 없어요.', ok: '폐기', tone: 'danger' }))) return
    try { await api(`/api-tokens/${id}`, { tenant, method: 'DELETE' }); void load() } catch (err) { setError(err) }
  }
  const live = list?.filter((t) => !t.revoked_at && new Date(t.expires_at) > new Date()) ?? []
  const newBtn = <button className={btn()} onClick={() => setForm({ name: '', role: 'viewer', days: '90', scope: '', ids: [] })}>토큰 만들기</button>
  return (
    <>
      {confirmEl}
      <ErrorBox error={error} />
      {list === null ? <Skeleton className="h-40" count={1} /> : live.length === 0
        ? <Empty icon="key" title="API 토큰이 없어요" body="스크립트나 다른 서버가 이 워크스페이스의 API를 부를 때 써요. 토큰은 편집자나 뷰어 권한만 가질 수 있어요." action={newBtn} />
        : <Card title="API 토큰" action={newBtn}>
          <ul className="divide-y divide-grey-100">
            {live.map((t) => (
              <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 py-3 text-[15px]">
                <span className="min-w-0"><b>{t.name}</b><span className="ml-2 font-mono text-[13px] text-sub">{t.prefix}…</span>
                  <span className="block text-[13px] text-sub">{day(t.expires_at)}까지 · {t.last_used_at ? `마지막 사용 ${day(t.last_used_at)}` : '아직 안 씀'}</span></span>
                <span className="flex items-center gap-2">
                  <Chip tone="grey">{ROLE_KO[t.role]}</Chip>
                  {t.scopes && <Chip tone="blue">{t.scopes.map(scopeLabel).join('·')}만</Chip>}
                  <button className={btn('grey', 'sm')} aria-label={`폐기: ${t.name}`} onClick={() => void revoke(t.id, t.name)}>폐기</button>
                </span>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-[13px] text-sub">요청 헤더에 <code className="font-mono">Authorization: Bearer 토큰</code>을 넣어요. 만든 사람이 워크스페이스를 나가면 그 토큰도 멈춰요.</p>
          <p className="mt-1 text-[13px] text-sub">토큰은 데이터를 읽고, 편집 토큰은 새로고침·올리기·가공 실행·니즈 등록만 할 수 있어요. 연결과 키, 저장한 파이프라인은 바꿀 수 없어요.</p>
        </Card>}
      <Dialog open={!!form} onClose={() => setForm(null)} title="API 토큰 만들기">
        {form && <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); void create() }}>
          <Field label="이름" hint="어디에 쓰는 토큰인지 알아보기 쉽게 적어요.">
            <input className={input} required maxLength={60} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="예: 매일 밤 적재 스크립트" />
          </Field>
          <Select label="권한" value={form.role} onChange={(v) => setForm({ ...form, role: v })}
            options={[{ value: 'viewer', label: ROLE_KO.viewer, hint: '읽기만 해요' }, { value: 'editor', label: '편집자', hint: '연결·데이터셋을 만들고 바꿔요' }]} />
          <Select label="쓸 수 있는 곳" value={form.scope} onChange={(v) => setForm({ ...form, scope: v })}
            options={[{ value: '', label: form.ids.length ? '고른 데이터셋만' : '토큰으로 쓸 수 있는 API 전체' },
              { value: 'datasets', label: '데이터셋만', hint: form.ids.length ? '데이터셋을 고르면 쓸 수 없어요' : '목록·행·내보내기', disabled: form.ids.length > 0 },
              { value: 'datasets,pipelines', label: '데이터셋과 데이터 가공', hint: form.ids.length ? '데이터셋을 고르면 쓸 수 없어요' : undefined, disabled: form.ids.length > 0 },
              { value: 'connections', label: form.ids.length ? '연결과 고른 데이터셋' : '연결만' },
              { value: 'ontology', label: form.ids.length ? '온톨로지와 고른 데이터셋' : '온톨로지만', hint: '게시한 객체와 관계 읽기' }]} />
          {datasets.length > 0 && (
            <fieldset className="grid gap-2" disabled={allDatasets}>
              <legend className="mb-2 text-[15px] font-semibold text-body">특정 데이터셋만 (선택, 최대 20개)</legend>
              <p className="-mt-1 text-[13px] text-sub">{allDatasets ? "'데이터셋' 범위가 이미 모든 데이터셋을 포함해요. 고르려면 범위를 바꿔 주세요." : '고른 데이터셋의 행과 내보내기만 읽을 수 있어요. 데이터셋 목록은 못 봐요.'}</p>
              <div className="grid max-h-48 gap-1.5 overflow-y-auto rounded-xl border border-grey-100 p-3">
                {datasets.map((d) => (
                  <label key={d.id} className={`flex items-center gap-2 text-[14px] ${allDatasets ? 'text-sub' : 'text-body'}`}>
                    <input type="checkbox" className="size-4 accent-primary" checked={form.ids.includes(d.id)}
                      disabled={!form.ids.includes(d.id) && form.ids.length >= 20} onChange={() => toggleId(d.id)} />
                    <span className="min-w-0 truncate">{d.name}</span>
                  </label>
                ))}
              </div>
            </fieldset>
          )}
          <Select label="유효 기간" value={form.days} onChange={(v) => setForm({ ...form, days: v })}
            options={[['30', '30일'], ['90', '90일'], ['365', '1년']].map(([value, label]) => ({ value, label }))} />
          <div className={dialogFooter}>
            <button type="button" className={btn('grey')} onClick={() => setForm(null)}>취소</button>
            <button className={btn()} disabled={busy || !form.name.trim()}>만들기</button>
          </div>
          <ErrorBox error={error} />
        </form>}
      </Dialog>
      <Dialog open={!!made} onClose={() => setMade(null)} title="토큰을 복사해 두세요">
        <p className="text-[15px] text-body">이 창을 닫으면 다시 볼 수 없어요. 비밀번호처럼 안전한 곳에 보관하세요.</p>
        <code className="mt-3 block break-all rounded-xl border border-grey-200 bg-grey-50 p-4 font-mono text-[14px]">{made}</code>
        <div className={dialogFooter}>
          <CopyButton key={made} text={made ?? ''} />
          <button className={btn()} onClick={() => setMade(null)}>다 했어요</button>
        </div>
      </Dialog>
    </>
  )
}
