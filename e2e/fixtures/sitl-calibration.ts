// Moves the SITL calibration frame through MAVLink, like ArduPilot's Tools/mavproxy_modules/sitl_calibration.py:
// servo 5 picks the mode and servos 6, 7 and 8 carry roll, pitch and yaw
import { expect, Page } from '@playwright/test'

const STOP = 1000
const HOLD_ATTITUDE = 1150
const WALK_POSES = 1250
// Angular velocity mode, 360 * (1450 - 1300) / 700 ~ 77 deg/s around the axis given by servos 6, 7 and 8
const SPIN = 1450
// Degrees per second, the spin is confirmed once the simulated gyroscope sees that much
const SPIN_RATE = 30
const SPIN_TIMEOUT = 15_000
// simple_accel_cal() takes ~10.8 s to give up on a moving vehicle
const ACK_TIMEOUT = 25_000
// Degrees, the frame creeps towards the asked attitude and a sample taken while it still turns is off the sphere
// the accelerometer fit expects
const ATTITUDE_TOLERANCE = 1
// A second still is enough for the calibration to take a sample
const SETTLE_TIME = 1_000
const SETTLE_TIMEOUT = 30_000
// Degrees and degrees per second. ArduPilot takes roll and pitch from its AHRS estimate in mag_cal_fixed_yaw, an
// estimate a few degrees off, or upside down, turns into wrong offsets
const LEVEL_TOLERANCE = 0.5
const STILL_RATE = 1
const LEVEL_TIME = 2_000
const LEVEL_TIMEOUT = 60_000
const LEVEL_POLL = 150
// A healthy EKF3 meets a still simulation well before that, a stale accelerometer bias keeps it off until a reboot
const STALE_BIAS_TIME = 5_000
// Hz, slower and two polls in a row can see the same ATTITUDE
const ATTITUDE_RATE = 10
// No new ATTITUDE or SIMSTATE for that long and the last one says nothing about now
const STALE_AFTER = 500
const ATTITUDE_ID = 30
const GPS_GLOBAL_ORIGIN_ID = 49
const EKF_STATUS_REPORT_ID = 193
const HOME_POSITION_ID = 242
// EKF_STATUS_FLAGS, a horizontal velocity and an absolute position only come from the GPS on this vehicle
const EKF_GPS_AIDING = { EKF_VELOCITY_HORIZ: 2, EKF_POS_HORIZ_ABS: 16 }
const POSITION_TIMEOUT = 60_000
const REPLY_TIMEOUT = 2_000

type Quaternion = [number, number, number, number]
interface Sample { message: Record<string, number>, status: { time: { counter: number, frequency: number } } }
// mavlink2rest gives an enum as { type }
interface AckSample extends Omit<Sample, 'message'> {
  message: { command: { type: string }, result: { type: string } }
}

function toPwm(degrees: number): number {
  return 1500 + Math.round(degrees * 500 / 180)
}

async function sendCommand(page: Page, command: string, params: number[], what: string): Promise<void> {
  const [param1, param2, param3, param4, param5, param6, param7] = [...params, 0, 0, 0, 0, 0, 0, 0]
  const response = await page.request.post('/mavlink2rest/mavlink', {
    data: {
      header: { system_id: 255, component_id: 240, sequence: 0 },
      message: {
        type: 'COMMAND_LONG',
        param1,
        param2,
        param3,
        param4,
        param5,
        param6,
        param7,
        command: { type: command },
        target_system: 1,
        target_component: 1,
        confirmation: 0,
      },
    },
  })
  expect(response.ok(), what).toBeTruthy()
}

async function setServo(page: Page, channel: number, pwm: number): Promise<void> {
  await sendCommand(page, 'MAV_CMD_DO_SET_SERVO', [channel, pwm], `servo ${channel} should be set to ${pwm}`)
}

async function latest(page: Page, message: string): Promise<Sample> {
  const response = await page.request.get(`/mavlink2rest/mavlink/vehicles/1/components/1/messages/${message}`)
  expect(response.ok(), `the vehicle should send ${message}`).toBeTruthy()
  return response.json()
}

// Nothing until the vehicle sent it once
async function received<T = Sample>(page: Page, message: string): Promise<T | undefined> {
  const response = await page.request.get(`/mavlink2rest/mavlink/vehicles/1/components/1/messages/${message}`)
  return response.ok() ? response.json().catch(() => undefined) : undefined
}

// Only a reply newer than the request, mavlink2rest keeps the last message from before a reboot. ArduPilot does not
// answer for a home or an EKF origin it does not have yet
async function requestMessage(page: Page, message: string, id: number): Promise<Record<string, unknown> | undefined> {
  const before = (await received(page, message))?.status.time.counter
  await sendCommand(page, 'MAV_CMD_REQUEST_MESSAGE', [id], `${message} should be requested`)
  for (const deadline = Date.now() + REPLY_TIMEOUT; Date.now() < deadline;) {
    await page.waitForTimeout(200)
    const sample = await received(page, message)
    if (sample && sample.status.time.counter !== before) {
      return sample.message
    }
  }
  return undefined
}

