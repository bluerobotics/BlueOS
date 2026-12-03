import type { FitResult, OrientationChoice } from '@bluerobotics/magfit'
import {
  AXES, CALIBRATION_ROWS, calibrationParamName, compassParamName, devIdParamName, externalParamName, isNewParamFormat,
  MAX_COMPASSES, MOT_COMP_CURRENT, orientationInUse, orientationSuggestion, orientedCompass, orientParamName,
  rotationName,
} from '@bluerobotics/magfit'
import { saveAs } from 'file-saver'
import { t } from 'ttag'

import { currentRejectedText, formatError } from './fitText'

export type { OrientationChoice }

export interface VehicleState {
  armed: boolean
  rebootPending: boolean
  // Current vehicle param values, missing if the vehicle doesn't have the param
  params: Record<string, number | undefined>
}

export interface PlanChoices {
  // Compass instances not to apply
  excluded: number[]
  // For compasses with a suggested orientation: keep the logged one and apply its fit, or change to the suggestion
  // and apply the fit for it. Until the pilot chooses, the plan is for orientationInUse() and blocked.
  orientation: Record<number, OrientationChoice | undefined>
}

export interface ParamRow {
  name: string
  current: number | null
  value: number
  changed: boolean
}

export type BlockerCode = 'armed' | 'reboot-pending' | 'compass-learn' | 'no-dev-id' | 'dev-id-changed'
  | 'orientation-changed' | 'missing-param' | 'orientation-choice' | 'out-of-range' | 'motor-compensation'
  | 'nothing-to-apply'

export interface CompassSlot {
  // Of the log
  instance: number
  // n of the vehicle's COMPASS_DEV_IDn with the compass's COMPASS_DEV_ID, the param set it is written to
  slot: number
  // 0 if the log has none
  devId: number
}

export interface CalibrationPlan {
  rows: ParamRow[]
  // Vehicle slot of each of the log's compasses
  slotMap: CompassSlot[]
  // Rows whose value changes, what is written
  writes: { name: string, value: number }[]
  blockers: string[]
  // Kind of each of the blockers, in the same order
  blockerCodes: BlockerCode[]
  warnings: string[]
  // Applied compass instances whose calibration on the vehicle differs from the one at the end of the log
  replacedCalibrations: number[]
  // Compass instances that are applied
  applied: number[]
  // Compass instances whose orientation the pilot has to choose
  orientationChoices: number[]
  motorFitted: boolean
  rebootRequired: boolean
}

// COMPASS_EXTERNx value that makes the firmware rotate an internal compass by COMPASS_ORIENTx instead of with the
// board (AHRS_ORIENTATION)
export const FORCED_EXTERNAL = 2

// COMPASS_LEARN values the autopilot learns offsets with: 2 copies them from the EKF, 3 learns them in flight
// (AP_Compass LearnType). 1 is left from older firmware, which no longer acts on it.
const LEARNING_VALUES = [2, 3]

// A compass is not used for yaw (COMPASS_USEx 0) if its error is over both of these: in mGauss (about 5 degrees of
// heading at 550 mGauss) and relative to the best applied fit. As MagFitTool.
const MAX_GOOD_ERROR = 50
const MAX_ERROR_RATIO = 2.5

// Float params read back from the vehicle are float32
export function sameValue(a: number | undefined | null, b: number): boolean {
  return a !== undefined && a !== null && Math.abs(a - b) <= 1e-4 * Math.max(1, Math.abs(b))
}

// As MagFitTool's param file
export function formatParamValue(value: number): number {
  return parseFloat(value.toFixed(6))
}

// The vehicle slot of each log slot with a COMPASS_DEV_ID, the slot with the same COMPASS_DEV_ID: the firmware
// reorders the slots by COMPASS_PRIOn_ID at boot, moving their params with them. null if the vehicle doesn't have
// the same compasses.
function vehicleSlots(
  logParams: Record<string, number>,
  vehicleParams: Record<string, number | undefined>,
): Record<number, number> | null {
  const logNewFormat = isNewParamFormat(logParams)
  const newFormat = isNewParamFormat(vehicleParams)
  const slots = Array.from({ length: MAX_COMPASSES }, (_, i) => i + 1)
  const vehicleDevId = (slot: number): number => vehicleParams[devIdParamName(slot, newFormat)] ?? 0
  const free = slots.filter((slot) => vehicleDevId(slot) !== 0)
  const map: Record<number, number> = {}
  for (const slot of slots) {
    const devId = logParams[devIdParamName(slot, logNewFormat)] ?? 0
    if (devId !== 0) {
      const index = free.findIndex((other) => vehicleDevId(other) === devId)
      if (index === -1) {
        return null
      }
      [map[slot]] = free.splice(index, 1)
    }
  }
  return free.length === 0 ? map : null
}

