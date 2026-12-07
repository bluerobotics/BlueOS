import type {
  BatteryCurrentCheck, Calibration, CompassAlternative, CompassFit, FitResult, OrientationCheck, OrientationParams,
  ReorientedFit,
} from '@bluerobotics/magfit'
import { applyFitChoices } from '@bluerobotics/magfit'
import { describe, expect, test } from 'bun:test'

import {
  backupReplaceReason, backupWouldBeReplaced, CalibrationBackup, CalibrationPlan, compassMismatches, makeBackup,
  mergeBackup, needsReboot, ParamIO, paramsFileContent, parseBackup, planCalibration, PlanChoices, restoreBlocker,
  restoreChanges, restoreSkipped, restoreWrites, settleBackup, settleLate, VehicleState, writeParams,
} from '../apply'

const LOGGED_CAL: Calibration = {
  offsets: [20, 30, -40], diagonals: [1, 1, 1], offDiagonals: [0, 0, 0], scale: 1, motor: [0, 0, 0],
}

const NEW_CAL: Calibration = {
  offsets: [120.12345678, -85.5, 240],
  diagonals: [1.04, 0.97, 0.99],
  offDiagonals: [0.03, -0.02, 0.015],
  scale: 1,
  motor: [2.5, -1.2, 4],
}

// Offsets fitted for the suggested orientation
const ROTATED_CAL: Calibration = {
  offsets: [-60, 15, 200], diagonals: [1, 1, 1], offDiagonals: [0, 0, 0], scale: 1, motor: [0, 0, 0],
}

function calParams(prefix: string, suffix: string, cal: Calibration): Record<string, number> {
  const params: Record<string, number> = {}
  const axes = ['X', 'Y', 'Z']
  axes.forEach((axis, i) => {
    params[`${prefix}OFS${suffix}_${axis}`] = cal.offsets[i]
    params[`${prefix}DIA${suffix}_${axis}`] = cal.diagonals[i]
    params[`${prefix}ODI${suffix}_${axis}`] = cal.offDiagonals[i]
    params[`${prefix}MOT${suffix}_${axis}`] = cal.motor[i]
  })
  params[`${prefix}SCALE${suffix}`] = cal.scale
  return params
}

const LOG_PARAMS: Record<string, number> = {
  ...calParams('COMPASS_', '', LOGGED_CAL),
  ...calParams('COMPASS_', '2', LOGGED_CAL),
  COMPASS_DEV_ID: 97539,
  COMPASS_DEV_ID2: 131874,
  COMPASS_DEV_ID3: 0,
  COMPASS_ORIENT: 0,
  COMPASS_ORIENT2: 0,
  COMPASS_EXTERNAL: 1,
  COMPASS_EXTERN2: 0,
  COMPASS_MOTCT: 0,
  AHRS_ORIENTATION: 0,
}

function vehicle(overrides: Record<string, number | undefined> = {}, state: Partial<VehicleState> = {}): VehicleState {
  return {
    armed: false, rebootPending: false, params: { ...LOG_PARAMS, ...overrides }, ...state,
  }
}

function orientationCheck(suggestion: number | null): OrientationCheck {
  return {
    checked: true,
    orientation: 0,
    correct: suggestion === null,
    costRatio: 5,
    minCostRatio: 2,
    suggestion,
    loggedRmsError: 40,
    results: [
      { rotation: suggestion ?? 0, rmsError: 3, cal: ROTATED_CAL },
      { rotation: 8, rmsError: 40, cal: LOGGED_CAL },
    ],
  }
}

const EXTERNAL_ORIENTATION: OrientationParams = {
  orientationName: 'COMPASS_ORIENT',
  externalName: 'COMPASS_EXTERNAL',
  orientation: 0,
  external: true,
  rotation: 0,
  rotationParam: 'COMPASS_ORIENT',
}

// Rotated with the board by AHRS_ORIENTATION, COMPASS_ORIENT2 is not used
const INTERNAL_ORIENTATION: OrientationParams = {
  orientationName: 'COMPASS_ORIENT2',
  externalName: 'COMPASS_EXTERN2',
  orientation: 0,
  external: false,
  rotation: 0,
  rotationParam: 'AHRS_ORIENTATION',
}

function compass(instance: number, patch: Partial<CompassFit> = {}): CompassFit {
  return {
    name: `MAG[${instance - 1}]`,
    instance,
    options: { fitType: 'iron', fitMotor: true, yawSource: 'mag' },
    fit: {
      ok: true,
      fitType: 'iron',
      valid: true,
      violations: [],
      warnings: [],
      cal: NEW_CAL,
      rmsError: 2,
      numSamples: 1500,
      coverage: 0.5,
      excitation: 0.3,
      iterations: 5,
      converged: true,
    },
    before: 30,
    after: 2,
    holdout: {
      before: 31, after: 3, error: null, message: null,
    },
    fieldCheck: null,
    iron: null,
    alternatives: [],
    logCalibration: LOGGED_CAL,
    orientation: instance === 1 ? EXTERNAL_ORIENTATION : INTERNAL_ORIENTATION,
    orientationCheck: orientationCheck(null),
    motorRemoved: true,
    changedParams: [],
    error: null,
    reoriented: null,
    ...patch,
  }
}

// Fitted for the suggested orientation, without motor compensation
function reoriented(rotation: number, patch: Partial<ReorientedFit> = {}): ReorientedFit {
  const logged = compass(1)
  return {
    rotation,
    options: { ...logged.options, fitMotor: false },
    fit: { ...logged.fit, cal: ROTATED_CAL } as CompassFit['fit'],
    before: logged.before,
    after: 1.5,
    holdout: logged.holdout,
    fieldCheck: null,
    iron: null,
    alternatives: [],
    ...patch,
  }
}

// A compass whose orientation looks wrong, fitted for both orientations
function misoriented(
  instance: number,
  suggestion: number,
  patch: Partial<CompassFit> = {},
  reorientedPatch: Partial<ReorientedFit> = {},
): CompassFit {
  return compass(instance, {
    orientationCheck: orientationCheck(suggestion), reoriented: reoriented(suggestion, reorientedPatch), ...patch,
  })
}

function result(
  compasses: CompassFit[],
  logParams = LOG_PARAMS,
  currentCheck: BatteryCurrentCheck | null = null,
): FitResult {
  return {
    path: '/ardupilot_logs/firmware/logs/00000042.BIN',
    kind: 'dataflash',
    location: { lat: -35, lon: 149, source: 'GPS' },
    earthField: [226.8, 48.2, -520.7],
    compasses,
    logParams,
    hasParams: true,
    currentSource: 'BAT.Curr',
    currentCheck,
    levelOnly: {
      level: false, reason: null, vehicle: 'Copter', tiltSpread: 60,
    },
  }
}

const NO_CHOICES: PlanChoices = { excluded: [], orientation: {} }

function written(plan: CalibrationPlan): Record<string, number> {
  return Object.fromEntries(plan.writes.map(({ name, value }) => [name, value]))
}

