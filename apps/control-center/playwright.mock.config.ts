import { defineConfig } from '@playwright/test'

// The *.mock.spec.ts files answer every API call themselves: only a dev server is needed, and they can run side by side.
export default defineConfig({
  testDir: './e2e',
  testMatch: '*.mock.spec.ts',
  fullyParallel: true,
  workers: 4,
  timeout: 30_000,
  webServer: { command: 'npx vite --port 5460 --strictPort', url: 'http://127.0.0.1:5460', reuseExistingServer: true },
  use: { baseURL: 'http://127.0.0.1:5460', locale: 'ko-KR' },
})
