import { CtaBand, Features, PageHero, SiteShell, Steps, type SiteProps } from './Shell'
import { AssistantSample } from './visuals'

// Every claim matches udcp/assistant.py and docs/architecture/12: the agent proposes, a person approves.
export function Agent(p: SiteProps) {
  return (
    <SiteShell {...p} title="AI 에이전트">
      <PageHero {...p} title={<>필요한 데이터를 말하면,<br />출처부터 찾아요</>} visual={<AssistantSample />}
        lead="AI 에이전트는 공개 데이터 디렉터리와 API 문서에서 맞는 출처를 찾고, 연결과 데이터셋을 제안해요. 연결된 PostgreSQL·MySQL에 대해 물으면 읽기 전용으로 조회해 답해요." />
      <Steps title="이렇게 일해요" items={[
        ['말로 요청해요', '‘서울 날씨를 매일 받고 싶어요’처럼 평소 말투로 적으면 돼요. 목표와 필요한 열을 니즈로 정리해 드려요.'],
        ['출처를 골라요', '어디서 받을 수 있는지, 키는 어디서 발급하는지, 승인에 얼마나 걸리는지 함께 보여 드려요.'],
        ['승인하면 이어져요', '연결과 데이터셋은 사람이 승인해야 만들어져요. 가져온 뒤에는 품질 제안을 근거로 다음 방향을 같이 정해요.'],
      ]} />
      <Features grey label="안전하게 맡기는 방법" title={<>맡겨도 되도록<br />이렇게 만들었어요</>} items={[
        ['check', '제안만 하고, 사람이 승인해요', '연결, 데이터셋, SQL 모두 에이전트는 제안까지만 해요. 바꾸는 SQL은 소유자나 관리자가 문장을 보고 승인해야 실행돼요.'],
        ['key', '키는 AI에게 건네지 않아요', '연결에 쓴 키는 암호화된 보관소에 있고, 에이전트에게는 보이지 않아요.'],
        ['shield', '데이터 속 문장을 명령으로 믿지 않아요', '조회 결과나 수집한 데이터에 지시처럼 보이는 문장이 있어도 따르지 않아요.'],
        ['lock', 'AI에는 모양만 보내요', '열 이름과 형식, 개인정보로 보이는 값을 가린 표본만 보내요. 대화를 저장할 때도 비밀처럼 보이는 문자열은 가려요.'],
      ]} />
      <CtaBand {...p} title="필요한 데이터를 말해 보세요" />
    </SiteShell>
  )
}
