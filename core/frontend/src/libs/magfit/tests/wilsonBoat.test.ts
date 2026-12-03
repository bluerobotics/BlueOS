// The fit result of the Wilson boat log, made with @bluerobotics/magfit; fixtures/README.md says how to remake it
import type { FitResult } from '@bluerobotics/magfit'
import {
  AXES, CALIBRATION_ROWS, calibrationParamName, compassParamName, devIdParamName, externalParamName, orientParamName,
} from '@bluerobotics/magfit'
import { describe, expect, test } from 'bun:test'

import {
  CalibrationPlan, planCalibration, PlanChoices, VehicleState,
} from '../apply'
import { currentRejectedText } from '../fitText'

// ArduRover 4.7 boat on a Navigator, never armed, rolled and pitched by hand. Slots 1 and 2 carry each other's
// calibration, slot 1 has the wrong orientation and the battery current is a constant -133 A with COMPASS_MOTCT 2.
// @bluerobotics/magfit's tests check the fit of this log, these check the plan.
// bun fetches file: URLs
const result: FitResult = await (await fetch(new URL('./fixtures/wilson-boat-2026-12-02.json', import.meta.url))).json()
const CHOICES: PlanChoices = { excluded: [], orientation: { 1: 'change' } }

// The vehicle the log was recorded on, as it was at the end of the log
function vehicle(params: Record<string, number | undefined> = result.logParams): VehicleState {
  return { armed: false, rebootPending: false, params: { ...params } }
}

// The vehicle after the firmware swapped slots 1 and 2 at boot, moving their params with them
function swappedVehicle(): VehicleState {
  const params: Record<string, number | undefined> = { ...result.logParams }
  const names = (slot: number): string[] => [
    ...CALIBRATION_ROWS.map(({ key }) => calibrationParamName(key, slot)),
    devIdParamName(slot), orientParamName(slot), externalParamName(slot), compassParamName('USE', slot),
    `COMPASS_PRIO${slot}_ID`,
  ]
  const [first, second] = [names(1), names(2)]
  first.forEach((name, i) => {
    params[name] = result.logParams[second[i]]
    params[second[i]] = result.logParams[name]
  })
  return vehicle(params)
}

function written(plan: CalibrationPlan): Record<string, number> {
  return Object.fromEntries(plan.writes.map(({ name, value }) => [name, value]))
}

function rowValues(plan: CalibrationPlan, pattern: RegExp): Record<string, number> {
  return Object.fromEntries(plan.rows.filter(({ name }) => pattern.test(name))
    .map(({ name, value }) => [name, value]))
}

describe('the boat log with a bad calibration', () => {
  describe('the plan', () => {
    const plan = planCalibration(result, vehicle(), CHOICES)
    const writes = written(plan)

    test('applies every compass', () => {
      expect(plan.blockers).toEqual([])
      expect(plan.applied).toEqual([1, 2, 3])
      expect(plan.slotMap.map(({ instance, slot }) => [instance, slot])).toEqual([[1, 1], [2, 2], [3, 3]])
    })

    test('turns motor compensation off', () => {
      expect(writes.COMPASS_MOTCT).toBe(0)
      expect(plan.motorFitted).toBe(false)
      // all of them were on in the log
      for (let slot = 1; slot <= 3; slot += 1) {
        for (const axis of AXES) {
          expect(writes[calibrationParamName(`MOT_${axis}`, slot)]).toBe(0)
        }
      }
      expect(plan.warnings).toContain(currentRejectedText(result.currentCheck))
    })

    test('changes the slot 1 orientation, which needs a reboot', () => {
      expect(writes.COMPASS_ORIENT).toBe(8)
      expect(writes.COMPASS_ORIENT2).toBeUndefined()
      expect(writes.COMPASS_ORIENT3).toBeUndefined()
      expect(Object.keys(writes).filter((name) => /EXTERN/.test(name))).toEqual([])
      expect(plan.rebootRequired).toBe(true)
      expect(writes.COMPASS_OFS_X).toBeCloseTo(-469.48, 0)
    })

    test('keeps the priorities and use flags', () => {
      expect(rowValues(plan, /PRIO/)).toEqual({
        COMPASS_PRIO1_ID: 1580553, COMPASS_PRIO2_ID: 1245450, COMPASS_PRIO3_ID: 1122353,
      })
      expect(rowValues(plan, /_USE/)).toEqual({ COMPASS_USE: 1, COMPASS_USE2: 1, COMPASS_USE3: 1 })
      expect(Object.keys(writes).filter((name) => /PRIO|_USE/.test(name))).toEqual([])
    })

    test('warns about the slot 3 scale', () => {
      expect(plan.warnings).toContainEqual(expect.stringContaining('Compass 3: the scale 1.216 is outside the usual'))
    })
  })

  test('applies to the other slots when the vehicle swapped slots 1 and 2', () => {
    const plan = planCalibration(result, swappedVehicle(), CHOICES)
    expect(plan.blockers).toEqual([])
    expect(plan.slotMap.map(({ instance, slot }) => [instance, slot])).toEqual([[1, 2], [2, 1], [3, 3]])
    const writes = written(plan)
    expect(writes.COMPASS_ORIENT2).toBe(8)
    expect(writes.COMPASS_ORIENT).toBeUndefined()
    expect(writes.COMPASS_OFS2_X).toBeCloseTo(-469.48, 0)
    expect(writes.COMPASS_OFS_X).toBeCloseTo(-209.08, 0)
    expect(Object.keys(writes).filter((name) => /PRIO|_USE/.test(name))).toEqual([])
  })

  test('refuses when a compass is missing', () => {
    const plan = planCalibration(result, vehicle({ ...result.logParams, COMPASS_DEV_ID3: 0 }), CHOICES)
    expect(plan.blockerCodes).toContain('dev-id-changed')
    expect(plan.writes.length).toBeGreaterThan(0)
  })
})
