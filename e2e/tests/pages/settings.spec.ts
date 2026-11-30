import { confirmLogDownload, fakeLogDownload, openLogDownload, selectLogCategories } from '@/fixtures/logs'
import { expect, test } from '@/fixtures/vehicle'

test('Settings page shows pirate mode enabled', async ({ page }) => {
  await page.goto('/settings')
  await expect(page.getByText('Enabled - Advanced features are visible')).toBeVisible()
})

test('Settings downloads the system logs since a custom date', async ({ page }) => {
  const day = '2025-01-01'
  const requests = await fakeLogDownload(page)
  await page.goto('/settings')
  const dialog = await openLogDownload(page, 'settings-download-logs')
  await selectLogCategories(dialog, ['system'])
  await dialog.getByRole('button', { name: 'Custom' }).click()
  await dialog.getByLabel('Modified since').fill(day)
  await confirmLogDownload(page, dialog)
  // Midnight in the browser timezone, the same as this machine
  const query = { categories: 'system', since: String(new Date(`${day}T00:00:00`).getTime() / 1000) }
  expect(requests.check, 'the selection should be checked first').toEqual([query])
  expect(requests.download, 'the same selection should be downloaded').toEqual([query])
})
