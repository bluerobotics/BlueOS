// Text of the fit results, scanned logs and backups for the calibration dialog
import type {
  AlternativeKind, BatteryCurrentCheck, CompassFit, FitType, GateCheck, Holdout, LevelOnly, LogScore,
  OrientationChoice, SummaryLocation,
} from '@bluerobotics/magfit'
import {
  GATE, holdoutImprovement, LEVEL_TILT_SPREAD, orientationSuggestion, orientedCompass, primaryCompass, rotationName,
} from '@bluerobotics/magfit'
import { t } from 'ttag'

import type { CalibrationBackup } from './apply'
import type { ScanEntry } from './logScan'
import type { RunNoun } from './wording'

export const TRAIN_PERCENT = Math.round(100 * GATE.splitFraction)
export const TEST_PERCENT = 100 - TRAIN_PERCENT

export interface FitNote {
  text: string
  alert: boolean
}

export type FitName = FitType | 'bounded' | 'motor'

export function fitName(name: FitName): string {
  switch (name) {
    case 'offsets':
      return t`offsets`
    case 'scale':
      return t`scale`
    case 'iron':
      return t`iron`
    case 'bounded':
      return t`bounded iron`
    default:
      return t`motor`
  }
}

// choice: the alternative in use, the chosen one or the automatic pick
export function fitTypeText(compass: CompassFit, choice: AlternativeKind | undefined): string {
  const bounded = compass.iron?.method === 'bounded' && choice === 'iron'
  const fits = [fitName(bounded ? 'bounded' : compass.options.fitType)]
  if (compass.options.fitMotor) {
    fits.push(fitName('motor'))
  }
  return fits.join(' + ')
}

export function scoreText(score: LogScore): string {
  return score.fits.map((fit) => fitName(fit)).join(', ')
}

export function levelOnlyText({ reason, vehicle, tiltSpread }: LevelOnly): string {
  const why = reason === 'vehicle' || tiltSpread === null
    ? vehicle ?? ''
    : t`tilt spread ${Math.round(tiltSpread)}° < ${LEVEL_TILT_SPREAD}°`
  return t`Level-only log (${why}): the vertical axis may be wrong, offsets only by default`
}

function stabilityText(offsetChange: number, ironChange: number): string {
  const reasons: string[] = []
  if (offsetChange > GATE.maxOffsetChange) {
    const change = Math.round(offsetChange)
    const limit = GATE.maxOffsetChange
    reasons.push(t`Offsets unstable: moved ${change} mGauss on the first ${TRAIN_PERCENT}% (limit ${limit})`)
  }
  if (ironChange > GATE.maxIronChange) {
    const change = ironChange.toFixed(3)
    const limit = GATE.maxIronChange
    reasons.push(t`Iron unstable: moved ${change} on the first ${TRAIN_PERCENT}% (limit ${limit})`)
  }
  return reasons.join('\n')
}

function holdoutCheckText(error: Holdout['error'], gain: number | null): string {
  if (error === 'few-samples') {
    return t`Too few samples in the last ${TEST_PERCENT}% to check the fit`
  }
  if (error === 'low-coverage') {
    return t`The last ${TEST_PERCENT}% covers too few orientations to check the fit`
  }
  const percent = gain === null ? null : Math.round(100 * gain)
  const needed = Math.round(100 * GATE.minHoldoutGain)
  if (percent === null) {
    return t`The fit could not be checked on the last ${TEST_PERCENT}%`
  }
  if (percent < 0) {
    const worse = -percent
    return t`Hold-out: ${worse}% worse than the logged calibration (needs ${needed}% better)`
  }
  return t`Hold-out: ${percent}% better than the logged calibration (needs ${needed}%)`
}

