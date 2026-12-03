import type {
  Calibration, CompassFit, FitOutcome, FitType, Holdout,
} from '@bluerobotics/magfit'
import { compassVerdict, FIELD_CHECK, LOW_COVERAGE } from '@bluerobotics/magfit'
import { describe, expect, test } from 'bun:test'

import { moreDataHint, verdictConfirmText, verdictHint } from '../verdictText'

const CAL: Calibration = {
  offsets: [20, 30, -40], diagonals: [1, 1, 1], offDiagonals: [0, 0, 0], scale: 1, motor: [0, 0, 0],
}

function outcome(coverage = 0.5): FitOutcome {
  return {
    ok: true,
    fitType: 'offsets',
    valid: true,
    violations: [],
    warnings: [],
    cal: CAL,
    rmsError: 2,
    numSamples: 1500,
    coverage,
    excitation: 0.3,
    iterations: 5,
    converged: true,
  }
}

function holdout(before: number | null, after: number | null, error: Holdout['error'] = null): Holdout {
  return {
    before, after, error, message: null,
  }
}

function compass(patch: Partial<CompassFit> = {}, fitType: FitType = 'offsets'): CompassFit {
  return {
    name: 'MAG[0]',
    instance: 1,
    options: { fitType, fitMotor: false, yawSource: 'mag' },
    fit: outcome(),
    before: 120,
    after: 20,
    holdout: holdout(100, 30),
    fieldCheck: { strengthRatio: 1.02, inclinationErrorDeg: -1 },
    iron: null,
    alternatives: [],
    logCalibration: CAL,
    orientation: null,
    orientationCheck: { checked: false, message: 'No attitude yaw data' },
    motorRemoved: true,
    changedParams: [],
    error: null,
    reoriented: null,
    ...patch,
  }
}

describe('verdictHint', () => {
  test('none when ready', () => {
    expect(verdictHint(compassVerdict(compass()), 'dive')).toBe(null)
  })

  test('failed when the hold-out error is worse than the logged calibration', () => {
    const worse = compassVerdict(compass({ before: 1900, after: 400, holdout: holdout(1913, 13252) }))
    expect(verdictHint(worse, 'dive')).toBe(
      'Keeps its current calibration. To calibrate it, use a dive where you turned in full circles and tilted more.',
    )
  })

  test('failed when out of range or the fit failed', () => {
    const fit = {
      ...outcome(),
      valid: false,
      violations: [{ name: 'OFS_X', value: 2000, range: [-1800, 1800] as [number, number] }],
    }
    expect(verdictHint(compassVerdict(compass({ fit })), 'dive')).toContain('OFS_X')
    const failed = compassVerdict(compass({ fit: { ok: false, message: 'No compass data' } }))
    const worse = compassVerdict(compass({ holdout: holdout(100, 200) }))
    expect(verdictHint(failed, 'dive')).toBe(verdictHint(worse, 'dive'))
  })

  test('failure hints say the compass keeps its calibration', () => {
    const failures = [
      compass({ holdout: holdout(100, 200) }),
      compass({ motorRemoved: false }),
      compass({ fit: { ok: false, message: 'No compass data' } }),
    ]
    for (const failure of failures) {
      for (const noun of ['dive', 'run', 'log'] as const) {
        expect(verdictHint(compassVerdict(failure), noun)).toStartWith('Keeps its current calibration.')
      }
    }
  })

  test('needs more data with low coverage or without a hold-out error', () => {
    const low = compassVerdict(compass({ fit: outcome(LOW_COVERAGE - 0.01) }))
    expect(verdictHint(low, 'dive')).toBe('Not applied by default, it keeps its current calibration. '
      + 'To calibrate it, turn in full circles and tilt more on your next dive.')
    const fewSamples = compassVerdict(compass({ holdout: holdout(null, null, 'few-samples') }))
    expect(verdictHint(fewSamples, 'dive')).toBe(verdictHint(low, 'dive'))
  })

  test('a fit that did not converge', () => {
    const fit = { ...outcome(), converged: false } as FitOutcome
    expect(verdictHint(compassVerdict(compass({ fit })), 'dive')).toContain('did not settle')
  })

  test('a field that doesn\'t match the location', () => {
    const mismatch = compassVerdict(compass({
      fieldCheck: { strengthRatio: 1 + FIELD_CHECK.maxStrengthError + 0.01, inclinationErrorDeg: 0 },
    }))
    expect(mismatch.reason).toBe('location-mismatch')
    expect(verdictHint(mismatch, 'dive')).toBe(
      'The magnetic field in this log doesn\'t match the location. Check the location, then calibrate again.',
    )
    expect(verdictConfirmText(mismatch)).toBe(
      'The magnetic field in this log doesn\'t match the location. Check the location, then apply anyway?',
    )
  })
})

describe('verdictConfirmText', () => {
  test('only compasses that need more data are confirmed', () => {
    expect(verdictConfirmText(compassVerdict(compass()))).toBe(null)
    expect(verdictConfirmText(compassVerdict(compass({ holdout: holdout(100, 200) })))).toBe(null)
    expect(verdictConfirmText(compassVerdict(compass({ fit: outcome(LOW_COVERAGE - 0.01) })))).toBe(
      'This compass needs more data. Its calibration may be worse than the current one. Apply it anyway?',
    )
  })
})

describe('motor hint', () => {
  test('covers any motor compensation, not only throttle based', () => {
    const hint = verdictHint(compassVerdict(compass({ motorRemoved: false })), 'dive')
    expect(hint).toBe('Keeps its current calibration. This dive used motor compensation that can\'t be undone.')
  })
})

describe('vehicle wording', () => {
  const VERDICTS = [
    compassVerdict(compass({ holdout: holdout(100, 200) })),
    compassVerdict(compass({ motorRemoved: false })),
    compassVerdict(compass({ fit: outcome(LOW_COVERAGE - 0.01) })),
    compassVerdict(compass({ fit: { ...outcome(), converged: false } as FitOutcome })),
  ]

  test('hints about the next recording use the vehicle\'s noun', () => {
    for (const verdict of VERDICTS) {
      expect(verdictHint(verdict, 'dive')).toContain('dive')
      expect(verdictHint(verdict, 'run')).toContain('run')
      expect(verdictHint(verdict, 'log')).toContain('log')
      expect(verdictHint(verdict, 'run')).not.toContain('dive')
      expect(verdictHint(verdict, 'log')).not.toContain('dive')
    }
    expect(moreDataHint('dive')).toBe('Turn in full circles and tilt more on your next dive.')
  })

  test('boats and rovers stay level, they are not asked to tilt', () => {
    for (const verdict of VERDICTS) {
      expect(verdictHint(verdict, 'run')).not.toContain('tilt')
    }
    expect(moreDataHint('run')).not.toContain('tilt')
  })
})
