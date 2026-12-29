import type { CSSProperties } from 'react'
import { Icon, type IconName } from '../../lib/icons'
import { Chip } from '../../lib/ui'

const lift = 'shadow-[0_1px_2px_rgb(0_23_51/0.05),0_6px_16px_rgb(0_23_51/0.06)]'

const at = (i: number) => ({ '--i': i }) as CSSProperties

// The assistant flow (docs/architecture/12) in one picture: need -> source -> key -> dataset -> suggestion. Sample content.
export function AssistantSample() {
  return (
    <div aria-hidden="true" className="grid gap-3">
      <p style={at(1)} className="rv ml-auto max-w-[85%] rounded-2xl rounded-br-md bg-primary px-4 py-3 text-[15px] font-medium text-white">서울 날씨를 매일 받아 보고 싶어요</p>
      <div style={at(5)} className={`rv max-w-[94%] rounded-2xl rounded-bl-md bg-white p-4 ${lift}`}>
        <p className="flex items-center gap-2 text-[14px] font-semibold text-ink"><Icon name="spark" className="size-4 text-primary" />여기서 받을 수 있어요</p>
        <div className="mt-3 flex items-center gap-3 rounded-xl bg-grey-50 px-3 py-2.5">
          <span className="grid size-9 shrink-0 place-items-center rounded-[10px] bg-white text-primary ring-1 ring-grey-200"><Icon name="db" className="size-[18px]" /></span>
          <span className="min-w-0 flex-1 leading-tight"><span className="block text-[15px] font-semibold text-ink">기상청 API허브</span><span className="text-[13px] text-sub">관측·예보 · 인증키 필요</span></span>
        </div>
        <p className="mt-3 text-[14px] leading-relaxed text-body">회원 가입 후 휴대전화 인증을 하면 키가 나와요. 받은 키만 붙여 넣어 주세요.</p>
      </div>
      <div style={at(10)} className={`rv flex items-center gap-3 rounded-2xl bg-white p-3.5 ${lift}`}>
        <span className="grid size-9 shrink-0 place-items-center rounded-[10px] bg-primary-weak text-primary"><Icon name="key" className="size-[18px]" /></span>
        <span className="min-w-0 flex-1 leading-tight"><span className="block text-[14px] font-semibold text-ink">인증키</span><span className="font-mono text-[13px] text-sub">••••••••••••</span></span>
        <span className="rv" style={at(13)}><Chip tone="blue">암호화해 보관</Chip></span>
      </div>
      <div style={at(16)} className={`rv rounded-2xl bg-white p-4 ${lift}`}>
        <p className="flex items-center gap-2 text-[15px] font-semibold text-ink"><Icon name="table" className="size-4 text-primary" />서울 초단기실황<span className="ml-auto text-[13px] font-medium text-sub">버전 3</span></p>
        <p style={at(19)} className="rv mt-3 flex gap-2 rounded-xl bg-primary-weak px-3 py-2.5 text-[14px] leading-relaxed text-ink">
          <Icon name="spark" className="mt-0.5 size-4 shrink-0 text-primary" />‘baseDate’는 날짜 열이에요. 기간별 집계나 변경분 적재 기준으로 쓸 수 있어요.
        </p>
      </div>
    </div>
  )
}

// A pipeline as the console builds it: pick data, blocks, an AI step, the result. Sample content.
export function PipelineSample() {
  const steps: [IconName, string, string][] = [
    ['table', '데이터 고르기', '데이터셋 ‘서울 초단기실황’'],
    ['layers', '조건 거르기', '기온이 비어 있지 않은 행'],
    ['spark', 'AI에게 말로 요청', '‘날짜별 평균 기온으로 묶어 줘’'],
    ['download', '결과 표', '미리보기 · CSV로 받기'],
  ]
  return (
    <ol aria-hidden="true" className="grid gap-4">
      {steps.map(([i, t, d], n) => (
        <li key={t} style={at(n * 3 + 1)} className={`rv relative flex items-center gap-4 rounded-2xl bg-white p-3 ${lift}`}>
          {n > 0 && <span className="absolute -top-4 left-8 h-4 w-0.5 bg-grey-300"><span className="join-dot" style={at(n)} /></span>}
          <span className={`grid size-10 shrink-0 place-items-center rounded-xl ${n === 2 ? 'bg-primary text-white' : 'bg-primary-weak text-primary'}`}><Icon name={i} className="size-5" /></span>
          <span className="flex-1 leading-tight"><span className="block text-[15px] font-semibold text-ink">{t}</span><span className="text-[13px] text-sub">{d}</span></span>
        </li>
      ))}
    </ol>
  )
}

