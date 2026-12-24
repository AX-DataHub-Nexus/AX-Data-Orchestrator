import { useEffect, useState, type ReactNode } from 'react'
import { Icon } from '../../lib/icons'
import { EgressNote } from '../../lib/ui'
import { Link, SiteShell, type SiteProps } from './Shell'

// Connection guide. Every statement here matches what the connectors actually do (apps/api-server/udcp/*probe.py,
// browse.py, presets.py); update both together.
type Doc = { id: string; group: string; title: string; body: ReactNode }

const Code = ({ children }: { children: string }) => (
  <pre className="no-scrollbar my-3 overflow-x-auto rounded-xl bg-grey-800 px-4 py-3 text-[13px] leading-relaxed text-grey-50"><code>{children}</code></pre>
)
const H = ({ children }: { children: ReactNode }) => <h3 className="mb-2 mt-6 text-[16px] font-bold">{children}</h3>
const P = ({ children }: { children: ReactNode }) => <p className="my-2 text-[15px] leading-relaxed text-body">{children}</p>
const L = ({ items }: { items: ReactNode[] }) => (
  <ul className="my-2 grid gap-1.5 text-[15px] leading-relaxed text-body">
    {items.map((x, i) => <li key={i} className="flex gap-2"><span className="mt-2.5 size-1 shrink-0 rounded-full bg-grey-400" /><span className="min-w-0">{x}</span></li>)}
  </ul>
)
const Fields = ({ rows }: { rows: [string, ReactNode][] }) => (
  <dl className="my-3 grid overflow-hidden rounded-xl border border-grey-100 text-[14px] sm:grid-cols-[180px_minmax(0,1fr)]">
    {rows.map(([k, v]) => (
      <div key={k} className="contents">
        <dt className="border-b border-grey-100 bg-grey-50 px-4 py-2.5 font-semibold">{k}</dt>
        <dd className="min-w-0 break-words border-b border-grey-100 px-4 py-2.5 text-body">{v}</dd>
      </div>
    ))}
  </dl>
)
const Note = ({ children }: { children: ReactNode }) => (
  <p className="my-3 rounded-xl bg-primary-weak px-4 py-3 text-[14px] leading-relaxed text-primary-text">{children}</p>
)

const DB_FIELDS = (port: string, extra: [string, ReactNode][] = []): [string, ReactNode][] => [
  ['호스트', '서버 주소. 예: db.example.com (http:// 같은 앞부분은 빼고)'],
  ['포트', port],
  ['데이터베이스', '읽을 데이터베이스 이름'],
  ['사용자 / 비밀번호', '아래에서 만든 읽기 전용 계정'],
  ...extra,
]

