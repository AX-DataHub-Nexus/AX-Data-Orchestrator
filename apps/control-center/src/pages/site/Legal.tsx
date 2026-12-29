import type { ReactNode } from 'react'
import { OPERATOR as BIZ, OPERATOR_DRAFT as BIZ_DRAFT } from '../../lib/operator'
import { Link, SiteShell, type SiteProps } from './Shell'

// Terms, privacy policy and refund policy for an individual operator. Placeholders (운영자가 채울 값) live in lib/operator.ts;
// the text needs a legal review before launch. Every statement about data must match what the code does (auth, vault,
// billing, assistant); update both together. Hosting (ADR-0016): console on Cloudflare Pages, API on Render (Singapore), DB on Neon (AWS Singapore), files and backups on Cloudflare R2, mail via Brevo. Audit retention: worker.KEEP_AUDIT.

const H = ({ children }: { children: ReactNode }) => <h2 className="mb-2 mt-8 text-[17px] font-bold">{children}</h2>
const P = ({ children }: { children: ReactNode }) => <p className="my-2 text-[15px] leading-relaxed text-body">{children}</p>
const L = ({ items }: { items: ReactNode[] }) => (
  <ol className="my-2 grid list-decimal gap-1.5 pl-5 text-[15px] leading-relaxed text-body">{items.map((x, i) => <li key={i}>{x}</li>)}</ol>
)
const Table = ({ head, rows }: { head: string[]; rows: ReactNode[][] }) => (
  <div className="my-3 overflow-x-auto rounded-xl border border-grey-100">
    <table className="w-full min-w-[560px] text-left text-[14px]">
      <thead className="bg-grey-50"><tr>{head.map((h) => <th key={h} className="px-4 py-2.5 font-semibold">{h}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i} className="border-t border-grey-100 align-top">{r.map((c, j) => <td key={j} className="px-4 py-2.5 text-body">{c}</td>)}</tr>)}</tbody>
    </table>
  </div>
)

