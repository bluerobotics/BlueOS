// Prepares the vehicle for the page tests: checks its board, or sets SITL when it has none
import { BACKEND_TIMEOUT, changeBoard, expectVehicle } from '@/fixtures/autopilot'
import { expect, expectedBoard, test } from '@/fixtures/vehicle'

test('Vehicle runs ArduPilot on its board', async ({ page }) => {
  test.skip(!expectedBoard, 'no board is connected')
  await page.goto('/vehicle/autopilot')
  await expect(page.getByTestId('autopilot-board-name')).toContainText(expectedBoard!, { timeout: BACKEND_TIMEOUT })
  await expect(page.getByTestId('autopilot-vehicle-type')).toContainText(/\(Ardu\w+\)/, { timeout: BACKEND_TIMEOUT })
})

test('Vehicle without a board runs ArduPilot on SITL', async ({ page }) => {
  test.skip(!!expectedBoard, 'a board is connected')
  const board = page.waitForResponse('**/ardupilot-manager/v1.0/board')
  await page.goto('/vehicle/autopilot')
  // SITL may already be running from a previous run
  if (!(await (await board).json())) {
    await changeBoard(page, 'SITL')
  }
  await expect(page.getByTestId('autopilot-board-name')).toHaveText('SITL', { timeout: BACKEND_TIMEOUT })
  // The page tests expect ArduSub
  await expectVehicle(page, 'ArduSub')
})
