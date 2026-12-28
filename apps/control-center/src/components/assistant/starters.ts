import { api, type Catalog, type Connection } from '../../lib/api'

export type Starter = { title: string; prompt: string; why: string }

// Starter prompts from what is actually connected: connection states and the table purposes in each saved catalog.
const BY_PURPOSE: Record<string, (where: string) => Omit<Starter, 'why'>> = {
  order: (w) => ({ title: '월별 매출 추이 보기', prompt: `${w}의 주문 데이터로 월별 매출과 주문 수 추이를 보고 싶어요` }),
  user: (w) => ({ title: '가입자·활성 사용자 분석', prompt: `${w}의 사용자 데이터로 가입 추이와 활성 사용자를 정리해 줘` }),
  event: (w) => ({ title: '사용 패턴 정리', prompt: `${w}의 이벤트·로그로 사용 패턴과 이상 징후를 정리해 줘` }),
  product: (w) => ({ title: '상품 데이터 정리', prompt: `${w}의 상품 데이터로 카테고리별 현황을 정리해 줘` }),
  analytics: (w) => ({ title: '리포트 테이블 요약', prompt: `${w}의 집계·리포트 테이블이 무엇을 보여 주는지 요약해 줘` }),
}

export async function starters(tenant: string): Promise<Starter[]> {
  const conns = await api<Connection[]>('/connections', { tenant })
  if (conns.length === 0) return [
    { title: '무엇부터 연결할까요', prompt: '우리 회사에서 먼저 연결하면 좋은 데이터 소스를 추천해 줘', why: '아직 연결이 없어요' },
    { title: '공개 API로 데이터 모으기', prompt: '날씨 공개 API로 지역별 기온 데이터를 모으고 싶어요', why: '연결 없이 시작할 수 있어요' },
  ]
  const out: Starter[] = []
  const broken = conns.filter((c) => ['DEGRADED', 'AUTH_FAILED', 'CONNECTION_FAILED'].includes(c.state))
  if (broken.length) out.push({ title: '연결 문제 진단', prompt: `${broken.map((c) => c.name).join(', ')} 연결이 왜 실패하는지 점검해 줘`, why: `문제 있는 연결 ${broken.length}개` })
  // shortcut: reads at most 4 saved catalogs, enough for starter chips; move server-side if workspaces grow large
  const cats = await Promise.all(conns.slice(0, 4).map((c) => api<Catalog>(`/connections/${c.id}/catalog`, { tenant }).then((cat) => ({ c, cat }), () => null)))
  let pii = 0
  for (const x of cats) {
    if (!x) continue
    const items = x.cat.groups.flatMap((g) => g.items)
    pii += items.filter((i) => i.purpose?.traits.includes('개인정보 가능')).length
    const seen = new Set(items.map((i) => i.purpose?.key).filter(Boolean))
    for (const key of Object.keys(BY_PURPOSE)) {
      if (seen.has(key) && !out.some((o) => o.title === BY_PURPOSE[key](x.c.name).title)) out.push({ ...BY_PURPOSE[key](x.c.name), why: `${x.c.name}에서 찾았어요` })
    }
    if (x.cat.kind === 'postgres' && items.length) out.push({ title: `${x.c.name} 실제 숫자 보기`, prompt: `${x.c.name}에서 행이 가장 많은 표 5개를 조회하고 각각 무엇을 기록하는지 알려 줘`, why: '읽기 전용으로 직접 조회해요' })
    if (items.length) out.push({ title: `${x.c.name} 한눈에 요약`, prompt: `${x.c.name}에 어떤 데이터가 있고 무엇에 쓰는지 요약해 줘`, why: `항목 ${items.length}개` })
  }
  if (pii) out.push({ title: '개인정보 열 점검', prompt: '개인정보가 들어 있을 수 있는 열과 보호 방법을 정리해 줘', why: `의심 표 ${pii}개` })
  out.push({ title: '데이터셋 품질 점검', prompt: '지금 가진 데이터셋의 품질을 점검하고 개선점을 알려 줘', why: '가져온 데이터 기준' })
  return out.slice(0, 6)
}
