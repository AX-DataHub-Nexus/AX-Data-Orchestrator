import type { CSSProperties } from 'react'
import { Icon } from '../../lib/icons'
import { AIS, DBS, OPEN_DATA, PROTOCOLS, STORAGE, TOTAL, WORKS, type Service } from './data'
import { CtaBand, ServiceTile, SiteShell, type SiteProps } from './Shell'

const GROUPS: [string, Service[]][] = [
  ['데이터베이스', DBS], ['파일 저장소', STORAGE], ['연결 방식', PROTOCOLS], ['AI', AIS], ['업무 · 개발 · 수집', WORKS],
]

export function Integrations(p: SiteProps) {
  return (
    <SiteShell {...p} title="연결 서비스">
      <section className="relative overflow-hidden border-b border-grey-100">
        <div aria-hidden="true" className="hero-wash pointer-events-none absolute inset-x-0 top-0 h-[520px]" />
        <div className="relative mx-auto max-w-[1200px] px-6 py-20 text-center md:py-28">
          <h1 data-reveal className="mx-auto max-w-3xl text-[38px] font-bold leading-[1.18] tracking-[-0.04em] text-balance md:text-[60px]">골라서 연결하는<br />{TOTAL}가지 서비스와 방식</h1>
          <p data-reveal style={{ '--i': 1 } as CSSProperties} className="mx-auto mt-6 max-w-[38rem] text-[17px] leading-[1.75] text-body md:text-[19px]">
            PostgreSQL·MySQL·SQL Server·Oracle·MongoDB·Redis·ClickHouse·Elasticsearch·S3·REST·MCP·웹훅 연결 방식(프로토콜)은 실제 서버로 검증했어요. 서비스마다 주소와 보안 설정의 기본값을 채워 두었고, 같은 방식을 쓰는 다른 서비스도 그대로 연결돼요. GraphQL은 베타예요.
          </p>
          <ul data-reveal style={{ '--i': 2 } as CSSProperties} className="mt-10 flex flex-wrap justify-center gap-2">
            {GROUPS.map(([g, list]) => <li key={g}><a href={`#${g}`} className="inline-flex h-10 items-center gap-2 rounded-full bg-white px-4 text-[14px] font-semibold text-body ring-1 ring-grey-200 transition-colors hover:text-ink hover:ring-grey-300">{g}<span className="text-sub tabular-nums">{list.length}</span></a></li>)}
          </ul>
        </div>
      </section>

      <div className="mx-auto grid max-w-[1200px] gap-12 px-6 py-16 md:gap-16 md:py-24">
        {GROUPS.map(([g, list]) => (
          <section key={g} id={g} data-reveal className="min-w-0 scroll-mt-24">
            <h2 className="flex items-baseline gap-3 text-[22px] font-bold md:text-[26px]">{g}<span className="text-[16px] font-semibold text-sub tabular-nums">{list.length}</span></h2>
            <ul className="mt-6 grid grid-cols-2 gap-2.5 sm:gap-3 lg:grid-cols-4">
              {list.map((s) => <ServiceTile key={s[0]} s={s} wrap />)}
            </ul>
          </section>
        ))}
        <div className="grid gap-6 border-t border-grey-200 pt-10">
          <p className="flex items-start gap-2 text-[15px] leading-[1.7] text-body">
            <Icon name="code" className="mt-1 size-4 shrink-0 text-primary" />
            찾는 서비스가 없나요? ‘REST API’로 주소와 키만 있으면 대부분의 API를 연결할 수 있어요.
          </p>
          <p className="flex items-start gap-2 text-[15px] leading-[1.7] text-body">
            <Icon name="search" className="mt-1 size-4 shrink-0 text-primary" />
            공개 데이터 {OPEN_DATA.length}곳(공공데이터포털, KOSIS, 한국은행 ECOS 등)은 연결 화면의 공개 데이터에 따로 있어요. 에이전트가 니즈에 맞는 곳을 찾아 드려요.
          </p>
        </div>
      </div>

      <CtaBand {...p} title="쓰는 서비스를 연결해 보세요" />
    </SiteShell>
  )
}