// The param writes to apply a fit to the vehicle, and why it can't be applied
export function planCalibration(result: FitResult, vehicle: VehicleState, choices: PlanChoices): CalibrationPlan {
  const blockers: string[] = []
  const blockerCodes: BlockerCode[] = []
  const warnings: string[] = []
  const replacedCalibrations: number[] = []
  const rows: ParamRow[] = []
  const applied: number[] = []
  const orientationChoices: number[] = []
  const logNewFormat = isNewParamFormat(result.logParams)
  const newFormat = isNewParamFormat(vehicle.params)
  // Vehicle slots of the applied compasses, whose calibration is written
  const calibrated: number[] = []
  // Error after the applied fit, by compass instance
  const appliedErrors: Record<number, number | null> = {}
  // Why motor compensation is turned off, null unless the battery current sensor reads wrong
  const currentRejected = currentRejectedText(result.currentCheck)
  let motorFitted = false
  let rebootRequired = false
  let firstMotorRemoved = false

  function block(code: BlockerCode, text: string): void {
    blockerCodes.push(code)
    blockers.push(text)
  }

  if (vehicle.armed) {
    block('armed', t`The vehicle is armed, disarm it to apply the calibration`)
  }
  if (vehicle.rebootPending) {
    block('reboot-pending', t`A reboot is pending, reboot the vehicle and scan a new log first`)
  }
  const learn = vehicle.params.COMPASS_LEARN
  if (learn !== undefined && LEARNING_VALUES.includes(learn)) {
    const text = t`COMPASS_LEARN is ${learn}, the autopilot would overwrite the new offsets. Set it to 0 first`
    block('compass-learn', text)
  } else if (learn !== undefined && learn !== 0) {
    warnings.push(t`COMPASS_LEARN is ${learn}. Set it to 0 to be sure the autopilot keeps the new offsets.`)
  }

  // The log has to be from the same compasses as the vehicle has now, each is written to the vehicle slot that has
  // its COMPASS_DEV_ID
  let slotMap: Record<number, number> = {}
  if (!result.hasParams || result.logParams[devIdParamName(1, logNewFormat)] === undefined) {
    block('no-dev-id', t`The log has no COMPASS_DEV_ID params, it can't be checked to be from this vehicle's compasses`)
  } else {
    const slots = vehicleSlots(result.logParams, vehicle.params)
    if (slots !== null) {
      slotMap = slots
    } else {
      for (let slot = 1; slot <= MAX_COMPASSES; slot += 1) {
        const name = devIdParamName(slot, newFormat)
        const logged = result.logParams[devIdParamName(slot, logNewFormat)] ?? 0
        const current = vehicle.params[name] ?? 0
        if (logged !== current) {
          const text = t`${name} is ${current} on the vehicle but was ${logged} in the log, the compasses changed`
          block('dev-id-changed', text)
        }
      }
    }
  }
  const vehicleSlot = (instance: number): number => slotMap[instance] ?? instance
  const loggedBoard = result.logParams.AHRS_ORIENTATION
  const currentBoard = vehicle.params.AHRS_ORIENTATION
  if (loggedBoard !== undefined && currentBoard !== undefined && loggedBoard !== currentBoard) {
    block('orientation-changed', t`AHRS_ORIENTATION changed since the log was recorded, record a new log`)
  }

  function row(name: string, value: number): void {
    const current = vehicle.params[name]
    if (current === undefined) {
      block('missing-param', t`The vehicle has no ${name} parameter`)
    }
    const formatted = formatParamValue(value)
    rows.push({
      name, current: current ?? null, value: formatted, changed: !sameValue(current, formatted),
    })
  }

  for (const logged of result.compasses) {
    const { instance } = logged
    const label = t`Compass ${instance}`
    const excluded = choices.excluded.includes(instance)
    const suggestion = orientationSuggestion(logged)
    const choice = suggestion === null ? undefined : choices.orientation[instance]
    const suggestionName = suggestion === null ? '' : rotationName(suggestion)
    const orientation = orientationInUse(logged, choice)
    const compass = orientedCompass(logged, orientation)
    const { fit } = compass
    // Also when the chosen fit failed, so that the pilot can choose the other one
    if (suggestion !== null && !excluded && [logged, orientedCompass(logged, 'change')].some((c) => c.fit.ok)) {
      orientationChoices.push(instance)
      if (choice === undefined) {
        const text = t`${label} orientation looks wrong (${suggestionName}?), choose to keep or change it`
        block('orientation-choice', text)
      }
    }
    if (!fit.ok) {
      warnings.push(t`${label} is not calibrated: ${fit.message}`)
      continue
    }
    if (excluded) {
      continue
    }
    applied.push(instance)

    // Log instance n is the compass of COMPASS_DEV_IDn only if it is also in priority slot n
    const prioName = `COMPASS_PRIO${instance}_ID`
    const prio = result.logParams[prioName]
    const devIdName = devIdParamName(instance, logNewFormat)
    const loggedDevId = result.logParams[devIdName]
    if (prio !== undefined && prio !== loggedDevId) {
      const text = t`${prioName} is ${prio} but ${devIdName} is ${loggedDevId} in the log, the compass order is unknown`
      block('dev-id-changed', text)
    }

    const slot = vehicleSlot(instance)
    for (const paramName of [orientParamName, externalParamName]) {
      const inLog = result.logParams[paramName(instance, logNewFormat)]
      const vehicleName = paramName(slot, newFormat)
      const current = vehicle.params[vehicleName]
      if (inLog !== undefined && current !== undefined && inLog !== current) {
        block('orientation-changed', t`${vehicleName} changed since the log was recorded, record a new log`)
      }
    }

    const orientName = orientParamName(slot, newFormat)
    const { cal, violations } = fit
    if (violations.length > 0) {
      const names = violations.map((violation) => violation.name).join(', ')
      block('out-of-range', t`${label} calibration is out of range (${names}), untick it to apply the others`)
    }
    for (const { value, range: [low, high] } of fit.warnings) {
      const scale = value.toFixed(3)
      // eslint-disable-next-line max-len
      warnings.push(t`${label}: the scale ${scale} is outside the usual ${low} to ${high}. If this is unexpected, check the location and that the compass is away from magnetic materials.`)
    }
    if (!compass.motorRemoved) {
      const text = t`${label}: the throttle based motor compensation in the log can't be removed, the fit is wrong`
      block('motor-compensation', text)
    }
    if (!fit.converged) {
      warnings.push(t`${label} fit did not fully converge`)
    }

    const loggedCal = compass.logCalibration
    const vehicleCalChanged = CALIBRATION_ROWS.some(({ key, value }) => {
      const current = vehicle.params[calibrationParamName(key, slot, newFormat)]
      return current !== undefined && !sameValue(current, value(loggedCal))
    })
    if (vehicleCalChanged) {
      replacedCalibrations.push(instance)
    }

    // A fit without motor compensation gets MOT = 0, no compensation whatever COMPASS_MOTCT is
    const fitMotor = compass.options.fitMotor && currentRejected === null
    for (const { key, value } of CALIBRATION_ROWS) {
      const noMotor = key.startsWith('MOT_') && !fitMotor
      row(calibrationParamName(key, slot, newFormat), noMotor ? 0 : value(cal))
    }
    if (orientation === 'change' && suggestion !== null) {
      // The firmware only rotates an internal compass by COMPASS_ORIENTx when it is forced external
      if (logged.orientation?.external === false) {
        const externalName = externalParamName(slot, newFormat)
        if ((vehicle.params[externalName] ?? 0) === 0) {
          row(externalName, FORCED_EXTERNAL)
        }
        row(orientName, suggestion)
        // eslint-disable-next-line max-len
        warnings.push(t`${label} is mounted on the board: ${externalName} is set to ${FORCED_EXTERNAL} (forced external) so that it uses ${orientName} ${suggestionName} instead of the board orientation. Its calibration is fitted for this orientation, reboot the autopilot after applying for the compass to use it.`)
      } else {
        row(orientName, suggestion)
        // eslint-disable-next-line max-len
        warnings.push(t`${label}: ${orientName} changes to ${suggestionName} and its calibration is fitted for it. Reboot the autopilot after applying for the compass to use it.`)
      }
      rebootRequired = true
    } else if (vehicle.params[orientName] !== undefined) {
      row(orientName, vehicle.params[orientName] as number)
    }
    calibrated.push(slot)
    appliedErrors[instance] = compass.after
    motorFitted = motorFitted || fitMotor
    firstMotorRemoved = firstMotorRemoved || slot === 1 && compass.motorRemoved
  }

  // Sets the MOT params of the compasses that are not calibrated to 0, returns those that were not
  function zeroMotorParams(): number[] {
    const zeroed: number[] = []
    for (let slot = 1; slot <= MAX_COMPASSES; slot += 1) {
      const names = AXES.map((axis) => calibrationParamName(`MOT_${axis}`, slot, newFormat))
        .filter((name) => vehicle.params[name] !== undefined)
      if (!calibrated.includes(slot) && names.some((name) => vehicle.params[name] !== 0)) {
        names.forEach((name) => row(name, 0))
        zeroed.push(slot)
      }
    }
    return zeroed
  }

  const motorType = vehicle.params.COMPASS_MOTCT
  if (applied.length === 0) {
    block('nothing-to-apply', t`No compass calibration to apply`)
  } else {
    if (currentRejected !== null) {
      // Motor compensation with a wrong current is worse than none, it is turned off for every compass
      const motorTypeChanges = motorType !== undefined && motorType !== 0
      if (motorTypeChanges) {
        row('COMPASS_MOTCT', 0)
      }
      const zeroed = zeroMotorParams()
      warnings.push(currentRejected)
      if (motorTypeChanges && zeroed.length > 0) {
        const list = zeroed.join(', ')
        // eslint-disable-next-line max-len
        warnings.push(t`The motor compensation of compass ${list} is turned off too, which changes its field: calibrate it too`)
      }
    } else if (motorFitted && (motorType ?? 0) !== MOT_COMP_CURRENT) {
      // Motor compensation type is shared by all compasses. Turning on current based compensation would turn on the
      // MOT params of the compasses that are not calibrated, they are set to 0.
      row('COMPASS_MOTCT', MOT_COMP_CURRENT)
      const zeroed = zeroMotorParams()
      if (zeroed.length > 0) {
        const list = zeroed.join(', ')
        // eslint-disable-next-line max-len
        warnings.push(t`COMPASS_MOTCT changes to current based compensation, the motor compensation of compass ${list} is set to 0`)
      }
    }
    // per-motor compensation replaces COMPASS_MOT on the first compass
    if (vehicle.params.COMPASS_PMOT_EN && calibrated.includes(1) && firstMotorRemoved) {
      row('COMPASS_PMOT_EN', 0)
      warnings.push(t`Per-motor compensation (COMPASS_PMOT_EN) is turned off`)
    }

    // The firmware reorders the slots by COMPASS_PRIOn_ID at boot. In the slot order, a pending change can't move the
    // new calibrations to other compasses, and COMPASS_USEk (per priority) is for slot k.
    const priorityChanges: string[] = []
    for (let slot = 1; slot <= MAX_COMPASSES; slot += 1) {
      const name = `COMPASS_PRIO${slot}_ID`
      const current = vehicle.params[name]
      if (current !== undefined) {
        const devId = vehicle.params[devIdParamName(slot, newFormat)] ?? 0
        row(name, devId)
        if (current !== devId) {
          priorityChanges.push(name)
        }
      }
    }
    if (priorityChanges.length > 0) {
      const names = priorityChanges.join(', ')
      // eslint-disable-next-line max-len
      warnings.push(t`${names} change: the compass priorities are set to the slot order, so that the compasses can't be reordered at the next boot`)
    }

    // A compass much worse than the best applied one is not used for yaw, none is turned on
    const appliedErrorValues = applied.map((instance) => appliedErrors[instance])
      .filter((error): error is number => error !== null && Number.isFinite(error))
    const limit = Math.max(MAX_GOOD_ERROR, MAX_ERROR_RATIO * Math.min(...appliedErrorValues))
    for (let slot = 1; slot <= MAX_COMPASSES && appliedErrorValues.length > 0; slot += 1) {
      const logged = result.compasses.find(({ instance }) => vehicleSlot(instance) === slot)
      const name = compassParamName('USE', slot, newFormat)
      const current = vehicle.params[name]
      if (logged === undefined || current === undefined) {
        continue
      }
      const { instance } = logged
      const isApplied = applied.includes(instance)
      // Of the applied fit, otherwise of the calibration in the log
      const error = isApplied ? appliedErrors[instance] : logged.before
      if (error === null || !Number.isFinite(error)) {
        continue
      }
      const disabled = error > limit && current !== 0
      row(name, disabled ? 0 : current)
      if (disabled) {
        const label = t`Compass ${instance}`
        const errorText = formatError(error)
        const limitText = formatError(limit)
        warnings.push(isApplied
          // eslint-disable-next-line max-len
          ? t`${label}: its error after the calibration, ${errorText}, is over ${limitText}. ${name} is set to 0 so that it is not used for yaw.`
          // eslint-disable-next-line max-len
          : t`${label} is not calibrated and its error, ${errorText}, is over ${limitText}. ${name} is set to 0 so that it is not used for yaw.`)
      }
    }
  }

  return {
    rows,
    slotMap: result.compasses.map(({ instance }) => ({
      instance,
      slot: vehicleSlot(instance),
      devId: result.logParams[devIdParamName(instance, logNewFormat)] ?? 0,
    })),
    writes: rows.filter((r) => r.changed).map(({ name, value }) => ({ name, value })),
    blockers,
    blockerCodes,
    warnings,
    replacedCalibrations,
    applied,
    orientationChoices,
    motorFitted,
    rebootRequired,
  }
}

