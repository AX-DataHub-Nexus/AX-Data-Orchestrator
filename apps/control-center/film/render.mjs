// Renders film.html to public/film/{nexus.mp4,nexus.webp}. Needs an ffmpeg with libx264 (not a project dependency):
//   FFMPEG=/path/to/ffmpeg node film/render.mjs            the film and its poster
//   OUT=/some/dir node film/render.mjs 1.2 5.9             stills at those seconds only
import { chromium } from '@playwright/test'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { fileURLToPath } from 'node:url'

const FPS = 30, POSTER = 9.6
const here = (p) => fileURLToPath(new URL(p, import.meta.url))
const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1200, height: 900 }, deviceScaleFactor: 1.2 })
await page.goto(new URL('film.html#still', import.meta.url).href)
await page.evaluate(() => Promise.all([500, 600, 700].map((w) => document.fonts.load(`${w} 40px "Pretendard Variable"`, '가A1'))))
const shot = async (t, path) => { await page.evaluate((x) => window.seek(x), t); return page.screenshot({ path }) }

const stills = process.argv.slice(2).map(Number)
if (stills.length) for (const t of stills) await shot(t, `${process.env.OUT ?? '.'}/film-${t.toFixed(2).padStart(5, '0')}.png`)
else {
  const ffmpeg = (args) => spawn(process.env.FFMPEG ?? 'ffmpeg', ['-y', '-loglevel', 'error', '-f', 'image2pipe', '-c:v', 'png', ...args], { stdio: ['pipe', 'inherit', 'inherit'] })
  const finish = async (p) => { p.stdin.end(); const [code] = await once(p, 'close'); if (code) throw new Error(`ffmpeg exited with ${code}`) }
  const film = ffmpeg(['-framerate', String(FPS), '-i', '-', '-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p',
    '-c:v', 'libx264', '-preset', 'veryslow', '-tune', 'animation', '-crf', '20', '-x264-params', 'colorprim=bt709:transfer=bt709:colormatrix=bt709', '-movflags', '+faststart', here('../public/film/nexus.mp4')])
  const frames = Math.round(await page.evaluate(() => window.DURATION) * FPS)
  for (let f = 0; f < frames; f++) if (!film.stdin.write(await shot(f / FPS))) await once(film.stdin, 'drain')
  await finish(film)
  const poster = ffmpeg(['-i', '-', '-c:v', 'libwebp', '-quality', '86', here('../public/film/nexus.webp')])
  poster.stdin.write(await shot(POSTER))
  await finish(poster)
}
await browser.close()
