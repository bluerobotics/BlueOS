/**
 * The wording and the controller, with stand-ins for zenoh and the backend. They can't verify what the real backend
 * publishes or how zenoh-ts behaves across a zenohd restart; that needs a SITL or vehicle check.
 */
import { expect, mock, test } from 'bun:test'

type SampleCallback = (sample: { payload: () => string }) => void
const subscribers: SampleCallback[] = []
let failure: Error | undefined

// The zenoh-ts wasm module cannot start under `bun test`.
mock.module('@eclipse-zenoh/zenoh-ts', () => ({}))
mock.module('@/libs/zenoh', () => ({
  default: {
    subscriber: (_topic: string, callback: SampleCallback) => {
      subscribers.push(callback)
      return Promise.resolve({ undeclare: () => undefined })
    },
  },
}))
// The autopilot store imports a module only vite provides
mock.module('@/store/autopilot', () => ({ default: { setRebootRequired: () => undefined } }))
mock.module('@/utils/api', () => ({
  default: async ({ method }: { method: string }) => {
    if (method === 'post' && failure) {
      throw failure
    }
    return { data: null }
  },
}))
const {
  CalibrationController, CalibrationKind, CalibrationStatus, display, NO_DISPLAY, PoseKey, ReasonCode, reasonsText,
  resolveSession,
} = await import('./calibration')

function refused(detail: unknown): Error {
  return Object.assign(new Error('Request failed with status code 409'), { response: { data: { detail } } })
}

const waiting = {
  job_id: '1',
  calibration: CalibrationKind.ACCELEROMETER,
  status: CalibrationStatus.WAITING_FOR_POSITION,
  position: PoseKey.LEFT,
  progress: null,
  fitness: {},
  reasons: [],
  reboot_required: false,
}
const done = { ...waiting, status: CalibrationStatus.DONE, position: null }

test('a running job the backend no longer has shows as failed', () => {
  const reasons = [{ code: ReasonCode.SERVICE_RESTARTED, params: {} }]
  expect(resolveSession(waiting, null)).toEqual({
    ...waiting, status: CalibrationStatus.FAILED, position: null, reasons,
  })
})

test('null without a running job stays null, and a real state always wins', () => {
  expect(resolveSession(null, null)).toBeNull()
  expect(resolveSession(done, null)).toBeNull()
  expect(resolveSession(waiting, done)).toBe(done)
})

test('reasons are worded, and what this version does not know shows as it came', () => {
  const reasons = [
    { code: ReasonCode.COMPASS_FAILED, params: { compass_id: 0, result: 'MAG_CAL_BAD_RADIUS' } },
    { code: ReasonCode.COMPASS_FAILED, params: { compass_id: 1, result: 'MAG_CAL_NEW' } },
    { code: 'from_a_newer_backend' as typeof ReasonCode.TIMED_OUT, params: {} },
  ]
  expect(reasonsText(reasons)).toBe('compass 0: bad radius; compass 1: MAG_CAL_NEW; from_a_newer_backend')
})

test('a dismissed result hides, a running job always shows, and an error wins', () => {
  const failed = { ...done, status: CalibrationStatus.FAILED, reasons: [{ code: ReasonCode.TIMED_OUT, params: {} }] }
  expect(display(failed, '', true)).toBe(NO_DISPLAY)
  expect(display(failed, '', false)).toMatchObject({ text: 'Calibration failed: timed out', type: 'error' })
  expect(display(waiting, '', true)).toMatchObject({ session: waiting, calibrating: true, text: 'Calibrating...' })
  expect(display(waiting, 'busy', false)).toMatchObject({ calibrating: true, text: 'Command failed: busy' })
})

test('the controller resumes a run it finds, and a new status replaces an old error', async () => {
  const shown: unknown[] = []
  const events: string[] = []
  const controller = new CalibrationController(CalibrationKind.ACCELEROMETER, {
    show: (current) => shown.push(current),
    resume: () => events.push('resume'),
    succeeded: () => events.push('succeeded'),
  })
  function publish(session: object): void {
    subscribers[subscribers.length - 1]?.({ payload: () => JSON.stringify(session) })
  }

  publish(waiting)
  expect(events).toEqual(['resume'])
  failure = refused({ code: 'busy', params: {} })
  expect(await controller.confirm()).toBe(false)
  expect(shown[shown.length - 1]).toMatchObject({ calibrating: true, error: 'another calibration is running' })
  publish(done)
  expect(events).toEqual(['resume', 'succeeded'])
  expect(shown[shown.length - 1]).toMatchObject({ error: '', text: 'Calibration done', type: 'success' })
  controller.dismiss()
  expect(shown[shown.length - 1]).toBe(NO_DISPLAY)
  controller.stop()
})

test('refusals are worded, a code this version does not know shows as it came, and no answer says so', async () => {
  const shown: { error: string }[] = []
  const controller = new CalibrationController(CalibrationKind.GYROSCOPE, { show: (current) => shown.push(current) })
  const answers: [Error, string][] = [
    [refused({ code: 'unsupported_autopilot', params: { autopilot: 'MAV_AUTOPILOT_PX4' } }),
      "calibration isn't supported on MAV_AUTOPILOT_PX4"],
    [refused({ code: 'from_a_newer_backend', params: {} }), 'from_a_newer_backend'],
    [new Error('Backend is offline'), 'the vehicle setup service is not available'],
  ]
  for (const [answer, text] of answers) {
    failure = answer
    expect(await controller.start()).toBe(false)
    expect(shown[shown.length - 1].error).toBe(text)
  }
  failure = undefined
  controller.stop()
})
