import type { AiModels, Connection, ConnState, DatasetSummary, Preset } from './api'
import type { Tone } from './ui'

export const STATE: Record<ConnState, [string, Tone]> = {
  NOT_CONFIGURED: ['키 입력 필요', 'grey'], CONFIGURED: ['확인 전', 'grey'], CONNECTED: ['연결됨', 'ok'],
  DEGRADED: ['불안정', 'warn'], AUTH_FAILED: ['키가 맞지 않음', 'err'], PERMISSION_DENIED: ['권한 부족', 'err'],
  RATE_LIMITED: ['요청 한도 초과', 'warn'], TIMEOUT: ['응답 없음', 'warn'], CONNECTION_FAILED: ['연결 실패', 'err'],
  DISABLED: ['꺼짐', 'grey'],
}

export const RESULT_TEXT: Record<ConnState, string> = {
  CONNECTED: '연결됐어요.', AUTH_FAILED: '키가 맞지 않아요. 키를 다시 확인해 주세요.',
  PERMISSION_DENIED: '키는 맞지만 권한이 부족해요. 키의 권한 범위를 확인해 주세요.',
  RATE_LIMITED: '요청이 너무 많다고 해요. 잠시 후 다시 확인해 주세요.', TIMEOUT: '응답이 오지 않았어요. 잠시 후 다시 확인해 주세요.',
  CONNECTION_FAILED: '서비스에 연결하지 못했어요. 주소와 설정을 확인해 주세요.', DEGRADED: '연결이 불안정해요.',
  CONFIGURED: '아직 확인하지 않았어요.', NOT_CONFIGURED: '키를 입력해 주세요.', DISABLED: '꺼져 있어요.',
}

// Where the error code says more than the state: what is wrong and what to do about it.
const CODE_TEXT: Record<string, string> = {
  'AUTH.KEY_FORMAT': '키가 온전하지 않은 것 같아요. 일부가 빠졌거나 다른 글자가 섞였을 수 있어요. 발급 화면에서 키 전체를 다시 복사해 넣어 주세요.',
  // data.go.kr answers a wrong key and a missing approval with the same code 30
  'AUTH.KEY_OR_APPROVAL': '키를 받아 주지 않았어요. 둘 중 하나예요. 이 데이터의 활용신청이 아직 승인되지 않았거나, 키가 잘못 복사됐어요. 승인 상태를 먼저 보고, 승인돼 있다면 키를 다시 복사해 넣어 주세요.',
  'PERM.NOT_APPROVED': '이 데이터의 활용신청 승인이 확인되지 않아요. 신청했는지, 승인이 났는지 확인해 주세요. 승인된 뒤에는 키를 다시 넣지 않고 시험하면 돼요. 그사이 키를 새로 발급받았다면 새 키를 넣어 주세요.',
  'AUTH.EXPIRED': '키의 이용 기간이 끝났어요. 발급한 곳에서 기간을 연장하거나 새 키를 받아 넣어 주세요.',
  'RATE.PROVIDER_DAILY': '제공 기관이 정한 오늘 호출 횟수를 다 썼어요. 키는 그대로 두고 내일 다시 해 주세요. 더 자주 필요하면 발급한 곳에서 한도를 늘려 달라고 신청할 수 있어요.',
}
export const resultText = (state: ConnState, code?: string | null) => CODE_TEXT[code ?? ''] ?? RESULT_TEXT[state]
export const codeText = (code?: string | null): string | undefined => CODE_TEXT[code ?? '']
// Where a person sees whether an application was approved (sign-in needed)
export const APPROVALS: Record<string, string> = { data_go_kr: 'https://www.data.go.kr/iim/api/selectAPIAcountView.do' }