describe('planCalibration', () => {
  test('writes the changed calibration params of every fitted compass', () => {
    const plan = planCalibration(result([compass(1), compass(2)]), vehicle(), NO_CHOICES)
    expect(plan.blockers).toEqual([])
    expect(plan.applied).toEqual([1, 2])
    expect(plan.motorFitted).toBe(true)
    expect(plan.rebootRequired).toBe(false)
    const writes = written(plan)
    expect(writes.COMPASS_OFS_X).toBe(120.123457)
    expect(writes.COMPASS_DIA2_Y).toBe(0.97)
    expect(writes.COMPASS_MOT2_Z).toBe(4)
    expect(writes.COMPASS_MOTCT).toBe(2)
    // unchanged values are shown but not written
    expect(writes.COMPASS_SCALE).toBeUndefined()
    expect(writes.COMPASS_ORIENT).toBeUndefined()
    expect(plan.rows.find((row) => row.name === 'COMPASS_ORIENT')).toEqual({
      name: 'COMPASS_ORIENT', current: 0, value: 0, changed: false,
    })
    expect(plan.rows.length).toBe(2 * 14 + 1)
  })

  test('only when disarmed and without a pending reboot', () => {
    const fit = result([compass(1)])
    expect(planCalibration(fit, vehicle({}, { armed: true }), NO_CHOICES).blockers.length).toBe(1)
    expect(planCalibration(fit, vehicle({}, { rebootPending: true }), NO_CHOICES).blockers.length).toBe(1)
  })

  test('only on the compasses the log was recorded with', () => {
    const swapped = planCalibration(result([compass(1)]), vehicle({ COMPASS_DEV_ID2: 0 }), NO_CHOICES)
    expect(swapped.blockers).toEqual([expect.stringContaining('COMPASS_DEV_ID2')])
    const added = planCalibration(result([compass(1)]), vehicle({ COMPASS_DEV_ID3: 42 }), NO_CHOICES)
    expect(added.blockers).toEqual([expect.stringContaining('COMPASS_DEV_ID3')])
    const { COMPASS_DEV_ID: _, ...withoutDevId } = LOG_PARAMS
    expect(planCalibration(result([compass(1)], withoutDevId), vehicle(), NO_CHOICES).blockers)
      .toEqual([expect.stringContaining('COMPASS_DEV_ID')])
  })

  describe('compasses in other slots on the vehicle', () => {
    // The firmware swapped slots 1 and 2 at boot (COMPASS_PRIOn_ID), moving their params with them
    const swapped = {
      COMPASS_DEV_ID: 131874, COMPASS_DEV_ID2: 97539, COMPASS_EXTERNAL: 0, COMPASS_EXTERN2: 1,
    }

    test('are calibrated in the slot with their COMPASS_DEV_ID', () => {
      const plan = planCalibration(result([compass(1)]), vehicle(swapped), NO_CHOICES)
      expect(plan.blockers).toEqual([])
      expect(plan.applied).toEqual([1])
      expect(plan.slotMap).toEqual([{ instance: 1, slot: 2, devId: 97539 }])
      expect(plan.rows.map(({ name }) => name)).toContain('COMPASS_OFS2_X')
      expect(plan.rows.some(({ name }) => name.startsWith('COMPASS_OFS_'))).toBe(false)
      expect(written(plan)).toMatchObject({ COMPASS_OFS2_X: 120.123457, COMPASS_MOT2_Z: 4, COMPASS_MOTCT: 2 })

      const both = planCalibration(result([compass(1), compass(2)]), vehicle(swapped), NO_CHOICES)
      expect(both.blockers).toEqual([])
      expect(both.slotMap.map(({ instance, slot }) => [instance, slot])).toEqual([[1, 2], [2, 1]])
      expect(compassMismatches(result([compass(1), compass(2)]), vehicle(swapped), {})).toEqual({})
    })

    test('the orientation is compared with the vehicle slot', () => {
      const moved = planCalibration(result([compass(2)]), vehicle({ ...swapped, COMPASS_EXTERNAL: 1 }), NO_CHOICES)
      expect(moved.blockers).toEqual([expect.stringContaining('COMPASS_EXTERNAL changed')])
      const changed = planCalibration(result([misoriented(2, 12)]), vehicle(swapped), {
        excluded: [], orientation: { 2: 'change' },
      })
      expect(changed.blockers).toEqual([])
      expect(written(changed)).toEqual({
        COMPASS_OFS_X: -60, COMPASS_OFS_Y: 15, COMPASS_OFS_Z: 200, COMPASS_EXTERNAL: 2, COMPASS_ORIENT: 12,
      })
    })

    test('motor compensation and the calibration check use the vehicle slots', () => {
      const current = vehicle({ ...swapped, COMPASS_MOT_X: 3, COMPASS_OFS_X: 99 })
      const plan = planCalibration(result([compass(1), compass(2)]), current, { excluded: [2], orientation: {} })
      expect(written(plan)).toMatchObject({ COMPASS_MOTCT: 2, COMPASS_MOT_X: 0 })
      expect(plan.warnings).toEqual([expect.stringContaining('compass 1 is set to 0')])
      expect(plan.replacedCalibrations).toEqual([])
      expect(planCalibration(result([compass(1), compass(2)]), current, NO_CHOICES).replacedCalibrations).toEqual([2])

      const pmot = vehicle({ ...swapped, COMPASS_PMOT_EN: 1 })
      expect(written(planCalibration(result([compass(2)]), pmot, NO_CHOICES)).COMPASS_PMOT_EN).toBe(0)
      expect(written(planCalibration(result([compass(1)]), pmot, NO_CHOICES)).COMPASS_PMOT_EN).toBeUndefined()
    })

    test('are backed up and restored in the vehicle slots', () => {
      const plan = planCalibration(result([compass(1)]), vehicle(swapped), NO_CHOICES)
      const backup = makeBackup(plan, vehicle(swapped), 1, null, 'log', 0)
      expect(backup.devIds).toEqual({ COMPASS_DEV_ID: 131874, COMPASS_DEV_ID2: 97539, COMPASS_DEV_ID3: 0 })
      expect(backup.params).toMatchObject({ COMPASS_OFS2_X: 20, COMPASS_MOT2_Z: 0, COMPASS_MOTCT: 0 })
      expect(Object.keys(backup.params).some((name) => name.startsWith('COMPASS_OFS_'))).toBe(false)
      expect(restoreWrites(backup)).toContainEqual({ name: 'COMPASS_OFS2_X', value: 20 })
      expect(restoreBlocker(backup, vehicle(swapped), 1, null)).toBe(null)
    })

    test('a missing or extra compass refuses', () => {
      const onlyOne = vehicle({ COMPASS_DEV_ID: 0, COMPASS_DEV_ID2: 97539 })
      const missing = planCalibration(result([compass(1)]), onlyOne, NO_CHOICES)
      expect(missing.blockerCodes).toEqual(['dev-id-changed', 'dev-id-changed'])
      const devIds = { COMPASS_DEV_ID: 131874, COMPASS_DEV_ID2: 97539 }
      const extra = planCalibration(result([compass(1)]), vehicle({ ...devIds, COMPASS_DEV_ID3: 42 }), NO_CHOICES)
      expect(extra.blockerCodes).toEqual(['dev-id-changed', 'dev-id-changed', 'dev-id-changed'])
      // the same compass twice is one too many
      const twice = planCalibration(result([compass(1)]), vehicle({ ...devIds, COMPASS_DEV_ID3: 97539 }), NO_CHOICES)
      expect(twice.blockerCodes).toEqual(['dev-id-changed', 'dev-id-changed', 'dev-id-changed'])
      for (const plan of [missing, extra, twice]) {
        expect(plan.slotMap).toEqual([{ instance: 1, slot: 1, devId: 97539 }])
      }
      expect(compassMismatches(result([compass(1), compass(2)]), vehicle({ ...swapped, COMPASS_DEV_ID3: 42 }), {}))
        .toEqual({ 1: 'dev-id-changed', 2: 'dev-id-changed' })
    })

    test('in the same order nothing moves', () => {
      const plan = planCalibration(result([compass(1), compass(2)]), vehicle(), NO_CHOICES)
      expect(plan.slotMap).toEqual([{ instance: 1, slot: 1, devId: 97539 }, { instance: 2, slot: 2, devId: 131874 }])
      expect(written(plan)).toMatchObject({ COMPASS_OFS_X: 120.123457, COMPASS_OFS2_X: 120.123457 })
    })
  })

  test('only if the orientations did not change since the log', () => {
    expect(planCalibration(result([compass(1)]), vehicle({ COMPASS_ORIENT: 6 }), NO_CHOICES).blockers)
      .toEqual([expect.stringContaining('COMPASS_ORIENT')])
    expect(planCalibration(result([compass(2)]), vehicle({ COMPASS_EXTERN2: 1 }), NO_CHOICES).blockers)
      .toEqual([expect.stringContaining('COMPASS_EXTERN2')])
    expect(planCalibration(result([compass(1)]), vehicle({ AHRS_ORIENTATION: 4 }), NO_CHOICES).blockers)
      .toEqual([expect.stringContaining('AHRS_ORIENTATION')])
  })

  test('out of range calibrations block until they are excluded', () => {
    const invalid = compass(2, {
      fit: {
        ...compass(2).fit,
        valid: false,
        violations: [{ name: 'offsets', value: 1600, range: [-1500, 1500] }],
      } as CompassFit['fit'],
    })
    const fit = result([compass(1), invalid])
    expect(planCalibration(fit, vehicle(), NO_CHOICES).blockers).toEqual([expect.stringContaining('offsets')])
    const plan = planCalibration(fit, vehicle(), { excluded: [2], orientation: {} })
    expect(plan.blockers).toEqual([])
    expect(plan.applied).toEqual([1])
    expect(Object.keys(written(plan)).some((name) => name.includes('2'))).toBe(false)
  })

  test('an out of range alternative can be chosen but not applied', () => {
    const fallback = compass(1, { options: { fitType: 'offsets', fitMotor: false, yawSource: 'mag' } })
    const outOfRange: CompassAlternative = {
      kind: 'unconstrained-iron',
      options: compass(1).options,
      fit: {
        ...compass(1).fit,
        valid: false,
        violations: [{ name: 'DIA_Z', value: 0.5, range: [0.8, 1.2] }],
      } as CompassFit['fit'],
      before: 30,
      after: 2,
      holdout: fallback.holdout,
      fieldCheck: null,
      optIn: true,
      warning: 'out-of-range',
    }
    const auto: CompassAlternative = {
      kind: 'fallback',
      options: fallback.options,
      fit: fallback.fit,
      before: fallback.before,
      after: fallback.after,
      holdout: fallback.holdout,
      fieldCheck: null,
      optIn: false,
      warning: null,
    }
    const fit = result([{ ...fallback, alternatives: [outOfRange, auto] }])
    expect(planCalibration(fit, vehicle(), NO_CHOICES).blockers).toEqual([])
    expect(planCalibration(applyFitChoices(fit, { 1: 'fallback' }), vehicle(), NO_CHOICES).blockers).toEqual([])
    expect(planCalibration(applyFitChoices(fit, { 1: 'unconstrained-iron' }), vehicle(), NO_CHOICES).blockers)
      .toEqual([expect.stringContaining('DIA_Z')])
  })

  test('failed fits are skipped, nothing to apply blocks', () => {
    const failed = compass(2, { fit: { ok: false, message: 'Not enough samples' } })
    const plan = planCalibration(result([compass(1), failed]), vehicle(), NO_CHOICES)
    expect(plan.applied).toEqual([1])
    expect(plan.warnings).toEqual([expect.stringContaining('Not enough samples')])
    expect(planCalibration(result([failed]), vehicle(), NO_CHOICES).blockers)
      .toEqual(['No compass calibration to apply'])
  })

  test('a suggested orientation has to be kept or changed', () => {
    const fit = result([misoriented(1, 6)])
    const undecided = planCalibration(fit, vehicle(), NO_CHOICES)
    expect(undecided.orientationChoices).toEqual([1])
    expect(undecided.blockers).toEqual([expect.stringContaining('orientation looks wrong')])
    // for the fit with the better verdict until the pilot chooses, both are Ready here
    expect(written(undecided)).toMatchObject({ COMPASS_OFS_X: -60, COMPASS_ORIENT: 6 })

    const kept = planCalibration(fit, vehicle(), { excluded: [], orientation: { 1: 'keep' } })
    expect(kept.blockers).toEqual([])
    expect(written(kept).COMPASS_OFS_X).toBe(120.123457)
    expect(written(kept).COMPASS_ORIENT).toBeUndefined()
    expect(kept.rebootRequired).toBe(false)
    expect(kept.warnings).toEqual([])
  })

  test('changing the orientation applies the calibration fitted for it', () => {
    const fit = result([misoriented(1, 6)])
    const changed = planCalibration(fit, vehicle(), { excluded: [], orientation: { 1: 'change' } })
    expect(changed.blockers).toEqual([])
    expect(written(changed)).toEqual({
      COMPASS_OFS_X: -60, COMPASS_OFS_Y: 15, COMPASS_OFS_Z: 200, COMPASS_ORIENT: 6,
    })
    // an external compass only changes COMPASS_ORIENTx, after its calibration
    expect(changed.rows.length).toBe(14)
    expect(changed.rows[13]).toEqual({
      name: 'COMPASS_ORIENT', current: 0, value: 6, changed: true,
    })
    expect(changed.applied).toEqual([1])
    expect(changed.motorFitted).toBe(false)
    expect(changed.rebootRequired).toBe(true)
    expect(changed.warnings).toEqual([
      // eslint-disable-next-line max-len
      'Compass 1: COMPASS_ORIENT changes to 6:Yaw270 and its calibration is fitted for it. Reboot the autopilot after applying for the compass to use it.',
    ])
    // whatever the fit for the logged orientation is
    const loggedOutOfRange = misoriented(1, 6, {
      fit: { ...compass(1).fit, valid: false, violations: [{ name: 'offsets', value: 1600, range: [-1500, 1500] }] },
    } as Partial<CompassFit>)
    expect(planCalibration(result([loggedOutOfRange]), vehicle(), { excluded: [], orientation: { 1: 'change' } })
      .blockers).toEqual([])
  })

  test('a reoriented fit that is out of range or failed is not applied', () => {
    const outOfRange = misoriented(1, 6, {}, {
      fit: { ...compass(1).fit, valid: false, violations: [{ name: 'offsets', value: 1600, range: [-1500, 1500] }] },
    } as Partial<ReorientedFit>)
    const change = { excluded: [], orientation: { 1: 'change' as const } }
    expect(planCalibration(result([outOfRange]), vehicle(), change).blockerCodes).toEqual(['out-of-range'])
    // untick it
    expect(planCalibration(result([outOfRange, compass(2)]), vehicle(), { ...change, excluded: [1] }).blockers)
      .toEqual([])

    const failed = misoriented(1, 6, {}, { fit: { ok: false, message: 'Not enough samples' } })
    const plan = planCalibration(result([failed]), vehicle(), change)
    expect(plan.applied).toEqual([])
    expect(plan.blockerCodes).toEqual(['nothing-to-apply'])
    expect(plan.warnings).toEqual([expect.stringContaining('Not enough samples')])
    expect(plan.rebootRequired).toBe(false)
    // the pilot can still keep the logged orientation
    expect(plan.orientationChoices).toEqual([1])
    expect(planCalibration(result([failed]), vehicle(), NO_CHOICES).blockerCodes).toEqual(['orientation-choice'])
    expect(written(planCalibration(result([failed]), vehicle(), { excluded: [], orientation: { 1: 'keep' } })))
      .toMatchObject({ COMPASS_OFS_X: 120.123457 })
  })

  test('changing the orientation of an internal compass forces it external', () => {
    const fit = result([misoriented(2, 12)])
    const undecided = planCalibration(fit, vehicle(), NO_CHOICES)
    expect(undecided.orientationChoices).toEqual([2])
    expect(undecided.blockerCodes).toEqual(['orientation-choice'])

    const changed = planCalibration(fit, vehicle(), { excluded: [], orientation: { 2: 'change' } })
    expect(changed.blockers).toEqual([])
    expect(changed.rows.slice(-2).map(({ name, value }) => [name, value]))
      .toEqual([['COMPASS_EXTERN2', 2], ['COMPASS_ORIENT2', 12]])
    expect(written(changed)).toEqual({
      COMPASS_OFS2_X: -60, COMPASS_OFS2_Y: 15, COMPASS_OFS2_Z: 200, COMPASS_EXTERN2: 2, COMPASS_ORIENT2: 12,
    })
    expect(changed.rebootRequired).toBe(true)
    expect(changed.motorFitted).toBe(false)
    expect(changed.warnings).toEqual([
      expect.stringContaining('COMPASS_EXTERN2 is set to 2 (forced external) so that it uses COMPASS_ORIENT2'),
    ])
    expect(changed.warnings[0]).toContain('Its calibration is fitted for this orientation, reboot the autopilot')

    // the suggestion can be the unused COMPASS_ORIENTx value, only EXTERN changes
    const same = planCalibration(fit, vehicle({ COMPASS_ORIENT2: 12 }), { excluded: [], orientation: { 2: 'change' } })
    expect(same.blockers).toEqual([expect.stringContaining('COMPASS_ORIENT2 changed')])
    const loggedSame = result([misoriented(2, 12)], { ...LOG_PARAMS, COMPASS_ORIENT2: 12 })
    const onlyExtern = planCalibration(loggedSame, vehicle({ COMPASS_ORIENT2: 12 }), {
      excluded: [], orientation: { 2: 'change' },
    })
    expect(onlyExtern.blockers).toEqual([])
    expect(written(onlyExtern)).toMatchObject({ COMPASS_EXTERN2: 2, COMPASS_OFS2_X: -60 })
    expect(written(onlyExtern).COMPASS_ORIENT2).toBeUndefined()
    expect(onlyExtern.rebootRequired).toBe(true)

    // and is backed up, so Undo makes it internal again, after a reboot
    const backup = makeBackup(changed, vehicle(), 1, null, 'log', 0)
    expect(backup.params).toEqual({
      COMPASS_OFS2_X: 20, COMPASS_OFS2_Y: 30, COMPASS_OFS2_Z: -40, COMPASS_EXTERN2: 0, COMPASS_ORIENT2: 0,
    })
    expect(parseBackup(JSON.parse(JSON.stringify(backup)))).toEqual(backup)
    const undo = restoreWrites(backup)
    expect(undo).toContainEqual({ name: 'COMPASS_EXTERN2', value: 0 })
    expect(undo).toContainEqual({ name: 'COMPASS_ORIENT2', value: 0 })
    expect(needsReboot(undo)).toBe(true)
    expect(needsReboot(undo.filter(({ name }) => name.startsWith('COMPASS_OFS')))).toBe(false)
  })

  test('changing the orientation in the new param format', () => {
    const newParams = {
      ...calParams('COMPASS1_', '', LOGGED_CAL),
      ...calParams('COMPASS2_', '', LOGGED_CAL),
      COMPASS1_DEV_ID: 97539,
      COMPASS2_DEV_ID: 131874,
      COMPASS3_DEV_ID: 0,
      COMPASS1_ORIENT: 0,
      COMPASS2_ORIENT: 0,
      COMPASS1_EXTERNAL: 1,
      COMPASS2_EXTERNAL: 0,
      COMPASS_MOTCT: 0,
      AHRS_ORIENTATION: 0,
    }
    const state: VehicleState = { armed: false, rebootPending: false, params: newParams }
    const plan = planCalibration(result([misoriented(2, 12)], newParams), state, {
      excluded: [], orientation: { 2: 'change' },
    })
    expect(plan.blockers).toEqual([])
    expect(written(plan)).toMatchObject({ COMPASS2_OFS_X: -60, COMPASS2_EXTERNAL: 2, COMPASS2_ORIENT: 12 })
    const backup = makeBackup(plan, state, 1, null, 'log', 0)
    expect(parseBackup(JSON.parse(JSON.stringify(backup)))).toEqual(backup)
    expect(backup.params).toMatchObject({ COMPASS2_EXTERNAL: 0, COMPASS2_ORIENT: 0 })
    expect(needsReboot(restoreWrites(backup))).toBe(true)
  })

  test('a scale outside the usual range is a warning, the fit is still applied', () => {
    const scaled = compass(1, {
      fit: {
        ...compass(1).fit,
        cal: { ...NEW_CAL, scale: 1.2159 },
        warnings: [{ name: 'SCALE', value: 1.2159, range: [0.8, 1.2] }],
      } as CompassFit['fit'],
    })
    const plan = planCalibration(result([scaled, compass(2)]), vehicle(), NO_CHOICES)
    expect(plan.blockers).toEqual([])
    expect(plan.applied).toEqual([1, 2])
    expect(written(plan).COMPASS_SCALE).toBe(1.2159)
    expect(plan.warnings).toEqual([
      // eslint-disable-next-line max-len
      'Compass 1: the scale 1.216 is outside the usual 0.8 to 1.2. If this is unexpected, check the location and that the compass is away from magnetic materials.',
    ])
    expect(planCalibration(result([scaled]), vehicle(), { excluded: [1], orientation: {} }).warnings).toEqual([])
  })

  describe('motor compensation type', () => {
    const noMotor = compass(1, { options: { fitType: 'iron', fitMotor: false, yawSource: 'mag' } })
    const mot2 = { COMPASS_MOT2_X: 3, COMPASS_MOT2_Y: 0, COMPASS_MOT2_Z: -1 }

    test('without a motor fit COMPASS_MOTCT is kept and the calibrated compasses get no compensation', () => {
      for (const motorType of [0, 1, 2]) {
        const plan = planCalibration(
          result([noMotor]),
          vehicle({ COMPASS_MOTCT: motorType, COMPASS_MOT_X: 7, ...mot2 }),
          NO_CHOICES,
        )
        expect(plan.blockers).toEqual([])
        expect(plan.rows.some(({ name }) => name === 'COMPASS_MOTCT')).toBe(false)
        expect(written(plan)).toMatchObject({ COMPASS_MOT_X: 0 })
        // a skipped compass keeps its compensation
        expect(Object.keys(written(plan)).filter((name) => name.startsWith('COMPASS_MOT2'))).toEqual([])
        expect(plan.warnings).toEqual([])
      }
    })

    test('turning on current based compensation zeroes the MOT params of skipped compasses', () => {
      for (const motorType of [0, 1]) {
        const plan = planCalibration(result([compass(1)]), vehicle({ COMPASS_MOTCT: motorType, ...mot2 }), NO_CHOICES)
        expect(plan.blockers).toEqual([])
        expect(written(plan)).toMatchObject({
          COMPASS_MOTCT: 2, COMPASS_MOT_X: 2.5, COMPASS_MOT2_X: 0, COMPASS_MOT2_Z: 0,
        })
        expect(plan.rows.find(({ name }) => name === 'COMPASS_MOT2_Y')?.changed).toBe(false)
        expect(plan.warnings).toEqual([expect.stringContaining('compass 2 is set to 0')])
        // so they are backed up
        const backup = makeBackup(plan, vehicle({ COMPASS_MOTCT: motorType, ...mot2 }), 1, null, 'log', 0)
        expect(backup.params).toMatchObject({ COMPASS_MOT2_X: 3, COMPASS_MOT2_Z: -1, COMPASS_MOTCT: motorType })
      }
    })

    test('a compass without MOT params is not zeroed', () => {
      const plan = planCalibration(result([compass(1)]), vehicle({ COMPASS_MOTCT: 0 }), NO_CHOICES)
      expect(Object.keys(written(plan)).filter((name) => name.startsWith('COMPASS_MOT2'))).toEqual([])
      expect(plan.warnings).toEqual([])
    })

    test('with current based compensation already on, skipped compasses keep theirs', () => {
      const plan = planCalibration(result([compass(1)]), vehicle({ COMPASS_MOTCT: 2, ...mot2 }), NO_CHOICES)
      expect(plan.rows.some(({ name }) => name === 'COMPASS_MOTCT')).toBe(false)
      expect(Object.keys(written(plan)).filter((name) => name.startsWith('COMPASS_MOT2'))).toEqual([])
      expect(plan.warnings).toEqual([])
    })

    test('a compass that changes orientation is calibrated with the motor compensation of its fit', () => {
      const fit = result([misoriented(1, 6), compass(2)])
      const plan = planCalibration(fit, vehicle({ COMPASS_MOT_X: 4 }), { excluded: [], orientation: { 1: 'change' } })
      expect(written(plan)).toMatchObject({ COMPASS_MOTCT: 2, COMPASS_MOT_X: 0, COMPASS_MOT2_X: 2.5 })
      expect(plan.warnings).not.toContainEqual(expect.stringContaining('compass 1 is set to 0'))
    })

    describe('with a battery current that looks wrong', () => {
      const rejected: BatteryCurrentCheck = {
        name: 'BAT.Curr',
        usable: false,
        reasons: ['negative (median -133.0 A)', 'the motor output was zero for the whole log'],
        median: -133,
        low: -133,
        high: -133,
        correlation: null,
        fault: true,
      }
      const usable: BatteryCurrentCheck = {
        ...rejected, usable: true, reasons: [], median: 12, low: 2, high: 30, correlation: 0.9, fault: false,
      }
      // a good sensor on a log rotated by hand
      const idle: BatteryCurrentCheck = {
        ...rejected,
        reasons: ['constant (0.3 to 0.3 A)', 'the vehicle was not armed during the log'],
        median: 0.3,
        low: 0.3,
        high: 0.3,
        fault: false,
      }
      // eslint-disable-next-line max-len
      const WARNING = 'The battery current sensor (BAT.Curr) looks wrong: negative (median -133.0 A), the motor output was zero for the whole log. Motor compensation is not calibrated and is turned off (COMPASS_MOTCT 0) when the calibration is applied. Fix the current sensor before calibrating motor compensation.'

      test('turns motor compensation off for every compass', () => {
        const current = vehicle({ COMPASS_MOTCT: 2, COMPASS_MOT_X: 7, ...mot2 })
        const plan = planCalibration(result([noMotor], LOG_PARAMS, rejected), current, NO_CHOICES)
        expect(plan.blockers).toEqual([])
        expect(plan.motorFitted).toBe(false)
        expect(written(plan)).toMatchObject({
          COMPASS_MOTCT: 0, COMPASS_MOT_X: 0, COMPASS_MOT2_X: 0, COMPASS_MOT2_Z: 0,
        })
        expect(plan.rows.find(({ name }) => name === 'COMPASS_MOT2_Y')?.changed).toBe(false)
        expect(plan.warnings).toEqual([
          WARNING,
          'The motor compensation of compass 2 is turned off too, which changes its field: calibrate it too',
        ])
        // and is backed up
        const backup = makeBackup(plan, current, 1, null, 'log', 0)
        expect(backup.params).toMatchObject({ COMPASS_MOTCT: 2, COMPASS_MOT_X: 7, COMPASS_MOT2_X: 3 })
      })

      test('a motor fit is not applied and COMPASS_MOTCT does not change to current based', () => {
        const fit = result([compass(1)], LOG_PARAMS, rejected)
        const plan = planCalibration(fit, vehicle({ COMPASS_MOTCT: 1 }), NO_CHOICES)
        expect(plan.motorFitted).toBe(false)
        expect(written(plan)).toMatchObject({
          COMPASS_MOTCT: 0, COMPASS_OFS_X: 120.123457,
        })
        expect(written(plan).COMPASS_MOT_X).toBeUndefined()
        expect(plan.rows.find(({ name }) => name === 'COMPASS_MOT_X')?.value).toBe(0)
        expect(plan.warnings).toEqual([WARNING])
      })

      test('with COMPASS_MOTCT already 0 the MOT params are still zeroed, the field does not change', () => {
        const plan = planCalibration(result([noMotor], LOG_PARAMS, rejected), vehicle(mot2), NO_CHOICES)
        expect(plan.rows.some(({ name }) => name === 'COMPASS_MOTCT')).toBe(false)
        expect(written(plan)).toMatchObject({ COMPASS_MOT2_X: 0, COMPASS_MOT2_Z: 0 })
        expect(plan.warnings).toEqual([WARNING])
      })

      test('nothing is written without a compass to apply', () => {
        const plan = planCalibration(
          result([noMotor], LOG_PARAMS, rejected),
          vehicle({ COMPASS_MOTCT: 2, ...mot2 }),
          { excluded: [1], orientation: {} },
        )
        expect(plan.writes).toEqual([])
        expect(plan.warnings).toEqual([])
      })

      test('a current that only lacks data does not turn motor compensation off', () => {
        const current = vehicle({ COMPASS_MOTCT: 2, COMPASS_MOT_X: 7, ...mot2 })
        const plan = planCalibration(result([noMotor], LOG_PARAMS, idle), current, NO_CHOICES)
        expect(plan).toEqual(planCalibration(result([noMotor]), current, NO_CHOICES))
        expect(plan.rows.some(({ name }) => name === 'COMPASS_MOTCT')).toBe(false)
        expect(written(plan)).toMatchObject({ COMPASS_MOT_X: 0 })
        expect(Object.keys(written(plan)).filter((name) => name.startsWith('COMPASS_MOT2'))).toEqual([])
        expect(plan.warnings).toEqual([])
      })

      test('a usable current changes nothing', () => {
        for (const fit of [compass(1), noMotor]) {
          const current = vehicle({ COMPASS_MOTCT: 1, ...mot2 })
          expect(planCalibration(result([fit], LOG_PARAMS, usable), current, NO_CHOICES))
            .toEqual(planCalibration(result([fit]), current, NO_CHOICES))
        }
        const motor = planCalibration(result([compass(1)], LOG_PARAMS, usable), vehicle(), NO_CHOICES)
        expect(written(motor)).toMatchObject({ COMPASS_MOTCT: 2, COMPASS_MOT_X: 2.5 })
      })
    })
  })

  test('per-motor compensation is turned off when the first compass is calibrated', () => {
    const pmot = vehicle({ COMPASS_PMOT_EN: 1 })
    expect(written(planCalibration(result([compass(1)]), pmot, NO_CHOICES)).COMPASS_PMOT_EN).toBe(0)
    expect(written(planCalibration(result([compass(1), compass(2)]), pmot, { excluded: [1], orientation: {} }))
      .COMPASS_PMOT_EN).toBeUndefined()
    const notRemoved = planCalibration(result([compass(1, { motorRemoved: false })]), pmot, NO_CHOICES)
    expect(written(notRemoved).COMPASS_PMOT_EN).toBeUndefined()
    expect(notRemoved.blockerCodes).toEqual(['motor-compensation'])
  })

  test('turning off per-motor compensation is a warning', () => {
    const pmot = planCalibration(result([compass(1)]), vehicle({ COMPASS_PMOT_EN: 1 }), NO_CHOICES)
    expect(pmot.warnings).toContainEqual(expect.stringContaining('COMPASS_PMOT_EN'))
    const off = planCalibration(result([compass(1)]), vehicle({ COMPASS_PMOT_EN: 0 }), NO_CHOICES)
    expect(off.warnings).toEqual([])
  })

  test.each([2, 3])('compass learning blocks (COMPASS_LEARN %s)', (learn) => {
    const plan = planCalibration(result([compass(1)]), vehicle({ COMPASS_LEARN: learn }), NO_CHOICES)
    expect(plan.blockerCodes).toEqual(['compass-learn'])
    expect(plan.blockers).toEqual([expect.stringContaining(`COMPASS_LEARN is ${learn}`)])
    expect(plan.warnings).toEqual([])
  })

  test.each([1, 4, 5])('other COMPASS_LEARN values are a warning (%s)', (learn) => {
    const plan = planCalibration(result([compass(1)]), vehicle({ COMPASS_LEARN: learn }), NO_CHOICES)
    expect(plan.blockers).toEqual([])
    expect(plan.warnings).toEqual([expect.stringContaining(`COMPASS_LEARN is ${learn}`)])
  })

  test('COMPASS_LEARN 0 or missing is fine', () => {
    for (const learn of [0, undefined]) {
      const plan = planCalibration(result([compass(1)]), vehicle({ COMPASS_LEARN: learn }), NO_CHOICES)
      expect(plan.blockers).toEqual([])
      expect(plan.warnings).toEqual([])
    }
  })

  test('a log compass has to be in the priority slot of its COMPASS_DEV_ID', () => {
    const fit = result([compass(1), compass(2)], { ...LOG_PARAMS, COMPASS_PRIO1_ID: 131874, COMPASS_PRIO2_ID: 97539 })
    const swapped = planCalibration(fit, vehicle(), NO_CHOICES)
    expect(swapped.blockerCodes).toEqual(['dev-id-changed', 'dev-id-changed'])
    expect(swapped.blockers[0]).toContain('COMPASS_PRIO1_ID is 131874')
    expect(planCalibration(fit, vehicle(), { excluded: [1, 2], orientation: {} }).blockerCodes)
      .toEqual(['nothing-to-apply'])
    const ordered = { ...LOG_PARAMS, COMPASS_PRIO1_ID: 97539, COMPASS_PRIO2_ID: 131874 }
    expect(planCalibration(result([compass(1), compass(2)], ordered), vehicle(), NO_CHOICES).blockers).toEqual([])
  })

  test('throttle based compensation that could not be removed blocks', () => {
    const plan = planCalibration(result([compass(1, { motorRemoved: false })]), vehicle(), NO_CHOICES)
    expect(plan.blockers).toEqual([expect.stringContaining('motor compensation')])
  })

  test('uses the vehicle param names', () => {
    const newParams = {
      ...calParams('COMPASS1_', '', LOGGED_CAL),
      ...calParams('COMPASS2_', '', LOGGED_CAL),
      COMPASS1_DEV_ID: 97539,
      COMPASS2_DEV_ID: 131874,
      COMPASS3_DEV_ID: 0,
      COMPASS1_ORIENT: 0,
      COMPASS2_ORIENT: 0,
      COMPASS1_EXTERNAL: 1,
      COMPASS2_EXTERNAL: 0,
      COMPASS_MOTCT: 0,
      AHRS_ORIENTATION: 0,
    }
    const plan = planCalibration(result([compass(1), compass(2)], newParams), {
      armed: false, rebootPending: false, params: newParams,
    }, NO_CHOICES)
    expect(plan.blockers).toEqual([])
    expect(written(plan).COMPASS1_OFS_X).toBe(120.123457)
    expect(written(plan).COMPASS2_DIA_Y).toBe(0.97)
  })

  test('the vehicle has to have every param', () => {
    const plan = planCalibration(result([compass(1)]), vehicle({ COMPASS_ODI_Z: undefined }), NO_CHOICES)
    expect(plan.blockers).toEqual([expect.stringContaining('COMPASS_ODI_Z')])
    expect(plan.blockerCodes).toEqual(['missing-param'])
  })

  test('a code for every blocker', () => {
    const plan = planCalibration(
      result([compass(1, { motorRemoved: false })]),
      vehicle({ COMPASS_DEV_ID: 1, COMPASS_DEV_ID2: 2, COMPASS_ORIENT: 6 }, { armed: true }),
      NO_CHOICES,
    )
    expect(plan.blockerCodes).toEqual([
      'armed', 'dev-id-changed', 'dev-id-changed', 'orientation-changed', 'motor-compensation',
    ])
    expect(plan.blockerCodes.length).toBe(plan.blockers.length)
  })

  describe('compass priorities and use flags', () => {
    const PRIORITIES = {
      COMPASS_PRIO1_ID: 97539, COMPASS_PRIO2_ID: 131874, COMPASS_PRIO3_ID: 0, COMPASS_USE: 1, COMPASS_USE2: 1,
      COMPASS_USE3: 1,
    }

    function rowValues(plan: CalibrationPlan, pattern: RegExp): Record<string, number> {
      return Object.fromEntries(plan.rows.filter(({ name }) => pattern.test(name))
        .map(({ name, value }) => [name, value]))
    }

    test('priorities in the slot order are kept', () => {
      const plan = planCalibration(result([compass(1), compass(2)]), vehicle(PRIORITIES), NO_CHOICES)
      expect(plan.blockers).toEqual([])
      expect(rowValues(plan, /PRIO/)).toEqual({
        COMPASS_PRIO1_ID: 97539, COMPASS_PRIO2_ID: 131874, COMPASS_PRIO3_ID: 0,
      })
      expect(rowValues(plan, /USE/)).toEqual({ COMPASS_USE: 1, COMPASS_USE2: 1 })
      expect(Object.keys(written(plan)).filter((name) => /PRIO|USE/.test(name))).toEqual([])
      expect(plan.warnings).toEqual([])
    })

    test('a pending reorder is set back to the slot order, and backed up', () => {
      const current = vehicle({ ...PRIORITIES, COMPASS_PRIO1_ID: 131874, COMPASS_PRIO2_ID: 97539 })
      const plan = planCalibration(result([compass(1)]), current, NO_CHOICES)
      expect(written(plan)).toMatchObject({ COMPASS_PRIO1_ID: 97539, COMPASS_PRIO2_ID: 131874 })
      expect(written(plan).COMPASS_PRIO3_ID).toBeUndefined()
      expect(plan.warnings).toEqual([
        // eslint-disable-next-line max-len
        'COMPASS_PRIO1_ID, COMPASS_PRIO2_ID change: the compass priorities are set to the slot order, so that the compasses can\'t be reordered at the next boot',
      ])
      const backup = makeBackup(plan, current, 1, null, 'log', 0)
      expect(backup.params).toMatchObject({ COMPASS_PRIO1_ID: 131874, COMPASS_PRIO2_ID: 97539 })
      expect(parseBackup(JSON.parse(JSON.stringify(backup)))).toEqual(backup)
      expect(restoreWrites(backup, current)).toContainEqual({ name: 'COMPASS_PRIO1_ID', value: 131874 })
      expect(needsReboot(restoreWrites(backup))).toBe(false)
    })

    test('a compass with a large error is not used for yaw', () => {
      const bad = compass(2, { after: 80 })
      const plan = planCalibration(result([compass(1, { after: 10 }), bad]), vehicle(PRIORITIES), NO_CHOICES)
      expect(written(plan)).toMatchObject({ COMPASS_USE2: 0 })
      expect(written(plan).COMPASS_USE).toBeUndefined()
      expect(plan.warnings).toEqual([
        // eslint-disable-next-line max-len
        'Compass 2: its error after the calibration, 80.0 mGauss, is over 50.0 mGauss. COMPASS_USE2 is set to 0 so that it is not used for yaw.',
      ])
      // relative to the best applied fit
      expect(written(planCalibration(result([compass(1, { after: 30 }), bad]), vehicle(PRIORITIES), NO_CHOICES))
        .COMPASS_USE2).toBe(0)
      expect(written(planCalibration(result([compass(1, { after: 40 }), bad]), vehicle(PRIORITIES), NO_CHOICES))
        .COMPASS_USE2).toBeUndefined()
      // and backed up
      const backup = makeBackup(plan, vehicle(PRIORITIES), 1, null, 'log', 0)
      expect(backup.params.COMPASS_USE2).toBe(1)
      expect(parseBackup(JSON.parse(JSON.stringify(backup)))).toEqual(backup)
    })

    test('a compass that is not applied is judged by the logged calibration', () => {
      const skip = { excluded: [2], orientation: {} }
      const fine = planCalibration(result([compass(1), compass(2, { before: 30 })]), vehicle(PRIORITIES), skip)
      expect(rowValues(fine, /USE/)).toEqual({ COMPASS_USE: 1, COMPASS_USE2: 1 })
      const bad = planCalibration(result([compass(1), compass(2, { before: 200 })]), vehicle(PRIORITIES), skip)
      expect(written(bad).COMPASS_USE2).toBe(0)
      expect(bad.warnings).toEqual([expect.stringContaining('Compass 2 is not calibrated and its error, 200.0 mGauss')])
      // unknown error, kept as it is
      const unknown = planCalibration(result([compass(1), compass(2, { before: null })]), vehicle(PRIORITIES), skip)
      expect(rowValues(unknown, /USE/)).toEqual({ COMPASS_USE: 1 })
    })

    test('a compass is never turned on, the best one never off', () => {
      const disabled = vehicle({ ...PRIORITIES, COMPASS_USE2: 0 })
      const off = planCalibration(result([compass(1), compass(2)]), disabled, NO_CHOICES)
      expect(rowValues(off, /USE/)).toEqual({ COMPASS_USE: 1, COMPASS_USE2: 0 })
      expect(written(off).COMPASS_USE2).toBeUndefined()
      const worse = planCalibration(
        result([compass(1, { after: 120 }), compass(2, { after: 200 })]),
        vehicle(PRIORITIES),
        NO_CHOICES,
      )
      expect(rowValues(worse, /USE/)).toEqual({ COMPASS_USE: 1, COMPASS_USE2: 1 })
      const alone = planCalibration(result([compass(1, { after: 500 })]), vehicle(PRIORITIES), NO_CHOICES)
      expect(rowValues(alone, /USE/)).toEqual({ COMPASS_USE: 1 })
    })

    test('nothing without an applied compass', () => {
      const plan = planCalibration(result([compass(1), compass(2, { before: 500 })]), vehicle(PRIORITIES), {
        excluded: [1, 2], orientation: {},
      })
      expect(rowValues(plan, /PRIO|USE/)).toEqual({})
      expect(plan.writes).toEqual([])
    })

    test('per vehicle slot when the compasses are in another order', () => {
      const swapped = {
        COMPASS_DEV_ID: 131874, COMPASS_DEV_ID2: 97539, COMPASS_EXTERNAL: 0, COMPASS_EXTERN2: 1,
        COMPASS_PRIO1_ID: 131874, COMPASS_PRIO2_ID: 97539,
      }
      const plan = planCalibration(
        result([compass(1), compass(2, { after: 200 })]),
        vehicle({ ...PRIORITIES, ...swapped }),
        NO_CHOICES,
      )
      expect(plan.blockers).toEqual([])
      expect(rowValues(plan, /PRIO/)).toEqual({
        COMPASS_PRIO1_ID: 131874, COMPASS_PRIO2_ID: 97539, COMPASS_PRIO3_ID: 0,
      })
      expect(written(plan)).toMatchObject({ COMPASS_USE: 0 })
      expect(written(plan).COMPASS_USE2).toBeUndefined()
    })

    test('in the new param format', () => {
      const newParams = {
        ...calParams('COMPASS1_', '', LOGGED_CAL),
        COMPASS1_DEV_ID: 97539,
        COMPASS2_DEV_ID: 0,
        COMPASS3_DEV_ID: 0,
        COMPASS1_ORIENT: 0,
        COMPASS1_EXTERNAL: 1,
        COMPASS1_USE: 1,
        COMPASS_PRIO1_ID: 0,
        COMPASS_MOTCT: 0,
        AHRS_ORIENTATION: 0,
      }
      const state: VehicleState = { armed: false, rebootPending: false, params: newParams }
      const plan = planCalibration(result([compass(1)], { ...newParams, COMPASS_PRIO1_ID: 97539 }), state, NO_CHOICES)
      expect(plan.blockers).toEqual([])
      expect(written(plan)).toMatchObject({ COMPASS_PRIO1_ID: 97539 })
      expect(rowValues(plan, /USE/)).toEqual({ COMPASS1_USE: 1 })
      expect(parseBackup(JSON.parse(JSON.stringify(makeBackup(plan, state, 1, null, 'log', 0))))).not.toBe(null)
    })
  })

  test('compasses whose calibration on the vehicle differs from the log are listed', () => {
    const changed = vehicle({ COMPASS_OFS2_X: 99 })
    expect(planCalibration(result([compass(1), compass(2)]), changed, NO_CHOICES).replacedCalibrations).toEqual([2])
    expect(planCalibration(result([compass(1), compass(2)]), changed, { excluded: [2], orientation: {} })
      .replacedCalibrations).toEqual([])
    expect(planCalibration(result([compass(1), compass(2)]), vehicle(), NO_CHOICES).replacedCalibrations).toEqual([])
  })
})