// A check of the iron gate (gate.ts)
export function checkText(check: GateCheck): string {
  switch (check.name) {
    case 'fit':
      return t`The iron fit failed: ${check.message}`
    case 'range': {
      const names = check.violations.map((violation) => violation.name).join(', ')
      return t`Unconstrained iron is out of range (${names}) and can't be applied`
    }
    case 'bounded': {
      if (check.message !== null) {
        return t`The bounded fit failed: ${check.message}`
      }
      const ratio = check.ratio === null ? '--' : check.ratio.toFixed(2)
      const limit = GATE.maxBoundedCostRatio
      const names = check.atBounds.join(', ')
      const text = check.passed
        ? t`Bounded to the valid ranges, ${ratio}× the unconstrained error (limit ${limit})`
        : t`The bounded fit has ${ratio}× the unconstrained error (limit ${limit})`
      return names ? text + t`, at bounds: ${names}` : text
    }
    case 'split':
      if (check.error === 'fit-failed') {
        return t`The fit on the first ${TRAIN_PERCENT}% failed: ${check.message}`
      }
      return t`The log could not be split to check the fit`
    case 'stability':
      return stabilityText(check.offsetChange, check.ironChange)
    case 'holdout':
      return holdoutCheckText(check.error, check.gain)
    default:
      return ''
  }
}

// Why the fit is out of range or iron wasn't used, null if there is nothing to note
export function fitNote(compass: CompassFit, choice: AlternativeKind | undefined, level: LevelOnly): FitNote | null {
  const { iron, fit } = compass
  const reasons: string[] = []
  let alert = false
  if (fit.ok && fit.violations.length > 0) {
    alert = true
    reasons.push(...fit.violations.map((violation) => {
      const [low, high] = violation.range
      const value = violation.value.toFixed(3)
      return t`${violation.name} ${value} is out of the ${low} to ${high} range`
    }))
  }
  if (choice === 'unconstrained-iron') {
    alert = true
    reasons.push(t`The unconstrained iron fit is out of range and can't be applied`)
  }
  if (iron && !(iron.autoPicked && iron.method !== 'bounded')) {
    if (!iron.passed) {
      alert = true
      reasons.push(t`Iron calibration not used`)
    }
    if (iron.levelOnly) {
      reasons.push(levelOnlyText(level))
    }
    reasons.push(...iron.checks
      .filter((check) => !check.passed || check.name === 'bounded'
        || check.name === 'range' && check.violations.length > 0)
      .map((check) => checkText(check)))
  }
  return reasons.length > 0 ? { text: reasons.join('\n'), alert } : null
}

export function formatError(value: number | null): string {
  return value === null ? '--' : `${value.toFixed(1)} mGauss`
}

export function holdoutTooltip(): string {
  // eslint-disable-next-line max-len
  return t`Error on the last ${TEST_PERCENT}% of the log of the same calibration fitted on the first ${TRAIN_PERCENT}%, in mGauss`
}

export function holdoutBeforeText({ before }: Holdout): string {
  const error = formatError(before)
  return t`Logged calibration on the same samples: ${error}`
}

export function holdoutErrorText({ error, message }: Holdout): string {
  switch (error) {
    case 'no-split':
      return t`The log could not be split`
    case 'fit-failed':
      return t`The fit on the first ${TRAIN_PERCENT}% of the log failed: ${message ?? ''}`
    case 'few-samples':
      return t`Too few samples in the last ${TEST_PERCENT}% of the log`
    case 'low-coverage':
      return t`The last ${TEST_PERCENT}% of the log covers too few orientations`
    default:
      return t`No compass data`
  }
}

export function improvementText(holdout: Holdout): string {
  const gain = holdoutImprovement(holdout)
  if (gain === null) {
    return '--'
  }
  return gain < 0 ? t`Worse` : `${Math.round(100 * gain)}%`
}

// Fit failure messages (FitOutcome.message of the vendored magfit, fit.ts and boundedFit.ts) by their start
const FIT_MESSAGES: [string, () => string][] = [
  ['Not enough valid samples', () => t`Not enough valid compass samples.`],
  ['Battery current does not vary enough', () => t`The battery current doesn't vary enough to fit motor compensation.`],
  ['Not enough attitude variation', () => t`Not enough tilt to fit iron.`],
  ['Not enough attitude coverage', () => t`Too few orientations to fit iron.`],
  ['Invalid earth field', () => t`The earth field at the location is invalid. Check the location.`],
  ['No compass data', () => t`No compass data.`],
  ['No battery current data', () => t`No battery current data for motor compensation.`],
  ['No attitude yaw data', () => t`No attitude data.`],
  ['Fit failed: the data does not constrain', () => t`Not enough attitude or current variation to fit every value.`],
  ['Fit failed: the best fit scale', () => t`The fitted scale is out of the range the firmware applies.`],
  ['Fit failed: the bounded iron fit', () => t`The bounded iron fit found no solution.`],
  ['Existing iron calibration', () => t`The logged iron calibration (DIA/ODI) can't be removed.`],
]

