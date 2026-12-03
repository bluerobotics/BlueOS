import type {
  Calibration, CompassFit, FitOutcome, GateCheck, Holdout, IronAssessment, LevelOnly,
} from '@bluerobotics/magfit'
import { assessCurrent, GATE } from '@bluerobotics/magfit'
import { describe, expect, test } from 'bun:test'
import { addLocale, useLocale } from 'ttag'

import type { CalibrationBackup } from '../apply'
import {
  backupText, checkText, currentReasonText, currentRejectedText, currentUnusableText, durationText, entryDateText,
  fitMessageText, fitNote, fitTypeText, formatDuration, formatError, formatSize, holdoutBeforeText, holdoutErrorText,
  improvementText, levelOnlyText, locationText, orientationOutcomeText, orientationRebootText, orientationText,
  orientationUndoRebootText, skipText, TEST_PERCENT, TRAIN_PERCENT,
} from '../fitText'
import type { ScanEntry } from '../logScan'

const CAL: Calibration = {
  offsets: [20, 30, -40], diagonals: [1, 1, 1], offDiagonals: [0, 0, 0], scale: 1, motor: [0, 0, 0],
}

const NOT_LEVEL: LevelOnly = {
  level: false, reason: null, vehicle: null, tiltSpread: 60,
}

function outcome(patch: Partial<Extract<FitOutcome, { ok: true }>> = {}): FitOutcome {
  return {
    ok: true,
    fitType: 'offsets',
    valid: true,
    violations: [],
    warnings: [],
    cal: CAL,
    rmsError: 2,
    numSamples: 1500,
    coverage: 0.5,
    excitation: 0.3,
    iterations: 5,
    converged: true,
    ...patch,
  }
}

function holdout(before: number | null, after: number | null, error: Holdout['error'] = null): Holdout {
  return {
    before, after, error, message: null,
  }
}

