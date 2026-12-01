import { confirmLogDownload, fakeLogDownload, openLogDownload, selectLogCategories } from '@/fixtures/logs'
import { expect, test } from '@/fixtures/vehicle'

const DAY = 24 * 60 * 60

test('Log browser shows the autopilot logs table', async ({ page }) => {
  await page.goto('/vehicle/logs')
  await expect(page.getByText('Autopilot logs')).toBeVisible({ timeout: 30_000 })
  await expect(page.getByRole('columnheader', { name: 'Modified' })).toBeVisible()
})

test('Log browser downloads the last 30 days of telemetry and system logs', async ({ page }) => {
  const requests = await fakeLogDownload(page)
  await page.goto('/vehicle/logs')
  const dialog = await openLogDownload(page, 'log-manager-download-logs')
  // System logs can always be downloaded, so Download is enabled on a vehicle without flight logs too
  await selectLogCategories(dialog, ['telemetry', 'system'])
  await dialog.getByRole('button', { name: 'Last 30 days' }).click()
  await confirmLogDownload(page, dialog)
  // The vehicle clock resolves relative ranges, so they are sent as an age
  const query = { categories: 'telemetry,system', max_age: String(30 * DAY) }
  expect(requests.check, 'the selection should be checked first').toEqual([query])
  expect(requests.download, 'the same selection should be downloaded').toEqual([query])
})
