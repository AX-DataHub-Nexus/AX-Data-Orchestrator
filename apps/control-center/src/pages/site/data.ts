import type { IconName } from '../../lib/icons'

// Services with a preset whose protocol (PG, MySQL, SQL Server, Oracle, MongoDB, Redis, ClickHouse, Elasticsearch, S3, REST, MCP, webhooks) is verified against real servers by the test suite;
// per-service live calls are not all verified (R2, Wasabi, hosted DBs; GraphQL only against a stub: see progress.md). Protocol shown = how, not just who.
export const PG = ['PostgreSQL', 'Neon', 'Supabase', 'CockroachDB', 'YugabyteDB', 'Aiven']
export const MYSQL = ['MySQL', 'MariaDB', 'TiDB Cloud']
export const S3 = ['AWS S3', 'Cloudflare R2', 'Backblaze B2', 'Google Cloud Storage', 'Tigris', 'Storj', 'Oracle Object Storage', 'MinIO']
export const REDIS = ['Redis', 'Upstash Redis', 'Valkey', 'Aiven for Valkey']
export const CLICKHOUSE = ['ClickHouse', 'ClickHouse Cloud']
export const MONGO = ['MongoDB', 'MongoDB Atlas', 'FerretDB']
export const MSSQL = ['SQL Server', 'Azure SQL Database']
export const AI = ['Anthropic', 'OpenAI', 'Google Gemini']
export const WORK = ['GitHub', 'Notion', 'Slack', 'Stripe', 'Firecrawl', 'Bright Data']
// beta: verified only against a stub, not a real provider (GraphQL; see the note above).
export type Service = [name: string, how: string, icon: IconName, beta?: boolean]
const via = (how: string, icon: IconName) => (n: string): Service => [n, how, icon]
export const DBS: Service[] = [...PG.map(via('PostgreSQL 방식', 'db')), ...MYSQL.map(via('MySQL 방식', 'db')), ...MSSQL.map(via('SQL Server 방식', 'db')), ['Oracle Database', 'Oracle 방식', 'db'], ...MONGO.map(via('MongoDB 방식', 'db')), ...REDIS.map(via('Redis 방식', 'db')), ...CLICKHOUSE.map(via('ClickHouse HTTP', 'db')), ['Elasticsearch', 'Elasticsearch HTTP', 'db']]
export const STORAGE: Service[] = S3.map(via('S3 호환 저장소', 'box'))
export const PROTOCOLS: Service[] = [['REST API', '어떤 REST API든', 'code'], ['GraphQL', 'GraphQL over HTTP', 'code', true], ['웹훅', '서명된 이벤트 받기', 'plug'], ['MCP', 'MCP 서버 (Streamable HTTP)', 'spark']]
export const AIS: Service[] = AI.map(via('AI API', 'spark'))
export const WORKS: Service[] = WORK.map(via('REST API', 'plug'))
export const DATA: Service[] = [...DBS, ...STORAGE]
export const APIS: Service[] = [...PROTOCOLS, ...AIS, ...WORKS]
export const TOTAL = DATA.length + APIS.length

// Open data directory: mirrors apps/api-server/udcp/sources.py (name, what it holds, whether a key is needed). Update both together.
export const OPEN_DATA: { name: string; what: string; kr: boolean; keyless?: boolean }[] = [
  { name: '공공데이터포털', what: '정부·공공기관 오픈 API', kr: true },
  { name: 'KOSIS 국가통계포털', what: '인구·고용·물가 통계', kr: true },
  { name: '한국은행 ECOS', what: '금리·환율·경제지표', kr: true },
  { name: 'OpenDART', what: '기업 공시·재무제표', kr: true },
  { name: '카카오 로컬', what: '장소·주소·좌표 검색', kr: true },
  { name: '도로명주소', what: '주소 검색·정제', kr: true },
  { name: '식품안전나라', what: '식품·영양 정보', kr: true },
  { name: '기상청 API허브', what: '관측·예보·지진', kr: true },
  { name: 'World Bank', what: '국가별 개발 지표', kr: false, keyless: true },
  { name: '환율 (Frankfurter)', what: '통화별 기준 환율', kr: false, keyless: true },
  { name: '미국 노동통계국 (BLS)', what: '고용·물가 지표', kr: false, keyless: true },
  { name: 'UN Comtrade', what: '국가 간 무역 통계 (미리보기)', kr: false, keyless: true },
  { name: 'FRED', what: '미국 경제 시계열', kr: false },
  { name: 'CoinGecko', what: '암호화폐 시세', kr: false },
  { name: 'OpenWeatherMap', what: '전 세계 날씨', kr: false },
]

export const PRODUCTS = [
  { to: '/services/connect', title: '데이터 연결', desc: 'API·데이터베이스·파일 저장소를 한곳에', icon: 'plug', live: true },
  { to: '/services/agent', title: 'AI 에이전트', desc: '필요한 데이터를 말하면 출처를 찾아 연결을 제안해요', icon: 'spark', live: true },
  { to: '/services/automation', title: '데이터 가공', desc: '블록을 이어 결과 표를 만들고 CSV로 받아요', icon: 'layers', live: true },
] as const
export const LINKS = [['/integrations', '연결 서비스'], ['/docs', '연결 가이드'], ['/faq', '자주 묻는 질문'], ['/security', '보안']] as const
