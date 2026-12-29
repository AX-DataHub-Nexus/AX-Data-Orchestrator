import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, type Plugin } from 'vite'

// Content-Security-Policy for production builds only (the dev server's HMR needs inline scripts). Third-party script
// is limited to the Toss payment SDK. Login runs through the API (BFF): the page never talks to the OIDC issuer, and no
// token is reachable from script, so a compromised SDK cannot lift one.
function csp(): Plugin {
  const policy = [
    "default-src 'self'", "base-uri 'self'", "object-src 'none'", "form-action 'self' https://*.tosspayments.com",
    "script-src 'self' https://js.tosspayments.com", "style-src 'self' 'unsafe-inline'", "img-src 'self' data: blob:",
    "font-src 'self' data:", "media-src 'self' blob:", "connect-src 'self' https://*.tosspayments.com", "frame-src https://*.tosspayments.com",
  ].join('; ')
  return { name: 'csp', apply: 'build', transformIndexHtml: () => [{ tag: 'meta', attrs: { 'http-equiv': 'Content-Security-Policy', content: policy }, injectTo: 'head-prepend' }] }
}

export default defineConfig(() => ({
  plugins: [react(), tailwindcss(), csp()],
  server: {
    host: '127.0.0.1',
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
}))
