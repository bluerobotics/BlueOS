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
mock.module('@/utils/api', () => ({
  default: async ({ method, url }: { method: string, url: string }) => {
    if (method === 'post' && failure) {
      throw failure
    }
    return { data: url.endsWith('/command/calibrate') ? { job_id: 'started' } : null }
  },
}))
const {
  CalibrationController, CalibrationKind, CalibrationStatus, display, NO_DISPLAY, PoseKey, ReasonCode, reasonsText,
  resolveSession,
} = await import('./calibration')

function refused(detail: unknown, status = 409): Error {
  const response = { status, data: { detail } }
  return Object.assign(new Error(`Request failed with status code ${status}`), { response })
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

function publish(session: object): void {
  subscribers[subscribers.length - 1]?.({ payload: () => JSON.stringify(session) })
}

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
    rebootRequired: () => events.push('reboot required'),
  })

  publish(waiting)
  expect(events).toEqual(['resume'])
  failure = refused({ code: 'busy', params: {} })
  expect(await controller.confirm()).toBe(false)
  expect(shown[shown.length - 1]).toMatchObject({ calibrating: true, error: 'another calibration is running' })
  publish({ ...done, reboot_required: true })
  expect(events).toEqual(['resume', 'reboot required', 'succeeded'])
  expect(shown[shown.length - 1]).toMatchObject({ error: '', text: 'Calibration done', type: 'success' })
  controller.dismiss()
  expect(shown[shown.length - 1]).toBe(NO_DISPLAY)
  controller.stop()
})

test('refusals are worded, a code this version does not know shows as it came, and no answer says so', async () => {
  const shown: { error: string }[] = []
  const view = { show: (current: typeof shown[number]) => shown.push(current), rebootRequired: () => undefined }
  const controller = new CalibrationController(CalibrationKind.GYROSCOPE, view)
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

test('a started job shows as running from its reply, over the last job the backend still serves', async () => {
  const shown: { session: { job_id: string } | null, calibrating: boolean }[] = []
  const view = { show: (current: typeof shown[number]) => shown.push(current), rebootRequired: () => undefined }
  const controller = new CalibrationController(CalibrationKind.ACCELEROMETER, view)
  publish(done)
  expect(await controller.start()).toBe(true)
  expect(shown[shown.length - 1]).toMatchObject({ session: { job_id: 'started' }, calibrating: true })
  const count = shown.length
  publish(done)
  expect(shown.length).toBe(count)
  publish({ ...waiting, job_id: 'started' })
  expect(shown[shown.length - 1]).toMatchObject({ session: { job_id: 'started', position: PoseKey.LEFT } })
  controller.stop()
})

test('a signal for a job the backend no longer has reads the state again at once', async () => {
  const shown: { text: string }[] = []
  const view = { show: (current: typeof shown[number]) => shown.push(current), rebootRequired: () => undefined }
  const controller = new CalibrationController(CalibrationKind.ACCELEROMETER, view)
  publish(waiting)
  failure = refused({ code: 'unknown_job', params: { job_id: '1' } }, 404)
  expect(await controller.confirm()).toBe(false)
  failure = undefined
  await new Promise((resolve) => { setTimeout(resolve, 0) })
  expect(shown[shown.length - 1].text).toBe('Calibration failed: the vehicle setup service restarted')
  controller.stop()
})
