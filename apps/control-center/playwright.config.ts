import { defineConfig } from '@playwright/test'

// Console E2E against the running local stack (make up, make api, make worker, npm run dev).
// Each run makes a throwaway user + zz_test_ workspace (e2e/session.ts); make test-clean removes the workspace.
export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/session.ts',
  globalTeardown: './e2e/teardown.ts',
  workers: 1,
  timeout: 30_000,
  use: { baseURL: process.env.E2E_BASE_URL ?? 'http://127.0.0.1:5173', storageState: 'e2e/.auth.json', locale: 'ko-KR' },
})
