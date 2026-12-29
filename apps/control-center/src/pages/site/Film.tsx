import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { Icon } from '../../lib/icons'
import { useReducedMotion } from '../../lib/motion'
import { btn, Chip } from '../../lib/ui'

const SRC = '/film/nexus.mp4'  // made by apps/control-center/film (film.html + render.mjs)

// The film in words, for anyone who does not watch it. Same steps and numbers as film.html.
const SCRIPT = [
  ['연결', '예시 데이터(가상 주문)를 연결하면 200행이 표로 들어와요.'],
  ['정리', '‘취소는 빼고, 상품별로 묶어 줘’라고 적으면 취소 주문이 빠지고, 상품 6개의 수량 합계 표가 돼요.'],
  ['질문', '에이전트에게 가장 많이 팔린 상품을 물으면 ‘모니터 암, 60개’라고 답해요.'],
  ['API', '같은 행을 GET /api/v1/datasets/…/rows 응답(JSON)으로 받아요.'],
]

/** The product film: plays once while in view, with a visible control; under reduced motion only the poster until asked. */
export function Film() {
  const video = useRef<HTMLVideoElement>(null)
  const want = useRef(false)  // the latest wish, so a download that ends after a pause or a scroll away stays quiet
  const held = useRef(false)  // paused by the visitor or watched to the end: scrolling back does not restart it
  const loading = useRef(false)
  const [state, setState] = useState<'idle' | 'playing' | 'ended'>('idle')
  const reduced = useReducedMotion()

  const play = async () => {
    const v = video.current
    if (!v) return
    want.current = true
    if (!v.src) {
      if (loading.current) return
      loading.current = true
      try {
        const r = await fetch(SRC)
        if (!r.ok) throw new Error(String(r.status))
        v.src = URL.createObjectURL(await r.blob())  // see public/_headers: Safari cannot stream it from Pages
      } catch { return } finally { loading.current = false }  // the poster stays, and the button tries again
    }
    if (want.current && video.current) v.play().catch(() => {})  // refused by the browser: the button is still there
  }
  const pause = () => { want.current = false; video.current?.pause() }

  useEffect(() => {
    if (reduced) pause()
    const io = new IntersectionObserver(([e]) => {
      if (!e.isIntersecting) pause()
      else if (!reduced && !held.current) void play()
    }, { threshold: 0.5 })
    io.observe(video.current!)
    return () => io.disconnect()
  }, [reduced])
  useEffect(() => {
    const v = video.current!
    return () => { want.current = false; if (v.src) URL.revokeObjectURL(v.src) }
  }, [])

  const playing = state === 'playing'
  return (
    <section id="film" aria-labelledby="film-title" className="scroll-mt-16 border-t border-grey-100">
      <div className="mx-auto grid max-w-[1200px] gap-10 px-6 py-16 md:grid-cols-[4fr_8fr] md:items-center md:gap-14 md:py-28">
        <div>
          <h2 id="film-title" data-reveal className="text-[30px] font-bold leading-[1.25] tracking-[-0.03em] text-balance md:text-[40px]">주문 데이터 하나가<br />API가 되기까지</h2>
          <p data-reveal style={{ '--i': 1 } as CSSProperties} className="mt-5 text-[17px] leading-[1.75] text-body">가입하면 바로 써 볼 수 있는 예시 데이터로, 연결부터 API까지 22초에 담았어요.</p>
          <details className="group mt-4">
            <summary className="flex min-h-11 w-fit cursor-pointer list-none items-center gap-1 text-[15px] font-semibold text-primary-text [&::-webkit-details-marker]:hidden">
              영상 내용 글로 읽기<Icon name="chevron" className="size-4 transition-transform group-open:rotate-90" />
            </summary>
            <ol className="mt-2 grid gap-3 text-[15px] leading-[1.7] text-body">
              {SCRIPT.map(([t, d]) => <li key={t}><b className="font-semibold text-ink">{t}</b> {d}</li>)}
            </ol>
          </details>
        </div>
        <figure data-reveal style={{ '--i': 1 } as CSSProperties} className="max-md:-mx-4">
          <video ref={video} width={1440} height={1080} poster="/film/nexus.webp" muted playsInline preload="none"
            aria-label="Nexus 소개 영상, 소리 없음. 내용은 ‘영상 내용 글로 읽기’에 있어요."
            onPlay={() => setState('playing')} onPause={() => setState('idle')} onError={() => setState('idle')} onEnded={() => { held.current = true; setState('ended') }}
            className="block aspect-[4/3] h-auto w-full rounded-[20px] bg-grey-50 object-cover ring-1 ring-grey-200 md:rounded-[28px]" />
          <figcaption className="mt-3 flex items-center justify-between gap-3 max-md:px-4">
            <Chip>예시 데이터로 재구성한 화면</Chip>
            <button type="button" className={btn('grey', 'sm')} onClick={() => { held.current = playing; if (playing) pause(); else void play() }}>
              <Icon name={playing ? 'pause' : state === 'ended' ? 'refresh' : 'play'} />{playing ? '영상 멈춤' : state === 'ended' ? '다시 보기' : '영상 재생'}
            </button>
          </figcaption>
        </figure>
      </div>
    </section>
  )
}