const DOCS: Doc[] = [
  { id: 'before', group: '시작하기', title: '연결 전에 준비할 것', body: <>
    <P>어떤 데이터를 연결하든 순서는 같아요. 계정을 만들고, 접속을 허용하고, 데이터 연결 화면에 값을 넣은 뒤 연결 확인을 누르면 끝이에요.</P>
    <L items={[
      <><b>읽기 전용 계정을 따로 만드세요.</b> 운영 중인 관리자 계정을 그대로 쓰지 마세요. 아래 각 항목에 계정을 만드는 명령을 적어 뒀어요.</>,
      <><b>방화벽에서 Nexus 서버를 허용하세요.</b> 클라우드 DB는 대부분 허용한 IP만 접속을 받아요. <EgressNote /></>,
      <><b>암호화 연결을 켜 두세요.</b> 기본값은 '인증서까지 확인'이에요. 자세한 내용은 <a className="font-semibold text-primary-text" href="#tls">암호화 옵션</a>을 보세요.</>,
    ]} />
    <H>입력한 비밀번호는 어떻게 보관되나요</H>
    <P>저장하는 순간 암호화돼요. 저장한 뒤에는 화면에 다시 보이지 않고, 끝 몇 글자만 표시돼요. 바꾸려면 연결 카드의 '키 교체'를 쓰세요.</P>
  </> },
  { id: 'postgres', group: '데이터베이스', title: 'PostgreSQL 계열', body: <>
    <P>PostgreSQL, Neon, Supabase, Aiven, CockroachDB, YugabyteDB가 여기에 해당해요.</P>
    <Fields rows={DB_FIELDS('기본 5432 (CockroachDB 26257, YugabyteDB 5433, Aiven은 서비스마다 달라요)')} />
    <H>읽기 전용 계정 만들기</H>
    <Code>{`CREATE ROLE nexus_reader LOGIN PASSWORD '비밀번호';
GRANT CONNECT ON DATABASE mydb TO nexus_reader;
GRANT USAGE ON SCHEMA public TO nexus_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO nexus_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO nexus_reader;`}</Code>
    <P>public 말고 다른 스키마도 보려면 그 스키마 이름으로 USAGE와 SELECT를 한 번씩 더 주세요. SELECT 권한이 없는 표는 데이터셋 화면에서 열 목록이 비어 보여요.</P>
    <H>서비스별로 다른 점</H>
    <L items={[
      <><b>Supabase</b>: 직접 연결 주소는 IPv6 전용이라 Supavisor(풀러) 주소를 쓰세요. Supabase는 자체 CA를 써서 기본값이 '암호화만'이에요. 대시보드에서 CA 인증서를 받아 넣으면 인증서까지 확인해요.</>,
      <><b>Aiven, YugabyteDB</b>: 콘솔에서 받은 CA 인증서를 넣으면 인증서까지 확인해요.</>,
      <><b>Neon</b>: 대시보드의 Connection string에서 호스트만 떼어 넣으세요.</>,
    ]} />
    <Note>에이전트가 표를 만들거나 데이터를 추가·수정·삭제하게 하려면 그 작업 권한이 있는 계정으로 연결하세요. 에이전트는 SQL을 제안만 하고, 소유자·관리자가 문장을 확인하고 승인해야 실행돼요. 읽기 전용 계정이면 조회와 데이터 진단만 할 수 있어요.</Note>
  </> },
  { id: 'mysql', group: '데이터베이스', title: 'MySQL 계열', body: <>
    <P>MySQL, MariaDB, TiDB Cloud, Aiven for MySQL이 여기에 해당해요.</P>
    <Fields rows={DB_FIELDS('기본 3306 (TiDB Cloud 4000, Aiven은 서비스마다 달라요)')} />
    <H>읽기 전용 계정 만들기</H>
    <Code>{`CREATE USER 'nexus_reader'@'%' IDENTIFIED BY '비밀번호' REQUIRE SSL;
GRANT SELECT, SHOW VIEW ON mydb.* TO 'nexus_reader'@'%';`}</Code>
    <L items={[
      <>Aiven은 자체 CA를 써서 콘솔의 CA 인증서를 꼭 넣어야 해요.</>,
      <>MySQL 계열은 '암호화만' 옵션이 없어요. 인증서까지 확인하거나, 내부망에서만 암호화 없이 연결할 수 있어요.</>,
    ]} />
  </> },
  { id: 'sqlserver', group: '데이터베이스', title: 'SQL Server · Azure SQL', body: <>
    <Fields rows={DB_FIELDS('1433')} />
    <H>SQL Server</H>
    <Code>{`CREATE LOGIN nexus_reader WITH PASSWORD = '비밀번호';
USE mydb;
CREATE USER nexus_reader FOR LOGIN nexus_reader;
ALTER ROLE db_datareader ADD MEMBER nexus_reader;
GRANT VIEW DEFINITION TO nexus_reader;`}</Code>
    <H>Azure SQL Database</H>
    <P>데이터베이스 안에서 바로 사용자를 만들어요. 데이터베이스 칸을 비우면 접속이 거절되니 꼭 넣으세요.</P>
    <Code>{`-- 대상 데이터베이스에 접속한 상태에서
CREATE USER nexus_reader WITH PASSWORD = '비밀번호';
ALTER ROLE db_datareader ADD MEMBER nexus_reader;`}</Code>
    <P>Azure 포털의 서버 &gt; 네트워킹에서 Nexus 서버 IP를 방화벽 규칙에 추가하세요.</P>
  </> },
  { id: 'mongodb', group: '데이터베이스', title: 'MongoDB 계열', body: <>
    <P>MongoDB, MongoDB Atlas, FerretDB가 여기에 해당해요. 로그인은 SCRAM-SHA-256만 지원해요.</P>
    <Fields rows={DB_FIELDS('27017', [['주의', '로그인은 데이터베이스 칸에 적은 DB에서 해요. 사용자를 그 DB에 만드세요.']])} />
    <Code>{`use mydb
db.createUser({
  user: "nexus_reader",
  pwd: "비밀번호",
  roles: [{ role: "read", db: "mydb" }],
  mechanisms: ["SCRAM-SHA-256"]
})`}</Code>
    <L items={[
      <><b>Atlas</b>: mongodb+srv:// 주소에서 @ 뒤의 클러스터 주소(예: cluster0.xxxxx.mongodb.net)만 넣으세요. Network Access에 Nexus 서버 IP를 허용해야 해요.</>,
      <>Atlas의 Database Access에서 사용자를 만들 때는 권한을 대상 DB의 read로 좁혀 주세요.</>,
    ]} />
  </> },
  { id: 'redis', group: '데이터베이스', title: 'Redis · Valkey', body: <>
    <P>Redis, Valkey, Upstash Redis, Aiven for Valkey가 여기에 해당해요.</P>
    <Fields rows={[['호스트', '서버 주소'], ['포트', '기본 6379 (Aiven은 서비스마다 달라요)'], ['사용자 / 비밀번호', 'ACL 사용자. 사용자를 따로 만들지 않았다면 default']]} />
    <Code>{`ACL SETUSER nexus_reader on >비밀번호 ~* +@read +@connection +info`}</Code>
    <L items={[
      <>데이터셋 화면에는 0번 DB(db0)의 키 일부만 보여요. 다른 번호의 DB는 키 개수만 표시돼요.</>,
      <><b>Upstash</b>: 콘솔의 Endpoint와 Password를 쓰세요. TLS는 기본으로 켜져 있어요.</>,
      <><b>Aiven</b>: 인증서 확인이 실패하면 콘솔의 CA 인증서를 넣어 주세요.</>,
    ]} />
  </> },
  { id: 'clickhouse', group: '데이터베이스', title: 'ClickHouse', body: <>
    <P>ClickHouse와 ClickHouse Cloud는 HTTPS 인터페이스로 연결해요. 네이티브 포트(9000, 9440)가 아니라 HTTPS 포트를 쓰세요.</P>
    <Fields rows={DB_FIELDS('8443 (HTTPS)')} />
    <Code>{`CREATE USER nexus_reader IDENTIFIED BY '비밀번호' SETTINGS readonly = 1;
GRANT SELECT ON mydb.* TO nexus_reader;`}</Code>
    <P>ClickHouse Cloud는 콘솔의 Connect에서 HTTPS를 고르면 호스트와 포트가 나와요.</P>
  </> },
  { id: 's3', group: '파일 저장소', title: 'S3 호환 저장소', body: <>
    <P>AWS S3, Cloudflare R2, Backblaze B2, Tigris, Google Cloud Storage, Supabase Storage, Storj, Oracle Cloud, Wasabi, MinIO를 같은 방식으로 연결해요. 버킷 하나를 연결 하나로 등록해요.</P>
    <Fields rows={[
      ['엔드포인트', 'AWS S3는 비워 두세요. 나머지는 서비스가 알려 주는 S3 API 주소를 넣으세요.'],
      ['리전', 'AWS는 버킷이 있는 리전(예: ap-northeast-2). 다른 서비스는 안내된 값, 없으면 us-east-1'],
      ['버킷', '읽을 버킷 이름'],
      ['액세스 키 / 시크릿 키', '아래 권한만 준 키'],
    ]} />
    <H>필요한 권한</H>
    <P>목록을 보는 데는 ListBucket 하나면 돼요. 파일 내용을 가져오려면 GetObject도 주세요.</P>
    <Code>{`{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow", "Action": ["s3:ListBucket"], "Resource": "arn:aws:s3:::my-bucket" },
    { "Effect": "Allow", "Action": ["s3:GetObject"], "Resource": "arn:aws:s3:::my-bucket/*" }
  ]
}`}</Code>
    <L items={[
      <><b>Google Cloud Storage</b>: Cloud Storage 설정의 상호 운용성 탭에서 HMAC 키를 만드세요.</>,
      <><b>Backblaze B2</b>: 엔드포인트와 리전은 버킷 상세 화면에 나와요.</>,
      <>리전을 잘못 넣으면 '다른 리전에 있는 버킷' 오류가 나요. 버킷 상세에서 리전을 다시 확인하세요.</>,
    ]} />
  </> },
  { id: 'rest', group: 'API', title: 'REST API', body: <>
    <P>목록에 없는 API는 'REST API'로 연결해요. 기본 주소, 연결 확인에 쓸 GET 경로, 인증 방식(API 키, Bearer, Basic, 없음)을 넣으면 그 경로로 요청을 한 번 보내 응답 코드로 연결을 확인해요.</P>
    <L items={[
      <>데이터 연결 &gt; 새 연결 &gt; 맨 위 'REST API'를 고르세요.</>,
      <>OpenAPI(Swagger) 문서(JSON, YAML)가 있으면 '문서로 자동 채우기'에 주소를 넣고 '분석'을 누르세요. 기본 주소, 확인 경로, 인증 방식이 채워지고 가져올 수 있는 GET 경로가 정리돼요.</>,
      <>문서가 없으면 칸을 직접 채우세요. 키를 넣고 '저장하고 연결 확인'을 누르면 끝이에요.</>,
    ]} />
    <P>주소는 https여야 하고, 사내망이나 내부 IP 주소로는 연결할 수 없어요. OpenAPI 문서도 공개 주소여야 해요.</P>
  </> },
  { id: 'api', group: 'API', title: '서비스 API 키', body: <>
    <P>GitHub, Notion, Slack, Stripe, OpenAI, Anthropic, Gemini, Firecrawl, Bright Data는 서비스에서 발급한 키 하나로 연결해요. 연결 확인은 키로 읽기 요청을 한 번 보내 보는 방식이에요.</P>
    <L items={[
      <><b>GitHub</b>: Fine-grained token을 만들고 필요한 저장소에 읽기 권한만 주세요.</>,
      <><b>Notion</b>: 내부 통합을 만들고, 읽을 페이지마다 '연결 추가'로 통합을 초대해야 내용이 보여요.</>,
      <><b>Slack</b>: 앱을 만들어 Bot Token(xoxb-)을 쓰세요.</>,
      <><b>Stripe</b>: 제한된 키(Restricted key)에 읽기 권한만 주는 것을 권해요.</>,
    ]} />
  </> },
  { id: 'tls', group: '보안', title: '암호화 옵션', body: <>
    <Fields rows={[
      ['인증서까지 확인 (권장)', '암호화하고, 서버 인증서가 믿을 수 있는지와 주소가 맞는지까지 확인해요. 자체 CA를 쓰는 서비스는 CA 인증서를 넣어 주세요.'],
      ['암호화만', 'PostgreSQL 계열에만 있어요. 암호화는 하지만 서버가 진짜인지는 확인하지 않아요.'],
      ['암호화 안 함', '허용된 내부 주소에서만 쓸 수 있어요. 인터넷을 거치는 연결에는 쓰지 마세요.'],
    ]} />
  </> },
]