describe('compassMismatches', () => {
  test('none when the dive matches the vehicle, whatever the vehicle state', () => {
    const fit = result([compass(1, { orientationCheck: orientationCheck(6) }), compass(2)])
    expect(compassMismatches(fit, vehicle({}, { armed: true, rebootPending: true }), {})).toEqual({})
  })

  test('a COMPASS_DEV_ID slot that differs blocks every compass', () => {
    const fit = result([compass(1), compass(2)])
    expect(compassMismatches(fit, vehicle({ COMPASS_DEV_ID3: 42 }), {})).toEqual({
      1: 'dev-id-changed', 2: 'dev-id-changed',
    })
  })

  test('a changed compass orientation blocks only that compass', () => {
    const fit = result([compass(1), compass(2)])
    expect(compassMismatches(fit, vehicle({ COMPASS_EXTERN2: 1 }), {})).toEqual({ 2: 'orientation-changed' })
    expect(compassMismatches(fit, vehicle({ AHRS_ORIENTATION: 4 }), {})).toEqual({
      1: 'orientation-changed', 2: 'orientation-changed',
    })
  })

  test('failed fits are not listed', () => {
    const failed = compass(2, { fit: { ok: false, message: 'Not enough samples' } })
    expect(compassMismatches(result([compass(1), failed]), vehicle({ COMPASS_DEV_ID: 1 }), {}))
      .toEqual({ 1: 'dev-id-changed' })
  })

  test('with the fit of the orientation in use', () => {
    const onlyReoriented = misoriented(1, 6, { fit: { ok: false, message: 'Not enough samples' } })
    const changed = vehicle({ COMPASS_DEV_ID: 1 })
    expect(compassMismatches(result([onlyReoriented]), changed, {})).toEqual({ 1: 'dev-id-changed' })
    expect(compassMismatches(result([onlyReoriented]), changed, { 1: 'change' })).toEqual({ 1: 'dev-id-changed' })
    expect(compassMismatches(result([onlyReoriented]), changed, { 1: 'keep' })).toEqual({})
  })
})

