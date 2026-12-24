import { useEffect, useMemo, useState } from 'react'
import { Icon } from '../../lib/icons'
import { Link, SiteShell, type SiteProps } from './Shell'

// Help center. Every answer matches what the product does today (connectors, credits ADR-0014, SSH ADR-0012 §1);
// change the code and this list together. `tags` are extra search words (service names, error words).
type Q = { q: string; a: string; tags?: string }
type Group = { id: string; title: string; items: Q[] }

const GROUPS: Group[] = [
  { id: 'start', title: '시작하기', items: [
    { q: 'Nexus는 무엇을 하는 서비스인가요?', a: '흩어진 DB, 파일 저장소, API를 한곳에 연결하고, 데이터셋으로 가져와 AI로 가공한 결과를 뽑아내는 데이터 플랫폼이에요. 코드를 몰라도 화면에서 바로 쓸 수 있어요.' },
    { q: '어떻게 가입하나요?', a: 'Google 계정으로 로그인하면 바로 가입돼요. 비밀번호는 따로 만들지 않아요. Nexus는 Google 계정의 이름, 이메일, 프로필 사진만 받아요.', tags: '로그인 구글 회원가입' },
    { q: '무료로 쓸 수 있나요?', a: '연결, 데이터셋, 데이터 가공은 모두 무료예요. 돈이 드는 건 AI뿐이고, Gemini는 매달 30건까지 무료예요. 그 뒤로는 충전한 크레딧이 빠져요.', tags: '요금 가격 비용' },
    { q: '워크스페이스는 무엇인가요?', a: '팀이 함께 쓰는 공간이에요. 연결, 데이터셋, 크레딧이 워크스페이스마다 따로 있고, 다른 워크스페이스의 데이터는 서로 볼 수 없어요.' },
    { q: '처음에는 무엇부터 하면 되나요?', a: "'데이터 연결'에서 지금 쓰는 DB나 저장소를 하나 연결하고 연결 확인을 누르세요. 그다음 '데이터 가공'에서 그 데이터를 고르고 원하는 결과를 말로 적으면 돼요." },
  ] },
  { id: 'db', title: '데이터베이스', items: [
    { q: '연결 확인이 계속 시간 초과로 끝나요.', a: '대부분 방화벽 문제예요. DB나 클라우드 콘솔의 허용 IP 목록에 Nexus 서버 주소가 있는지, 포트 번호가 맞는지 확인하세요.', tags: 'timeout 방화벽 IP' },
    { q: '인증 실패가 떠요. 비밀번호는 맞는데요.', a: '사용자를 만든 위치를 확인하세요. MongoDB는 데이터베이스 칸에 적은 DB에서 로그인하고, MySQL은 사용자 뒤의 @호스트가 접속 위치와 맞아야 해요.', tags: '로그인 실패 password' },
    { q: '인증서 오류가 나요.', a: '자체 CA를 쓰는 서비스(Supabase, Aiven, YugabyteDB 등)는 콘솔에서 CA 인증서를 받아 연결 화면에 붙여 넣으세요. 호스트 칸에 IP 대신 인증서에 적힌 도메인을 넣었는지도 확인하세요.', tags: 'TLS SSL CA' },
    { q: '표는 보이는데 열이 비어 있어요.', a: '그 표에 SELECT 권한이 없어서예요. 계정에 스키마 USAGE와 표 SELECT 권한을 주고 목록을 새로 읽으세요.', tags: '권한 컬럼' },
    { q: 'PostgreSQL은 어떤 계정으로 연결하나요?', a: '읽기 전용 계정을 따로 만드세요. CONNECT, 스키마 USAGE, 표 SELECT만 주면 돼요. 연결 가이드에 그대로 붙여 넣을 명령이 있어요. 기본 포트는 5432예요.', tags: 'postgres postgresql' },
    { q: 'Supabase 연결 주소는 무엇을 넣나요?', a: '직접 연결 주소는 IPv6 전용이라 Supavisor(풀러) 주소를 쓰세요. 기본 보안 연결은 "암호화만"이고, 대시보드의 CA 인증서를 넣으면 인증서까지 확인해요.', tags: 'supabase pooler' },
    { q: 'Neon은 어떻게 연결하나요?', a: '대시보드의 Connection string에서 호스트만 떼어 넣으세요. 데이터베이스 이름과 사용자, 비밀번호도 같은 화면에 있어요.', tags: 'neon' },
    { q: 'Aiven 포트는 몇 번인가요?', a: 'Aiven은 서비스마다 포트가 달라요. 콘솔의 Connection information에 나온 포트를 넣고, CA 인증서도 함께 넣어 주세요.', tags: 'aiven postgresql mysql valkey' },
    { q: 'CockroachDB, YugabyteDB도 되나요?', a: 'PostgreSQL 계열로 연결해요. 기본 포트는 CockroachDB 26257, YugabyteDB 5433이에요.', tags: 'cockroach yugabyte' },
    { q: 'MySQL, MariaDB는 어떻게 연결하나요?', a: "SELECT, SHOW VIEW 권한만 준 계정을 만드세요. MySQL 계열은 '암호화만' 옵션이 없어서 인증서까지 확인하거나, 허용된 내부 주소에서만 암호화 없이 연결할 수 있어요.", tags: 'mysql mariadb' },
    { q: 'TiDB Cloud 포트가 3306이 아니에요.', a: 'TiDB Cloud는 기본 포트가 4000이에요. 콘솔의 Connect 화면에 나온 호스트와 포트를 그대로 넣으세요.', tags: 'tidb' },
    { q: 'SQL Server, Azure SQL은 어떻게 연결하나요?', a: 'db_datareader 역할을 준 계정으로 1433 포트에 연결해요. Azure SQL은 데이터베이스 칸을 꼭 채우고, 포털의 네트워킹에서 Nexus 서버 IP를 허용하세요.', tags: 'mssql sqlserver azure' },
    { q: 'MongoDB Atlas 주소는 어떻게 넣나요?', a: 'mongodb+srv:// 주소에서 @ 뒤의 클러스터 주소(예: cluster0.xxxxx.mongodb.net)만 넣으세요. 로그인은 SCRAM-SHA-256만 지원하고, Network Access에 Nexus 서버 IP를 허용해야 해요.', tags: 'mongodb atlas ferretdb srv' },
    { q: 'Redis, Valkey는 무엇을 확인하나요?', a: '로그인과 PING만 보내요. 데이터셋 화면에는 0번 DB의 키 일부만 보이고, 다른 번호의 DB는 키 개수만 표시돼요. Upstash는 TLS가 기본으로 켜져 있어요.', tags: 'redis valkey upstash' },
    { q: 'ClickHouse는 어떤 포트를 쓰나요?', a: 'HTTPS 인터페이스(기본 8443)로 연결해요. 네이티브 포트(9000, 9440)는 쓰지 않아요. ClickHouse Cloud는 Connect에서 HTTPS를 고르면 호스트와 포트가 나와요.', tags: 'clickhouse' },
    { q: '사설망에 있는 DB도 연결할 수 있나요?', a: 'PostgreSQL 계열은 SSH 서버(배스천)를 거쳐 연결할 수 있어요. 연결을 저장하면 Nexus 전용 공개키를 보여 드리니 배스천의 authorized_keys에 넣으세요. 비밀번호 방식 SSH는 쓰지 않아요.', tags: 'ssh 터널 bastion 배스천 private vpc' },
    { q: '배스천 지문을 확인하라고 나와요.', a: '처음 연결하는 SSH 서버라서예요. 배스천에서 ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub로 본 값과 화면의 지문이 같으면 고정하세요. 고정한 뒤 지문이 바뀌면 가로채기일 수 있어 연결하지 않아요.', tags: 'ssh fingerprint 지문 host key' },
    { q: 'SSH 서버가 포트 전달을 막았다고 나와요.', a: '배스천 sshd_config에서 해당 사용자의 AllowTcpForwarding을 local(또는 yes)로 켜고 sshd를 다시 읽게 하세요.', tags: 'ssh AllowTcpForwarding' },
    { q: '목록에 없는 DB도 연결할 수 있나요?', a: 'PostgreSQL이나 MySQL과 호환되는 DB는 그 항목으로 연결해 보세요. 그 밖의 DB는 아직 지원하지 않아요.' },
  ] },
  { id: 'storage', title: '파일 저장소', items: [
    { q: 'S3 호환 저장소는 어떤 것들이 되나요?', a: 'AWS S3, Cloudflare R2, Backblaze B2, Tigris, Google Cloud Storage, Supabase Storage, Storj, Oracle Cloud, Wasabi, MinIO를 같은 방식으로 연결해요. 버킷 하나가 연결 하나예요.', tags: 's3 r2 b2 gcs wasabi minio storj oracle tigris' },
    { q: '키에 어떤 권한을 줘야 하나요?', a: '목록을 보려면 ListBucket, 파일 내용을 가져오려면 GetObject를 주세요. 그 밖의 권한은 필요 없어요.', tags: 's3 iam policy' },
    { q: "'다른 리전에 있는 버킷' 오류가 나요.", a: '리전을 잘못 넣었어요. 버킷 상세 화면에서 리전을 확인하세요. AWS S3는 엔드포인트를 비우고, 다른 서비스는 안내된 S3 API 주소를 넣어요.', tags: 'region 리전' },
    { q: 'Google Cloud Storage 키는 어디서 받나요?', a: 'Cloud Storage 설정의 상호 운용성 탭에서 HMAC 키를 만드세요.', tags: 'gcs hmac' },
    { q: 'Cloudflare R2, Backblaze B2 리전은 무엇을 넣나요?', a: 'R2는 auto, B2는 버킷 상세 화면에 나온 리전(예: us-west-004)과 엔드포인트를 넣으세요.', tags: 'r2 b2' },
    { q: 'Supabase Storage는 DB 연결과 다른가요?', a: '네. Storage 설정에서 S3 액세스 키를 만들어 파일 저장소로 따로 연결해요. 엔드포인트는 https://<프로젝트 ref>.supabase.co/storage/v1/s3 형식이에요.', tags: 'supabase storage' },
  ] },
  { id: 'api', title: 'API 서비스', items: [
    { q: 'GitHub는 어떤 토큰을 쓰나요?', a: 'Fine-grained token을 만들고 필요한 저장소에 읽기 권한만 주세요.', tags: 'github' },
    { q: 'Notion 내용이 안 보여요.', a: "내부 통합을 만든 뒤, 읽을 페이지마다 '연결 추가'로 그 통합을 초대해야 내용이 보여요.", tags: 'notion' },
    { q: 'Slack은 어떤 토큰을 쓰나요?', a: '앱을 만들어 Bot Token(xoxb-로 시작)을 쓰세요.', tags: 'slack' },
    { q: 'Stripe 키는 무엇을 넣나요?', a: '제한된 키(Restricted key)에 읽기 권한만 주는 것을 권해요.', tags: 'stripe' },
    { q: 'Firecrawl, Bright Data도 되나요?', a: '서비스에서 발급한 API 키 하나로 연결해요. 연결 확인은 키로 읽기 요청을 한 번 보내 보는 방식이에요.', tags: 'firecrawl brightdata 수집' },
    { q: '목록에 없는 API는요?', a: "'REST API'로 연결해요. 기본 주소, 확인용 GET 경로, 인증 방식(API 키, Bearer, Basic, 없음)을 넣으세요. OpenAPI(Swagger) 문서가 있으면 주소만 넣어도 칸이 자동으로 채워져요.", tags: 'rest openapi swagger custom' },
    { q: '사내망 API도 연결할 수 있나요?', a: '아니요. 주소는 https여야 하고, 사내망이나 내부 IP로는 연결할 수 없어요. OpenAPI 문서도 공개 주소여야 해요.', tags: 'internal 내부' },
  ] },
  { id: 'datasets', title: '데이터셋', items: [
    { q: '데이터셋은 무엇인가요?', a: '연결한 곳에서 표나 파일을 가져와 Nexus에 저장한 데이터예요. 가져오기 전에는 표 이름과 열 같은 구조 정보만 보여요.' },
    { q: '데이터를 자동으로 새로 가져올 수 있나요?', a: "데이터셋 상세에서 '자동 새로고침'을 1시간, 6시간, 24시간 중에 고르세요. 이전 가져오기가 아직 진행 중이면 그 차례는 건너뛰어요.", tags: '동기화 스케줄 sync' },
    { q: '표끼리 어떻게 이어지는지 볼 수 있나요?', a: '데이터셋 표 보기에서 기본 키, 외래 키, 인덱스와 이어진 표를 카드로 보여 줘요. 표를 누르면 오른쪽에 쉬운 말 설명이 나와요.', tags: 'erd 관계' },
  ] },
  { id: 'pipelines', title: '데이터 가공', items: [
    { q: '데이터 가공은 어떻게 쓰나요?', a: "왼쪽 '1. 데이터 고르기'에서 데이터를 하나 고르면 AI Agent와 최종 결과 블록이 자동으로 이어져요. 원하는 결과를 말로 적고 실행을 누르면 돼요.", tags: '파이프라인 pipeline' },
    { q: '데이터 목록에 제가 연결한 DB가 안 보여요.', a: "지금 연결된 데이터만 보여요. '데이터 연결'에서 연결 확인을 다시 눌러 '연결됨'이 되면 나타나요. 데이터셋은 한 번 이상 가져온 것만 보여요." },
    { q: 'AI에게 데이터가 다 넘어가나요?', a: '아니요. AI에는 열 이름과 타입, 그리고 개인정보로 보이는 값을 가린 표본 5행만 보내요. 실제 계산은 Nexus 서버에서 해요.', tags: '개인정보 보안' },
    { q: '다시 실행하면 크레딧이 또 빠지나요?', a: '요청 문장이 그대로면 AI가 만든 계획을 저장해 두고 다시 써요. AI를 다시 부르지 않으니 크레딧도 빠지지 않아요.' },
    { q: "CSV로 내보내기를 누르니 '먼저 실행해 주세요'가 나와요.", a: '내보내기는 AI를 부르지 않아요. AI Agent 단계를 한 번 실행해 계획을 만든 뒤 내보내 주세요.', tags: 'csv export' },
    { q: '직접 조건을 고를 수도 있나요?', a: "'다른 옵션'에서 조건 거르기, 열 고르기, 이름 바꾸기, 정렬, 묶어서 합계, 합치기 같은 블록을 직접 이어 쓸 수 있어요." },
  ] },
  { id: 'agent', title: 'AI 에이전트', items: [
    { q: '어떤 AI를 쓸 수 있나요?', a: 'AI 채팅과 데이터 가공 모두 Google Gemini 하나로 동작해요. 모델을 고를 필요 없이 바로 쓰면 돼요.', tags: 'claude gpt openai grok perplexity gemini 모델' },
    { q: '내 API 키를 넣으면 크레딧이 빠지나요?', a: '아니요. 에이전트 화면의 AI 키에 내 Gemini 키를 넣으면 크레딧이 빠지지 않고, 사용료는 그 AI 회사에서 키 주인에게 청구돼요. 키는 넣을 때 실제로 확인한 뒤 암호화해 보관하고, 끝 4자리만 보여요.', tags: 'byok api key' },
    { q: '키는 누가 넣을 수 있나요?', a: '워크스페이스 소유자와 관리자만 넣고 지울 수 있어요. 보기 전용 멤버는 Gemini 무료 사용량만 쓸 수 있어요.' },
    { q: '에이전트가 DB를 바꿀 수도 있나요?', a: '에이전트는 SQL을 제안만 해요. 소유자나 관리자가 정확한 문장을 확인하고 승인해야 실행되고, 실행은 연결 계정의 권한 안에서만 돼요.', tags: 'sql 변경 승인' },
    { q: '다른 화면에 갔다 오면 대화가 끊기나요?', a: '아니요. 에이전트와 데이터 가공 화면은 다른 메뉴에 다녀와도 하던 대화와 작업이 그대로 남아 있어요.' },
  ] },
  { id: 'credits', title: '크레딧 · 결제', items: [
    { q: '크레딧은 어떻게 빠지나요?', a: '1크레딧은 1원이에요. Gemini 무료 사용량(매달 30건)을 다 쓴 뒤에 쓰는 만큼 빠져요. 1건당 가격은 설정 화면에 있어요.', tags: '요금 가격' },
    { q: '충전은 어떻게 하나요?', a: '설정 화면에서 5,000원부터 50,000원까지 묶음을 골라 카드로 결제해요. 낸 금액만큼 크레딧이 1:1로 들어오고, 자동 결제는 없어요.', tags: '결제 토스 카드' },
    { q: '구독은 없나요?', a: '없어요. 매달 나가는 돈 없이 필요할 때 충전해서 쓰는 방식이에요.', tags: '정기결제' },
    { q: '결제창을 닫았는데 돈이 나갔나요?', a: '아니요. 결제를 마치지 않으면 크레딧도 충전되지 않고 요금도 청구되지 않아요.' },
    { q: '영수증은 어디서 보나요?', a: '설정 화면의 충전 내역에서 건마다 영수증을 열 수 있어요.' },
    { q: '누가 충전할 수 있나요?', a: '워크스페이스 소유자와 관리자요. 잔액과 내역은 모든 멤버가 볼 수 있어요.' },
    { q: '환불되나요?', a: '환불 조건은 환불 정책 문서에 정리돼 있어요. 워크스페이스 이름과 결제일을 적어 문의해 주세요.' },
  ] },
  { id: 'security', title: '보안 · 계정', items: [
    { q: '어떤 데이터가 Nexus에 저장되나요?', a: '연결 정보(암호화한 키 포함)와 표 이름, 열 이름 같은 구조 정보만 저장해요. 표 안의 행은 데이터셋으로 가져왔을 때만 저장돼요.' },
    { q: '입력한 비밀번호와 키는 어떻게 보관하나요?', a: '저장하는 순간 암호화하고, 다시 화면에 보여 주지 않아요. 바꾸려면 연결 카드의 키 바꾸기를 쓰세요. 이전 키는 바로 폐기돼요.', tags: '암호화 vault' },
    { q: '연결 정보를 바꾸면 저장된 키는요?', a: '주소나 포트처럼 키가 갈 곳이 바뀌면 저장된 키를 바로 폐기해요. 새 주소로 다른 곳에 키가 새지 않게 하려는 거예요.' },
    { q: '키가 만료되면 어떻게 되나요?', a: "만료일을 정해 둔 키는 그날 자동으로 폐기되고 연결은 '설정 필요' 상태가 돼요. 새 키를 넣으면 다시 쓸 수 있어요." },
    { q: '멤버마다 권한이 다른가요?', a: '소유자, 관리자, 편집자, 보기 전용이 있어요. 연결과 데이터 가공은 편집자 이상, 충전과 AI 키는 소유자·관리자만 할 수 있어요.', tags: '역할 role 초대' },
    { q: '워크스페이스를 지우면요?', a: '바로 아무도 쓸 수 없게 되고, 7일 뒤 연결 정보, 키, 가져온 데이터, 멤버가 지워져요. 7일 안에는 소유자가 복구할 수 있어요. 결제와 활동 기록은 법에 따라 보관해요.', tags: '삭제 탈퇴' },
    { q: '누가 무엇을 했는지 볼 수 있나요?', a: '활동 기록에서 연결, 키 교체, 내보내기, 충전 같은 작업을 누가 언제 했는지 볼 수 있어요.', tags: '감사 로그 audit' },
  ] },
]