// A fit failure message in plain words for the basic view, null if unknown (the raw message is in Advanced)
export function fitMessageText(message: string | null): string | null {
  return FIT_MESSAGES.find(([start]) => message?.startsWith(start))?.[1]() ?? null
}

// Why assessCurrent() of the vendored magfit finds the battery current unusable, with the numbers it formats
const CURRENT_REASONS: [RegExp, (values: string[]) => string][] = [
  [/^only (\S+) current samples$/, ([count]) => t`only ${count} current samples`],
  [/^negative \(median (\S+) A\)$/, ([median]) => t`negative (median ${median} A)`],
  [/^constant \((\S+) to (\S+) A\)$/, ([low, high]) => t`constant (${low} to ${high} A)`],
  [/^the vehicle was not armed during the log$/, () => t`the vehicle was not armed during the log`],
  [/^the motor output was zero for the whole log$/, () => t`the motor output was zero for the whole log`],
  [/^(\S+) A with the motors off$/, ([amps]) => t`${amps} A with the motors off`],
  [
    /^does not follow the motor output \(correlation (\S+)\)$/,
    ([correlation]) => t`does not follow the motor output (correlation ${correlation})`,
  ],
]

// The reason as is if unknown
export function currentReasonText(reason: string): string {
  for (const [pattern, text] of CURRENT_REASONS) {
    const match = reason.match(pattern)
    if (match) {
      return text(match.slice(1))
    }
  }
  return reason
}

// Why motor compensation is turned off, null unless the battery current sensor reads wrong
export function currentRejectedText(check: BatteryCurrentCheck | null): string | null {
  if (!check?.fault) {
    return null
  }
  const { name } = check
  const reasons = check.reasons.map(currentReasonText).join(', ')
  // eslint-disable-next-line max-len
  return t`The battery current sensor (${name}) looks wrong: ${reasons}. Motor compensation is not calibrated and is turned off (COMPASS_MOTCT 0) when the calibration is applied. Fix the current sensor before calibrating motor compensation.`
}

// Why the log can't calibrate motor compensation when the current sensor looks fine, null if it can or there is none
export function currentUnusableText(check: BatteryCurrentCheck | null, noun: RunNoun): string | null {
  if (!check || check.usable || check.fault) {
    return null
  }
  const reasons = check.reasons.map(currentReasonText).join(', ')
  return {
    dive: t`Motor compensation can't be calibrated from this dive: ${reasons}.`,
    run: t`Motor compensation can't be calibrated from this run: ${reasons}.`,
    log: t`Motor compensation can't be calibrated from this log: ${reasons}.`,
  }[noun]
}

export function formatDate(time: number): string {
  return new Date(time).toLocaleString()
}

export function formatDay(time: number): string {
  return new Date(time).toLocaleString(undefined, {
    year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
  })
}

export function formatDuration(ms: number): string {
  const minutes = Math.round(ms / 60000)
  if (minutes < 1) {
    const seconds = Math.max(1, Math.round(ms / 1000))
    return t`${seconds} s`
  }
  if (minutes < 60) {
    return t`${minutes} min`
  }
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return rest === 0 ? t`${hours} h` : t`${hours} h ${rest} min`
}

// '--' without a duration
export function durationText(durationMs: number | null | undefined): string {
  return durationMs !== null && durationMs !== undefined && durationMs > 0 ? formatDuration(durationMs) : '--'
}

