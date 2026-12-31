import { defineConfig } from '@playwright/test'

// The *.mock.spec.ts files answer every API call themselves: they need only the built console, and can run side by side:
// npx vite build --outDir node_modules/.mock-dist && npx playwright test -c playwright.mock.config.ts
// Two checkouts at once: give one its own MOCK_PORT. A server that is already there is refused, it may show other code.
const port = process.env.MOCK_PORT ?? '5461'

export default defineConfig({
  testDir: './e2e',
  testMatch: '*.mock.spec.ts',
  fullyParallel: true,
  workers: 4,
  timeout: 30_000,
  webServer: { command: `npx vite preview --outDir node_modules/.mock-dist --port ${port} --strictPort`, url: `http://127.0.0.1:${port}`, reuseExistingServer: false },
  use: { baseURL: `http://127.0.0.1:${port}`, locale: 'ko-KR' },
})
