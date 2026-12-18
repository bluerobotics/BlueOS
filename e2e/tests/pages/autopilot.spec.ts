import { Page } from '@playwright/test'

import { BACKEND_TIMEOUT, isArmed, setArmed } from '@/fixtures/autopilot'
import { expect, test } from '@/fixtures/vehicle'

const sitl = { name: 'SITL', manufacturer: 'ArduPilot Team', platform: 'SITL_x86_64_linux_gnu', path: null, flags: [] }
const navigator = { name: 'Navigator', manufacturer: 'Blue Robotics', platform: 'Navigator', path: null, flags: [] }
const pixhawk = { name: 'Pixhawk1', manufacturer: '3D Robotics', platform: 'Pixhawk1', path: '/dev/ttyACM0', flags: [] }

async function mockNoBoardSelected(page: Page, availableBoards: object[]): Promise<void> {
  await page.route('**/ardupilot-manager/v1.0/board', (route) => route.fulfill({ json: null }))
  await page.route('**/ardupilot-manager/v1.0/available_boards', (route) => route.fulfill({ json: availableBoards }))
}

test('Autopilot page shows the board name', async ({ page }) => {
  await page.goto('/vehicle/autopilot')
  await expect(page.getByTestId('autopilot-board-name')).toHaveText(/^\s*(?!Unknown)\S/)
})

test('Header disarms a vehicle armed by a ground station', async ({ page, request }) => {
  // Leaves time to disarm when the test fails
  test.setTimeout(BACKEND_TIMEOUT * 4)
  await page.goto('/vehicle/autopilot')
  await setArmed(request, true)
  try {
    await page.getByTestId('header-disarm-button').click()
    await expect.poll(() => isArmed(request), { message: 'the vehicle should disarm', timeout: BACKEND_TIMEOUT })
      .toBe(false)
    await expect(page.getByTestId('header-disarm-button'), 'the armed warning should go away').toBeHidden()
  } finally {
    await setArmed(request, false)
  }
})

test('Header tells the user when the disarm fails', async ({ page, request }) => {
  test.setTimeout(BACKEND_TIMEOUT * 4)
  await page.goto('/vehicle/autopilot')
  // The commands never reach the vehicle, so it stays armed
  await page.route('**/mavlink2rest/mavlink', (route) => (
    route.request().method() === 'POST' ? route.abort() : route.fallback()
  ))
  await setArmed(request, true)
  try {
    await page.getByTestId('header-disarm-button').click()
    await expect(page.getByTestId('alert-message'), 'the user should be told the disarm failed')
      .toHaveText(/Failed to disarm/, { timeout: BACKEND_TIMEOUT })
    await expect(page.getByTestId('header-disarm-button'), 'the vehicle should still be armed').toBeVisible()
  } finally {
    await setArmed(request, false)
  }
})

test('Autopilot page warns when only SITL is available', async ({ page }) => {
  await mockNoBoardSelected(page, [sitl])
  await page.goto('/vehicle/autopilot')
  const alert = page.getByTestId('autopilot-no-board')
  await expect(alert, 'the alert should say that no flight controller was detected')
    .toHaveText('No flight controller detected')
  await expect(alert, 'the alert should not tell to change the board').not.toContainText('Change board')
  await expect(page.getByTestId('autopilot-board-name'), 'no board info should be shown').toBeHidden()
})

test('Autopilot page lists the detected boards when none is selected', async ({ page }) => {
  await mockNoBoardSelected(page, [navigator, pixhawk, sitl])
  await page.goto('/vehicle/autopilot')
  const alert = page.getByTestId('autopilot-no-board')
  await expect(alert, 'the alert should list the detected boards without SITL')
    .toHaveText('No flight controller selected, detected: Navigator, Pixhawk1')
  await expect(alert, 'the alert should not tell to change the board').not.toContainText('Change board')
  await expect(page.getByTestId('autopilot-board-name'), 'no board info should be shown').toBeHidden()
})

test('Autopilot page asks to start a stopped autopilot', async ({ page }) => {
  test.setTimeout(BACKEND_TIMEOUT * 4)
  await page.goto('/vehicle/autopilot')
  await expect(page.getByTestId('autopilot-firmware-version'), 'the running autopilot should be shown')
    .toBeVisible({ timeout: BACKEND_TIMEOUT })
  try {
    await page.getByRole('button', { name: 'Stop autopilot', exact: true }).click()
    await expect(page.getByTestId('autopilot-stopped'), 'it should ask to start the autopilot')
      .toBeVisible({ timeout: BACKEND_TIMEOUT })
    await expect(page.getByTestId('autopilot-firmware-version'), 'the old vehicle info should be gone').toBeHidden()
    await page.getByRole('button', { name: 'Start autopilot', exact: true }).click()
    await expect(page.getByTestId('autopilot-firmware-version'), 'the vehicle info should be back')
      .toBeVisible({ timeout: BACKEND_TIMEOUT })
  } finally {
    await page.request.post('/ardupilot-manager/v1.0/start', { timeout: BACKEND_TIMEOUT })
  }
})