class FakeVehicle implements ParamIO {
  params: Record<string, number>

  writes: string[] = []

  constructor(params: Record<string, number>, private readonly dropFirst: number, private readonly ignore = '') {
    this.params = { ...params }
  }

  write(name: string, value: number): void {
    this.writes.push(name)
    if (name === this.ignore || this.writes.filter((other) => other === name).length <= this.dropFirst) {
      return
    }
    this.params[name] = Math.fround(value)
  }

  read(name: string): number | undefined {
    return this.params[name]
  }
}

describe('writeParams', () => {
  const writes = [{ name: 'COMPASS_OFS_X', value: 120.123457 }, { name: 'COMPASS_MOTCT', value: 2 }]

  test('resends until the vehicle reports the float32 value', async () => {
    const fake = new FakeVehicle({ COMPASS_OFS_X: 20, COMPASS_MOTCT: 0 }, 1)
    const progress: number[] = []
    await writeParams(writes, fake, { interval: 20, poll: 5, onProgress: (done) => progress.push(done) })
    expect(fake.writes).toEqual(['COMPASS_OFS_X', 'COMPASS_MOTCT', 'COMPASS_OFS_X', 'COMPASS_MOTCT'])
    expect(progress[0]).toBe(0)
    expect(progress[progress.length - 1]).toBe(2)
  })

  test('skips values the vehicle already has', async () => {
    const fake = new FakeVehicle({ COMPASS_OFS_X: 120.123457, COMPASS_MOTCT: 0 }, 0)
    await writeParams(writes, fake, { interval: 20, poll: 5 })
    expect(fake.writes).toEqual(['COMPASS_MOTCT'])
  })

  test('fails with the params the vehicle never confirmed', async () => {
    const fake = new FakeVehicle({ COMPASS_OFS_X: 20, COMPASS_MOTCT: 0 }, 0, 'COMPASS_MOTCT')
    await expect(writeParams(writes, fake, { retries: 2, interval: 10, poll: 5 })).rejects.toThrow('COMPASS_MOTCT')
  })

  test('returns the values the vehicle reported', async () => {
    const fake = new FakeVehicle({ COMPASS_OFS_X: 20, COMPASS_MOTCT: 2 }, 0)
    const confirmed = await writeParams(writes, fake, { interval: 20, poll: 5 })
    expect(confirmed).toEqual({ COMPASS_OFS_X: Math.fround(120.123457), COMPASS_MOTCT: 2 })
  })

  test('stops before the first write when aborted', async () => {
    const fake = new FakeVehicle({ COMPASS_OFS_X: 20, COMPASS_MOTCT: 0 }, 0)
    await expect(writeParams(writes, fake, { abort: () => 'armed' })).rejects.toThrow('armed')
    expect(fake.writes).toEqual([])
  })

  test('stops writing when aborted during a poll', async () => {
    const fake = new FakeVehicle({ COMPASS_OFS_X: 20, COMPASS_MOTCT: 0 }, 5)
    let polls = 0
    function abort(): string | null {
      polls += 1
      // before the first send, 2 polls, before the second send, then the next poll
      return polls > 4 ? 'The vehicle was armed' : null
    }
    await expect(writeParams(writes, fake, { interval: 10, poll: 5, abort })).rejects.toThrow('The vehicle was armed')
    expect(fake.writes).toEqual(['COMPASS_OFS_X', 'COMPASS_MOTCT', 'COMPASS_OFS_X', 'COMPASS_MOTCT'])
  })
})