export function formatSize(bytes: number): string {
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

// The file date only for logs without a start date, which may be when it was uploaded rather than recorded
export function entryDateText(entry: ScanEntry): string {
  const start = entry.summary?.startDate ?? null
  if (start !== null) {
    return formatDay(start)
  }
  const date = formatDay(entry.file.modified)
  return t`File date: ${date}`
}

export function skipText(entry: ScanEntry): string {
  return entry.skip === 'too-large' ? t`Too large, not scanned` : t`Not scanned`
}

export function unusableReason(entry: ScanEntry): string {
  return entry.summary?.magfit.error ?? (entry.summary && primaryCompass(entry.summary)?.blockers.offsets) ?? ''
}

// fromVehicle: the fallback location is the vehicle's current position, not an entered one
export function locationText(location: SummaryLocation, fromVehicle: boolean): string {
  const lat = location.lat.toFixed(4)
  const lon = location.lon.toFixed(4)
  switch (location.source) {
    case 'GPS':
      return t`Location: ${lat}, ${lon} (from the log's GPS)`
    case 'ORGN':
    case 'GPS_GLOBAL_ORIGIN':
      return t`Location: ${lat}, ${lon} (from the log's EKF origin)`
    case 'home':
    case 'HOME_POSITION':
      return t`Location: ${lat}, ${lon} (from the log's home position)`
    case 'POS':
    case 'GLOBAL_POSITION_INT':
      return t`Location: ${lat}, ${lon} (from the log's position estimate)`
    case 'fallback':
      return fromVehicle
        ? t`Location: ${lat}, ${lon} (from the vehicle's current position)`
        : t`Location: ${lat}, ${lon} (entered)`
    default:
      return t`Location: ${lat}, ${lon} (entered)`
  }
}

// name: the compass's title. Empty without a suggested orientation.
export function orientationText(name: string, compass: CompassFit, noun: RunNoun): string {
  const suggestion = orientationSuggestion(compass)
  if (suggestion === null) {
    return ''
  }
  const suggested = rotationName(suggestion)
  /* eslint-disable max-len */
  if (compass.orientation?.external === false) {
    const board = rotationName(compass.orientation.rotation)
    const { orientationName, externalName } = compass.orientation
    return {
      dive: t`${name} is mounted on the board (AHRS_ORIENTATION ${board}), but its orientation looks wrong: this dive fits ${suggested} much better. Changing it sets ${externalName} to 2 (forced external), so that it uses ${orientationName} instead of the board orientation.`,
      run: t`${name} is mounted on the board (AHRS_ORIENTATION ${board}), but its orientation looks wrong: this run fits ${suggested} much better. Changing it sets ${externalName} to 2 (forced external), so that it uses ${orientationName} instead of the board orientation.`,
      log: t`${name} is mounted on the board (AHRS_ORIENTATION ${board}), but its orientation looks wrong: this log fits ${suggested} much better. Changing it sets ${externalName} to 2 (forced external), so that it uses ${orientationName} instead of the board orientation.`,
    }[noun]
  }
  const current = compass.orientation ? rotationName(compass.orientation.orientation) : '--'
  return {
    dive: t`${name} is mounted as ${current}, but this dive fits ${suggested} much better.`,
    run: t`${name} is mounted as ${current}, but this run fits ${suggested} much better.`,
    log: t`${name} is mounted as ${current}, but this log fits ${suggested} much better.`,
  }[noun]
  /* eslint-enable max-len */
}

function outcomeText(compass: CompassFit): string {
  if (!compass.fit.ok) {
    return t`no calibration could be fitted`
  }
  const before = formatError(compass.before)
  const after = formatError(compass.after)
  return t`the error goes from ${before} to ${after}`
}

// What keeping or changing a suggested orientation gives, for the pilot's choice
export function orientationOutcomeText(compass: CompassFit, choice: OrientationChoice): string {
  const outcome = outcomeText(orientedCompass(compass, choice))
  if (choice === 'keep') {
    const current = compass.orientation ? rotationName(compass.orientation.rotation) : '--'
    return t`Keep ${current} and apply the calibration fitted for it: ${outcome}`
  }
  const suggestion = orientationSuggestion(compass)
  const suggested = suggestion === null ? '--' : rotationName(suggestion)
  return t`Change to ${suggested} and apply the calibration fitted for it: ${outcome}. Needs a reboot.`
}

// After applying or undoing a calibration that changes a compass orientation
export function orientationRebootText(): string {
  // eslint-disable-next-line max-len
  return t`Reboot the autopilot for the new orientation to take effect, the compass uses the calibration fitted for it after the reboot.`
}

export function orientationUndoRebootText(): string {
  return t`Reboot the autopilot for the previous orientation to take effect.`
}

export function backupText(backup: CalibrationBackup): string {
  const date = formatDate(backup.date)
  const count = Object.keys(backup.params).length
  return t`${count} compass parameters were backed up on ${date} before applying a log-based calibration.`
}
