import { expect, Locator, Page } from '@playwright/test'

import { BACKEND_TIMEOUT, setChecked } from '@/fixtures/ui'

export const LOG_CATEGORIES = ['autopilot', 'telemetry', 'streamed_binlogs', 'system'] as const
export type LogCategory = typeof LOG_CATEGORIES[number]
type LogsSummary = Record<LogCategory, { files: number, total_files: number }>
// The query of each request, by endpoint
export type LogDownloadRequests = { check: Record<string, string>[], download: Record<string, string>[] }

const FAKE_LOG_NAME = 'e2e.log'

// The vehicle would collect and send every selected log, so the check and the download are answered here with a tiny
// file. The size estimates still come from the vehicle
export async function fakeLogDownload(page: Page): Promise<LogDownloadRequests> {
  const requests: LogDownloadRequests = { check: [], download: [] }
  const query = (url: string) => Object.fromEntries(new URL(url).searchParams)
  // Chromium fetches <a download> links from its download manager, out of reach of page.route, so the vehicle would
  // send the logs anyway. Followed as a plain link the request is routed, and the attachment still downloads
  await page.addInitScript(() => {
    const click = HTMLAnchorElement.prototype.click
    HTMLAnchorElement.prototype.click = function (this: HTMLAnchorElement) {
      if (this.href.includes('/commander/v1.0/logs/download?')) {
        this.removeAttribute('download')
      }
      click.call(this)
    }
  })
  await page.route('**/commander/v1.0/logs/download/check?**', async (route) => {
    requests.check.push(query(route.request().url()))
    await route.fulfill({ json: { files: 1, bytes: 4 } })
  })
  await page.route('**/commander/v1.0/logs/download?**', async (route) => {
    requests.download.push(query(route.request().url()))
    await route.fulfill({
      body: 'e2e\n',
      contentType: 'application/octet-stream',
      headers: { 'Content-Disposition': `attachment; filename="${FAKE_LOG_NAME}"` },
    })
  })
  return requests
}

// Opens the dialog from the page button, once every category shows what the vehicle estimated
export async function openLogDownload(page: Page, button: string): Promise<Locator> {
  const summary = page.waitForResponse('**/commander/v1.0/logs/summary?**', { timeout: BACKEND_TIMEOUT })
  await expect(page.getByTestId(button), 'the download logs button should be shown')
    .toBeVisible({ timeout: BACKEND_TIMEOUT })
  await page.getByTestId(button).click()
  const dialog = page.getByTestId('log-download-dialog')
  await expect(dialog, 'the download dialog should open').toBeVisible()
  const response = await summary
  expect(response.ok(), 'the vehicle should estimate the log sizes').toBeTruthy()
  const counts: LogsSummary = await response.json()
  for (const category of LOG_CATEGORIES) {
    const estimate = dialog.getByTestId(`log-download-estimate-${category}`)
    // Streamed binlogs are only listed when the vehicle has some
    if (category === 'streamed_binlogs' && !counts[category].total_files) {
      await expect(estimate, 'streamed binlogs should not be listed').toBeHidden()
      continue
    }
    await expect(estimate, `the ${category} estimate should come from the vehicle`)
      .toHaveText(new RegExp(`^\\s*${counts[category].files} files? · `))
  }
  return dialog
}

// Leaves only these categories checked
export async function selectLogCategories(dialog: Locator, categories: LogCategory[]): Promise<void> {
  for (const category of LOG_CATEGORIES) {
    const checkbox = dialog.getByTestId(`log-download-category-${category}`)
    if (await checkbox.count()) {
      await setChecked(checkbox, categories.includes(category))
    }
  }
}

export async function confirmLogDownload(page: Page, dialog: Locator): Promise<void> {
  const download = page.waitForEvent('download')
  await dialog.getByTestId('log-download-confirm').click()
  const file = await download
  expect(file.suggestedFilename(), 'the browser should download the logs').toBe(FAKE_LOG_NAME)
  expect(await file.failure(), 'the download should finish').toBeNull()
  await expect(dialog, 'the dialog should close once the download starts').toBeHidden()
}
