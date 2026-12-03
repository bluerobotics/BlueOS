// What a recorded log is called for the vehicle: subs dive, boats and rovers run, other vehicles just record logs.
// Every sentence is written out for each noun, as word order and grammar around it differ across languages.
import { t } from 'ttag'

export type RunNoun = 'dive' | 'run' | 'log'

// Autopilot vehicle types (MAV_TYPE names) and log summary vehicles (logSummary.js)
const DIVING_VEHICLES = ['Submarine', 'Sub']
const RUNNING_VEHICLES = ['Surface Boat', 'Ground Rover', 'Boat', 'Rover']

export function runNoun(vehicleType: string | null | undefined): RunNoun {
  if (vehicleType && DIVING_VEHICLES.includes(vehicleType)) {
    return 'dive'
  }
  if (vehicleType && RUNNING_VEHICLES.includes(vehicleType)) {
    return 'run'
  }
  return 'log'
}

export function scanProgressText(noun: RunNoun, done: number, total: number): string {
  return {
    dive: t`Looking at your recent dives… ${done} of ${total}`,
    run: t`Looking at your recent runs… ${done} of ${total}`,
    log: t`Looking at your recent logs… ${done} of ${total}`,
  }[noun]
}

export function noUsableText(noun: RunNoun): string {
  return {
    dive: t`None of your recent dives can be used for a calibration.`,
    run: t`None of your recent runs can be used for a calibration.`,
    log: t`None of your recent logs can be used for a calibration.`,
  }[noun]
}

export function noPositionText(noun: RunNoun): string {
  return {
    dive: t`This dive has no GPS position. Enter the approximate location where it was recorded:`,
    run: t`This run has no GPS position. Enter the approximate location where it was recorded:`,
    log: t`This log has no GPS position. Enter the approximate location where it was recorded:`,
  }[noun]
}

// duration: null if unknown
export function calibratedFromText(noun: RunNoun, date: string, duration: string | null): string {
  if (duration === null) {
    return {
      dive: t`Calibrated from your dive on ${date}.`,
      run: t`Calibrated from your run on ${date}.`,
      log: t`Calibrated from your log of ${date}.`,
    }[noun]
  }
  return {
    dive: t`Calibrated from your dive on ${date} (${duration}).`,
    run: t`Calibrated from your run on ${date} (${duration}).`,
    log: t`Calibrated from your log of ${date} (${duration}).`,
  }[noun]
}

export function latestNotEnoughTurningText(noun: RunNoun, date: string): string {
  return {
    dive: t`Your latest dive didn't have enough turning, so we used the one from ${date}.`,
    run: t`Your latest run didn't have enough turning, so we used the one from ${date}.`,
    log: t`Your latest log didn't have enough turning, so we used the one from ${date}.`,
  }[noun]
}

export function staleText(noun: RunNoun): string {
  return {
    dive: t`This dive is more than 30 days old.`,
    run: t`This run is more than 30 days old.`,
    log: t`This log is more than 30 days old.`,
  }[noun]
}

export function useOtherText(noun: RunNoun): string {
  return {
    dive: t`Use a different dive`,
    run: t`Use a different run`,
    log: t`Use a different log`,
  }[noun]
}

// Column header of the dive picker
export function runHeader(noun: RunNoun): string {
  return {
    dive: t`Dive`,
    run: t`Run`,
    log: t`Log`,
  }[noun]
}

// Column header of the recording date of the scanned logs
export function runDateHeader(noun: RunNoun): string {
  return {
    dive: t`Dive date`,
    run: t`Run date`,
    log: t`Log date`,
  }[noun]
}

// name: the compass's title
export function replacedCalibrationText(noun: RunNoun, name: string): string {
  /* eslint-disable max-len */
  return {
    dive: t`${name} already has a different calibration on the vehicle than in this dive. Applying will replace it with the new one.`,
    run: t`${name} already has a different calibration on the vehicle than in this run. Applying will replace it with the new one.`,
    log: t`${name} already has a different calibration on the vehicle than in this log. Applying will replace it with the new one.`,
  }[noun]
  /* eslint-enable max-len */
}