describe('backup', () => {
  const plan = planCalibration(result([compass(1)]), vehicle(), NO_CHOICES)
  const backup = makeBackup(plan, vehicle(), 1, 'abc', '00000042.BIN', 0)

  // The vehicle after writing the plan
  function appliedVehicle(writes = plan.writes, base = vehicle()): VehicleState {
    const params = { ...base.params }
    writes.forEach(({ name, value }) => { params[name] = Math.fround(value) })
    return { ...base, params }
  }

  test('has the current values of the written params and the written ones', () => {
    expect(backup.version).toBe(1)
    expect(backup.vehicleUid).toBe('abc')
    expect(Object.keys(backup.params).sort()).toEqual(plan.writes.map(({ name }) => name).sort())
    expect(backup.params.COMPASS_OFS_X).toBe(20)
    expect(backup.params.COMPASS_MOTCT).toBe(0)
    expect(backup.applied.COMPASS_OFS_X).toBe(120.123457)
    expect(backup.applied.COMPASS_MOTCT).toBe(2)
    expect(backup.devIds).toEqual({ COMPASS_DEV_ID: 97539, COMPASS_DEV_ID2: 131874, COMPASS_DEV_ID3: 0 })
    expect(restoreWrites(backup)).toContainEqual({ name: 'COMPASS_OFS_X', value: 20 })
  })

  test('is only restored on the same vehicle and compasses, disarmed', () => {
    expect(restoreBlocker(backup, vehicle(), 1, 'abc')).toBe(null)
    expect(restoreBlocker(backup, vehicle(), 1, null)).toBe(null)
    expect(restoreBlocker(backup, vehicle(), 1, 'def')).toContain('another autopilot')
    expect(restoreBlocker(backup, vehicle(), 2, 'abc')).toContain('vehicle 1')
    expect(restoreBlocker(backup, vehicle({ COMPASS_DEV_ID: 1 }), 1, 'abc')).toContain('compasses changed')
    expect(restoreBlocker(backup, vehicle({}, { armed: true }), 1, 'abc')).toContain('armed')
  })

  test('is not restored when the vehicle has none of the params, the skipped ones are listed', () => {
    const names = Object.keys(backup.params)
    const none = vehicle(Object.fromEntries(names.map((name) => [name, undefined])))
    expect(restoreWrites(backup, none)).toEqual([])
    expect(restoreBlocker(backup, none, 1, 'abc')).toBe('None of the backed up parameters are on the vehicle')
    expect(restoreSkipped(backup, none).sort()).toEqual([...names].sort())

    const some = vehicle({ COMPASS_MOTCT: undefined })
    expect(restoreBlocker(backup, some, 1, 'abc')).toBe(null)
    expect(restoreSkipped(backup, some)).toEqual(['COMPASS_MOTCT'])
    expect(restoreSkipped(backup, vehicle())).toEqual([])
  })

  test('settles on the values the vehicle confirmed, dropping the ones it never got', () => {
    const confirmed = { COMPASS_OFS_X: Math.fround(120.123457) }
    expect(settleBackup(backup, appliedVehicle(), confirmed).applied).toEqual({
      ...Object.fromEntries(plan.writes.map(({ name, value }) => [name, Math.fround(value)])),
      ...confirmed,
    })
    const partial = settleBackup(backup, appliedVehicle(plan.writes.slice(0, 3)))
    expect(Object.keys(partial.applied)).toEqual(plan.writes.slice(0, 3).map(({ name }) => name))
    expect(partial.params).toEqual(backup.params)
  })

  test('a retry after a partial failure keeps every original', () => {
    // the first apply wrote some params, then failed
    const written3 = plan.writes.slice(0, 3)
    const afterFailure = appliedVehicle(written3)
    const first = settleBackup(backup, afterFailure)
    // the retry only writes what still differs
    const retryPlan = planCalibration(result([compass(1)]), afterFailure, NO_CHOICES)
    expect(retryPlan.writes.length).toBe(plan.writes.length - 3)
    const retry = makeBackup(retryPlan, afterFailure, 1, 'abc', '00000043.BIN', 1000)
    const merged = mergeBackup(first, retry, afterFailure)
    expect(merged.params).toEqual(backup.params)
    expect(merged.date).toBe(0)
    expect(merged.log).toBe('00000042.BIN')
    expect(Object.keys(merged.applied).sort()).toEqual(plan.writes.map(({ name }) => name).sort())
    // Undo restores all of them
    const done = appliedVehicle(retryPlan.writes, afterFailure)
    expect(Object.fromEntries(restoreWrites(merged).map(({ name, value }) => [name, value]))).toEqual(backup.params)
    expect(restoreChanges(merged, done).some(({ changed }) => changed)).toBe(false)
  })

  test('also merges into a backup whose apply was interrupted before settling', () => {
    const afterCrash = appliedVehicle(plan.writes.slice(0, 3))
    const retryPlan = planCalibration(result([compass(1)]), afterCrash, NO_CHOICES)
    const merged = mergeBackup(backup, makeBackup(retryPlan, afterCrash, 1, 'abc', 'x', 1000), afterCrash)
    expect(merged.params).toEqual(backup.params)
  })

  test('a stale backup or one of other compasses is replaced', () => {
    const fresh = makeBackup(plan, vehicle(), 1, 'abc', 'new.BIN', 1000)
    // the vehicle was calibrated again since
    const recalibrated = appliedVehicle([...plan.writes, { name: 'COMPASS_OFS_X', value: 55 }])
    expect(mergeBackup(backup, fresh, recalibrated)).toBe(fresh)
    const otherCompasses = { ...backup, devIds: { ...backup.devIds, COMPASS_DEV_ID3: 42 } }
    expect(mergeBackup(otherCompasses, fresh, appliedVehicle())).toBe(fresh)
    expect(mergeBackup({ ...backup, vehicleUid: 'def' }, fresh, appliedVehicle())).toBe(fresh)
    expect(mergeBackup({ ...backup, systemId: 2 }, fresh, appliedVehicle())).toBe(fresh)
    expect(mergeBackup(null, fresh, vehicle())).toBe(fresh)
    // unknown uids are not a mismatch
    expect(mergeBackup({ ...backup, vehicleUid: null }, fresh, appliedVehicle()).vehicleUid).toBe('abc')
  })

  test('tells when an existing backup would be replaced, and why', () => {
    const fresh = makeBackup(plan, vehicle(), 1, 'abc', 'new.BIN', 1000)
    const recalibrated = appliedVehicle([...plan.writes, { name: 'COMPASS_OFS_X', value: 55 }])
    expect(backupWouldBeReplaced(backup, fresh, recalibrated)).toBe(true)
    expect(backupReplaceReason(backup, fresh, recalibrated)).toBe('not-in-effect')
    const otherCompasses = { ...backup, devIds: { ...backup.devIds, COMPASS_DEV_ID3: 42 } }
    expect(backupReplaceReason(otherCompasses, fresh, appliedVehicle())).toBe('other-compasses')
    expect(backupReplaceReason({ ...backup, vehicleUid: 'def' }, fresh, appliedVehicle())).toBe('other-vehicle')
    expect(backupReplaceReason({ ...backup, systemId: 2 }, fresh, appliedVehicle())).toBe('other-vehicle')
    // merged, or nothing to replace
    expect(backupWouldBeReplaced(backup, fresh, appliedVehicle())).toBe(false)
    expect(backupWouldBeReplaced({ ...backup, vehicleUid: null }, fresh, appliedVehicle())).toBe(false)
    expect(backupWouldBeReplaced(null, fresh, vehicle())).toBe(false)
    // never applied: nothing was written, it still has the originals
    expect(backupWouldBeReplaced(backup, fresh, vehicle())).toBe(false)
    // whenever it is replaced, mergeBackup returns the new one
    for (const [existing, state] of [[backup, recalibrated], [otherCompasses, appliedVehicle()]] as const) {
      expect(mergeBackup(existing, fresh, state)).toBe(fresh)
    }
  })

  test('picks up writes the vehicle reported after settling', () => {
    // the apply timed out before the vehicle reported the last write
    const late = plan.writes[plan.writes.length - 1]
    const settled = settleBackup(backup, appliedVehicle(plan.writes.slice(0, -1)))
    expect(settled.applied[late.name]).toBeUndefined()
    const now = appliedVehicle()
    const picked = settleLate(settled, backup, now)
    expect(Object.keys(picked.applied).sort()).toEqual(Object.keys(backup.applied).sort())
    expect(restoreChanges(picked, now).some(({ changed }) => changed)).toBe(false)
    // what was confirmed stays, even if it was edited since
    const edited = appliedVehicle([...plan.writes, { name: plan.writes[0].name, value: 55 }])
    expect(settleLate(settled, backup, edited).applied[plan.writes[0].name]).toBe(settled.applied[plan.writes[0].name])
    // another backup is left as is
    expect(settleLate(settled, { ...backup, date: 5 }, now)).toBe(settled)
  })

  test('params the vehicle doesn\'t have are not restored', () => {
    const without = vehicle({ COMPASS_OFS_X: undefined })
    const writes = restoreWrites(backup, without)
    expect(writes.map(({ name }) => name)).not.toContain('COMPASS_OFS_X')
    expect(writes.length).toBe(restoreWrites(backup).length - 1)
    const row = restoreChanges(backup, without).find(({ name }) => name === 'COMPASS_OFS_X')
    expect(row).toMatchObject({ current: null, changed: false })
  })

  test('Undo of a backup with a param the vehicle no longer has writes the others', async () => {
    const without = appliedVehicle()
    delete without.params.COMPASS_OFS_X
    const fake = new FakeVehicle(without.params as Record<string, number>, 0)
    await writeParams(restoreWrites(backup, without), fake, { retries: 1, interval: 10, poll: 5 })
    expect(fake.writes).not.toContain('COMPASS_OFS_X')
    expect(fake.params.COMPASS_OFS_Y).toBe(backup.params.COMPASS_OFS_Y)
  })

  test('lists what Undo changes and what changed since the apply', () => {
    const rows = restoreChanges(backup, appliedVehicle())
    expect(rows.find(({ name }) => name === 'COMPASS_OFS_X')).toEqual({
      name: 'COMPASS_OFS_X', current: Math.fround(120.123457), applied: 120.123457, restored: 20, changed: false,
    })
    const edited = appliedVehicle([...plan.writes, { name: 'COMPASS_OFS_X', value: 55 }])
    expect(restoreChanges(backup, edited).filter(({ changed }) => changed).map(({ name }) => name))
      .toEqual(['COMPASS_OFS_X'])
    // back at the original, Undo overwrites nothing
    const reverted = appliedVehicle([...plan.writes, { name: 'COMPASS_OFS_X', value: 20 }])
    expect(restoreChanges(backup, reverted).some(({ changed }) => changed)).toBe(false)
  })

  test('only valid backups of this version are read', () => {
    const stored = JSON.parse(JSON.stringify(backup))
    expect(parseBackup(stored)).toEqual(backup)
    expect(parseBackup({ ...stored, extra: 1 })).toEqual(backup)
    const newFormat = {
      ...stored, devIds: { COMPASS1_DEV_ID: 1 }, params: { COMPASS2_OFS_X: 1, COMPASS2_SCALE: 1 }, applied: {},
    }
    expect(parseBackup(newFormat)).not.toBe(null)
    const valid: Record<string, number>[] = [
      {
        COMPASS_OFS3_Z: 1, COMPASS_DIA2_X: 1, COMPASS_ODI3_Y: 0, COMPASS_MOT2_Z: 0, COMPASS_SCALE3: 1,
      },
      { COMPASS3_OFS_X: 1, COMPASS1_SCALE: 1, COMPASS2_ORIENT: 6 },
      {
        COMPASS_ORIENT: 0, COMPASS_ORIENT3: 38, COMPASS_MOTCT: 2, COMPASS_PMOT_EN: 1,
      },
      { COMPASS_MOTCT: 0, COMPASS_PMOT_EN: 0 },
      { COMPASS_EXTERNAL: 0, COMPASS_EXTERN2: 2, COMPASS_EXTERN3: 1 },
      { COMPASS1_EXTERNAL: 2, COMPASS3_EXTERNAL: 0 },
      {
        COMPASS_PRIO1_ID: 1580553, COMPASS_PRIO2_ID: 0, COMPASS_PRIO3_ID: 1122353, COMPASS_USE: 1, COMPASS_USE2: 0,
        COMPASS_USE3: 1,
      },
      { COMPASS1_USE: 0, COMPASS3_USE: 1 },
    ]
    for (const params of valid) {
      expect(parseBackup({ ...stored, params, applied: params })).not.toBe(null)
    }
    const invalidParams: Record<string, number>[] = [
      { COMPASS4_OFS_X: 1 }, { COMPASS_OFS1_X: 1 }, { COMPASS_OFS4_X: 1 }, { COMPASS_SCALE4: 1 },
      { COMPASS_ORIENT4: 0 }, { COMPASS0_OFS_X: 1 }, { COMPASS_ORIENT: 1.5 }, { COMPASS2_ORIENT: 0.5 },
      { COMPASS_MOTCT: 3 }, { COMPASS_MOTCT: -1 }, { COMPASS_MOTCT: 1.5 }, { COMPASS_PMOT_EN: 2 },
      { COMPASS_PMOT_EN: 0.5 }, { COMPASS_EXTERN2: 3 }, { COMPASS_EXTERNAL: -1 }, { COMPASS2_EXTERNAL: 1.5 },
      { COMPASS_EXTERN4: 0 }, { COMPASS_EXTERN: 0 }, { COMPASS_PRIO4_ID: 0 }, { COMPASS_PRIO1_ID: -1 },
      { COMPASS_PRIO2_ID: 1.5 }, { COMPASS_PRIO_ID: 0 }, { COMPASS1_PRIO1_ID: 0 }, { COMPASS_USE: 2 },
      { COMPASS_USE2: -1 }, { COMPASS3_USE: 0.5 }, { COMPASS_USE4: 1 }, { COMPASS_USE1: 1 },
    ]
    for (const params of invalidParams) {
      expect(parseBackup({ ...stored, params })).toBe(null)
      expect(parseBackup({ ...stored, applied: params })).toBe(null)
    }
    const invalid: unknown[] = [
      null, 'backup', [], { ...stored, version: undefined }, { ...stored, version: 2 }, { ...stored, systemId: '1' },
      { ...stored, systemId: 1.5 }, { ...stored, date: 'today' }, { ...stored, log: 3 }, { ...stored, vehicleUid: 7 },
      { ...stored, params: { ...stored.params, SERVO1_FUNCTION: 0 } },
      { ...stored, params: { ...stored.params, COMPASS_LEARN: 0 } },
      { ...stored, applied: { COMPASS_OFS_X: 'x' } },
      { ...stored, params: { COMPASS_OFS_X: Number.NaN } },
      { ...stored, params: { COMPASS_OFS_X: Number.POSITIVE_INFINITY } },
      { ...stored, params: { COMPASS_OFS_X: null } },
      { ...stored, devIds: { COMPASS_OFS_X: 1 } },
      { ...stored, params: [1, 2] },
      { ...stored, applied: undefined },
    ]
    for (const data of invalid) {
      expect(parseBackup(data)).toBe(null)
    }
  })

  test('only calibration params with finite values are restored', () => {
    const tampered = {
      ...backup, params: { COMPASS_OFS_X: 20, SERVO1_FUNCTION: 0, COMPASS_DIA_X: Number.NaN },
    } as CalibrationBackup
    expect(restoreWrites(tampered)).toEqual([{ name: 'COMPASS_OFS_X', value: 20 }])
  })

  test('params file the parameter editor can load', () => {
    expect(paramsFileContent({ COMPASS_OFS_X: 20, COMPASS_MOTCT: 0 }, ['Backup']))
      .toBe('# Backup\nCOMPASS_OFS_X,20\nCOMPASS_MOTCT,0\n')
  })
})
