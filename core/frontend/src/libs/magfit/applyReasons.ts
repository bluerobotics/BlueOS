// Plain language reasons the calibration can't be applied, for the basic view. The detailed ones are plan.blockers.
import { t } from 'ttag'

import { BlockerCode, MISMATCH_CODES } from './apply'
import type { RunNoun } from './wording'

export type ApplyReasonCode = BlockerCode
  | 'writing' | 'busy' | 'location-needed' | 'no-calibration' | 'already-applied'

// Why a compass can't be applied whatever is ticked
export type CompassBlockCode = BlockerCode | 'not-on-vehicle'

export interface ApplyReason {
  text: string
  // A problem to fix, not something to wait for or choose
  error: boolean
}

/* eslint-disable max-len */
function rebootPendingText(noun: RunNoun): string {
  return {
    dive: t`Can't apply: the vehicle needs a reboot first. Reboot, then use a new dive.`,
    run: t`Can't apply: the vehicle needs a reboot first. Reboot, then use a new run.`,
    log: t`Can't apply: the vehicle needs a reboot first. Reboot, then record a new log.`,
  }[noun]
}

function noDevIdText(noun: RunNoun): string {
  return {
    dive: t`Can't apply: this dive has no compass identification, so it can't be checked against the vehicle.`,
    run: t`Can't apply: this run has no compass identification, so it can't be checked against the vehicle.`,
    log: t`Can't apply: this log has no compass identification, so it can't be checked against the vehicle.`,
  }[noun]
}

function devIdChangedText(noun: RunNoun): string {
  return {
    dive: t`Can't apply: this dive was recorded with different compasses than the ones on the vehicle now.`,
    run: t`Can't apply: this run was recorded with different compasses than the ones on the vehicle now.`,
    log: t`Can't apply: this log was recorded with different compasses than the ones on the vehicle now.`,
  }[noun]
}

function orientationChangedText(noun: RunNoun): string {
  return {
    dive: t`Can't apply: the vehicle's orientation settings have changed since this dive. Record a new dive and try again.`,
    run: t`Can't apply: the vehicle's orientation settings have changed since this run. Record a new run and try again.`,
    log: t`Can't apply: the vehicle's orientation settings have changed since this log. Record a new log and try again.`,
  }[noun]
}
/* eslint-enable max-len */

function locationNeededText(noun: RunNoun): string {
  return {
    dive: t`Enter the approximate location of the dive above.`,
    run: t`Enter the approximate location of the run above.`,
    log: t`Enter the approximate location of the log above.`,
  }[noun]
}

export function applyReasonText(code: ApplyReasonCode, noun: RunNoun): string {
  switch (code) {
    case 'armed':
      return t`Can't apply: the vehicle is armed. Disarm it first.`
    case 'reboot-pending':
      return rebootPendingText(noun)
    case 'compass-learn':
      // eslint-disable-next-line max-len
      return t`Can't apply: compass learning is on and would overwrite the new calibration. Turn off Compass Learn first.`
    case 'no-dev-id':
      return noDevIdText(noun)
    case 'dev-id-changed':
      return devIdChangedText(noun)
    case 'orientation-changed':
      return orientationChangedText(noun)
    case 'missing-param':
      return t`Can't apply: this vehicle is missing a parameter needed to apply the calibration.`
    case 'orientation-choice':
      return t`A compass looks like it is mounted differently. Choose what to do in Advanced.`
    case 'out-of-range':
      return t`Can't apply: a selected compass calibration is out of range. Untick it to apply the others.`
    case 'motor-compensation':
      return t`Can't apply: a selected compass used a kind of motor compensation that can't be undone.`
    case 'nothing-to-apply':
      return t`No compass is selected to apply.`
    case 'writing':
      return t`Writing the parameters…`
    case 'busy':
      return t`Wait for the calibration to finish.`
    case 'location-needed':
      return locationNeededText(noun)
    case 'already-applied':
      return t`The vehicle already has this calibration.`
    default:
      return t`No calibration to apply.`
  }
}

const NOT_ERRORS: ApplyReasonCode[] = [
  'orientation-choice', 'nothing-to-apply', 'writing', 'busy', 'location-needed', 'already-applied', 'no-calibration',
]

// One line per distinct reason, in the order they first appear. Nothing is selected because the dive doesn't
// match the vehicle, so that is the only reason given then.
export function applyReasons(codes: ApplyReasonCode[], noun: RunNoun): ApplyReason[] {
  const mismatch = codes.some((code) => (MISMATCH_CODES as ApplyReasonCode[]).includes(code))
  return [...new Set(codes)]
    .filter((code) => !(mismatch && code === 'nothing-to-apply'))
    .map((code) => ({ text: applyReasonText(code, noun), error: !NOT_ERRORS.includes(code) }))
}

// Next to a compass's Can't apply
export function compassBlockText(code: CompassBlockCode, noun: RunNoun): string {
  switch (code) {
    case 'not-on-vehicle':
      return {
        dive: t`This compass was in the dive but isn't on the vehicle now.`,
        run: t`This compass was in the run but isn't on the vehicle now.`,
        log: t`This compass was in the log but isn't on the vehicle now.`,
      }[noun]
    case 'dev-id-changed':
      return {
        dive: t`The vehicle's compasses changed since this dive.`,
        run: t`The vehicle's compasses changed since this run.`,
        log: t`The vehicle's compasses changed since this log.`,
      }[noun]
    case 'no-dev-id':
      return {
        dive: t`This dive can't be checked against the vehicle's compasses.`,
        run: t`This run can't be checked against the vehicle's compasses.`,
        log: t`This log can't be checked against the vehicle's compasses.`,
      }[noun]
    case 'orientation-changed':
      return {
        dive: t`The orientation settings changed since this dive.`,
        run: t`The orientation settings changed since this run.`,
        log: t`The orientation settings changed since this log.`,
      }[noun]
    case 'missing-param':
      return t`The vehicle is missing a parameter needed to apply it.`
    default:
      return applyReasonText(code, noun)
  }
}