function compass(patch: Partial<CompassFit> = {}): CompassFit {
  return {
    name: 'MAG[0]',
    instance: 1,
    options: { fitType: 'offsets', fitMotor: false, yawSource: 'mag' },
    fit: outcome(),
    before: 120,
    after: 20,
    holdout: holdout(100, 30),
    fieldCheck: null,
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

function iron(patch: Partial<IronAssessment>): IronAssessment {
  return {
    method: 'unconstrained',
    checks: [],
    passed: true,
    autoPicked: true,
    levelOnly: false,
    violatorChecks: null,
    ...patch,
  }
}

function entry(patch: Partial<ScanEntry> = {}): ScanEntry {
  return {
    file: {
      path: '/logs/00000001.BIN', name: '00000001.BIN', folder: '/logs/', kind: 'dataflash', size: 1, modified: 0,
    },
    status: 'done',
    bytesRead: 0,
    summary: null,
    score: null,
    error: null,
    cached: false,
    skip: null,
    ...patch,
  }
}

describe('fit type', () => {
  test('names the fit, bounded iron only when iron is in use, plus motor', () => {
    expect(fitTypeText(compass(), 'fallback')).toBe('offsets')
    const bounded = compass({
      options: { fitType: 'iron', fitMotor: true, yawSource: 'mag' }, iron: iron({ method: 'bounded' }),
    })
    expect(fitTypeText(bounded, 'iron')).toBe('bounded iron + motor')
    expect(fitTypeText(bounded, 'unconstrained-iron')).toBe('iron + motor')
  })
})

describe('gate checks', () => {
  test('one line per failed check', () => {
    const checks: GateCheck[] = [
      { name: 'fit', passed: false, message: 'No compass data' },
      {
        name: 'range',
        passed: false,
        violations: [{ name: 'COMPASS_DIA_X', value: 1.5, range: [0.8, 1.2] }],
        bounded: false,
      },
      {
        name: 'split', passed: false, error: 'no-split', message: null,
      },
      {
        name: 'holdout', passed: false, before: null, after: null, gain: null, error: 'few-samples',
      },
    ]
    expect(checks.map(checkText)).toEqual([
      'The iron fit failed: No compass data',
      "Unconstrained iron is out of range (COMPASS_DIA_X) and can't be applied",
      'The log could not be split to check the fit',
      `Too few samples in the last ${TEST_PERCENT}% to check the fit`,
    ])
  })

  test('bounded fits with their cost ratio and parameters at the bounds', () => {
    const check: GateCheck = {
      name: 'bounded',
      passed: true,
      unconstrainedAfter: 10,
      boundedAfter: 11,
      ratio: 1.1,
      atBounds: ['COMPASS_ODI_X'],
      message: null,
    }
    const limit = GATE.maxBoundedCostRatio
    expect(checkText(check))
      .toBe(`Bounded to the valid ranges, 1.10× the unconstrained error (limit ${limit}), at bounds: COMPASS_ODI_X`)
    expect(checkText({ ...check, message: 'Fit failed' })).toBe('The bounded fit failed: Fit failed')
  })

  test('stability lists what moved past its limit', () => {
    const check: GateCheck = {
      name: 'stability', passed: false, offsetChange: GATE.maxOffsetChange + 50, ironChange: GATE.maxIronChange + 0.05,
    }
    expect(checkText(check).split('\n')).toEqual([
      `Offsets unstable: moved ${GATE.maxOffsetChange + 50} mGauss on the first ${TRAIN_PERCENT}% `
        + `(limit ${GATE.maxOffsetChange})`,
      `Iron unstable: moved ${(GATE.maxIronChange + 0.05).toFixed(3)} on the first ${TRAIN_PERCENT}% `
        + `(limit ${GATE.maxIronChange})`,
    ])
  })

  test('hold-out gains, worse ones as such', () => {
    function holdoutCheck(gain: number): GateCheck {
      return {
        name: 'holdout', passed: false, before: 100, after: 100 * (1 - gain), gain, error: null,
      }
    }
    const needed = Math.round(100 * GATE.minHoldoutGain)
    expect(checkText(holdoutCheck(0.05))).toBe(`Hold-out: 5% better than the logged calibration (needs ${needed}%)`)
    expect(checkText(holdoutCheck(-0.2)))
      .toBe(`Hold-out: 20% worse than the logged calibration (needs ${needed}% better)`)
  })
})

describe('fit note', () => {
  test('none for an automatically picked unconstrained iron fit in range', () => {
    expect(fitNote(compass({ iron: iron({}) }), 'iron', NOT_LEVEL)).toBe(null)
    expect(fitNote(compass(), undefined, NOT_LEVEL)).toBe(null)
  })

  test('out of range values and the out of range alternative alert', () => {
    const fit = outcome({ valid: false, violations: [{ name: 'COMPASS_OFS_X', value: 2000, range: [-1800, 1800] }] })
    expect(fitNote(compass({ fit }), 'unconstrained-iron', NOT_LEVEL)).toEqual({
      text: 'COMPASS_OFS_X 2000.000 is out of the -1800 to 1800 range\n'
        + "The unconstrained iron fit is out of range and can't be applied",
      alert: true,
    })
  })

  test('a level-only log only informs when iron passed', () => {
    const level: LevelOnly = {
      level: true, reason: 'vehicle', vehicle: 'Rover', tiltSpread: 5,
    }
    const note = fitNote(compass({ iron: iron({ autoPicked: false, levelOnly: true }) }), 'fallback', level)
    expect(note).toEqual({ text: levelOnlyText(level), alert: false })
    expect(levelOnlyText(level)).toBe('Level-only log (Rover): the vertical axis may be wrong, offsets only by default')
    expect(levelOnlyText({ ...level, reason: 'tilt', vehicle: null }))
      .toBe('Level-only log (tilt spread 5° < 20°): the vertical axis may be wrong, offsets only by default')
  })

  test('iron that failed the gate alerts with the failed checks', () => {
    const checks: GateCheck[] = [{ name: 'fit', passed: false, message: 'singular' }]
    const note = fitNote(compass({ iron: iron({ passed: false, autoPicked: false, checks }) }), 'fallback', NOT_LEVEL)
    expect(note).toEqual({ text: 'Iron calibration not used\nThe iron fit failed: singular', alert: true })
  })
})

describe('hold-out and errors', () => {
  test('errors in mGauss, -- when unknown', () => {
    expect(formatError(12.34)).toBe('12.3 mGauss')
    expect(formatError(null)).toBe('--')
    expect(holdoutBeforeText(holdout(31.25, 3))).toBe('Logged calibration on the same samples: 31.3 mGauss')
  })

  test('why there is no hold-out error', () => {
    expect(holdoutErrorText(holdout(null, null, 'few-samples')))
      .toBe(`Too few samples in the last ${TEST_PERCENT}% of the log`)
    expect(holdoutErrorText({ ...holdout(null, null, 'fit-failed'), message: 'No compass data' }))
      .toBe(`The fit on the first ${TRAIN_PERCENT}% of the log failed: No compass data`)
    expect(holdoutErrorText(holdout(null, null, 'no-data'))).toBe('No compass data')
  })

  test('improvement in percent, worse as such', () => {
    expect(improvementText(holdout(100, 25))).toBe('75%')
    expect(improvementText(holdout(100, 150))).toBe('Worse')
    expect(improvementText(holdout(null, null, 'few-samples'))).toBe('--')
  })
})

describe('fit failure messages', () => {
  test('the vendored magfit, fit.ts and boundedFit.ts messages in plain words', () => {
    const messages = [
      'Not enough valid samples (12, need 50)',
      'Battery current does not vary enough to fit motor compensation',
      'Not enough attitude variation to fit iron: the field direction varies by 1.0% ...',
      'Not enough attitude coverage to fit iron: the log covers 10% of orientations ...',
      'Invalid earth field, check the location',
      'No compass data',
      'No battery current data for motor compensation',
      'No attitude yaw data',
      'Fit failed: the data does not constrain all parameters (not enough attitude or current variation)',
      'Fit failed: the best fit scale (2.500) is outside the range the firmware applies ...',
      'Fit failed: the bounded iron fit did not find a solution',
      'Existing iron calibration (DIA/ODI) is singular, cannot remove it',
    ]
    const texts = messages.map(fitMessageText)
    expect(texts.every((text) => text !== null && text.endsWith('.'))).toBe(true)
    expect(new Set(texts).size).toBe(messages.length)
    expect(fitMessageText('No compass data')).toBe('No compass data.')
  })

  test('unknown messages are not shown in the basic view', () => {
    expect(fitMessageText('Unknown fit type foo')).toBe(null)
    expect(fitMessageText(null)).toBe(null)
  })
})

describe('battery current', () => {
  const n = 200
  const zeros = new Array(n).fill(0)
  const ramp = Array.from({ length: n }, (_, i) => i / (n - 1))
  // every reason of the vendored assessCurrent()
  const reasons = [
    assessCurrent({ current: [1, 2, 3] }),
    assessCurrent({ current: new Array(n).fill(-133), throttle: zeros }),
    assessCurrent({ current: ramp.map((v) => 5 + 20 * v), armed: new Array(n).fill(false) }),
    assessCurrent({ current: ramp.map((v) => 30 - 20 * v), throttle: ramp }),
  ].flatMap((check) => check.reasons)

  test('assessCurrent() gives these reasons', () => {
    expect(reasons.map((reason) => reason.replace(/-?\d+(\.\d+)?/g, 'N'))).toEqual(expect.arrayContaining([
      'only N current samples',
      'negative (median N A)',
      'constant (N to N A)',
      'the vehicle was not armed during the log',
      'the motor output was zero for the whole log',
      'N A with the motors off',
      'does not follow the motor output (correlation N)',
    ]))
  })

  test('its reasons are translated with their numbers', () => {
    // ttag msgids
    /* eslint-disable no-template-curly-in-string */
    const msgids = [
      'only ${ count } current samples',
      'negative (median ${ median } A)',
      'constant (${ low } to ${ high } A)',
      'the vehicle was not armed during the log',
      'the motor output was zero for the whole log',
      '${ amps } A with the motors off',
      'does not follow the motor output (correlation ${ correlation })',
    ]
    /* eslint-enable no-template-curly-in-string */
    addLocale('magfit-test', {
      charset: 'utf-8', headers: { 'plural-forms': 'nplurals=2; plural=(n != 1);' },
      translations: { '': Object.fromEntries(msgids.map((msgid) => [msgid, { msgid, msgstr: [`<${msgid}>`] }])) },
    })
    useLocale('magfit-test')
    try {
      expect(reasons.map(currentReasonText)).toEqual(reasons.map((reason) => `<${reason}>`))
      expect(currentReasonText('something new')).toBe('something new')
    } finally {
      useLocale('en')
    }
  })

  test('why motor compensation is turned off', () => {
    const check = {
      ...assessCurrent({ current: new Array(n).fill(-133), throttle: zeros }), name: 'BAT.Curr', fault: true,
    }
    const text = currentRejectedText(check)
    expect(text).toContain('(BAT.Curr) looks wrong: negative (median -133.0 A), constant (-133.0 to -133.0 A)')
    expect(text).toContain('COMPASS_MOTCT 0')
    expect(currentUnusableText(check, 'dive')).toBe(null)
    expect(currentRejectedText({ ...check, fault: false })).toBe(null)
    expect(currentRejectedText(null)).toBe(null)
  })

  test('why a log with a good current sensor can not calibrate motor compensation', () => {
    const check = {
      ...assessCurrent({ current: new Array(n).fill(0.3), armed: new Array(n).fill(false) }),
      name: 'BAT.Curr',
      fault: false,
    }
    expect(currentRejectedText(check)).toBe(null)
    expect(currentUnusableText(check, 'run')).toBe("Motor compensation can't be calibrated from this run: "
      + 'constant (0.3 to 0.3 A), the vehicle was not armed during the log.')
    expect(currentUnusableText({ ...check, usable: true, reasons: [] }, 'run')).toBe(null)
    expect(currentUnusableText(null, 'run')).toBe(null)
  })
})

describe('formatting', () => {
  test('durations in seconds, minutes and hours', () => {
    expect(formatDuration(200)).toBe('1 s')
    expect(formatDuration(25_000)).toBe('25 s')
    expect(formatDuration(5 * 60_000)).toBe('5 min')
    expect(formatDuration(120 * 60_000)).toBe('2 h')
    expect(formatDuration(135 * 60_000)).toBe('2 h 15 min')
    expect(durationText(0)).toBe('--')
    expect(durationText(null)).toBe('--')
    expect(durationText(undefined)).toBe('--')
    expect(durationText(90_000)).toBe('2 min')
  })

  test('sizes in MB', () => {
    expect(formatSize(1.5 * 1024 * 1024)).toBe('1.5 MB')
  })
})

describe('scanned logs', () => {
  test('the file date only without a start date', () => {
    expect(entryDateText(entry())).toStartWith('File date: ')
    const summary = { startDate: Date.UTC(2026, 0, 2) } as ScanEntry['summary']
    expect(entryDateText(entry({ summary }))).not.toContain('File date')
  })

  test('why a log was not scanned', () => {
    expect(skipText(entry({ status: 'skipped', skip: 'too-large' }))).toBe('Too large, not scanned')
    expect(skipText(entry({ status: 'skipped' }))).toBe('Not scanned')
  })
})

describe('location', () => {
  test('with its source', () => {
    const location = { lat: -35.36326, lon: 149.16523, source: 'GPS' }
    expect(locationText(location, false)).toBe("Location: -35.3633, 149.1652 (from the log's GPS)")
    expect(locationText({ ...location, source: 'ORGN' }, false)).toContain("from the log's EKF origin")
    expect(locationText({ ...location, source: 'fallback' }, true)).toContain("from the vehicle's current position")
    expect(locationText({ ...location, source: 'fallback' }, false)).toContain('(entered)')
    expect(locationText({ ...location, source: 'manual' }, true)).toContain('(entered)')
  })
})

describe('orientation', () => {
  const misoriented = compass({
    orientation: {
      orientationName: 'COMPASS_ORIENT',
      externalName: 'COMPASS_EXTERNAL',
      orientation: 0,
      external: true,
      rotation: 0,
      rotationParam: 'COMPASS_ORIENT',
    },
    orientationCheck: {
      checked: true, correct: false, suggestion: 8, costRatio: 0.1, results: [], loggedRmsError: 100,
    } as unknown as CompassFit['orientationCheck'],
    reoriented: {
      rotation: 8,
      options: { fitType: 'offsets', fitMotor: false, yawSource: 'mag' },
      fit: outcome(),
      before: 120,
      after: 4,
      holdout: holdout(100, 5),
      fieldCheck: null,
      iron: null,
      alternatives: [],
    },
  })

  test('the mounted and the suggested orientation', () => {
    expect(orientationText('Compass 1 (external)', misoriented, 'dive'))
      .toBe('Compass 1 (external) is mounted as 0:None, but this dive fits 8:Roll180 much better.')
    expect(orientationText('Compass 1', misoriented, 'run')).toContain('this run fits')
    expect(orientationText('Compass 1', misoriented, 'log')).toContain('this log fits')
  })

  test('what keeping or changing it gives', () => {
    expect(orientationOutcomeText(misoriented, 'keep')).toBe(
      'Keep 0:None and apply the calibration fitted for it: the error goes from 120.0 mGauss to 20.0 mGauss',
    )
    expect(orientationOutcomeText(misoriented, 'change')).toBe('Change to 8:Roll180 and apply the calibration '
      + 'fitted for it: the error goes from 120.0 mGauss to 4.0 mGauss. Needs a reboot.')
    const failed = { ...misoriented, reoriented: { ...misoriented.reoriented!, fit: { ok: false, message: 'x' } } }
    expect(orientationOutcomeText(failed as CompassFit, 'change')).toContain(': no calibration could be fitted.')
  })

  test('an internal compass is on the board and gets forced external to change it', () => {
    const internal = compass({
      orientation: {
        orientationName: 'COMPASS_ORIENT2',
        externalName: 'COMPASS_EXTERN2',
        orientation: 0,
        external: false,
        rotation: 8,
        rotationParam: 'AHRS_ORIENTATION',
      },
      orientationCheck: { ...misoriented.orientationCheck, suggestion: 12 } as CompassFit['orientationCheck'],
    })
    const text = orientationText('Compass 2 (internal)', internal, 'log')
    expect(text).toStartWith('Compass 2 (internal) is mounted on the board (AHRS_ORIENTATION 8:Roll180), but its')
    expect(text).toContain('this log fits 12:Pitch180 much better')
    expect(text).toContain('COMPASS_EXTERN2 to 2 (forced external), so that it uses COMPASS_ORIENT2')
    expect(orientationText('Compass 2', internal, 'dive')).toContain('this dive fits')
    expect(orientationOutcomeText(internal, 'keep')).toStartWith('Keep 8:Roll180 and')
  })

  test('nothing to say without a suggestion', () => {
    expect(orientationText('Compass 1', compass(), 'dive')).toBe('')
  })

  test('the reboot after applying or undoing a new orientation', () => {
    expect(orientationRebootText()).toBe('Reboot the autopilot for the new orientation to take effect, the compass '
      + 'uses the calibration fitted for it after the reboot.')
    expect(orientationUndoRebootText()).toContain('previous orientation')
  })
})

describe('backup', () => {
  test('how many params were backed up', () => {
    const backup = { date: 0, params: { COMPASS_OFS_X: 1, COMPASS_OFS_Y: 2 } } as unknown as CalibrationBackup
    expect(backupText(backup)).toStartWith('2 compass parameters were backed up on ')
  })
})