// The dive doesn't match the vehicle: ticking other compasses or choosing in the dialog doesn't fix them
export const MISMATCH_CODES: BlockerCode[] = ['no-dev-id', 'dev-id-changed', 'orientation-changed', 'missing-param']

// Why each fitted compass can't be applied, even alone, missing if it can. A compass missing on the vehicle or an
// extra one (by COMPASS_DEV_ID) blocks the whole plan, so it blocks every compass.
export function compassMismatches(
  result: FitResult,
  vehicle: VehicleState,
  orientation: Record<number, OrientationChoice | undefined>,
): Record<number, BlockerCode> {
  const fitted = result.compasses
    .filter((compass) => orientedCompass(compass, orientationInUse(compass, orientation[compass.instance])).fit.ok)
    .map(({ instance }) => instance)
  const mismatches: Record<number, BlockerCode> = {}
  for (const instance of fitted) {
    const plan = planCalibration(result, vehicle, {
      excluded: fitted.filter((other) => other !== instance),
      orientation: { [instance]: orientation[instance] },
    })
    const code = plan.blockerCodes.find((blocker) => MISMATCH_CODES.includes(blocker))
    if (code !== undefined) {
      mismatches[instance] = code
    }
  }
  return mismatches
}

export interface ParamIO {
  write(name: string, value: number): void
  // Value the vehicle reports, undefined if unknown
  read(name: string): number | undefined
}

