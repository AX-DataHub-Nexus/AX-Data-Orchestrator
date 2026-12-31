import { useState } from 'react'
import { api, type SqlResult, type Proposal } from '../../lib/api'
import { btn, Chip, ErrorBox, input } from '../../lib/ui'

const SQL_FAIL: Record<string, string> = {
  'PERM.DENIED': '연결 계정에 이 작업 권한이 없어요. 데이터 연결 화면에서 쓰기 권한이 있는 계정으로 키를 바꿔 주세요.',
  'VAL.INVALID_INPUT': 'DB가 문장을 받아들이지 않았어요(문법, 없는 표나 열, 중복, 제약 조건). 바뀐 것은 없어요.',
  'TIMEOUT.READ': '표가 사용 중이라 기다리다 멈췄어요. 바뀐 것은 없어요.',
}

// The exact statement the server will run; the AI's own words never stand in for it.
export function SqlCard({ p, tenant, manager }: { p: Proposal; tenant: string; manager: boolean }) {
  const i = p.input as { connection_id: string; connection_name: string; sql: string; summary: string; danger: boolean }
  const [typed, setTyped] = useState('')
  const word = i.danger ? i.connection_name : '실행'  // a risky statement needs the target typed, not a habit word
  const [res, setRes] = useState<SqlResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const run = async () => {
    setBusy(true); setError(null)
    try { setRes(await api<SqlResult>(`/connections/${i.connection_id}/sql`, { tenant, method: 'POST', body: JSON.stringify({ sql: i.sql, confirm: '실행', proposal_id: p.id }) })) }
    catch (err) { setError(err) } finally { setBusy(false) }
  }
  return (
    <div className="rounded-2xl border border-grey-200 bg-white p-4">
      <p className="mb-1 flex flex-wrap items-center gap-2 text-[14px] font-semibold"><Chip tone={i.danger ? 'err' : 'blue'}>DB 변경 제안</Chip>{i.connection_name}</p>
      {i.summary && <p className="mb-2 text-[14px] text-body"><span className="text-[12px] font-semibold text-sub">AI 설명 · 검증되지 않음 </span>{i.summary}</p>}
      <code className="block whitespace-pre-wrap break-all rounded-lg bg-grey-50 px-3 py-2 text-[13px] text-grey-800">{i.sql}</code>
      {i.danger && <p id={`w-${p.id}`} className="mt-2 rounded-xl bg-err-weak px-3 py-2 text-[13px] text-err">지우기, 조건 없는 수정·삭제, 권한·함수 변경처럼 되돌리기 어려울 수 있는 문장이에요. 백업을 확인하고, 실행하려면 연결 이름 <b>{i.connection_name}</b>을 입력하세요.</p>}
      <ErrorBox error={error} />
      <div role="status">{res && (
        res.ok ? <p className="mt-3 text-[14px]"><Chip tone="ok">실행했어요</Chip> <span className="ml-1 text-sub">{res.status}{res.rowcount != null && res.rowcount >= 0 ? ` · ${res.rowcount}행` : ''}</span></p>
          : <p className="mt-3 text-[14px] text-err">{SQL_FAIL[res.error_code ?? ''] ?? '실행 중 오류가 났어요. 바뀐 것은 없어요.'}</p>
      )}</div>
      {res ? null : manager ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <label className="text-[13px] text-sub" htmlFor={`c-${p.id}`}>확인하려면 "{word}" 입력</label>
          <input id={`c-${p.id}`} className={`${input} h-9 w-40`} aria-describedby={i.danger ? `w-${p.id}` : undefined} value={typed} onChange={(e) => setTyped(e.target.value)} />
          <button className={btn(i.danger ? 'danger' : 'primary', 'sm')} disabled={typed !== word || busy} onClick={() => void run()}>{busy ? '실행 중…' : '원본 DB에 실행'}</button>
        </div>
      ) : <p className="mt-3 text-[13px] text-sub">소유자·관리자만 실행할 수 있어요.</p>}
    </div>
  )
}
