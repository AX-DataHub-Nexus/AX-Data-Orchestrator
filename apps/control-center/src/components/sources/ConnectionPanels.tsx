import { api, type Connection, type TestResult } from '../../lib/api'
import { btn, CopyButton } from '../../lib/ui'

// Inbound webhook: the address the sender posts to (same origin as the console's API).
export function HookPanel({ id, waiting }: { id: string; waiting: boolean }) {
  const url = `${location.origin}/api/v1/hooks/${id}`
  return (
    <div className="mb-4 grid gap-1.5 rounded-2xl bg-grey-50 px-4 py-3 text-[14px] leading-relaxed">
      <p className="font-semibold">받는 주소</p>
      <p className="text-sub">보내는 서비스에 이 주소와 서명 비밀값을 넣어 주세요. JSON 본문의 HMAC-SHA256을 <code>X-Hub-Signature-256: sha256=…</code> 헤더로 보내야 받아요.</p>
      <div className="flex items-start gap-2">
        <code className="min-w-0 flex-1 break-all rounded-xl bg-white px-3 py-2 font-mono text-[12px]">{url}</code>
        <CopyButton text={url} size="sm" />
      </div>
      {waiting && <p className="text-sub">아직 받은 이벤트가 없어요. 보내는 쪽에서 테스트 이벤트를 보내 보세요.</p>}
    </div>
  )
}

// SSH tunnel (ADR-0012 §1): our public key for the bastion, and the bastion fingerprint a person confirms once.
export function SshPanel({ c, r, canEdit, tenant, onPinned, onError }: { c: Connection; r: TestResult | null; canEdit: boolean; tenant: string; onPinned: () => void; onError: (e: unknown) => void }) {
  const ssh = c.config.ssh as { host: string; port: number; user: string; public_key?: string; host_key?: string } | undefined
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
          <p className="text-sub">중계 서버(배스천)의 <code>/home/{ssh.user}/.ssh/authorized_keys</code>에 이 한 줄을 넣어 주세요. 개인키는 Nexus 밖으로 나가지 않아요.</p>
          <div className="flex items-start gap-2">
            <code className="min-w-0 flex-1 break-all rounded-xl bg-white px-3 py-2 font-mono text-[12px]">{ssh.public_key}</code>
            <CopyButton key={ssh.public_key} text={ssh.public_key} size="sm" />
          </div>
        </div>
      ) : <p className="text-sub">키를 다시 넣으면 새 공개키를 만들어 드려요.</p>}
      {ssh.host_key && !seen && <p className="text-sub">고정한 배스천 지문: <code className="break-all">{ssh.host_key}</code></p>}
      {seen && (
        <div className={`grid gap-2 rounded-xl px-3 py-2 ${changed ? 'bg-err-weak' : 'bg-white'}`}>
          <p>{changed ? '중계 서버의 지문(식별값)이 저장된 값과 달라요. 서버를 바꾸지 않았다면 연결하지 마세요. 바꾸기는 소유자·관리자만 할 수 있어요.' : '처음 연결하는 배스천이에요. 아래 지문이 서버의 지문과 같은지 확인해 주세요.'}</p>
          <code className="break-all font-mono text-[12px]">{seen}</code>
          <p className="text-[13px] text-sub">배스천에서 <code>ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub</code>로 확인할 수 있어요.</p>
          {canEdit && <button type="button" className={btn(changed ? 'danger' : 'primary', 'sm')} onClick={() => void pin()}>{changed ? '새 지문으로 바꾸기' : '지문이 같아요, 고정하기'}</button>}
        </div>
      )}
    </div>
  )
}
