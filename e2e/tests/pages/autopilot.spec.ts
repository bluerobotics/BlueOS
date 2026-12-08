import { BACKEND_TIMEOUT, isArmed, setArmed } from '@/fixtures/autopilot'
import { expect, test } from '@/fixtures/vehicle'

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
