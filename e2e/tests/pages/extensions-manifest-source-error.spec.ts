import { expect, test } from '@/fixtures/vehicle'

const reason = 'backend is offline'

test('Manifest settings show why a source failed to load', async ({ page }) => {
  const source = { url: 'https://example.invalid/manifest.json', enabled: true, factory: false }
  await page.route(/\/kraken\/v2\.0\/manifest\/\?data=false/, (route) => route.fulfill({
    json: [
      { ...source, identifier: 'e2e-ok', name: 'E2E good source', priority: 0 },
      { ...source, identifier: 'e2e-bad', name: 'E2E bad source', priority: 1, error: reason },
    ],
  }))

  await page.goto('/tools/extensions-manager')
  await page.locator('.extension-tabs ~ button:has(.mdi-cog)').click()
  await expect(page.getByText('E2E bad source')).toBeVisible()
  await expect(page.locator('.mdi-alert-circle-outline')).toHaveCount(1)
  await page.locator('.mdi-alert-circle-outline').hover()
  await expect(page.getByText(`Failed to load this source: ${reason}`)).toBeVisible()
})