export const ACTION_KO: Record<string, string> = {
  'tenant.created': '워크스페이스를 만들었어요', 'tenant.deletion_scheduled': '워크스페이스 삭제를 예약했어요', 'tenant.restored': '워크스페이스를 복구했어요', 'tenant.purged': '워크스페이스 데이터를 파기했어요', 'member.account_deleted': '멤버가 계정을 삭제했어요', 'invitation.created': '팀원을 초대했어요', 'invitation.revoked': '초대를 취소했어요',
  'member.joined': '팀원이 참여했어요', 'member.role_changed': '역할을 바꿨어요', 'member.removed': '팀원을 내보냈어요',
  'member.left': '팀원이 나갔어요', 'connection.created': '서비스를 연결했어요', 'connection.updated': '연결 설정을 바꿨어요', 'connection.ssh_host_key_pinned': 'SSH 배스천 지문을 고정했어요', 'connection.ssh_host_key_replaced': 'SSH 배스천 지문을 바꿨어요',
  'connection.deleted': '연결을 삭제했어요', 'webhook.paused': '계속 실패한 웹훅 전송을 멈췄어요', 'secret.rotated': '키를 바꿨어요', 'secret.expired': '만료된 키를 폐기했어요',
  'connection.catalog_refreshed': '표 목록을 새로 읽었어요', 'connection.tuning_started': '진단 항목 적용을 시작했어요', 'connection.tuning_applied': '진단 항목을 적용했어요', 'connection.sql_started': 'DB 변경 실행을 시작했어요', 'connection.sql_executed': 'DB 변경을 실행했어요', 'ai_key.saved': 'AI 키를 등록했어요', 'ai_key.deleted': 'AI 키를 삭제했어요',
  'assistant.message': '에이전트에게 물었어요', 'brief.created': '필요한 데이터를 정리했어요', 'research.fetched': 'API 문서를 분석했어요',
  'dataset.deleted': '데이터셋을 지웠어요', 'dataset.run_cancelled': '데이터 가져오기를 취소했어요', 'dataset.schedule_paused': '계속 실패해서 자동 새로고침을 멈췄어요', 'data.exported': '데이터를 내려받았어요', 'api_token.created': 'API 토큰을 만들었어요', 'api_token.revoked': 'API 토큰을 폐기했어요', 'credits.adjusted': '운영자가 크레딧을 조정했어요', 'credits.refunded': '크레딧을 환불했어요', 'account.blocked': '계정 이용이 제한됐어요', 'security.signal': '보안 정책에 어긋나는 요청이 감지됐어요', 'assistant.profanity': '대화에서 욕설이 감지됐어요',
  'dataset.created': '데이터셋을 만들었어요', 'dataset.ingest_queued': '데이터 가져오기를 시작했어요', 'dataset.ingested': '데이터를 가져왔어요', 'dataset.refresh_skipped': '오늘 횟수를 다 써서 결과를 새로 계산하지 못했어요', 'dataset.schedule_changed': '자동 새로고침 주기를 바꿨어요',
  'dataset.exported': '데이터를 내보냈어요', 'pipeline.created': '가공 파이프라인을 만들었어요', 'pipeline.updated': '가공 파이프라인을 고쳤어요', 'pipeline.deleted': '가공 파이프라인을 지웠어요', 'pipeline.exported': '가공 결과를 내보냈어요', 'credits.topup_started': '크레딧 충전을 시작했어요', 'credits.topped_up': '크레딧을 충전했어요', 'credits.topup_failed': '크레딧 충전이 실패했어요',
  'ontology.extract_queued': '온톨로지 초안 만들기를 시작했어요', 'ontology.extracted': '온톨로지 초안에 제안을 넣었어요', 'ontology.draft_created': '온톨로지 초안을 열었어요', 'ontology.draft_discarded': '온톨로지 초안을 버렸어요', 'ontology.published': '온톨로지를 게시했어요', 'ontology.rebound': '온톨로지가 읽는 데이터를 새로 확인했어요',
  'ontology.item_accepted': '온톨로지 제안을 승인했어요', 'ontology.item_edited': '온톨로지 제안을 고쳐서 승인했어요', 'ontology.item_rejected': '온톨로지 제안을 거절했어요', 'ontology.item_proposed': '온톨로지 제안에 대한 결정을 되돌렸어요',
  // kept for audit rows written before credits replaced subscriptions (ADR-0014)
  'tenant.suspended': '운영자가 워크스페이스를 정지했어요', 'tenant.resumed': '운영자가 워크스페이스를 다시 열었어요', 'job.cancelled': '운영자가 작업을 취소했어요',
  'billing.confirmed': '구독 결제를 마쳤어요', 'billing.renewed': '구독이 갱신됐어요', 'billing.canceled': '구독 해지를 예약했어요',
}

