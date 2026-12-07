// The pilot's text for a compassVerdict() of @bluerobotics/magfit
import type { CompassVerdict } from '@bluerobotics/magfit'
import { t } from 'ttag'

import type { RunNoun } from './wording'

// Boats and rovers stay level, so they are only asked to turn
export function moreDataHint(noun: RunNoun): string {
  return {
    dive: t`Turn in full circles and tilt more on your next dive.`,
    run: t`Turn in full circles on your next run.`,
    log: t`Turn in full circles and tilt more while recording your next log.`,
  }[noun]
}

/* eslint-disable max-len */
function notConvergedHint(noun: RunNoun): string {
  return {
    dive: t`Not applied by default, it keeps its current calibration. The fit did not settle on a result, a longer dive with full circles and more tilt may help.`,
    run: t`Not applied by default, it keeps its current calibration. The fit did not settle on a result, a longer run with full circles may help.`,
    log: t`Not applied by default, it keeps its current calibration. The fit did not settle on a result, a longer log with full circles and more tilt may help.`,
  }[noun]
}

function needsDataHint(noun: RunNoun): string {
  return {
    dive: t`Not applied by default, it keeps its current calibration. To calibrate it, turn in full circles and tilt more on your next dive.`,
    run: t`Not applied by default, it keeps its current calibration. To calibrate it, turn in full circles on your next run.`,
    log: t`Not applied by default, it keeps its current calibration. To calibrate it, turn in full circles and tilt more while recording your next log.`,
  }[noun]
}

function motorHint(noun: RunNoun): string {
  return {
    dive: t`Keeps its current calibration. This dive used motor compensation that can't be undone.`,
    run: t`Keeps its current calibration. This run used motor compensation that can't be undone.`,
    log: t`Keeps its current calibration. This log used motor compensation that can't be undone.`,
  }[noun]
}

function failedHint(noun: RunNoun): string {
  return {
    dive: t`Keeps its current calibration. To calibrate it, use a dive where you turned in full circles and tilted more.`,
    run: t`Keeps its current calibration. To calibrate it, use a run where you turned in full circles.`,
    log: t`Keeps its current calibration. To calibrate it, use a log where the vehicle turned in full circles and tilted more.`,
  }[noun]
}
/* eslint-enable max-len */

// What the pilot confirms to apply a compass that needs more data, null for the others
export function verdictConfirmText({ kind, reason }: CompassVerdict): string | null {
  if (kind !== 'needs-data') {
    return null
  }
  if (reason === 'location-mismatch') {
    return t`The magnetic field in this log doesn't match the location. Check the location, then apply anyway?`
  }
  return t`This compass needs more data. Its calibration may be worse than the current one. Apply it anyway?`
}

// What happens to the compass and how to fix it, null if Ready
export function verdictHint({ kind, reason, detail }: CompassVerdict, noun: RunNoun): string | null {
  if (kind === 'ready') {
    return null
  }
  if (reason === 'not-converged') {
    return notConvergedHint(noun)
  }
  if (reason === 'location-mismatch') {
    return t`The magnetic field in this log doesn't match the location. Check the location, then calibrate again.`
  }
  if (kind === 'needs-data') {
    return needsDataHint(noun)
  }
  switch (reason) {
    case 'out-of-range':
      return t`Keeps its current calibration. The new values are out of the valid range (${detail ?? ''}).`
    case 'motor':
      return motorHint(noun)
    default:
      return failedHint(noun)
  }
}