export interface WriteOptions {
  // Writes are resent every interval ms until read back, up to retries times
  retries?: number
  interval?: number
  poll?: number
  onProgress?: (done: number, total: number) => void
  // Why to stop writing, null to go on. Checked before every send and poll.
  abort?: () => string | null
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => { setTimeout(resolve, ms) })
}

// Write params and wait until the vehicle reports the new values, as ParameterLoader does. Returns the values the
// vehicle reported for each param, which are float32 and rounded by the parameter fetcher.
export async function writeParams(
  writes: { name: string, value: number }[],
  io: ParamIO,
  {
    retries = 5, interval = 1000, poll = 100, onProgress, abort,
  }: WriteOptions = {},
): Promise<Record<string, number>> {
  const confirmed: Record<string, number> = {}
  function unconfirmed(list: { name: string, value: number }[]): { name: string, value: number }[] {
    return list.filter(({ name, value }) => {
      const current = io.read(name)
      if (current !== undefined && sameValue(current, value)) {
        confirmed[name] = current
        return false
      }
      return true
    })
  }
  function checkAbort(): void {
    const reason = abort?.() ?? null
    if (reason !== null) {
      throw new Error(reason)
    }
  }
  let pending = unconfirmed(writes)
  onProgress?.(writes.length - pending.length, writes.length)
  for (let attempt = 0; attempt <= retries && pending.length > 0; attempt += 1) {
    checkAbort()
    pending.forEach(({ name, value }) => io.write(name, value))
    for (let waited = 0; waited < interval && pending.length > 0; waited += poll) {
      await sleep(poll)
      checkAbort()
      pending = unconfirmed(pending)
      onProgress?.(writes.length - pending.length, writes.length)
    }
  }
  if (pending.length > 0) {
    const names = pending.map(({ name }) => name).join(', ')
    throw new Error(t`The vehicle did not confirm ${names}`)
  }
  return confirmed
}

