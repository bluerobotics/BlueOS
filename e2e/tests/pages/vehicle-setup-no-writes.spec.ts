// Only opening a Vehicle Setup page must not write any parameter, the parameter guard fails on any write or change.
// How to run: BLUEOS_URL=http://<ip> bun --cwd e2e e2e vehicle-setup-no-writes.spec.ts
import { Locator, Page } from '@playwright/test'

import { expect, test } from '@/fixtures/param-guard'

// The frontend loads every parameter before showing most pages, up to a minute on a Raspberry Pi
const LOAD_TIMEOUT = 90_000
// After the page is shown, for anything written once the parameters or the vehicle state arrive
const WATCH_TIME = 5_000

// Something each page only shows once its parameters are loaded. Some are texts, the test ids of those pages are
// newer than frontends still under test
const CONFIGURE: [string, (page: Page) => Locator][] = [
  ['parameters', (page) => page.getByRole('button', { name: 'Reset All Parameters' })],
  ['vehiclebody', (page) => page.getByText('Board Orientation', { exact: true })],
  ['gyroscope', (page) => page.getByTestId('gyro-calibrate-button')],
  ['accelerometer', (page) => page.getByTestId('accelerometer-calibration').first()],
  ['compass', (page) => page.getByTestId('compass-calibration-chip').first()],
  ['baro', (page) => page.getByTestId('baro-pressure').first()],
  // "undefined steps" until JS_LIGHTS_STEPS arrives
  ['lights', (page) => page.getByText(/\d+ steps result in a/)],
  ['failsafes', (page) => page.getByText('Control Station Heartbeat Loss', { exact: true })],
  ['power', (page) => page.getByText('Battery Monitor').first()],
  ['camera', (page) => page.getByText('Mount 1 Pitch Servo').first()],
  ['systemid', (page) => page.getByLabel('MAVLink system ID')],
]

// The guard takes its own full list before the test, the watch only starts once the frontend has every parameter too,
// for what the page writes when they arrive
async function watch(page: Page, ready: Locator, name: string): Promise<void> {
  await expect(ready, `the ${name} page should load`).toBeVisible({ timeout: LOAD_TIMEOUT })
  // Shown instead of every Vehicle Setup page until the parameters and their metadata are loaded
  await expect(page.getByText(/\d+\/\d+ parameters loaded/).filter({ visible: true }), 'the parameters should load')
    .toHaveCount(0, { timeout: LOAD_TIMEOUT })
  await page.waitForTimeout(WATCH_TIME)
}

test.describe('Vehicle Setup pages do not write parameters when opened', () => {
  test.setTimeout(LOAD_TIMEOUT + WATCH_TIME + 30_000)

  test('overview', async ({ page }) => {
    await page.goto('/vehicle/setup')
    await watch(page, page.getByRole('row', { name: /^Flight Controller \S+/ }), 'overview')
  })

  test('PWM outputs', async ({ page }) => {
    await page.goto('/vehicle/setup/pwm_outputs')
    await watch(page, page.getByRole('row').filter({ hasText: /^\s*Motor \d/ }).first(), 'PWM outputs')
  })

  for (const [subtab, ready] of CONFIGURE) {
    test(`configure ${subtab}`, async ({ page }) => {
      await page.goto(`/vehicle/setup/configure/${subtab}`)
      // Some tabs depend on the vehicle, the links show which ones this one has. Parameters is always there and the
      // Overview and Configure tabs above show earlier
      const tabs = page.getByRole('tab')
      await expect(tabs.filter({ hasText: 'Parameters' }), 'the configure tabs should show')
        .toBeVisible({ timeout: LOAD_TIMEOUT })
      const hrefs = await tabs.evaluateAll((links) => links.map((link) => link.getAttribute('href') ?? ''))
      test.skip(!hrefs.some((href) => href.endsWith(`/configure/${subtab}`)), `this vehicle has no ${subtab} tab`)
      await watch(page, ready(page), subtab)
    })
  }
})
