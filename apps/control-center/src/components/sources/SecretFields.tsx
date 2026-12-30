import { useState } from 'react'
import { type AuthType } from '../../lib/api'
import { Field, input } from '../../lib/ui'
import { type Secret } from '../../lib/secret'

function ExpiryField({ value, onChange }: { value: Secret; onChange: (s: Secret) => void }) {
  const [today] = useState(() => new Date().toLocaleDateString('sv'))
  return (
    <details className="rounded-2xl bg-grey-50 px-4 py-3">
      <summary className="mb-1 cursor-pointer text-[15px] font-semibold text-body">키 만료일 정하기 (선택)</summary>
      <Field label="키 만료일" hint="서비스에서 정한 만료일이 있으면 넣어 주세요. 그날 자정 전까지 쓰고, 지나면 쓰지 않고 파기해요.">
        <input className={input} type="date" min={today} value={value.expires ?? ''}
          onChange={(e) => onChange({ ...value, expires: e.target.value })} />
      </Field>
    </details>
  )
}

export function SecretFields({ auth, label, placeholder, value, onChange, userLabel, userHint }:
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
