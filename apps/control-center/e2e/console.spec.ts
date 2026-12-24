import { expect, test } from '@playwright/test'

// Real console, real API, real session: no mocks. Each test leaves its objects in the throwaway workspace.

test('first visit shows the tour once', async ({ page }) => {
  await page.addInitScript(() => { if (!sessionStorage.getItem('e2e')) { localStorage.removeItem('udcp.tutorial.v2'); sessionStorage.setItem('e2e', '1') } })
  await page.goto('/app')
  await page.getByRole('dialog', { name: 'Nexus는 이렇게 나뉘어 있어요' }).getByRole('button', { name: '건너뛰기' }).click()
  await page.reload()
  await expect(page.getByRole('dialog', { name: 'Nexus는 이렇게 나뉘어 있어요' })).toHaveCount(0)
})

test('example data connects', async ({ page }) => {
  await page.goto('/app/sources')
  await page.getByRole('button', { name: '첫 데이터 연결하기' }).click()
  await page.getByRole('button', { name: /예시 데이터/ }).click()
  await page.getByRole('button', { name: '저장하고 연결 확인' }).click()
  await expect(page.getByText('연결됨').first()).toBeVisible()
})

test('webhook shows its receiving address', async ({ page }) => {
  await page.goto('/app/sources')
  await page.getByRole('button', { name: '데이터 연결', exact: true }).click()
  await page.getByRole('button', { name: /웹훅/ }).click()
  await page.getByLabel(/서명 비밀값/).fill('e2e-signing-secret-0123456789')
  await page.getByRole('button', { name: '저장하고 연결 확인' }).click()
  await expect(page.getByText('받는 주소')).toBeVisible()  // the new connection opens on its own
  await expect(page.getByText('아직 받은 이벤트가 없어요', { exact: false }).first()).toBeVisible()
  await expect(page.locator('code', { hasText: '/api/v1/hooks/' })).toBeVisible()
})

test('API token is shown once and can be revoked', async ({ page }) => {
  await page.goto('/app/billing')
  await page.getByRole('tab', { name: 'API 토큰' }).click()
  await page.getByRole('button', { name: '토큰 만들기' }).first().click()
  await page.getByPlaceholder('예: 매일 밤 적재 스크립트').fill('e2e')
  await page.getByRole('button', { name: '만들기', exact: true }).click()
  await expect(page.locator('code', { hasText: /^nx_/ })).toBeVisible()
  await page.getByRole('button', { name: '다 했어요' }).click()
  await expect(page.getByText('e2e', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '폐기' }).click()
  await expect(page.getByText('API 토큰이 없어요')).toBeVisible()
})

test('past conversations open empty for a new member', async ({ page }) => {
  await page.goto('/app/assistant')
  await page.getByRole('button', { name: '지난 대화' }).click()
  await expect(page.getByText('저장된 대화가 없어요')).toBeVisible()
})

test('public status page reports every part', async ({ page }) => {
  await page.goto('/status')
  await expect(page.getByRole('status')).toHaveText('모든 서비스가 정상이에요.')
  await expect(page.getByText('정상', { exact: true })).toHaveCount(5)
})