// the public status page's parts (GET /api/v1/status), also shown in the operator console
export const STATUS_PARTS: Record<string, [string, string]> = {
  api: ['API', '콘솔과 연동 요청을 받아요'],
  database: ['데이터베이스', '연결 설정, 데이터셋, 기록을 보관해요'],
  cache: ['캐시', '요청 한도와 알림 중복을 관리해요'],
  storage: ['파일 저장소', '가져온 데이터 원본을 보관해요'],
  worker: ['백그라운드 작업', '수집, 예약 실행, 키 만료 처리를 해요'],
}

export function ago(iso: string) {
  const s = (Date.now() - new Date(iso).getTime()) / 1000
  if (s < 60) return '방금'
  if (s < 3600) return `${Math.floor(s / 60)}분 전`
  if (s < 86400) return `${Math.floor(s / 3600)}시간 전`
  return new Date(iso).toLocaleDateString('ko-KR', { month: 'long', day: 'numeric' })
}

// the brand each AI provider is drawn with (lib/brands)
export const AI_BRAND: Record<string, string> = { anthropic: 'Anthropic', openai: 'OpenAI', gemini: 'Google Gemini', xai: 'xAI', perplexity: 'Perplexity' }

// what one message costs, shown next to each model in the picker
export function hint(p: AiModels['providers'][number], m: string, free?: AiModels['free']) {
  if (p.source === 'workspace') return `${p.name} · 내 키`
  // the operator's model is the product: shown as Nexus agent tokens, not as the provider behind it
  if (free && free.model === `${p.id}:${m}`) return free.left > 0 ? `Nexus 에이전트 · 이번 달 토큰 ${free.left.toLocaleString('ko-KR')}개 남음` : 'Nexus 에이전트 · 이번 달 토큰을 다 썼어요'
  const c = p.prices[m]
  return c == null ? 'Nexus 에이전트' : c === 0 ? 'Nexus 에이전트 · 무료' : `Nexus 에이전트 · ${c.toLocaleString('ko-KR')} 크레딧/건`
}

export const day = (s: string) => new Date(s).toLocaleDateString('ko-KR', { year: 'numeric', month: 'long', day: 'numeric' })

// dataset ingest job states, and connections that cannot be read yet
export const JOB: Record<string, [string, Tone]> = {
  QUEUED: ['대기 중', 'grey'], INITIALIZING: ['준비 중', 'blue'], RUNNING: ['가져오는 중', 'blue'], RETRYING: ['다시 시도 중', 'warn'],
  COMPLETED: ['완료', 'ok'], FAILED: ['실패', 'err'], CANCELLED: ['취소됨', 'grey'],
}

// what a kind of connection can give: said the same way in the add dialog and the connection list
export const usage = (p?: Preset): string => !p ? '' : p.dataset ? '데이터셋 가능' : p.kind === 'webhook_out' ? '알림 보내기' : '목록만'

export const unusable = (c: Connection) => c.state === 'NOT_CONFIGURED' || c.state === 'DISABLED'

// A cell as a number: numbers, and numeric strings with thousands separators ("1,234"); anything else is null.
export const toNum = (v: unknown) => {
  if (typeof v === 'number') return Number.isFinite(v) ? v : null
  if (typeof v !== 'string' || !/^\s*-?[\d,]*\.?\d+\s*$/.test(v)) return null
  const n = Number(v.replace(/,/g, ''))
  return Number.isFinite(n) ? n : null
}

// How fresh the last good version is. Quiet when it is on time; a chip only when it is late.
// shortcut: judged from version_at and the schedule only (the API has no auto-pause flag yet); add one when it does.
export function freshness(s: DatasetSummary, now: number): string | null {
  if (!s.version_at || s.source.upload) return null  // a file has no source to be late against
  const hours = (now - new Date(s.version_at).getTime()) / 3_600_000
  const late = s.sync_every_hours ? hours > s.sync_every_hours * 2 + 1 : hours > 24 * 7
  if (!late) return null
  const days = Math.floor(hours / 24)
  return `${days >= 1 ? `${days}일` : `${Math.floor(hours)}시간`} 전 데이터${s.sync_every_hours ? ' · 새로고침 늦어짐' : ''}`
}