const TERMS = (
  <>
    <H>제1조 (목적)</H>
    <P>이 약관은 {BIZ.name}(이하 "운영자")가 제공하는 Nexus 서비스(이하 "서비스")를 이용하는 조건과 절차, 운영자와 이용자의 권리와 의무를 정합니다.</P>
    <H>제2조 (정의)</H>
    <L items={[
      '"이용자"는 이 약관에 동의하고 서비스를 쓰는 개인 또는 법인입니다.',
      '"워크스페이스"는 이용자가 데이터 연결, 데이터셋, 구성원을 관리하는 단위입니다. 워크스페이스를 만든 사람이 소유자가 됩니다.',
      '"연결"은 이용자가 등록한 데이터베이스, 저장소, API에 접속하는 설정과 키를 말합니다.',
      '"유료 서비스"는 매달 무료 사용량을 넘긴 뒤 미리 충전한 크레딧으로 쓰는 AI 기능입니다.',
    ]} />
    <H>제3조 (약관의 효력과 변경)</H>
    <P>운영자는 약관을 바꿀 때 시행 7일 전(이용자에게 불리한 변경은 30일 전)부터 서비스 화면에 알립니다. 바뀐 약관에 동의하지 않으면 이용을 멈추고 탈퇴할 수 있습니다.</P>
    <H>제4조 (서비스 내용)</H>
    <L items={[
      '데이터 소스 연결과 연결 상태 점검',
      '연결된 데이터의 표 목록과 용도 분석, 데이터셋 가져오기',
      '에이전트: 대화로 데이터 출처를 찾고, 연결된 데이터를 조회하고, 연결과 가져오기를 제안하는 기능',
      '구성원 초대와 권한 관리, 활동 기록',
    ]} />
    <H>제5조 (계정)</H>
    <P>이용자는 Google 계정으로 로그인합니다. 계정과 로그인 기기는 이용자가 관리하며, 다른 사람이 쓰고 있다고 의심되면 '보안 · 기기 관리'에서 세션을 끝내고 운영자에게 알려야 합니다.</P>
    <H>제6조 (이용자의 의무)</H>
    <L items={[
      '접근 권한이 있는 데이터만 연결합니다. 연결에는 읽기 전용 계정을 쓰기를 권합니다.',
      '다른 사람의 개인정보가 담긴 데이터를 연결할 때는 관련 법령에 따른 근거를 갖춰야 합니다.',
      '서비스를 이용해 다른 시스템을 공격하거나 허가 없이 접속하지 않습니다.',
      '에이전트 대화에서 욕설·비속어를 쓰지 않습니다. 감지되면 그 메시지는 AI에 전달되지 않고 경고가 표시되며, 같은 대화에서 한 번 더 감지되면 그 대화는 종료됩니다. 새 대화는 언제든 시작할 수 있습니다.',
    ]} />
    <H>제6조의2 (보안 위반에 따른 이용 제한)</H>
    <P>에이전트를 이용해 서비스나 다른 이용자를 공격하려는 시도가 확인되면(클라우드 내부·링크 로컬 주소에 접근시키기, 시스템 지시문이나 비밀 정보를 빼내려는 요청과 공격 구문을 함께 보내기 등) 운영자는 사전 통지 없이 계정 이용을 즉시 제한합니다. 제한되면 모든 로그인 세션과 API 토큰이 해지되고, 열려 있는 대화와 시작 전인 작업이 멈추며, 같은 Google 계정으로 다시 로그인할 수 없습니다. 데이터는 삭제하지 않고 그대로 보관합니다. 판단이 애매한 경우에는 제한하지 않고 경고만 표시합니다. 기록에는 위반 유형과 횟수, 시각만 남기며 문제가 된 문장은 기록하지 않습니다.</P>
    <P>제한이 잘못되었다고 생각하면 {BIZ.email}로 이의를 제기할 수 있습니다. 운영자는 확인한 결과를 알려 드리고, 잘못된 제한은 바로 해제합니다.</P>
    <H>제7조 (데이터의 권리)</H>
    <P>이용자가 연결하고 가져온 데이터의 권리는 이용자에게 있습니다. 운영자는 서비스를 제공하는 데 필요한 범위에서만 데이터를 처리하며, 다른 목적으로 쓰거나 제3자에게 팔지 않습니다. 처리 방식은 <Link to="/privacy" className="text-primary-text underline">개인정보처리방침</Link>을 따릅니다.</P>
    <H>제8조 (유료 서비스와 결제)</H>
    <P>유료 서비스는 구독 없이 크레딧을 미리 충전해 쓰는 방식이며 자동 결제는 없습니다. 현재는 무료 베타 기간이라 유료 결제를 받지 않습니다. 유료 판매를 시작하면 결제는 토스페이먼츠를 통해 이루어지고, 운영자는 카드 번호를 저장하지 않습니다. 환불은 <Link to="/refund" className="text-primary-text underline">환불 정책</Link>을 따릅니다.</P>
    <H>제9조 (에이전트 결과의 한계)</H>
    <P>에이전트의 답변과 제안은 AI가 만든 것이라 틀릴 수 있습니다. 데이터 가져오기와 변경은 이용자가 승인해야 실행되며, 중요한 결정 전에는 원본 데이터로 확인해야 합니다.</P>
    <H>제10조 (서비스 중단)</H>
    <P>운영자는 점검, 장애, 외부 서비스(클라우드, 결제사, AI 제공사)의 중단이 있으면 서비스를 일시 중단할 수 있으며, 미리 알릴 수 있는 경우 사전에 공지합니다.</P>
    <H>제11조 (책임의 제한)</H>
    <P>운영자는 고의 또는 중대한 과실이 없는 한, 이용자가 연결한 외부 시스템의 장애나 이용자의 설정 잘못으로 생긴 손해에 책임지지 않습니다.</P>
    <H>제12조 (분쟁 해결)</H>
    <P>이 약관은 대한민국 법을 따르며, 분쟁은 민사소송법상 관할 법원에서 해결합니다.</P>
    <P>부칙: 이 약관은 {BIZ.effective}부터 시행합니다.</P>
  </>
)

