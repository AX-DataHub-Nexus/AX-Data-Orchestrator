import { type FieldSpec } from '../../lib/api'

const NUM = new Set(['integer', 'number', 'numeric', 'bigint', 'int', 'int4', 'int8', 'float8', 'double precision', 'real', 'decimal', 'smallint'])

// English column-name words -> plain Korean, so suggestions read like a request, not a schema. Unknown words: no label.
const WORD: Record<string, string> = {
  primary: '', value: '금액', val: '값', amount: '금액', amt: '금액', price: '가격', cost: '비용', sales: '매출', revenue: '매출',
  net: '순', gross: '총', wgt: '중량', weight: '중량', qty: '수량', quantity: '수량', volume: '물량', count: '건수', cnt: '건수',
  total: '합계', avg: '평균', fob: '본선인도', cif: '운임포함', date: '날짜', dt: '날짜', day: '일', month: '월', year: '연도', yr: '연도',
  period: '기간', ref: '기준', reporter: '신고국', partner: '상대국', partner2: '경유국', country: '국가', region: '지역', city: '도시',
  area: '지역', item: '품목', cmd: '품목', commodity: '품목', product: '상품', category: '분류', kind: '품종', type: '유형', desc: '이름',
  name: '이름', nm: '이름', flow: '거래 구분', market: '시장', unit: '단위', rank: '순위', rate: '비율', ratio: '비율', pct: '비율',
  temp: '기온', order: '주문', customer: '고객', user: '사용자', status: '상태', grade: '등급', origin: '원산지', trade: '거래', import: '수입',
  export: '수출', indicator: '지표', population: '인구', gdp: 'GDP', mot: '운송수단', customs: '세관', alt: '보조', last: '최근', first: '처음',
}

const SKIP = /(^|_)(id|code|cd|seq|no|key|uuid|is|has|flag|estimated|aggr(level)?|level|typecode|classification)$|^(is|has)[A-Z_]|Code$|Id$/i

const hasHangul = (x: string) => /[가-힣]/.test(x)

function label(name: string): string | null {
  if (hasHangul(name)) return name
  const words = name.replace(/([a-z0-9])([A-Z])/g, '$1 $2').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean)
  if (!words.length || words.some((w) => !(w in WORD))) return null
  const ko = words.map((w) => WORD[w]).filter(Boolean)
  return ko.length ? [...new Set(ko)].join(' ').replace('순 중량', '순중량').replace('총 중량', '총중량') : null
}

const METRIC = [/value|amount|amt|sales|revenue|금액|매출/i, /price|cost|가격|비용/i, /wgt|weight|qty|quantity|volume|수량|물량|중량/i]

const metricRank = (n: string) => { const i = METRIC.findIndex((r) => r.test(n)); return i < 0 ? 9 : i }

// 이/가: by whether the last Hangul syllable has a final consonant
const ga = (w: string) => { const c = w.charCodeAt(w.length - 1) - 0xac00; return w + (c >= 0 && c < 11172 && c % 28 ? '이' : '가') }

// Requests that fit the chosen data, from its column profile (types, distinct counts, personal-data flags), worded for
// people rather than schemas. Local and free: nothing is sent anywhere to make them.
export function suggest(fields: FieldSpec[]): string[] {
  const usable = fields.filter((f) => String(f.type) !== 'boolean' && !SKIP.test(f.name)).map((f) => ({ ...f, ko: label(f.name) }))
    .filter((f): f is FieldSpec & { ko: string } => !!f.ko)
  const isNum = (f: FieldSpec) => NUM.has(String(f.type).toLowerCase())
  const yearish = (f: FieldSpec) => /year|yr|연도|년도/i.test(f.name)
  const timeish = (f: FieldSpec) => yearish(f) || /period|month|기간|월$/i.test(f.name)
  const num = usable.filter((f) => isNum(f) && !timeish(f)).sort((a, b) => metricRank(a.name) - metricRank(b.name))
  const date = usable.find((f) => f.format === 'date' || /timestamp|date/i.test(String(f.type)))
  const year = usable.find(yearish)
  const cats = usable.filter((f) => !isNum(f) && f !== date && !timeish(f) && !f.pii && (f.distinct == null || (f.distinct > 1 && f.distinct <= 60)))
  const c0 = cats.find((f) => /desc|name|nm|이름|명$/i.test(f.name)) ?? cats[0]
  const cat = c0 && { ...c0, ko: c0.ko.replace(/ 이름$/, '') }  // "신고국 이름별" reads as "신고국별"
  const pii = fields.filter((f) => f.pii)
  const out: string[] = []
  if (cat && num[0]) out.push(`${cat.ko}별 ${num[0].ko} 합계를 큰 순으로 보여 줘`)
  if (date && num[0]) out.push(`월별 ${num[0].ko} 추이를 보여 줘`)
  else if (year && num[0]) out.push(`연도별 ${num[0].ko} 추이를 보여 줘`)
  if (date) out.push('최근 30일 데이터만 남겨 줘')
  if (cat && num[1]) out.push(`${cat.ko}별 ${num[1].ko} 평균을 보여 줘`)
  if (pii.length) out.push('개인정보(이메일·전화번호 등) 열은 빼 줘')
  if (num[0]) out.push(`${ga(num[0].ko)} 큰 상위 10개만 보여 줘`)
  if (fields.some((f) => (f.null_rate ?? 0) > 0.2)) out.push('빈 값이 많은 행은 빼 줘')
  return out.slice(0, 5)
}