export interface CalibrationBackup {
  version: 1
  // Of the first apply. Later applies on top of it are merged into it (mergeBackup), keeping its date and log.
  date: number
  systemId: number
  // Of the autopilot (vehicleUid()), null if it reports none
  vehicleUid: string | null
  log: string
  // COMPASS_DEV_ID* when the backup was made, to only restore on the same compasses
  devIds: Record<string, number>
  // Values before the first apply, what Undo writes
  params: Record<string, number>
  // Values the applies wrote, as the vehicle reported them once confirmed
  applied: Record<string, number>
}

// Only these are restored, whatever a stored backup contains: the params planCalibration writes, in both formats
// eslint-disable-next-line max-len
const RESTORED_PARAM = /^COMPASS[123]?_(?:(?:OFS|DIA|ODI|MOT)[23]?_[XYZ]|SCALE[23]?|ORIENT[23]?|EXTERNAL|EXTERN[23]|MOTCT|PMOT_EN|USE[23]?)$|^COMPASS_PRIO[123]_ID$/
const DEV_ID_PARAM = /^COMPASS\d?_DEV_ID\d?$/

// Integer params, with their valid range if it is checked
const INTEGER_PARAMS: { pattern: RegExp, min?: number, max?: number }[] = [
  { pattern: /_ORIENT[23]?$/ },
  { pattern: /_EXTERN(?:AL|[23])$/, min: 0, max: 2 },
  { pattern: /_MOTCT$/, min: 0, max: 2 },
  { pattern: /_PMOT_EN$/, min: 0, max: 1 },
  { pattern: /_PRIO[123]_ID$/, min: 0 },
  { pattern: /_USE[23]?$/, min: 0, max: 1 },
]

