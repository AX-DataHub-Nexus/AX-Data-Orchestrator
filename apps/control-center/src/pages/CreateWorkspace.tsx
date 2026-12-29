import { useState } from 'react'
import { api, errorCode } from '../lib/api'
import { Icon } from '../lib/icons'
import { CONTACT_HREF } from '../lib/operator'
import { SLUG_RE, slugFrom } from '../lib/slug'
import { SetupSteps } from './Consent'
import { btn, Empty, ErrorBox, Field, input } from '../lib/ui'

// The address is drafted from the name (lib/slug) and stays editable; it becomes /app/w/<slug> and cannot change later.
export function CreateWorkspace({ onCreated }: { onCreated: (id: string) => void }) {
  const [name, setName] = useState('')
  const [slug, setSlug] = useState('')
  const [edited, setEdited] = useState(false)  // once the user types an address, the name no longer rewrites it
  const [tried, setTried] = useState(false)
  const [taken, setTaken] = useState<string | null>(null)
  const [waitlisted, setWaitlisted] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)

  const nameErr = !name.trim() ? '워크스페이스 이름을 적어 주세요.' : undefined
  const slugErr = !slug ? '주소에 쓸 이름을 적어 주세요.'
    : !/^[a-z]/.test(slug) ? '주소에 쓸 이름은 영문 소문자로 시작해 주세요.'
    : !SLUG_RE.test(slug) ? '영문 소문자·숫자·밑줄(_)로 2~41자까지 쓸 수 있어요.'
    : slug === taken ? '이미 쓰고 있는 주소예요. 다른 이름을 적어 주세요.' : undefined

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setTried(true)
    if (nameErr || slugErr) return
    setBusy(true)
    setError(null)
    try {
      const t = await api<{ id: string }>('/tenants', { method: 'POST', body: JSON.stringify({ name: name.trim(), slug }) })
      onCreated(t.id)
    } catch (err) {
      const code = errorCode(err)
      if (code === 'TENANT.SIGNUP_CLOSED') setWaitlisted(true)
      else if (code === 'CONFLICT.ALREADY_EXISTS') setTaken(slug)
      else setError(err)
      setBusy(false)
    }
  }

  if (waitlisted) {
    return (
      <Empty icon="clock" title="대기 명단에 올렸어요"
        body="지금은 초대받은 분만 워크스페이스를 만들 수 있어요. 로그인한 이메일을 대기 명단에 올렸고, 자리가 나면 메일로 알려 드려요. 대기 명단은 90일 동안만 보관해요. 팀의 초대 메일을 받았다면 그 링크로 들어와 주세요."
        action={<a className={btn('grey')} href={CONTACT_HREF}>운영자에게 문의</a>} />
    )
  }
  return (
    <div className="mx-auto grid w-full max-w-[440px] gap-8 py-2 md:py-6">
      <SetupSteps at={1} />
      <div>
      <h1 className="text-[28px] font-bold leading-snug">워크스페이스 도메인을<br />정해 주세요</h1>
      <p className="mt-3 text-[16px] text-body">이름을 적으면 주소가 자동으로 만들어져요. 팀이나 회사 이름이면 좋아요.</p>
      <form noValidate onSubmit={submit} className="mt-10 grid gap-6">
        <Field label="이름" error={tried ? nameErr : undefined}>
          <input className={input} value={name} maxLength={100} placeholder="예: 가나상사 데이터팀" autoComplete="organization"
            onChange={(e) => { setName(e.target.value); if (!edited) setSlug(e.target.value.trim() ? slugFrom(e.target.value) : '') }} />
        </Field>
        <Field label="도메인(주소)" hint="이름에서 자동으로 만들었어요. 영문 소문자·숫자·밑줄(_)만 쓸 수 있고, 만든 뒤에는 바꿀 수 없어요."
          error={tried || slug === taken ? slugErr : undefined}>
          <input className={input} value={slug} maxLength={41} spellCheck={false} autoCapitalize="off" placeholder="gana_data"
            onChange={(e) => { setSlug(e.target.value.toLowerCase()); setEdited(true) }} />
        </Field>
        {slug && !slugErr && (
          <p className="-mt-3 flex items-center gap-2 break-all text-[13px] text-sub"><Icon name="link" className="size-4 shrink-0" />
            <span>콘솔 주소: <span className="font-mono text-body">{window.location.host}/app/w/{slug}</span></span></p>
        )}
        <ErrorBox error={error} />
        <button className={`${btn('primary', 'lg')} mt-2 w-full`} disabled={busy}>{busy ? '만드는 중…' : '만들고 시작하기'}</button>
      </form>
      </div>
    </div>
  )
}