// mavlink2rest gives a bitmask as { bits }
function bits(value: unknown): number {
  return typeof value === 'number' ? value : Number((value as { bits?: number } | undefined)?.bits ?? 0)
}

// ArduPilot sets home once it has a position, the first time it also saves it as mission item 0
export async function waitHome(page: Page): Promise<void> {
  await expect(async () => {
    expect(await requestMessage(page, 'HOME_POSITION', HOME_POSITION_ID), 'the vehicle should send HOME_POSITION')
      .toBeDefined()
  }, 'the home position should be set').toPass({ intervals: [1000], timeout: POSITION_TIMEOUT })
}

// Before a walk, EKF3 has to aid with the GPS from an origin set since the last reboot, the attitude it keeps through
// the rotations is what the calibrations read
export async function waitEkfAiding(page: Page): Promise<void> {
  await expect(async () => {
    const report = await requestMessage(page, 'EKF_STATUS_REPORT', EKF_STATUS_REPORT_ID)
    expect(report, 'the vehicle should send EKF_STATUS_REPORT').toBeDefined()
    const flags = bits(report?.flags)
    const missing = Object.entries(EKF_GPS_AIDING).filter(([, bit]) => !(flags & bit)).map(([name]) => name)
    expect(missing, `EKF3 should use the GPS, its flags are ${flags}`).toEqual([])
    expect(await requestMessage(page, 'GPS_GLOBAL_ORIGIN', GPS_GLOBAL_ORIGIN_ID), 'the EKF origin should be set')
      .toBeDefined()
  }, 'EKF3 should use the GPS and have its origin set before the vehicle walks')
    .toPass({ intervals: [1000], timeout: POSITION_TIMEOUT })
}

function degrees(radians: number): number {
  return radians * 180 / Math.PI
}

// Degrees, wrapped so 179 and -179 are 2 apart
function angleDifference(first: number, second: number): number {
  return Math.abs(((degrees(first - second) % 360) + 540) % 360 - 180)
}

// Euler angles in radians, ZYX like ArduPilot
function quaternion(roll: number, pitch: number, yaw: number): Quaternion {
  const [cr, sr] = [Math.cos(roll / 2), Math.sin(roll / 2)]
  const [cp, sp] = [Math.cos(pitch / 2), Math.sin(pitch / 2)]
  const [cy, sy] = [Math.cos(yaw / 2), Math.sin(yaw / 2)]
  return [
    cr * cp * cy + sr * sp * sy,
    sr * cp * cy - cr * sp * sy,
    cr * sp * cy + sr * cp * sy,
    cr * cp * sy - sr * sp * cy,
  ]
}

function angleBetween(first: Quaternion, second: Quaternion): number {
  const dot = Math.abs(first.reduce((sum, value, index) => sum + value * second[index], 0))
  return 2 * Math.acos(Math.min(dot, 1)) * 180 / Math.PI
}

// The simulated attitude, the AHRS estimate is off while the sensors are not calibrated
async function attitude(page: Page): Promise<Quaternion> {
  const response = await page.request.get('/mavlink2rest/mavlink/vehicles/1/components/1/messages/SIMSTATE')
  const { roll, pitch, yaw } = (await response.json()).message
  return quaternion(roll, pitch, yaw)
}

// Degrees, the frame holds it until something else is asked
export async function setAttitude(page: Page, roll: number, pitch: number, yaw = 0): Promise<void> {
  await setServo(page, 6, toPwm(roll))
  await setServo(page, 7, toPwm(pitch))
  await setServo(page, 8, toPwm(yaw))
  await setServo(page, 5, HOLD_ATTITUDE)
  const wanted = quaternion(...[roll, pitch, yaw].map((degrees) => degrees * Math.PI / 180) as [number, number, number])
  let settledSince = Date.now()
  await expect(async () => {
    if (angleBetween(await attitude(page), wanted) > ATTITUDE_TOLERANCE) {
      settledSince = Date.now()
    }
    expect(Date.now() - settledSince, `the vehicle should hold roll ${roll} pitch ${pitch} yaw ${yaw}`)
      .toBeGreaterThan(SETTLE_TIME)
  }).toPass({ intervals: [200], timeout: SETTLE_TIMEOUT })
}

