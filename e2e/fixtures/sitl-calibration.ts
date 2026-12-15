// Moves the SITL calibration frame through MAVLink, like ArduPilot's Tools/mavproxy_modules/sitl_calibration.py:
// servo 5 picks the mode and servos 6, 7 and 8 carry roll, pitch and yaw
import { expect, Page } from '@playwright/test'

const STOP = 1000
const HOLD_ATTITUDE = 1150
const WALK_POSES = 1250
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
// Hz, slower and two polls in a row can see the same ATTITUDE
const ATTITUDE_RATE = 10
// No new ATTITUDE or SIMSTATE for that long and the last one says nothing about now
const STALE_AFTER = 500
const ATTITUDE_ID = 30

type Quaternion = [number, number, number, number]
interface Sample { message: Record<string, number>, status: { time: { counter: number, frequency: number } } }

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
  await expect(async () => {
    try {
      const [estimate, simulated] = await Promise.all([fresh('ATTITUDE'), fresh('SIMSTATE')])
      const state = `AHRS roll ${degrees(estimate.roll).toFixed(2)} pitch ${degrees(estimate.pitch).toFixed(2)}, `
        + `sim roll ${degrees(simulated.roll).toFixed(2)} pitch ${degrees(simulated.pitch).toFixed(2)}, rates `
        + ['rollspeed', 'pitchspeed', 'yawspeed'].map((rate) => degrees(estimate[rate]).toFixed(2)).join(' ')
      const level = ['roll', 'pitch'].every((axis) => angleDifference(estimate[axis], simulated[axis]) < LEVEL_TOLERANCE
        && angleDifference(estimate[axis], 0) < LEVEL_TOLERANCE)
      const still = ['rollspeed', 'pitchspeed', 'yawspeed'].every((rate) => Math.abs(degrees(estimate[rate])) < STILL_RATE)
      expect(level && still, `the AHRS should be level and still like the simulation: ${state}`).toBeTruthy()
    } catch (error) {
      settledSince = Date.now()
      throw error
    }
    expect(Date.now() - settledSince, 'the AHRS should stay level').toBeGreaterThan(LEVEL_TIME)
  }, `the vehicle should hold level at yaw ${yaw} with an AHRS that agrees`)
    .toPass({ intervals: [LEVEL_POLL], timeout: LEVEL_TIMEOUT })
}

// The frame walks by itself through rotations around every axis, what the compass calibration needs
export async function walkPoses(page: Page): Promise<void> {
  await setServo(page, 5, WALK_POSES)
}

export async function stopMoving(page: Page): Promise<void> {
  await setServo(page, 5, STOP)
}
