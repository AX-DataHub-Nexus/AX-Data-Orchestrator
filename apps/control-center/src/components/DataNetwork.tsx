import { useEffect, useRef, useState } from 'react'

// Decorative 3D backdrop: sources on the left stream into one pipeline node, which feeds API nodes on the right.
// three is imported inside the effect, so it loads as its own chunk only when this component mounts.
const SOURCES = 7
const APIS = 3
const PARTICLES = 90

function hasWebGL() {
  try { return !!document.createElement('canvas').getContext('webgl2') } catch { return false }
}

export function DataNetwork({ className = '' }: { className?: string }) {
  const host = useRef<HTMLDivElement>(null)
  const [fallback, setFallback] = useState(() => !hasWebGL())

  useEffect(() => {
    const el = host.current!
    if (fallback) return
    let stop = () => {}
    let cancelled = false

    import('three').then((T) => {
      if (cancelled) return
      const still = matchMedia('(prefers-reduced-motion: reduce)').matches
      const css = getComputedStyle(document.documentElement)
      const blue = new T.Color(css.getPropertyValue('--color-primary').trim() || '#2a6de6')
      const soft = new T.Color(css.getPropertyValue('--color-grey-400').trim() || '#b0b8c1')

      let renderer: InstanceType<typeof T.WebGLRenderer>
      try { renderer = new T.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'low-power' }) } catch { setFallback(true); return }
      renderer.setPixelRatio(Math.min(devicePixelRatio, 2))
      renderer.setClearColor(0x000000, 0)
      renderer.domElement.setAttribute('aria-hidden', 'true')
      renderer.domElement.style.display = 'block'
      el.appendChild(renderer.domElement)

      const scene = new T.Scene()
      const camera = new T.PerspectiveCamera(40, 1, 0.1, 50)
      camera.position.set(0, 0.6, 9.5)
      camera.lookAt(0, 0, 0)
      const group = new T.Group()
      scene.add(group)

      // Round point sprite drawn once on a small canvas.
      const dot = document.createElement('canvas')
      dot.width = dot.height = 64
      const g = dot.getContext('2d')!
      const grad = g.createRadialGradient(32, 32, 0, 32, 32, 32)
      grad.addColorStop(0, 'rgba(255,255,255,1)'); grad.addColorStop(0.45, 'rgba(255,255,255,0.9)'); grad.addColorStop(1, 'rgba(255,255,255,0)')
      g.fillStyle = grad; g.fillRect(0, 0, 64, 64)
      const sprite = new T.CanvasTexture(dot)

      const hub = new T.Vector3(0, 0, 0)
      const ring = (n: number, x: number, r: number) => Array.from({ length: n }, (_, k) => {
        const a = (k / n) * Math.PI * 2 + 0.4
        return new T.Vector3(x + Math.sin(a * 2) * 0.35, Math.cos(a) * r, Math.sin(a) * r * 0.9)
      })
      const srcs = ring(SOURCES, -4.2, 1.9)
      const apis = ring(APIS, 4.2, 1.3)
      // Each route is a gentle quadratic curve; particles ride source→hub or hub→api.
      const routes = [...srcs.map((s) => [s, hub] as const), ...apis.map((a) => [hub, a] as const)].map(([a, b]) => {
        const mid = a.clone().lerp(b, 0.5).add(new T.Vector3(0, 0, (a.z + b.z) * 0.4 + 0.6))
        return new T.QuadraticBezierCurve3(a, mid, b)
      })

      const lineGeo = new T.BufferGeometry().setFromPoints(routes.flatMap((c) => {
        const p = c.getPoints(24)
        return p.slice(1).flatMap((q, k) => [p[k], q])
      }))
      const lineMat = new T.LineBasicMaterial({ color: blue, transparent: true, opacity: 0.18 })
      group.add(new T.LineSegments(lineGeo, lineMat))

      const nodeGeo = new T.BufferGeometry().setFromPoints([...srcs, ...apis, hub])
      const nodeMat = new T.PointsMaterial({ color: blue, size: 0.34, map: sprite, transparent: true, depthWrite: false })
      group.add(new T.Points(nodeGeo, nodeMat))

      // Faint dust around the hub gives the scene depth.
      const dust = new Float32Array(240 * 3).map(() => (Math.random() - 0.5) * 11)
      const dustGeo = new T.BufferGeometry()
      dustGeo.setAttribute('position', new T.BufferAttribute(dust, 3))
      const dustMat = new T.PointsMaterial({ color: soft, size: 0.06, map: sprite, transparent: true, opacity: 0.6, depthWrite: false })
      group.add(new T.Points(dustGeo, dustMat))

      const seeds = Array.from({ length: PARTICLES }, (_, k) => ({ route: k % routes.length, t: Math.random(), speed: 0.08 + Math.random() * 0.08 }))
      const flow = new Float32Array(PARTICLES * 3)
      const flowGeo = new T.BufferGeometry()
      flowGeo.setAttribute('position', new T.BufferAttribute(flow, 3))
      const flowMat = new T.PointsMaterial({ color: blue, size: 0.12, map: sprite, transparent: true, depthWrite: false, blending: T.AdditiveBlending })
      group.add(new T.Points(flowGeo, flowMat))
      const tmp = new T.Vector3()
      const place = (dt: number) => {
        seeds.forEach((s, k) => {
          s.t = (s.t + s.speed * dt) % 1
          routes[s.route].getPoint(s.t, tmp).toArray(flow, k * 3)
        })
        flowGeo.attributes.position.needsUpdate = true
      }

      const resize = () => {
        const w = el.clientWidth, h = el.clientHeight
        if (!w || !h) return
        renderer.setSize(w, h, false)
        renderer.domElement.style.width = '100%'; renderer.domElement.style.height = '100%'
        camera.aspect = w / h
        camera.position.z = w / h < 1.2 ? 13 : 9.5 // narrow boxes: step back so both ends stay in frame
        camera.updateProjectionMatrix()
        renderer.render(scene, camera)
      }

      let frame = 0, last = performance.now(), onScreen = true
      const tick = (now: number) => {
        const dt = Math.min((now - last) / 1000, 0.05)
        last = now
        place(dt)
        group.rotation.y = Math.sin(now / 9000) * 0.35
        group.rotation.x = Math.sin(now / 13000) * 0.08
        renderer.render(scene, camera)
        frame = requestAnimationFrame(tick)
      }
      const run = () => {
        if (still || frame || !onScreen || document.hidden) return
        last = performance.now(); frame = requestAnimationFrame(tick)
      }
      const pause = () => { cancelAnimationFrame(frame); frame = 0 }

      place(0)
      resize()
      const ro = new ResizeObserver(resize)
      ro.observe(el)
      const io = new IntersectionObserver(([e]) => { onScreen = e.isIntersecting; if (onScreen) run(); else pause() })
      io.observe(el)
      const onVis = () => (document.hidden ? pause() : run())
      document.addEventListener('visibilitychange', onVis)
      run()

      stop = () => {
        pause(); ro.disconnect(); io.disconnect()
        document.removeEventListener('visibilitychange', onVis)
        ;[lineGeo, nodeGeo, dustGeo, flowGeo, lineMat, nodeMat, dustMat, flowMat, sprite].forEach((d) => d.dispose())
        renderer.dispose(); renderer.domElement.remove()
      }
    }, () => setFallback(true))

    return () => { cancelled = true; stop() }
  }, [fallback])

  return (
    <div ref={host} aria-hidden="true" className={className}>
      {fallback && <div className="network-fallback size-full" />}
    </div>
  )
}
