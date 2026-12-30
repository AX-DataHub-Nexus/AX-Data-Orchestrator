import { defineConfig } from '@playwright/test'

// The *.mock.spec.ts files answer every API call themselves: they need only the built console, and can run side by side:
// npx vite build --outDir node_modules/.mock-dist && npx playwright test -c playwright.mock.config.ts
export default defineConfig({
  testDir: './e2e',
  testMatch: '*.mock.spec.ts',
  fullyParallel: true,
  workers: 4,
  timeout: 30_000,
  webServer: { command: 'npx vite preview --outDir node_modules/.mock-dist --port 5461 --strictPort', url: 'http://127.0.0.1:5461', reuseExistingServer: true },
  use: { baseURL: 'http://127.0.0.1:5461', locale: 'ko-KR' },
})