function validValue(name: string, value: unknown): boolean {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    return false
  }
  const integer = INTEGER_PARAMS.find(({ pattern }) => pattern.test(name))
  return integer === undefined || Number.isInteger(value)
    && value >= (integer.min ?? -Infinity) && value <= (integer.max ?? Infinity)
}

function isParamValues(data: unknown, pattern: RegExp): data is Record<string, number> {
  return typeof data === 'object' && data !== null && !Array.isArray(data) && Object.entries(data).every(
    ([name, value]) => pattern.test(name) && validValue(name, value),
  )
}

// A stored backup (Bag of Holding, browser), null if it isn't a valid one of this version
export function parseBackup(data: unknown): CalibrationBackup | null {
  if (typeof data !== 'object' || data === null) {
    return null
  }
  const {
    version, date, systemId, vehicleUid, log, devIds, params, applied,
  } = data as Record<string, unknown>
  if (version !== 1 || typeof date !== 'number' || !Number.isFinite(date) || !Number.isInteger(systemId)
    || !(vehicleUid === null || typeof vehicleUid === 'string') || typeof log !== 'string'
    || !isParamValues(devIds, DEV_ID_PARAM) || !isParamValues(params, RESTORED_PARAM)
    || !isParamValues(applied, RESTORED_PARAM)) {
    return null
  }
  return {
    version, date, systemId: systemId as number, vehicleUid, log, devIds, params, applied,
  }
}

// Unknown uids match any
export function sameVehicleUid(a: string | null, b: string | null): boolean {
  return a === null || b === null || a === b
}

function sameDevIds(a: Record<string, number>, b: Record<string, number>): boolean {
  const names = Object.keys(a)
  return names.length === Object.keys(b).length && names.every((name) => a[name] === b[name])
}