// n8n-style flow picture of the product: sources -> assistant -> table -> outputs. Sample content, labelled.
export function FlowCanvas() {
  const src = [['API', '결제 API', 58, true], ['DB', 'PostgreSQL', 178, true], ['S3', 'S3 파일', 298, true]] as const // node centres 90/210/330
  const out = [['미리보기', 126], ['CSV', 246]] as const // centres 150/270
  // Every connector runs port to port: it starts and ends on a port ring at a node's edge.
  const edges = [
    ...src.map(([, , y]) => elbow(212, y + 32, 262, 312, 210, 14)),
    'M592 210 H632',
    ...out.map(([, y]) => elbow(812, 210, 842, 872, y + 24, 14)),
  ]
  const ports = [...src.map(([, , y]) => [212, y + 32]), [312, 210], [592, 210], [632, 210], [812, 210], ...out.map(([, y]) => [872, y + 24])]
  return (
    <figure data-reveal className="relative overflow-hidden rounded-[32px] bg-grey-50 ring-1 ring-grey-100">
      <figcaption className="absolute bottom-4 left-4 z-10 md:bottom-5 md:left-5"><Chip>예시</Chip></figcaption>
      <svg viewBox="0 0 1000 420" role="img" aria-label="API, 데이터베이스, 파일 저장소의 데이터가 에이전트를 거쳐 표가 되고, 미리보기와 CSV로 나가는 흐름 (예시)" className="hidden w-full md:block">
        <defs>
          <pattern id="dots" width="20" height="20" patternUnits="userSpaceOnUse"><circle cx="1.5" cy="1.5" r="1.2" fill="var(--color-grey-300)" /></pattern>
          <filter id="lift" x="-10%" y="-10%" width="120%" height="130%"><feDropShadow dx="0" dy="3" stdDeviation="6" floodColor="#001733" floodOpacity="0.07" /></filter>
        </defs>
        <rect width="1000" height="420" fill="url(#dots)" opacity="0.6" />
        {edges.map((d, i) => (
          <g key={i}>
            <path d={d} pathLength={1} className="rv-draw" style={{ '--i': i < 3 ? 2 : i === 3 ? 5 : 7 } as CSSProperties} fill="none" stroke="var(--color-edge)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
            <circle r="3.5" fill="var(--color-primary)" className="flow-dot" style={{ offsetPath: `path("${d}")`, animationDelay: `${1.6 + i * 0.35}s` }} />
          </g>
        ))}
        {src.map(([l, n, y, live], i) => (
          <g key={n} filter="url(#lift)" className="rv" style={{ '--i': i } as CSSProperties}>
            <rect x="32" y={y} width="180" height="64" rx="16" fill="var(--color-white)" />
            <rect x="46" y={y + 14} width="36" height="36" rx="10" fill="var(--color-grey-100)" />
            <text x="64" y={y + 37} textAnchor="middle" fontSize="12" fontWeight="700" fill="var(--color-body)">{l}</text>
            <text x="94" y={y + 29} fontSize="16" fontWeight="700" fill="var(--color-ink)">{n}</text>
            <text x="94" y={y + 48} fontSize="13" fontWeight="600" fill={live ? 'var(--color-ok)' : 'var(--color-sub)'}>{live ? '연결됨' : '곧 열려요'}</text>
          </g>
        ))}
        <g filter="url(#lift)" className="rv" style={{ '--i': 3 } as CSSProperties}>
          <rect x="312" y="62" width="280" height="296" rx="20" fill="var(--color-white)" />
          <text x="334" y="96" fontSize="15" fontWeight="700" fill="var(--color-ink)">에이전트</text>
          <rect x="370" y="114" width="202" height="40" rx="14" fill="var(--color-primary)" />
          <text x="471" y="139" textAnchor="middle" fontSize="14" fill="var(--color-white)">지난달 결제를 고객별로</text>
          <text x="334" y="186" fontSize="13" fontWeight="600" fill="var(--color-sub)">이렇게 정리할 수 있어요</text>
          {[['고객별 결제 합계', true, 202], ['주별 추이', true, 250], ['환불 건 따로 보기', false, 298]].map(([t, on, y]) => (
            <g key={String(t)}>
              <rect x="332" y={Number(y)} width="240" height="40" rx="12" fill={on ? 'var(--color-primary-weak)' : 'var(--color-grey-50)'} />
              <rect x="346" y={Number(y) + 12} width="16" height="16" rx="4" fill={on ? 'var(--color-primary)' : 'var(--color-white)'} stroke={on ? 'none' : 'var(--color-grey-300)'} strokeWidth="2" />
              {on && <path d={`M350 ${Number(y) + 20.5}l3 3 5.5-6`} pathLength={1} className="rv-draw" style={{ '--i': Number(y) < 240 ? 5 : 6 } as CSSProperties} fill="none" stroke="var(--color-white)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />}
              <text x="372" y={Number(y) + 25} fontSize="14" fontWeight="500" fill="var(--color-ink)">{String(t)}</text>
            </g>
          ))}
        </g>
        <g filter="url(#lift)" className="rv" style={{ '--i': 5 } as CSSProperties}>
          <rect x="632" y="104" width="180" height="212" rx="20" fill="var(--color-white)" />
          <text x="652" y="138" fontSize="15" fontWeight="700" fill="var(--color-ink)">결과 표</text>
          {[['가나상사', '124만'], ['다라마켓', '86만'], ['마바랩', '41만'], ['사아스토어', '29만']].map(([a, b], i) => (
            <g key={a} className="rv" style={{ '--i': 6 + i * 0.6 } as CSSProperties}>
              <line x1="652" x2="792" y1={156 + i * 38} y2={156 + i * 38} stroke="var(--color-grey-100)" strokeWidth="2" />
              <text x="652" y={181 + i * 38} fontSize="14" fontWeight="500" fill="var(--color-grey-800)">{a}</text>
              <text x="792" y={181 + i * 38} textAnchor="end" fontSize="14" fill="var(--color-body)">{b}</text>
            </g>
          ))}
        </g>
        {out.map(([t, y], i) => (
          <g key={t} filter="url(#lift)" className="rv" style={{ '--i': 8 + i } as CSSProperties}>
            <rect x="872" y={y} width="104" height="48" rx="14" fill="var(--color-white)" />
            <text x="924" y={y + 30} textAnchor="middle" fontSize="14" fontWeight="700" fill="var(--color-ink)">{t}</text>
          </g>
        ))}
        {ports.map(([x, y]) => <circle key={`${x}-${y}`} cx={x} cy={y} r="5" fill="var(--color-white)" stroke="var(--color-grey-400)" strokeWidth="2" />)}
      </svg>
      <MobileFlow src={src} />
    </figure>
  )
}

// Below md the 1000-unit canvas would shrink its text to ~5px, so the same flow is laid out vertically at real sizes.
function MobileFlow({ src }: { src: readonly (readonly [string, string, number, boolean])[] }) {
  const box = 'rounded-2xl bg-white p-4 shadow-[0_2px_8px_rgba(0,23,51,0.06)]'
  // Same staging as the desktop canvas: blocks rise in turn (.rv), then a dot keeps running down each connector.
  const join = (i: number) => <div className="rv relative mx-auto h-6 w-0.5 bg-grey-400" style={at(i)}><span className="join-dot" style={at((i - 3) / 2)} /></div>
  return (
    <div className="grid p-4 pb-16 md:hidden" aria-hidden="true">
      <div className="grid grid-cols-3 gap-2">
        {src.map(([l, n, , live], i) => (
          <div key={n} className={`rv ${box} grid justify-items-center gap-1.5 !px-1 text-center`} style={at(i)}>
            <span className="grid size-9 place-items-center rounded-[10px] bg-grey-100 text-[13px] font-bold text-body">{l}</span>
            <b className="text-[14px]">{n}</b>
            <span className={`text-[13px] font-semibold ${live ? 'text-ok' : 'text-sub'}`}>{live ? '연결됨' : '곧 열려요'}</span>
          </div>
        ))}
      </div>
      {join(3)}
      <div className={`rv ${box}`} style={at(4)}>
        <p className="flex justify-between text-[15px] font-bold">에이전트</p>
        <p className="mt-3 w-fit rounded-[14px] bg-primary px-3 py-2 text-[14px] text-white">지난달 결제를 고객별로</p>
        <p className="mt-3 text-[14px] text-body">고객별 결제 합계 · 주별 추이</p>
      </div>
      {join(5)}
      <div className={`rv ${box}`} style={at(6)}>
        <p className="flex justify-between text-[15px] font-bold">결과 표</p>
        {[['가나상사', '124만'], ['다라마켓', '86만'], ['마바랩', '41만']].map(([a, b]) => (
          <p key={a} className="mt-2 flex justify-between border-t border-grey-100 pt-2 text-[14px] tabular-nums"><span>{a}</span><span className="text-body">{b}</span></p>
        ))}
      </div>
      {join(7)}
      <div className="rv grid grid-cols-2 gap-2" style={at(8)}>
        {['미리보기', 'CSV'].map((t) => <span key={t} className={`${box} p-3 text-center text-[14px] font-bold`}>{t}</span>)}
      </div>
    </div>
  )
}

// Orthogonal connector: horizontal, a 90° turn at mx, vertical, another turn, horizontal; corners rounded by r.
function elbow(x1: number, y1: number, mx: number, x2: number, y2: number, r = 10) {
  if (y1 === y2) return `M${x1} ${y1} H${x2}`
  const d = y2 > y1 ? 1 : -1
  const k = Math.min(r, Math.abs(y2 - y1) / 2)
  return `M${x1} ${y1} H${mx - k} Q${mx} ${y1} ${mx} ${y1 + d * k} V${y2 - d * k} Q${mx} ${y2} ${mx + k} ${y2} H${x2}`
}