// Holds the frame level and waits until the AHRS agrees with the simulation, level and still, for LEVEL_TIME
export async function holdLevel(page: Page, yaw = 0): Promise<void> {
  await setAttitude(page, 0, 0, yaw)
  if ((await latest(page, 'ATTITUDE')).status.time.frequency < ATTITUDE_RATE * 0.8) {
    await sendCommand(page, 'MAV_CMD_SET_MESSAGE_INTERVAL', [ATTITUDE_ID, 1_000_000 / ATTITUDE_RATE],
      `ATTITUDE should be asked at ${ATTITUDE_RATE} Hz`)
  }
  const seen: Record<string, { counter: number, at: number }> = {}
  // A new sample since the last poll, or the previous one if it is recent enough
  const fresh = async (message: string) => {
    const sample = await latest(page, message)
    const { counter } = sample.status.time
    if (seen[message]?.counter !== counter) {
      seen[message] = { counter, at: Date.now() }
    }
    expect(Date.now() - seen[message].at, `${message} should keep arriving`).toBeLessThan(STALE_AFTER)
    return sample.message
  }
  let settledSince = Date.now()
  let offSince: number | undefined
  let stale: string | undefined
  await expect(async () => {
    try {
      const [estimate, simulated] = await Promise.all([fresh('ATTITUDE'), fresh('SIMSTATE')])
      const state = `AHRS roll ${degrees(estimate.roll).toFixed(2)} pitch ${degrees(estimate.pitch).toFixed(2)}, `
        + `sim roll ${degrees(simulated.roll).toFixed(2)} pitch ${degrees(simulated.pitch).toFixed(2)}, rates `
        + ['rollspeed', 'pitchspeed', 'yawspeed'].map((rate) => degrees(estimate[rate]).toFixed(2)).join(' ')
      const off = ['roll', 'pitch'].some((axis) => angleDifference(estimate[axis], simulated[axis]) >= LEVEL_TOLERANCE)
      const level = !off && ['roll', 'pitch'].every((axis) => angleDifference(estimate[axis], 0) < LEVEL_TOLERANCE)
      const still = ['rollspeed', 'pitchspeed', 'yawspeed'].every((rate) => Math.abs(degrees(estimate[rate])) < STILL_RATE)
      offSince = off && still ? offSince ?? Date.now() : undefined
      if (offSince !== undefined && Date.now() - offSince > STALE_BIAS_TIME) {
        // Stops the retries, waiting longer would not change anything
        stale = `EKF3 roll ${degrees(estimate.roll).toFixed(2)} pitch ${degrees(estimate.pitch).toFixed(2)} stays off `
          + `the simulated roll ${degrees(simulated.roll).toFixed(2)} pitch ${degrees(simulated.pitch).toFixed(2)} `
          + 'while still, a stale accelerometer bias does not decay: the autopilot needs a reboot after a calibration'
        return
      }
      expect(level && still, `the AHRS should be level and still like the simulation: ${state}`).toBeTruthy()
    } catch (error) {
      settledSince = Date.now()
      throw error
    }
    expect(Date.now() - settledSince, 'the AHRS should stay level').toBeGreaterThan(LEVEL_TIME)
  }, `the vehicle should hold level at yaw ${yaw} with an AHRS that agrees`)
    .toPass({ intervals: [LEVEL_POLL], timeout: LEVEL_TIMEOUT })
  if (stale) {
    throw new Error(stale)
  }
}

// The frame walks by itself through rotations around every axis, what the compass calibration needs
export async function walkPoses(page: Page): Promise<void> {
  await setServo(page, 5, WALK_POSES)
}

// The frame rolls around its X axis without stopping, so gravity keeps turning in the body frame, which walkPoses does
// not guarantee. Returns once the simulated gyroscope sees the spin
export async function spinRoll(page: Page): Promise<void> {
  await setServo(page, 6, 2000)
  await setServo(page, 7, 1500)
  await setServo(page, 8, 1500)
  await setServo(page, 5, SPIN)
  await expect.poll(async () => Math.abs(degrees((await latest(page, 'SIMSTATE')).message.xgyro)), {
    message: `the vehicle should roll at ${SPIN_RATE} deg/s or more`,
    timeout: SPIN_TIMEOUT,
  }).toBeGreaterThanOrEqual(SPIN_RATE)
}

export async function stopMoving(page: Page): Promise<void> {
  await setServo(page, 5, STOP)
}

// Taken before an action, so waitCommandAck only accepts a COMMAND_ACK sent after it
export async function latestAckCounter(page: Page): Promise<number | undefined> {
  return (await received<AckSample>(page, 'COMMAND_ACK'))?.status.time.counter
}

// What ArduPilot answered, which can come after the page stopped waiting for it
export async function waitCommandAck(
  page: Page, command: string, expectedResult: string, beforeCounter?: number,
): Promise<void> {
  let ack: AckSample['message'] | undefined
  await expect.poll(async () => {
    const sample = await received<AckSample>(page, 'COMMAND_ACK')
    if (sample && sample.status.time.counter !== beforeCounter && sample.message.command?.type === command) {
      ack = sample.message
    }
    return ack !== undefined
  }, { message: `the vehicle should answer ${command}`, intervals: [200], timeout: ACK_TIMEOUT }).toBe(true)
  expect(ack?.result?.type, `the vehicle should answer ${command} with ${expectedResult}`).toBe(expectedResult)
}