// One page per group; the sidebar moves between pages and lists the sections of the current one.
const SECTIONS = [
  { path: '/docs', group: '시작하기', title: '시작하기', sub: '연결하기 전에 준비할 계정과 순서를 정리했어요.' },
  { path: '/docs/databases', group: '데이터베이스', title: '데이터베이스', sub: '읽기 전용 계정 만들기, 넣을 값, 자주 막히는 부분을 DB마다 정리했어요.' },
  { path: '/docs/storage', group: '파일 저장소', title: '파일 저장소', sub: 'S3와 호환 저장소를 연결하는 방법이에요.' },
  { path: '/docs/api', group: 'API', title: 'API', sub: 'REST API와 서비스 API 키로 연결하는 방법이에요.' },
  { path: '/docs/security', group: '보안', title: '보안', sub: '연결을 암호화하고 안전하게 쓰는 방법이에요.' },
]
const navItem = 'block rounded-lg px-3 py-1.5 text-[14px] text-body transition-colors hover:bg-grey-50 aria-[current=true]:bg-grey-100 aria-[current=true]:font-semibold aria-[current=true]:text-ink'

function DocNav({ path, docs, active }: { path: string; docs: Doc[]; active: string }) {
  return (
    <nav aria-label="문서 목차" className="no-scrollbar lg:sticky lg:top-24 lg:max-h-[calc(100vh-7rem)] lg:self-start lg:overflow-y-auto">
      <ul className="flex flex-wrap gap-1 lg:grid">
        {SECTIONS.map((x) => (
          <li key={x.path}>
            <Link to={x.path} className={`${navItem} ${x.path === path ? 'font-semibold text-ink' : ''}`}>{x.title}</Link>
            {x.path === path && docs.length > 1 && (
              <ul className="ml-3 mt-1 hidden border-l border-grey-100 pl-2 lg:grid">
                {docs.map((d) => <li key={d.id}><a href={`#${d.id}`} aria-current={active === d.id ? 'true' : undefined} className={`${navItem} text-[13px]`}>{d.title}</a></li>)}
              </ul>
            )}
          </li>
        ))}
        <li className="lg:mt-3 lg:border-t lg:border-grey-100 lg:pt-3"><Link to="/faq" className={`${navItem} ${path === '/faq' ? 'font-semibold text-ink' : ''}`}>자주 묻는 질문</Link></li>
      </ul>
    </nav>
  )
}