const PRIVACY = (
  <>
    <P>{BIZ.name}(이하 "운영자")는 개인정보 보호법에 따라 이용자의 개인정보를 보호하고, 관련 고충을 빠르게 처리하기 위해 다음과 같이 처리방침을 둡니다.</P>
    <H>1. 처리하는 개인정보와 목적</H>
    <Table head={['구분', '항목', '목적']} rows={[
      ['회원 가입·로그인', 'Google 계정의 이메일, 이름, 계정 식별자', '본인 확인, 워크스페이스 구성원 관리'],
      ['로그인 기기', '접속 IP, 브라우저·기기 종류, 접속 시각', '기기 관리 화면 제공, 부정 이용 방지'],
      ['유료 결제', '카드사와 카드번호 일부(마스킹), 결제 내역', '크레딧 충전, 영수증, 환불 처리'],
      ['활동 기록', '누가 언제 어떤 설정을 바꿨는지', '보안 감사, 분쟁 대응'],
      ['약관 동의', '동의한 문서와 버전, 동의 시각, 만 14세 이상 확인', '동의를 받았다는 증빙'],
      ['가입 대기', '초대 전 가입을 시도한 Google 계정 이메일', '가입이 열리면 안내'],
      ['이용 제한', '보안 위반으로 제한된 계정의 계정 식별자, 이메일, 위반 유형, 제한·해제 시각', '재가입을 통한 우회 방지, 이의 제기 처리'],
    ]} />
    <P>카드 번호 전체는 토스페이먼츠가 처리하며 운영자는 받지 않습니다.</P>
    <H>2. 이용자가 연결한 데이터</H>
    <P>이용자가 연결한 데이터베이스와 API에 들어 있는 정보는 이용자가 관리하는 정보이며, 운영자는 이용자의 지시에 따라 처리하는 수탁자 지위에서 다룹니다. 연결에 쓴 비밀번호와 키는 암호화해 보관하고 화면이나 응답으로 다시 보여 주지 않습니다.</P>
    <H>3. 보유 기간</H>
    <Table head={['항목', '기간', '근거']} rows={[
      ['계정 정보', '탈퇴할 때까지', '-'],
      ['결제·환불 기록', '5년', '전자상거래법'],
      ['접속 기록', '3개월 이상', '통신비밀보호법'],
      ['활동 기록', '2년', '내부 보안 정책'],
      ['약관 동의 기록', '탈퇴 후에도 보관(이름 대신 계정 식별자로만)', '고지·동의를 받았다는 증빙'],
      ['가입 대기 명단', '등록 후 90일, 지나면 삭제', '-'],
      ['이용 제한 기록', '제한 해제 후에도 보관', '부정 이용 방지, 분쟁 대응'],
    ]} />
    <H>4. 처리 위탁과 국외 이전</H>
    <Table head={['받는 곳', '내용', '국가']} rows={[
      ['토스페이먼츠', '크레딧 충전 카드 결제', '대한민국'],
      ['Google', 'Google 계정 로그인', '미국'],
      ['Google', '에이전트와 데이터 가공의 AI 처리(Gemini: 대화 내용과, 개인정보로 보이는 값을 가린 조회 결과)', '미국'],
      ['Groq LLC, Cerebras Systems Inc., NVIDIA Corporation, OpenRouter, Inc., Google LLC, Mistral AI, Cohere Inc.', '에이전트와 데이터 가공의 AI 처리(무료 등급: 대화 내용과, 개인정보로 보이는 값을 가린 조회 결과). 서비스가 정해진 순서로 한 곳에 보내고, 그곳이 한도 초과나 장애면 다음 곳으로 보냅니다. Groq와 Cerebras는 약관에서 입력과 출력을 모델 학습에 쓰지 않는다고 밝힙니다. Google, NVIDIA, Mistral, Cohere는 서비스 개선이나 모델 학습에 쓸 수 있고, Google은 사람이 내용을 검토할 수 있습니다. OpenRouter는 다른 모델 제공사로 다시 보내며, 그 제공사가 저장하거나 학습에 쓸 수 있습니다', '미국, 프랑스(Mistral), 캐나다(Cohere). 공급자에 따라 그 밖의 나라에서도 처리할 수 있습니다'],
      ['SideGuide Technologies Inc.(Firecrawl)', '에이전트가 공개 웹 페이지를 읽을 때 그 페이지의 주소와, 뽑을 열 이름(기본 읽기로 내용을 얻지 못했거나, 표가 없는 페이지에서 행을 뽑을 때만). 이용자의 계정 정보와 데이터셋은 보내지 않습니다', '미국'],
      ['Render Services, Inc.', '서비스 서버와 세션 캐시 운영(Render, 싱가포르 리전)', '싱가포르(미국 법인)'],
      ['Neon', '데이터베이스 운영(Neon, AWS 싱가포르 리전)', '싱가포르(미국 법인)'],
      ['Cloudflare, Inc.', '웹 화면 전송과 API 요청 중계(Cloudflare Pages), 데이터셋 파일과 암호화한 백업 사본 보관(Cloudflare R2)', '미국 등 Cloudflare 데이터센터 소재국'],
      ['GitHub, Inc.', '암호화한 백업 작업 실행(평문을 보관하지 않음)', '미국'],
      ['Sendinblue SAS(Brevo)', '초대·알림 메일 발송(이메일 주소, 메일 본문)', '프랑스'],
    ]} />
    <P>국외 이전 세부 사항(개인정보 보호법 제28조의8):</P>
    <Table head={['항목', '내용']} rows={[
      ['이전받는 자', 'Render Services, Inc.(서버·세션 캐시), Neon(데이터베이스), Cloudflare, Inc.(화면 전송·요청 중계·파일·백업), GitHub, Inc.(백업 작업 실행), Sendinblue SAS(메일), 위 표의 무료 AI 공급자(AI 요청). 연락처는 각 회사의 개인정보 문의 창구'],
      ['이전되는 국가', '싱가포르(Render 서버, Neon 데이터베이스), 미국 등 Cloudflare 데이터센터 소재국, 미국(GitHub, AI 공급자), 프랑스(Brevo, Mistral), 캐나다(Cohere). AI 공급자는 그 밖의 나라에서도 처리할 수 있습니다'],
      ['이전 항목', '1항의 회원·기기·결제·활동 기록 전부, 이용자가 연결한 데이터와 암호화한 연결 키, 업로드·수집한 데이터셋 파일, 이들의 암호화 백업'],
      ['이전 목적', '서비스 제공을 위한 화면 전송과 요청 중계, 서버 운영, 데이터 보관, 백업과 복구, 메일 발송'],
      ['이전 시기와 방법', '서비스를 이용할 때마다 암호화된 네트워크(TLS)로 전송하고 저장합니다. 백업은 운영자 키로 암호화한 뒤 보냅니다'],
      ['보유·이용 기간', '탈퇴하거나 위탁 계약이 끝날 때까지(3항의 기간). 요청 중계(Cloudflare)는 보관하지 않고 넘기기만 합니다. 지운 데이터의 백업 사본은 최대 14일 안에 삭제됩니다. AI 공급자가 밝힌 보관 기간은 Groq 장애·악용 조사 때만 최대 30일, Cerebras 보관하지 않음, Mistral 30일, Google 악용 감시용 55일이며, 학습·개선에 쓰는 내용과 나머지 공급자의 기간은 확인되지 않았습니다'],
    ]} />
    <P>근거: 서비스 제공 계약의 이행에 필요한 처리위탁·보관으로서 이 처리방침에 공개합니다(같은 법 제28조의8 제1항 제3호). 서버 보관과 백업은 서비스 제공에 꼭 필요하므로, 국외 이전을 거부하면 서비스를 이용할 수 없습니다. 거부나 문의는 {BIZ.email}로 보내 주세요.</P>
    <P>에이전트와 데이터 가공은 이용자가 요청을 보낼 때만 AI 공급자로 내용을 보냅니다. 기본으로는 위 표의 무료 AI 공급자(Groq·Cerebras·OpenRouter·NVIDIA·Google: 미국, Mistral: 프랑스, Cohere: 캐나다) 중 한 곳으로 바로 갑니다. 웹 검색어는 이 공급자 중 몇 곳과 Google(Gemini)로도 가고, 워크스페이스가 등록한 자체 AI 키를 쓴 요청은 그 키의 공급자로 갑니다. 조회 결과 중 이름, 이메일, 전화번호처럼 보이는 값과 자유 텍스트는 가린 뒤 보냅니다. 직접 적은 대화 내용은 가리지 않습니다. 일부 무료 공급자가 내용을 학습에 쓸 수 있으므로 개인정보나 민감한 내용은 에이전트에 적지 마세요.</P>
    <H>5. 이용자의 권리</H>
    <P>이용자는 언제든 개인정보 열람, 정정, 삭제, 처리 정지를 요구할 수 있습니다. 계정은 콘솔의 보안 · 기기 관리 &gt; 계정 삭제에서 직접 지울 수 있고, 워크스페이스는 소유자가 멤버 화면에서 삭제할 수 있습니다(7일 뒤 파기). 그 밖의 요청은 {BIZ.email}로 보내면 10일 이내에 처리 결과를 알려 드립니다.</P>
    <H>6. 안전성 확보 조치</H>
    <L items={[
      '연결 키는 봉투 암호화로 보관하고, 워크스페이스마다 데이터를 분리합니다.',
      '구성원 권한(소유자, 관리자, 편집자, 보기 전용)에 따라 접근을 나눕니다.',
      '설정 변경과 데이터 조회는 활동 기록에 남깁니다.',
    ]} />
    <H>7. 개인정보 보호책임자</H>
    <P>운영자 본인({BIZ.name}) · {BIZ.email}</P>
    <P>개인정보 침해 신고나 상담은 개인정보침해신고센터(국번 없이 118), 개인정보분쟁조정위원회(1833-6972)에도 할 수 있습니다.</P>
    <P>시행일: {BIZ.effective}</P>
  </>
)

