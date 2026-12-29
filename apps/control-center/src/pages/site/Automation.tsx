import { CtaBand, Features, PageHero, SiteShell, Steps, type SiteProps } from './Shell'
import { PipelineSample } from './visuals'

// Matches udcp/pipelines.py: on-demand runs, preview and CSV. Scheduled pipeline runs are not built; datasets refresh on a schedule.
export function Automation(p: SiteProps) {
  return (
    <SiteShell {...p} title="데이터 가공">
      <PageHero {...p} title={<>블록을 잇고,<br />말로 다듬어요</>} visual={<PipelineSample />}
        lead="데이터셋과 연결을 블록으로 이어 결과 표 하나를 만들어요. 원하는 결과를 말로 적으면 AI가 블록 순서로 바꿔 줘요." />
      <Steps title="세 단계면 돼요" items={[
        ['데이터를 골라요', '가져온 데이터셋이나 연결된 PostgreSQL 계열 DB의 표를 골라요. 여러 개를 골라 합칠 수도 있어요.'],
        ['블록을 이어요', '조건 거르기, 열 고르기, 정렬, 묶어서 합계, 합치기 블록을 잇거나, 원하는 결과를 말로 적어요.'],
        ['결과를 받아요', '실행하면 결과 표를 바로 미리 보고, CSV로 내려받아요.'],
      ]} />
      <Features grey label="다시 돌려도 같은 이유" title={<>다시 돌려도<br />똑같이 나와요</>} items={[
        ['layers', 'AI가 만든 계획을 재사용해요', '요청 문장이 같으면 저장된 계획을 다시 써요. AI를 다시 부르지 않으니 크레딧도 빠지지 않아요.'],
        ['refresh', '데이터셋은 정한 주기로 새로 가져와요', '1·6·24시간 중에 고르면 그때마다 새 버전을 가져와요. 가공은 언제나 최신 버전을 읽어요.'],
        ['lock', 'AI에는 모양만 보내요', '열 이름과 형식, 개인정보로 보이는 값을 가린 표본 몇 행만 보내요. 계산은 Nexus 서버에서 해요.'],
      ]} />
      <CtaBand {...p} title="첫 결과 표를 만들어 보세요" />
    </SiteShell>
  )
}
