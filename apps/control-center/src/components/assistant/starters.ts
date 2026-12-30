import { api, type Catalog, type Connection, type DatasetSummary } from '../../lib/api'

export type Starter = { title: string; prompt: string; why: string; upload?: boolean }  // upload: opens the file panel, asks nothing

// Starter prompts from what is actually connected: connection states and the table purposes in each saved catalog.
const BY_PURPOSE: Record<string, (where: string) => Omit<Starter, 'why'>> = {
  order: (w) => ({ title: '월별 매출 추이 보기', prompt: `${w}의 주문 데이터로 월별 매출과 주문 수 추이를 보고 싶어요` }),
  user: (w) => ({ title: '가입자·활성 사용자 분석', prompt: `${w}의 사용자 데이터로 가입 추이와 활성 사용자를 정리해 줘` }),
  event: (w) => ({ title: '사용 패턴 정리', prompt: `${w}의 이벤트·로그로 사용 패턴과 이상 징후를 정리해 줘` }),
  product: (w) => ({ title: '상품 데이터 정리', prompt: `${w}의 상품 데이터로 카테고리별 현황을 정리해 줘` }),
  analytics: (w) => ({ title: '리포트 테이블 요약', prompt: `${w}의 집계·리포트 테이블이 무엇을 보여 주는지 요약해 줘` }),
}

// Nothing here yet: one for each reason people come, all possible without a key.
const FIRST: Starter[] = [
  { title: '환율 받아 보기', prompt: '올해 원달러 환율을 날짜별로 받고 싶어요', why: '가입이나 키 없이 바로 가져올 수 있어요' },
  { title: '엑셀·CSV 파일 정리하기', prompt: '', why: '가진 파일을 올리면 표로 만들고 문제를 찾아 드려요', upload: true },
  { title: '나라별 GDP 비교하기', prompt: '한국, 일본, 미국의 연도별 GDP를 비교하고 싶어요', why: '세계은행 공개 통계를 써요' },
  { title: '무엇이 필요한지 모르겠어요', prompt: '어떤 데이터부터 모으면 좋을지 모르겠어요. 업종별로 많이 쓰는 데이터를 추천해 줘', why: '많이 쓰는 데이터부터 골라 드려요' },
]

export async function starters(tenant: string, edit: boolean): Promise<Starter[]> {
  const first = FIRST.filter((s) => edit || !s.upload)
  // a list that cannot be read counts as empty: the first questions need nothing from it
  const [conns, sets] = await Promise.all([api<Connection[]>('/connections', { tenant }).catch(() => []), api<DatasetSummary[]>('/datasets', { tenant }).catch(() => [])])
  const out: Starter[] = []
  const newest = sets.filter((d) => d.row_count).sort((a, b) => b.created_at.localeCompare(a.created_at))[0]
  if (newest) out.push({ title: '최근 데이터 살펴보기', prompt: `'${newest.name}' 데이터가 무엇을 보여 주는지 요약해 줘`, why: newest.name })
  if (!conns.length) return [...out, ...first].slice(0, 4)
  const broken = conns.filter((c) => ['DEGRADED', 'AUTH_FAILED', 'CONNECTION_FAILED'].includes(c.state))
  if (broken.length) out.unshift({ title: '연결 문제 진단', prompt: `${broken.map((c) => c.name).join(', ')} 연결이 왜 실패하는지 점검해 줘`, why: `문제 있는 연결 ${broken.length}개` })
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
  if (sets.length) out.push({ title: '데이터셋 품질 점검', prompt: '지금 가진 데이터셋의 품질을 점검하고 개선점을 알려 줘', why: '가져온 데이터 기준' })
  return [...out, ...first].slice(0, 4)
}