const REFUND = (
  <>
    <H>크레딧 충전과 결제</H>
    <P>현재 유료 결제 없음(무료 베타). 아래 내용은 유료 판매를 시작한 뒤에 적용됩니다.</P>
    <P>서비스는 구독 없이 크레딧을 미리 충전해 쓰는 방식입니다. 1크레딧은 1원(부가세 포함)이며, 충전은 한 번 결제할 때마다 한 번만 이루어지고 자동 결제는 없습니다. AI를 쓸 때 콘솔의 '설정' 화면에 적힌 1건당 가격만큼 차감되며, 충전 내역과 카드 영수증도 그 화면에서 볼 수 있습니다.</P>
    <H>유효기간</H>
    <P>충전한 크레딧은 마지막 충전일로부터 5년 동안 쓸 수 있습니다.</P>
    <H>환불</H>
    <L items={[
      '쓰지 않은 충전 크레딧은 요청하면 환불합니다.',
      '일부를 쓴 충전 건은 쓴 만큼을 빼고 남은 금액을 환불합니다.',
      '서비스 장애로 AI 요청이 실패해 차감된 크레딧은 확인 후 되돌려 드립니다.',
      '결제가 실패하면 크레딧이 충전되지 않으며 요금도 청구되지 않습니다.',
    ]} />
    <H>환불 요청 방법</H>
    <P>{BIZ.email}로 워크스페이스 이름과 결제일을 보내 주세요. 확인 후 3영업일 안에 결제 취소를 진행하며, 카드사에 따라 환불이 반영되기까지 3~7영업일이 걸릴 수 있습니다.</P>
    <H>영수증</H>
    <P>카드 결제는 카드 영수증(매출전표)을 증빙으로 쓸 수 있습니다.</P>
  </>
)

