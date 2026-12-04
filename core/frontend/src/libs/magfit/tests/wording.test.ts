import { describe, expect, test } from 'bun:test'

import {
  calibratedFromText, latestNotEnoughTurningText, noPositionText, noUsableText, replacedCalibrationText, runDateHeader,
  runHeader, RunNoun, runNoun, scanProgressText, staleText, useOtherText,
} from '../wording'

const NOUNS: RunNoun[] = ['dive', 'run', 'log']

describe('runNoun', () => {
  test('subs dive, boats and rovers run, for autopilot and log summary vehicle names', () => {
    expect(runNoun('Submarine')).toBe('dive')
    expect(runNoun('Sub')).toBe('dive')
    for (const vehicle of ['Surface Boat', 'Ground Rover', 'Boat', 'Rover']) {
      expect(runNoun(vehicle)).toBe('run')
    }
  })

  test('other or unknown vehicles record logs', () => {
    for (const vehicle of ['Quadrotor', 'Copter', 'Plane', '', null, undefined]) {
      expect(runNoun(vehicle)).toBe('log')
    }
  })
})

describe('sentences', () => {
  const sentences: ((noun: RunNoun) => string)[] = [
    (noun) => scanProgressText(noun, 1, 3),
    noUsableText,
    noPositionText,
    (noun) => calibratedFromText(noun, 'Jan 2', null),
    (noun) => calibratedFromText(noun, 'Jan 2', '5 min'),
    (noun) => latestNotEnoughTurningText(noun, 'Jan 2'),
    staleText,
    useOtherText,
    (noun) => replacedCalibrationText(noun, 'Compass 1'),
  ]

  test('each says the noun, and only that one', () => {
    for (const sentence of sentences) {
      for (const noun of NOUNS) {
        const text = sentence(noun).toLowerCase()
        expect(text).toContain(noun)
        for (const other of NOUNS.filter((candidate) => candidate !== noun && candidate !== 'log')) {
          expect(text).not.toContain(other)
        }
      }
    }
  })

  test('the dive sentences are unchanged', () => {
    expect(calibratedFromText('dive', 'Jan 2', '5 min')).toBe('Calibrated from your dive on Jan 2 (5 min).')
    expect(staleText('dive')).toBe('This dive is more than 30 days old.')
    expect(scanProgressText('dive', 1, 3)).toBe('Looking at your recent dives… 1 of 3')
  })

  test('column headers', () => {
    expect(NOUNS.map(runHeader)).toEqual(['Dive', 'Run', 'Log'])
    expect(NOUNS.map(runDateHeader)).toEqual(['Dive date', 'Run date', 'Log date'])
  })
})