export function Docs(p: SiteProps & { path: string }) {
  const at = SECTIONS.findIndex((x) => x.path === p.path)
  const sec = SECTIONS[at]
  const docs = DOCS.filter((d) => d.group === sec.group)
  const [active, setActive] = useState(docs[0]?.id ?? '')
  useEffect(() => {
    const io = new IntersectionObserver((es) => es.forEach((e) => e.isIntersecting && setActive(e.target.id)), { rootMargin: '-80px 0px -70% 0px' })
    document.querySelectorAll('[data-doc]').forEach((el) => io.observe(el))
    return () => io.disconnect()
  }, [])
  const next = SECTIONS[at + 1]
  return (
    <SiteShell {...p} title={`${sec.title} · 연결 가이드`}>
      <div className="mx-auto grid max-w-[1200px] gap-10 px-6 py-12 lg:grid-cols-[220px_minmax(0,1fr)] lg:py-16">
        <DocNav path={p.path} docs={docs} active={active} />
        <article className="min-w-0 max-w-[760px]">
          <header className="mb-10">
            <p className="text-[14px] font-semibold text-primary-text">연결 가이드</p>
            <h1 className="mt-1 text-[32px] font-bold tracking-tight md:text-[40px]">{sec.title}</h1>
            <p className="mt-3 text-[16px] leading-relaxed text-sub">{sec.sub}</p>
          </header>
          {docs.map((d) => (
            <section key={d.id} id={d.id} data-doc className="scroll-mt-24 border-t border-grey-100 py-10 first-of-type:border-t-0 first-of-type:pt-0">
              <h2 className="text-[24px] font-bold tracking-tight">{d.title}</h2>
              {d.body}
            </section>
          ))}
          <Link to={next?.path ?? '/faq'} className="mt-6 flex items-center justify-between rounded-2xl border border-grey-100 px-5 py-4 transition-colors hover:bg-grey-50">
            <span><span className="block text-[13px] text-sub">다음</span><span className="text-[16px] font-semibold">{next?.title ?? '자주 묻는 질문'}</span></span>
            <Icon name="arrow" className="size-5 text-grey-400" />
          </Link>
        </article>
      </div>
    </SiteShell>
  )
}