const DOCS = {
  '/terms': ['이용약관', TERMS],
  '/privacy': ['개인정보처리방침', PRIVACY],
  '/refund': ['환불 정책', REFUND],
} as const

export function Legal({ path, ...p }: SiteProps & { path: keyof typeof DOCS }) {
  const [title, body] = DOCS[path]
  return (
    <SiteShell {...p} title={title}>
      <article className="mx-auto max-w-[760px] px-6 py-12 lg:py-16">
        <nav aria-label="정책 문서" className="mb-8 flex flex-wrap gap-1">
          {Object.entries(DOCS).map(([to, [t]]) => (
            <Link key={to} to={to} className={`rounded-full px-3.5 py-1.5 text-[14px] ${to === path ? 'bg-grey-100 font-semibold text-ink' : 'text-body hover:bg-grey-50'}`}>{t}</Link>
          ))}
        </nav>
        <h1 className="text-[28px] font-bold tracking-tight">{title}</h1>
        {BIZ_DRAFT && <p className="mt-4 rounded-xl bg-warn-weak px-4 py-3 text-[14px] text-warn">초안이에요. 대괄호로 표시된 운영자 정보를 채우고 법률 검토를 마친 뒤 시행해요.</p>}
        {body}
      </article>
    </SiteShell>
  )
}