export function makeBackup(
  plan: CalibrationPlan,
  vehicle: VehicleState,
  systemId: number,
  vehicleUid: string | null,
  log: string,
  date = Date.now(),
): CalibrationBackup {
  const newFormat = isNewParamFormat(vehicle.params)
  const devIds: Record<string, number> = {}
  for (let slot = 1; slot <= MAX_COMPASSES; slot += 1) {
    const name = devIdParamName(slot, newFormat)
    if (vehicle.params[name] !== undefined) {
      devIds[name] = vehicle.params[name] as number
    }
  }
  const params: Record<string, number> = {}
  const applied: Record<string, number> = {}
  for (const { name, value } of plan.writes) {
    if (vehicle.params[name] !== undefined) {
      // From the vehicle store, which rounds params to 4 decimals: Undo can differ from the true original by up to
      // 5e-5, harmless for offsets and scales
      params[name] = vehicle.params[name] as number
      applied[name] = value
    }
  }
  return {
    version: 1, date, systemId, vehicleUid, log, devIds, params, applied,
  }
}

// Whether every param the backup applied still has the applied value, or still its original one if the write never
// happened (an apply that failed or was interrupted)
function backupInEffect(backup: CalibrationBackup, vehicle: VehicleState): boolean {
  return Object.entries(backup.applied).every(([name, value]) => {
    const current = vehicle.params[name]
    return sameValue(current, value) || backup.params[name] !== undefined && sameValue(current, backup.params[name])
  })
}

export type ReplaceReason = 'other-vehicle' | 'other-compasses' | 'not-in-effect'

// Why mergeBackup() replaces an existing backup instead of merging into it, null if it merges or there is none
export function backupReplaceReason(
  existing: CalibrationBackup | null,
  fresh: CalibrationBackup,
  vehicle: VehicleState,
): ReplaceReason | null {
  if (existing === null) {
    return null
  }
  if (existing.systemId !== fresh.systemId || !sameVehicleUid(existing.vehicleUid, fresh.vehicleUid)) {
    return 'other-vehicle'
  }
  if (!sameDevIds(existing.devIds, fresh.devIds)) {
    return 'other-compasses'
  }
  return backupInEffect(existing, vehicle) ? null : 'not-in-effect'
}

export function backupWouldBeReplaced(
  existing: CalibrationBackup | null,
  fresh: CalibrationBackup,
  vehicle: VehicleState,
): boolean {
  return backupReplaceReason(existing, fresh, vehicle) !== null
}

export function replaceReasonText(reason: ReplaceReason): string {
  return {
    'other-vehicle': t`It was made on another vehicle or autopilot.`,
    'other-compasses': t`The compasses changed since it was made.`,
    // eslint-disable-next-line max-len
    'not-in-effect': t`Some of the parameters it applied were changed since (another calibration or a manual edit), so it can't be merged with the new one.`,
  }[reason]
}

// The backup to save before applying: a new apply on top of a backup that is still in effect, on the same vehicle
// and compasses, keeps its originals, so Undo restores the calibration from before the first apply. Otherwise the
// existing backup could not be undone safely anymore and the new one replaces it.
export function mergeBackup(
  existing: CalibrationBackup | null,
  fresh: CalibrationBackup,
  vehicle: VehicleState,
): CalibrationBackup {
  if (existing === null || backupWouldBeReplaced(existing, fresh, vehicle)) {
    return fresh
  }
  return {
    ...existing,
    vehicleUid: existing.vehicleUid ?? fresh.vehicleUid,
    params: { ...fresh.params, ...existing.params },
    applied: { ...existing.applied, ...fresh.applied },
  }
}

// The backup after writing: applied has the values the vehicle confirmed, otherwise reports, and drops the ones it
// doesn't have (never written). Their originals stay in params.
export function settleBackup(
  backup: CalibrationBackup,
  vehicle: VehicleState,
  confirmed: Record<string, number> = {},
): CalibrationBackup {
  const applied: Record<string, number> = {}
  for (const [name, value] of Object.entries(backup.applied)) {
    const current = confirmed[name] ?? vehicle.params[name]
    if (current !== undefined && sameValue(current, value)) {
      applied[name] = current
    }
  }
  return { ...backup, applied }
}

