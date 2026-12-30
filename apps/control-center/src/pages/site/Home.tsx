import { useState, type CSSProperties } from 'react'
import { Icon, type IconName } from '../../lib/icons'
import { btn, Chip } from '../../lib/ui'
import { WorldMap } from '../WorldMap'
import { APIS, DATA, OPEN_DATA, PRODUCTS, TOTAL } from './data'
import { CtaBand, Link, ServiceTile, SiteShell, SnapRow, type SiteProps } from './Shell'
import { Film } from './Film'
import { AssistantSample, FlowCanvas } from './visuals'

const i = (n: number) => ({ '--i': n }) as CSSProperties
const more = 'group inline-flex items-center gap-1 rounded-lg text-[16px] font-semibold text-primary-text'
const Arrow = () => <Icon name="arrow" className="size-4 transition-transform group-hover:translate-x-0.5" />

// Every claim on this page is something the running product does (sources.py, profile.py, vault, audit chain, billing).
export function Home(p: SiteProps) {
  const [held, setHeld] = useState(false)
  const cta = p.signedIn ? '콘솔로 가기' : '무료로 시작하기'
  return (
    <SiteShell {...p}>
      <section className="relative overflow-hidden text-center md:min-h-[calc(100svh-64px)]">
        <div className="relative z-10 mx-auto max-w-[1200px] px-6 pt-14 md:pt-24">
          <h1 data-reveal className="mx-auto max-w-3xl text-[36px] font-bold leading-[1.2] tracking-[-0.04em] text-balance md:text-[64px] md:leading-[1.16]">
            원하는 데이터를 말하면,<br />키 하나로 연결돼요
          </h1>
          <p data-reveal style={i(1)} className="mx-auto mt-6 max-w-[36rem] text-[17px] leading-[1.7] text-body md:text-[19px]">
            API·PostgreSQL·MySQL·파일을 표 하나로 정리해 팀의 API로 내보내요. 어디서 받는지는 AI 에이전트가 찾아 드리고, 키는 암호화해 보관해요.
          </p>
          <div data-reveal style={i(2)} className="mx-auto mt-9 flex max-w-[320px] flex-col gap-2.5 md:max-w-none md:flex-row md:justify-center md:gap-3">
            <button id="hero-cta" className={btn('primary', 'lg')} onClick={p.onStart}>{cta}</button>
            <a href="#film" className={btn('grey', 'lg')}>어떻게 되는지 보기</a>
          </div>
          <p data-reveal style={i(3)} className="mt-5 text-[14px] font-medium text-sub">연결 {TOTAL}가지 · 공개 데이터 {OPEN_DATA.length}곳 · 카드 등록 없음</p>
        </div>
        <figure id="hero-globe" className="relative z-0 mt-8 px-4 md:absolute md:inset-0 md:m-0 md:p-0 md:[mask-image:radial-gradient(ellipse_24%_27%_at_50%_42%,transparent_55%,black_100%)]">
          <WorldMap />
        </figure>
      </section>

      <section aria-labelledby="flow-title" className="border-t border-grey-100">
        <div className="mx-auto max-w-[1200px] px-6 py-16 md:py-32">
          <h2 id="flow-title" data-reveal className="max-w-2xl text-[30px] font-bold leading-[1.25] tracking-[-0.03em] md:text-[44px]">모은 데이터는<br />표 하나로 정리해요</h2>
          <p data-reveal style={i(1)} className="mt-5 max-w-xl text-[17px] leading-[1.75] text-body">여러 곳의 데이터를 블록으로 잇고, 원하는 결과는 말로 적어요. 아래는 결제 데이터를 고객별로 정리하는 예시예요.</p>
          <div className="mt-12 md:mt-16"><FlowCanvas /></div>
          <SnapRow label="서비스 세 가지" className="mt-10 grid md:mt-16 md:grid-cols-3 md:gap-12">
            {PRODUCTS.map((s, n) => (
              <li key={s.to} data-reveal style={i(n)} className="relative border-t-2 border-grey-200 pt-6">
                <span className="step-rule -top-0.5" />
                <h3 className="flex flex-wrap items-center gap-2.5 text-[21px] font-bold tracking-[-0.02em]">{s.title}{!s.live && <Chip>곧 열려요</Chip>}</h3>
                <p className="mt-3 text-[16px] leading-[1.75] text-body">{STEP[n]}</p>
                <Link to={s.to} className={`${more} mt-4 text-[15px]`}>자세히 보기<Arrow /></Link>
              </li>
            ))}
          </SnapRow>
        </div>
      </section>

      <Film />

      <section id="how" aria-labelledby="how-title" className="scroll-mt-16 border-t border-grey-100">
        <div className="mx-auto grid max-w-[1200px] gap-14 px-6 py-16 md:grid-cols-[6fr_5fr] md:gap-20 md:py-32">
          <div>
            <h2 id="how-title" data-reveal className="text-[30px] font-bold leading-[1.25] tracking-[-0.03em] text-balance md:text-[44px]">말 한마디에서<br />데이터셋까지</h2>
            <p data-reveal style={i(1)} className="mt-5 max-w-lg text-[17px] leading-[1.75] text-body">
              API 문서를 뒤지고 발급 절차를 알아보는 일은 에이전트가 맡아요. 사람은 무엇이 필요한지 말하고, 키를 받고, 결과를 고르면 돼요.
            </p>
            <SnapRow as="ol" label="데이터셋까지 다섯 단계" className="mt-10 grid md:mt-12">
              {HOW.map(([t, d], n) => (
                <li key={t} data-reveal style={i(n % 3)} className="route-step grid gap-x-5 max-md:content-start max-md:gap-y-3 md:grid-cols-[2.5rem_1fr] md:pb-9">
                  <span aria-hidden="true" className="grid size-10 place-items-center rounded-full bg-primary-weak text-[15px] font-bold text-primary-text tabular-nums">{n + 1}</span>
                  <div>
                    <h3 className="pt-1.5 text-[19px] font-bold tracking-[-0.02em] md:text-[20px]">{t}</h3>
                    <p className="mt-2 text-[16px] leading-[1.75] text-body">{d}</p>
                  </div>
                </li>
              ))}
            </SnapRow>
          </div>
          <div className="md:pt-24">
            <figure data-reveal style={i(1)} className="canvas-dots rounded-[var(--radius-card)] bg-grey-50 p-5 ring-1 ring-grey-100 md:sticky md:top-24 md:p-7">
              <AssistantSample />
              <figcaption className="mt-5 flex justify-end"><Chip>예시 화면</Chip></figcaption>
            </figure>
          </div>
        </div>
      </section>

      <section aria-labelledby="dir-title" className="bg-grey-50">
        <div className="mx-auto max-w-[1200px] px-6 py-16 md:py-32">
          <div className="grid gap-6 md:grid-cols-2 md:items-end md:gap-16">
            <h2 id="dir-title" data-reveal className="text-[30px] font-bold leading-[1.25] tracking-[-0.03em] text-balance md:text-[44px]">어디서 받는지 몰라도,<br />공개 데이터 {OPEN_DATA.length}곳에서 찾아요</h2>
            <p data-reveal style={i(1)} className="max-w-md text-[17px] leading-[1.75] text-body">
              기관마다 키 발급 페이지, 승인에 걸리는 시간, 확인된 요청 예시를 정리해 두었어요. 키가 필요 없는 곳은 바로 연결돼요.
            </p>
          </div>
          <div className="mt-12 grid gap-10 md:mt-14 md:grid-cols-2 md:gap-16">
            {([['국내', true], ['해외', false]] as const).map(([label, kr]) => (
              <div key={label} data-reveal style={i(kr ? 0 : 1)}>
                <h3 className="text-[15px] font-semibold text-sub">{label}</h3>
                <ul className="mt-3 border-b border-grey-200 max-md:grid max-md:grid-cols-2 max-md:gap-x-5">
                  {OPEN_DATA.filter((s) => s.kr === kr).map((s) => (
                    <li key={s.name} className="flex min-h-16 items-center gap-4 border-t border-grey-200 py-3 max-md:flex-col max-md:items-start max-md:gap-1.5">
                      <span className="min-w-0 leading-snug md:flex-1">
                        <span className="block text-[16px] font-semibold text-ink">{s.name}</span>
                        <span className="text-[14px] text-sub">{s.what}</span>
                      </span>
                      <span className="shrink-0 empty:hidden">{s.keyless && <Chip tone="blue">키 없이 연결</Chip>}</span>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
          <p className="mt-10 flex items-start gap-2 text-[15px] leading-[1.7] text-body">
            <Icon name="search" className="mt-1 size-4 shrink-0 text-primary" />
            목록에 없는 API도 OpenAPI(Swagger) 문서 주소를 주면 에이전트가 엔드포인트와 응답 열을 읽어 연결 초안을 만들어요.
          </p>
        </div>
      </section>

      <section aria-labelledby="conn-title" className="overflow-hidden py-16 md:py-32">
        <div className="mx-auto flex max-w-[1200px] flex-col gap-6 px-6 md:flex-row md:items-end md:justify-between">
          <div>
            <h2 id="conn-title" data-reveal className="text-[30px] font-bold leading-[1.25] tracking-[-0.03em] md:text-[44px]">회사 데이터도<br />연결 방식 그대로</h2>
            <p data-reveal style={i(1)} className="mt-5 max-w-xl text-[17px] leading-[1.75] text-body">
              {TOTAL}가지를 골라 연결하고, API와 PostgreSQL·MySQL 방식 데이터는 표로 가져와요. 저장하는 순간 실제로 접속해 보고 결과를 그대로 알려 드려요.
            </p>
          </div>
          <div className="flex items-center gap-3">
            <button type="button" className={`${btn('grey', 'sm')} motion-reduce:hidden`} onClick={() => setHeld(!held)}>{held ? '다시 움직이기' : '움직임 멈추기'}</button>
            <Link to="/integrations" className={more}>연결 서비스 전체 보기<Arrow /></Link>
          </div>
        </div>
        <div className="mt-12 grid gap-3">
          {[DATA, APIS].map((row, r) => (
            <div key={r} className={`marquee${held ? ' marquee-held' : ''}`}>
              {/* duration per tile, so both rows move at the same speed whatever their length */}
              <div className={`marquee-track${r ? ' marquee-track--rev' : ''}`} style={{ '--marquee-dur': `${row.length * 2.4}s` } as CSSProperties}>
                {[0, 1].map((copy) => (
                  <ul key={copy} aria-hidden={copy === 1 || undefined} className="flex gap-3">
                    {row.map((s) => <ServiceTile key={s[0]} s={s} />)}
                  </ul>
                ))}
              </div>
            </div>
          ))}
        </div>
      </section>

      <section aria-labelledby="trust-title" className="bg-grey-50">
        <div className="mx-auto grid max-w-[1200px] gap-12 px-6 py-16 md:grid-cols-[5fr_7fr] md:gap-16 md:py-32">
          <div><div className="md:sticky md:top-28">
            <h2 id="trust-title" data-reveal className="text-[30px] font-bold leading-[1.25] tracking-[-0.03em] text-balance md:text-[42px]">키를 맡기는 일이라<br />처음부터 이렇게 만들었어요</h2>
            <div className="mt-6 grid justify-items-start gap-1">
              <Link to="/security" className={`${more} py-2.5`}>보안 자세히 보기<Arrow /></Link>
              <Link to="/status" className={`${more} py-2.5`}>지금 서비스 상태 보기<Arrow /></Link>
            </div>
          </div></div>
          <SnapRow as="dl" label="키를 지키는 방법" className="grid gap-x-10 md:grid-cols-2">
            {TRUST.map(([ic, t, d], n) => (
              <div key={t} data-reveal style={i(n % 2)} className="border-t border-grey-200 py-7">
                <dt className="flex items-center gap-3 text-[18px] font-bold tracking-[-0.02em] text-ink">
                  <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-white text-primary ring-1 ring-grey-200"><Icon name={ic} className="size-5" /></span>{t}
                </dt>
                <dd className="mt-3 text-[15px] leading-[1.75] text-body">{d}</dd>
              </div>
            ))}
          </SnapRow>
        </div>
      </section>

      <section aria-labelledby="price-title" className="mx-auto max-w-[1200px] px-6 py-16 md:py-32">
        <div className="grid gap-12 md:grid-cols-[5fr_7fr] md:gap-16">
          <div>
            <h2 id="price-title" data-reveal className="text-[30px] font-bold leading-[1.25] tracking-[-0.03em] text-balance md:text-[42px]">베타 기간에는<br />무료예요</h2>
            <p data-reveal style={i(1)} className="mt-5 max-w-md text-[17px] leading-[1.75] text-body">지금은 무료 베타라 결제를 받지 않아요. 카드 등록, 자동 결제, 구독도 없어요. AI는 매달 정해진 사용 횟수 안에서 써요.</p>
          </div>
          <dl data-reveal style={i(1)} className="grid divide-y divide-grey-200 border-y border-grey-200">
            {PRICE.map(([t, d]) => (
              <div key={t} className="grid gap-1 py-5 sm:grid-cols-[11rem_1fr] sm:gap-6">
                <dt className="text-[16px] font-semibold text-ink">{t}</dt>
                <dd className="text-[16px] leading-[1.7] text-body">{d}</dd>
              </div>
            ))}
          </dl>
        </div>
      </section>

      <section aria-labelledby="faq-title" className="border-t border-grey-100">
        <div className="mx-auto max-w-[880px] px-6 py-16 md:py-28">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <h2 id="faq-title" data-reveal className="text-[28px] font-bold tracking-[-0.03em] md:text-[36px]">자주 묻는 질문</h2>
            <Link to="/faq" className={more}>질문 모두 보기<Arrow /></Link>
          </div>
          <div className="mt-8 divide-y divide-grey-100 overflow-hidden rounded-2xl border border-grey-100 bg-white">
            {FAQ.map(([q, a]) => (
              <details key={q} className="group">
                <summary className="flex cursor-pointer list-none items-center justify-between gap-4 px-5 py-4 text-[16px] font-semibold transition-colors hover:bg-grey-50 [&::-webkit-details-marker]:hidden">
                  <span className="min-w-0">{q}</span>
                  <Icon name="chevron" className="size-4 shrink-0 text-grey-400 transition-transform group-open:rotate-90" />
                </summary>
                <p className="px-5 pb-5 text-[15px] leading-relaxed text-body">{a}</p>
              </details>
            ))}
          </div>
        </div>
      </section>

      <CtaBand {...p} title="필요한 데이터를 말해 보세요" />
    </SiteShell>
  )
}

const HOW: [string, string][] = [
  ['필요한 데이터를 말해요', '‘서울 날씨를 매일 받고 싶어요’처럼 적으면, 목표와 필요한 열을 니즈로 정리해요.'],
  ['어디서 받는지 찾아요', '공개 데이터 디렉터리와 API 문서에서 맞는 출처와 엔드포인트를 골라, 연결 초안을 만들어 드려요.'],
  ['키만 발급받아요', '발급 페이지와 승인에 걸리는 시간을 알려 드려요. 붙여 넣은 키는 바로 암호화되고 다시 보이지 않아요.'],
  ['데이터셋으로 받아요', '실제로 접속해 확인한 뒤 가져와요. 가져올 때마다 버전이 남고, 1·6·24시간마다 새로 가져오게 정할 수 있어요.'],
  ['더 나은 방향을 알려 줘요', '모든 행을 살펴 품질 프로필을 만들고, 키로 쓸 열, 비어 있는 열, 개인정보로 보이는 열, 니즈에서 빠진 열을 짚어 드려요.'],
]

const STEP = [
  '연결할 곳을 고르고 키를 붙여 넣으면, 저장하는 순간 실제로 접속해 보고 결과를 알려 드려요.',
  '필요한 데이터를 말하면 출처를 찾아 연결을 제안하고, 연결된 DB에는 읽기 전용으로만 물어봐요.',
  '데이터셋과 연결을 블록으로 이어 결과 표 하나를 만들고, 미리 보거나 CSV로 받아요.',
]

const TRUST: [IconName, string, string][] = [
  ['lock', '넣은 키는 다시 볼 수 없어요', '키마다 따로 암호화해(봉투 암호화) 보관하고, 저장한 뒤에는 누구에게도 다시 보여 주지 않아요.'],
  ['shield', '워크스페이스끼리 섞이지 않아요', '데이터베이스가 워크스페이스마다 행 단위로 막아요. 워크스페이스 정보 없는 조회는 실패해요.'],
  ['check', 'DB는 읽기만 해요', '에이전트의 조회는 읽기 전용 트랜잭션과 시간 제한 안에서만 돌아요. 바꾸는 SQL은 관리자가 문장을 보고 승인해야 실행돼요.'],
  ['log', '기록은 고칠 수 없어요', '연결, 키 교체, 권한 변경을 활동 기록에 남기고, 기록을 해시로 이어 두어 바뀐 곳을 찾아내요.'],
]

const PRICE: [string, string][] = [
  ['무료', '데이터 연결, 공개 데이터 디렉터리, 데이터셋, 데이터 가공, 데이터셋 API'],
  ['AI 사용 횟수', '워크스페이스마다 매달 30회. 다 쓰면 다음 달 1일에 다시 채워지고, 내 Gemini 키를 넣으면 이어서 쓸 수 있어요.'],
  ['베타가 끝나면', 'AI를 더 쓸 때만 크레딧(1 크레딧 = 1원)을 충전해 써요. 구독료는 없고, 바뀌기 전에 미리 알려 드려요.'],
]

const FAQ: [string, string][] = [
  ['공개 데이터 키는 누가 발급받나요?', '사용자가 직접 발급받아요. 에이전트가 발급 페이지와 절차, 승인에 걸리는 시간을 알려 드리고, 받은 키를 붙여 넣으면 실제로 연결해 확인해요.'],
  ['붙여 넣은 키는 어디에 보관되나요?', '저장하는 순간 암호화해 보관하고, 화면이나 응답으로 다시 보여 주지 않아요. 바꾸려면 새 키를 넣으면 되고, 이전 키는 바로 폐기돼요.'],
  ['AI에게 제 데이터가 다 넘어가나요?', '아니요. 열 이름과 형식, 그리고 개인정보로 보이는 값을 가린 표본만 보내요. 실제 계산은 Nexus 서버에서 해요.'],
  ['팀이 함께 쓸 수 있나요?', '워크스페이스에 메일로 초대하면 돼요. 소유자, 관리자, 편집자, 뷰어 역할로 할 수 있는 일을 나눠요.'],
]
