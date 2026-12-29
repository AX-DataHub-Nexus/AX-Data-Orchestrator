// Operator details shown in the legal pages, the site footer and the console help links. One place for all of them.
// 운영자가 채울 값: every value in [대괄호] is a placeholder; pages show "준비 중" while any is unset (OPERATOR_DRAFT).
// The operator is an individual (no business registration), so no 사업자등록번호 / 통신판매업 lines are shown.
export const OPERATOR = {
  name: '[운영자 이름]',
  email: 'boodev0914@gmail.com',
  effective: '2026-12-30', // 약관·개인정보처리방침 시행일: update on launch day
}
export const OPERATOR_DRAFT = Object.values(OPERATOR).some((v) => v.startsWith('['))
// mailto only once the address is filled in; until then the link opens the public status/FAQ instead of a broken address
export const CONTACT_HREF = OPERATOR_DRAFT ? '/faq' : `mailto:${OPERATOR.email}`
// AUTH.ACCOUNT_BLOCKED (ADR-0018): the server's message names no address; the console adds the operator's
export const BLOCKED_MESSAGE = `보안 정책 위반으로 계정 이용이 제한되었어요. 문의: ${OPERATOR.email}`
export const STATUS_HREF = '/status' // public status page (site/Status.tsx)
