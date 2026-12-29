# Pages Functions

`api/[[path]].ts` proxies `/api/*` from Cloudflare Pages to the Render API, so the console and API share one origin (ADR-0016 §1). `public/_routes.json` limits Functions to `/api/*`, so static files never use the daily Functions quota. `public/assets/404.html` makes a missing `/assets/*` file a 404 (the rest of the site keeps the SPA fallback to `index.html`).

## Settings (Cloudflare dashboard > Workers & Pages > project > Settings)
- Root directory: `apps/control-center`. Build command: `npm run build`. Output: `dist`. Pages finds `functions/` next to the output.
- Variables and Secrets, **Production only**, both type Secret:
  - `RENDER_ORIGIN`: the Render service URL, e.g. `https://ax-cdp-product.onrender.com` (no trailing path).
  - `ORIGIN_SECRET`: the same value as `UDCP_ORIGIN_SECRET` on Render. Generate it once (e.g. `openssl rand -base64 32`) and paste it into both. Never commit it.
- Builds > Preview deployments: **off** (previews are a different origin, and without `ORIGIN_SECRET` the API answers 404).

## Behaviour
- Removes client-sent `X-Origin-Auth` and `X-Client-IP`, then sets `X-Origin-Auth` and `X-Client-IP` (from `CF-Connecting-IP`).
- Passes method, body, headers, cookies and `Set-Cookie` unchanged. Uses `redirect: manual`, so the login 302 reaches the browser. Sets `Cache-Control: no-store`.
- 404 for `/api/v1/docs*`, `/api/v1/redoc*`, `/api/v1/openapi.json`. 413 `FILE.TOO_LARGE` above 2 MB (Content-Length).
- No response headers within 90 s, or the upstream is unreachable: 502 problem JSON with `NET.CONNECT_REFUSED`.

Type check: `npx tsc -b` (references `functions/tsconfig.json`). Vite does not bundle this folder.