const norm = (s: string) => s.toLowerCase().replace(/\s+/g, '')

export function Faq(p: SiteProps) {
  const [q, setQ] = useState(() => new URLSearchParams(window.location.search).get('q') ?? '')
  const [tab, setTab] = useState('all')
  useEffect(() => {  // keep the search in the address so an answer can be shared as a link
    const u = new URL(window.location.href)
    if (q) u.searchParams.set('q', q); else u.searchParams.delete('q')
    window.history.replaceState(null, '', u)
  }, [q])
  const shown = useMemo(() => {
    const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean).map(norm)
    return GROUPS.filter((g) => tab === 'all' || g.id === tab).map((g) => ({
      ...g, items: g.items.filter((it) => { const hay = norm(`${g.title} ${it.q} ${it.a} ${it.tags ?? ''}`); return words.every((w) => hay.includes(w)) }),
    })).filter((g) => g.items.length)
  }, [q, tab])
  const total = shown.reduce((n, g) => n + g.items.length, 0)

  return (
    <SiteShell {...p} title="자주 묻는 질문">
      <section className="border-b border-grey-100 bg-grey-50">
        <div className="mx-auto grid max-w-[880px] justify-items-center gap-5 px-6 py-14 text-center md:py-20">
          <p className="text-[14px] font-semibold text-primary-text">도움말</p>
          <h1 className="text-[32px] font-bold tracking-tight md:text-[44px]">무엇을 도와드릴까요?</h1>
          <label className="relative w-full max-w-[640px]">
            <span className="sr-only">질문 검색</span>
            <Icon name="search" className="pointer-events-none absolute left-5 top-1/2 size-5 -translate-y-1/2 text-grey-400" />
            <input type="search" value={q} onChange={(e) => setQ(e.target.value)} autoFocus placeholder="예: Supabase 인증서, 크레딧, SSH"
              className="h-14 w-full rounded-2xl border border-grey-200 bg-white pl-13 pr-5 text-[17px] shadow-sm outline-none transition focus:border-primary focus:ring-4 focus:ring-primary/15" />
          </label>
        </div>
      </section>

      <div className="mx-auto max-w-[880px] px-6 py-10 md:py-14">
        <div role="tablist" aria-label="분류" className="no-scrollbar -mx-6 mb-8 flex gap-2 overflow-x-auto px-6 md:mx-0 md:flex-wrap md:overflow-visible md:px-0">
          {[{ id: 'all', title: '전체' }, ...GROUPS].map((g) => (
            <button key={g.id} role="tab" aria-selected={tab === g.id} onClick={() => setTab(g.id)}
              className={`h-9 shrink-0 rounded-full px-4 text-[14px] font-semibold transition-colors ${tab === g.id ? 'bg-ink text-white' : 'bg-grey-100 text-body hover:bg-grey-200'}`}>{g.title}</button>
          ))}
        </div>

        {q && <p role="status" className="mb-6 text-[14px] text-sub">‘{q}’ 검색 결과 {total}개</p>}
        {total === 0 ? (
          <div className="grid justify-items-center gap-3 rounded-3xl border border-grey-100 px-6 py-14 text-center">
            <p className="text-[17px] font-semibold">찾는 답이 없어요</p>
            <p className="text-[15px] text-sub">다른 낱말로 찾아보거나, 연결 가이드에서 서비스별 설정을 확인해 보세요.</p>
            <div className="mt-2 flex gap-2">
              <button className="h-10 rounded-xl bg-grey-100 px-4 text-[14px] font-semibold hover:bg-grey-200" onClick={() => { setQ(''); setTab('all') }}>검색 지우기</button>
              <Link to="/docs" className="inline-flex h-10 items-center rounded-xl bg-primary px-4 text-[14px] font-semibold text-white">연결 가이드</Link>
            </div>
          </div>
        ) : (
          <div className="grid gap-10">
            {shown.map((g) => (
              <section key={g.id} aria-labelledby={`faq-${g.id}`}>
                <h2 id={`faq-${g.id}`} className="mb-3 flex items-baseline gap-2 text-[20px] font-bold tracking-tight">{g.title}<span className="text-[14px] font-medium text-sub">{g.items.length}</span></h2>
                <div className="divide-y divide-grey-100 overflow-hidden rounded-2xl border border-grey-100 bg-white">
                  {g.items.map((it) => (
                    <details key={it.q} className="group" open={!!q && total <= 3}>
                      <summary className="flex cursor-pointer list-none items-center justify-between gap-4 px-5 py-4 text-[15px] font-semibold transition-colors hover:bg-grey-50 [&::-webkit-details-marker]:hidden">
                        <span className="min-w-0">{it.q}</span>
                        <Icon name="chevron" className="size-4 shrink-0 text-grey-400 transition-transform group-open:rotate-90" />
                      </summary>
                      <p className="px-5 pb-5 text-[15px] leading-relaxed text-body">{it.a}</p>
                    </details>
                  ))}
                </div>
              </section>
            ))}
          </div>
        )}
      </div>
    </SiteShell>
  )
}