// A settled backup, with the writes of the same backup before settling (unsettled) that the vehicle reported since:
// their PARAM_VALUE came after settling. Another backup is returned as is.
export function settleLate(
  settled: CalibrationBackup,
  unsettled: CalibrationBackup,
  vehicle: VehicleState,
): CalibrationBackup {
  if (settled.date !== unsettled.date || settled.systemId !== unsettled.systemId) {
    return settled
  }
  const late = settleBackup(unsettled, vehicle).applied
  return { ...settled, applied: { ...late, ...settled.applied } }
}

// Why a backup can't be restored, null if it can
export function restoreBlocker(
  backup: CalibrationBackup,
  vehicle: VehicleState,
  systemId: number,
  vehicleUid: string | null,
): string | null {
  if (vehicle.armed) {
    return t`The vehicle is armed, disarm it to undo the calibration`
  }
  if (backup.systemId !== systemId) {
    return t`The backup is from vehicle ${backup.systemId}, not this one (${systemId})`
  }
  if (!sameVehicleUid(backup.vehicleUid, vehicleUid)) {
    return t`The backup is from another autopilot`
  }
  const changed = Object.entries(backup.devIds).filter(([name, value]) => vehicle.params[name] !== value)
  if (changed.length > 0) {
    return t`The compasses changed since the backup was made`
  }
  // Writing nothing would succeed and drop the backup
  if (restoreWrites(backup, vehicle).length === 0) {
    return t`None of the backed up parameters are on the vehicle`
  }
  return null
}

// The firmware reads the compass orientation params at boot
export function needsReboot(writes: { name: string }[]): boolean {
  return writes.some(({ name }) => /_(?:ORIENT[23]?|EXTERN(?:AL|[23]))$/.test(name))
}

// With a vehicle, only the params it has: the others can't be written
export function restoreWrites(backup: CalibrationBackup, vehicle?: VehicleState): { name: string, value: number }[] {
  return Object.entries(backup.params)
    .filter(([name, value]) => RESTORED_PARAM.test(name) && Number.isFinite(value))
    .filter(([name]) => vehicle === undefined || vehicle.params[name] !== undefined)
    .map(([name, value]) => ({ name, value }))
}

// The params Undo skips, the vehicle doesn't have them
export function restoreSkipped(backup: CalibrationBackup, vehicle: VehicleState): string[] {
  return restoreWrites(backup).map(({ name }) => name).filter((name) => vehicle.params[name] === undefined)
}

export interface RestoreRow {
  name: string
  // null if the vehicle doesn't have it, Undo skips it
  current: number | null
  // null if the apply never wrote it
  applied: number | null
  restored: number
  // Changed since the calibration was applied (another calibration or a manual edit), Undo overwrites it
  changed: boolean
}

// A param that already has its restored value is not changed, Undo doesn't overwrite anything
export function restoreChanges(backup: CalibrationBackup, vehicle: VehicleState): RestoreRow[] {
  return restoreWrites(backup).map(({ name, value: restored }) => {
    const current = vehicle.params[name] ?? null
    const applied = backup.applied[name] ?? null
    const changed = current !== null && !sameValue(current, restored)
      && (applied === null || !sameValue(current, applied))
    return {
      name, current, applied, restored, changed,
    }
  })
}

// NAME,value lines, which the parameter editor can load
export function paramsFileContent(params: Record<string, number>, comments: string[]): string {
  return [...comments.map((line) => `# ${line}`), ...Object.entries(params).map(([name, value]) => `${name},${value}`)]
    .join('\n').concat('\n')
}

export function downloadBackup(backup: CalibrationBackup): void {
  const date = new Date(backup.date)
  const content = paramsFileContent(Object.fromEntries(restoreWrites(backup).map(({ name, value }) => [name, value])), [
    `Compass calibration backup of vehicle ${backup.systemId}`,
    ...backup.vehicleUid === null ? [] : [`Autopilot uid: ${backup.vehicleUid}`],
    `Made before applying the log based calibration of ${backup.log}`,
    `Date: ${date}`,
  ])
  const stamp = date.toISOString().replace(/[-:]/g, '').replace(/\..*/, '')
  saveAs(new File([content], `compass-backup-${stamp}.params`, { type: 'text/plain' }))
}
