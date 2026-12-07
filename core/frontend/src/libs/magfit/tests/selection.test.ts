import type { CompassFit, FitResult, LogSummary } from '@bluerobotics/magfit'
import { bestLog, SUMMARY_VERSION, VERDICT } from '@bluerobotics/magfit'
import { describe, expect, test } from 'bun:test'

import {
  ACTIVE_LOG_AGE_MS, AUTO_CANDIDATE_COUNT, AUTO_PICK_OLDER, autoCandidates, cacheKey, diveAutoPickReady, diveTime,
  isClosedLog, isStaleDive, MAX_SCAN_SIZE, MIN_LOG_SIZE, SCAN_BUDGET_MS, ScanBudget, shouldStartScan, STALE_DIVE_MS,
  toLogFile, usableDives,
} from '../selection'
import type { LogFile } from '../types'

const BIN_FOLDER = '/ardupilot_logs/firmware/logs/'
const TLOG_FOLDER = '/ardupilot_logs/logs/'
const NOW = Date.parse('2026-12-01T12:00:00Z')
const MINUTE = 60 * 1000

function log(name: string, minutesAgo: number, size = 10 * MIN_LOG_SIZE): LogFile {
  const kind = name.toLowerCase().endsWith('.tlog') ? 'tlog' : 'dataflash'
  const folder = kind === 'tlog' ? TLOG_FOLDER : BIN_FOLDER
  return {
    path: `${folder}${name}`, name, folder, kind, size, modified: NOW - minutesAgo * MINUTE,
  }
}

function candidateNames(files: LogFile[]): string[] {
  return autoCandidates(files).map(({ file }) => file.name)
}

describe('autoCandidates', () => {
  test('newest dataflash logs only, even with telemetry logs', () => {
    const files = [
      log('00000001.BIN', 50), log('00000003.BIN', 30), log('00000002.BIN', 40), log('a.tlog', 5), log('b.tlog', 1),
    ]
    expect(candidateNames(files)).toEqual(['00000003.BIN', '00000002.BIN', '00000001.BIN'])
  })

  test('at most the newest AUTO_CANDIDATE_COUNT logs', () => {
    const files = Array.from({ length: AUTO_CANDIDATE_COUNT + 5 }, (_, i) => log(`${i}.BIN`, i))
    const candidates = autoCandidates(files)
    expect(candidates.length).toBe(AUTO_CANDIDATE_COUNT)
    expect(candidates[0].file.name).toBe('0.BIN')
    expect(candidates[AUTO_CANDIDATE_COUNT - 1].file.name).toBe(`${AUTO_CANDIDATE_COUNT - 1}.BIN`)
  })

  test('falls back to telemetry logs without usable dataflash logs', () => {
    const files = [log('00000001.BIN', 10, 0), log('00000002.BIN', 5, MIN_LOG_SIZE - 1), log('a.tlog', 30),
      log('b.tlog', 20), log('c.tlog', 10), log('d.tlog', 1), log('e.tlog', 0, 0)]
    expect(candidateNames(files)).toEqual(['d.tlog', 'c.tlog', 'b.tlog', 'a.tlog'])
  })

  test('too large logs stay, marked to skip', () => {
    const files = [
      log('00000001.BIN', 10), log('00000002.BIN', 5, MAX_SCAN_SIZE + 1), log('00000003.BIN', 1, MAX_SCAN_SIZE),
    ]
    expect(autoCandidates(files).map(({ file, skip }) => [file.name, skip])).toEqual([
      ['00000003.BIN', null], ['00000002.BIN', 'too-large'], ['00000001.BIN', null],
    ])
  })

  test('no logs, no candidates', () => {
    expect(autoCandidates([])).toEqual([])
    expect(autoCandidates([log('00000001.BIN', 10, 0), log('a.tlog', 1, MIN_LOG_SIZE - 1)])).toEqual([])
  })
})

describe('shouldStartScan', () => {
  const scan: ScanBudget = {
    elapsedMs: 0, budgetMs: SCAN_BUDGET_MS, isNewestUsable: false, skip: null,
  }

  test('within the budget', () => {
    expect(shouldStartScan(scan)).toBe(true)
    expect(shouldStartScan({ ...scan, elapsedMs: SCAN_BUDGET_MS - 1 })).toBe(true)
    expect(shouldStartScan({ ...scan, elapsedMs: SCAN_BUDGET_MS })).toBe(false)
  })

  test('always the newest usable log', () => {
    expect(shouldStartScan({ ...scan, elapsedMs: 10 * SCAN_BUDGET_MS, isNewestUsable: true })).toBe(true)
  })

  test('never too large logs', () => {
    expect(shouldStartScan({ ...scan, skip: 'too-large' })).toBe(false)
    expect(shouldStartScan({ ...scan, skip: 'too-large', isNewestUsable: true })).toBe(false)
  })
})

describe('toLogFile', () => {
  const file = {
    path: '/ardupilot_logs/logs/x.TLOG',
    name: 'x.TLOG',
    size: 1234,
    extension: '.TLOG',
    modified: '2026-12-01T09:00:00.123-03:00',
    mode: 420,
    isDir: false,
    type: 'blob',
  }

  test('keeps dataflash and telemetry logs', () => {
    expect(toLogFile(file, TLOG_FOLDER)).toEqual({
      path: file.path, name: file.name, folder: TLOG_FOLDER, kind: 'tlog', size: 1234, modified: NOW + 123,
    })
    expect(toLogFile({ ...file, extension: '.bin' }, BIN_FOLDER)?.kind).toBe('dataflash')
  })

  test('drops folders and other files', () => {
    expect(toLogFile({ ...file, isDir: true }, TLOG_FOLDER)).toBe(null)
    expect(toLogFile({ ...file, extension: '.txt' }, TLOG_FOLDER)).toBe(null)
    expect(toLogFile({ ...file, modified: 'not a date' }, TLOG_FOLDER)).toBe(null)
  })
})

describe('isClosedLog', () => {
  const files = [log('00000001.BIN', 30), log('00000002.BIN', 20), log('a.tlog', 25), log('b.tlog', 1)]

  test('the newest log of each folder may still be written', () => {
    expect(isClosedLog(files[0], files, NOW)).toBe(true)
    expect(isClosedLog(files[1], files, NOW)).toBe(false)
    expect(isClosedLog(files[2], files, NOW)).toBe(true)
    expect(isClosedLog(files[3], files, NOW)).toBe(false)
  })

  test('recently modified logs may still be written', () => {
    const recent = [log('00000001.BIN', 1), log('00000002.BIN', 0)]
    expect(isClosedLog(recent[0], recent, NOW)).toBe(false)
    expect(isClosedLog(recent[0], recent, NOW + ACTIVE_LOG_AGE_MS)).toBe(true)
  })

  test('the cache key changes with the size and modification time', () => {
    const file = files[0]
    expect(cacheKey(file)).not.toBe(cacheKey({ ...file, size: file.size + 1 }))
    expect(cacheKey(file)).not.toBe(cacheKey({ ...file, modified: file.modified + 1 }))
  })

  test('the cache key has the summary version, so summaries of older versions miss', () => {
    const file = files[0]
    expect(cacheKey(file)).toBe(`${SUMMARY_VERSION}|${file.path}|${file.size}|${file.modified}`)
    expect(SUMMARY_VERSION).toBeGreaterThanOrEqual(2)
  })
})

describe('diveAutoPickReady', () => {
  function compass(instance: number, before: number, after: number, fieldMatches = true): CompassFit {
    return {
      name: `MAG[${instance - 1}]`,
      instance,
      options: { fitType: 'offsets', fitMotor: false, yawSource: 'mag' },
      fit: {
        ok: true,
        fitType: 'offsets',
        valid: true,
        violations: [],
        warnings: [],
        cal: {
          offsets: [0, 0, 0], diagonals: [1, 1, 1], offDiagonals: [0, 0, 0], scale: 1, motor: [0, 0, 0],
        },
        rmsError: 2,
        numSamples: 1500,
        coverage: 0.5,
        excitation: 0.3,
        iterations: 5,
        converged: true,
      },
      before,
      after,
      holdout: {
        before, after, error: null, message: null,
      },
      fieldCheck: { strengthRatio: fieldMatches ? 1 : 2, inclinationErrorDeg: 0 },
      iron: null,
      alternatives: [],
      logCalibration: {
        offsets: [0, 0, 0], diagonals: [1, 1, 1], offDiagonals: [0, 0, 0], scale: 1, motor: [0, 0, 0],
      },
      orientation: null,
      orientationCheck: { checked: false, message: '' },
      motorRemoved: true,
      changedParams: [],
      error: null,
      reoriented: null,
    }
  }

  function result(...compasses: CompassFit[]): FitResult {
    return {
      path: '/logs/a.BIN',
      kind: 'dataflash',
      location: { lat: 0, lon: 0, source: 'GPS' },
      earthField: [200, 0, 400],
      compasses,
      logParams: {},
      hasParams: true,
      currentSource: null,
      currentCheck: null,
      levelOnly: {
        level: false, reason: null, vehicle: null, tiltSpread: null,
      },
    }
  }

  test('twice the Ready margins for older dives', () => {
    expect(AUTO_PICK_OLDER.minHoldoutGain).toBe(2 * VERDICT.minHoldoutGain)
    expect(AUTO_PICK_OLDER.minHoldoutImprovement).toBe(2 * VERDICT.minHoldoutImprovement)
  })

  test('the newest dive with any Ready compass', () => {
    // Ready, 7% better
    const justReady = compass(1, 1000, 930)
    expect(diveAutoPickReady(result(justReady), true)).toBe(true)
    expect(diveAutoPickReady(result(justReady), false)).toBe(false)
  })

  test('an older dive needs a compass that is clearly better on the hold-out', () => {
    const clear = compass(2, 1000, 1000 * (1 - AUTO_PICK_OLDER.minHoldoutGain - 0.01))
    expect(diveAutoPickReady(result(compass(1, 1000, 930), clear), false)).toBe(true)
    // a large relative gain of a few mGauss
    const fewMilliGauss = compass(1, 20, 20 - AUTO_PICK_OLDER.minHoldoutImprovement + 1)
    expect(diveAutoPickReady(result(fewMilliGauss), true)).toBe(true)
    expect(diveAutoPickReady(result(fewMilliGauss), false)).toBe(false)
  })

  test('never without a Ready compass', () => {
    const mismatch = compass(1, 1000, 100, false)
    const worse = compass(2, 100, 200)
    expect(diveAutoPickReady(result(mismatch, worse), true)).toBe(false)
    expect(diveAutoPickReady(result(mismatch, worse), false)).toBe(false)
    expect(diveAutoPickReady(result(), true)).toBe(false)
  })
})

function summary(compasses: { name: string, numSamples: number, coverage: number, iron?: string | null,
  motor?: string | null, offsets?: string | null }[], error: string | null = null): LogSummary {
  return {
    durationMs: 1000,
    startDate: null,
    firmware: null,
    vehicle: null,
    armed: { wasArmed: false, armedMs: 0 },
    gps: {
      instances: [], bestFix: null, timeTo3dFix: null, maxSats: null, typicalSats: null, bestHdop: null, location: null,
    },
    location: { lat: 0, lon: 0, source: 'GPS' },
    magfit: {
      error,
      current: null,
      compasses: compasses.map((compass) => ({
        name: compass.name,
        numSamples: compass.numSamples,
        coverage: compass.coverage,
        excitation: 0.1,
        currentRange: 0,
        blockers: { offsets: compass.offsets ?? null, scale: compass.offsets ?? null, iron: compass.iron ?? null },
        motorBlocker: compass.motor === undefined ? 'no current' : compass.motor,
      })),
    },
  }
}

describe('usable dives', () => {
  const DAY_MINUTES = 24 * 60
  const DAY = DAY_MINUTES * MINUTE
  function full(startDate: number | null = null): LogSummary {
    return {
      ...summary([{
        name: 'MAG[0]', numSamples: 900, coverage: 0.9, motor: null,
      }]),
      startDate,
    }
  }
  const level = summary([{
    name: 'MAG[0]', numSamples: 900, coverage: 0.2, iron: 'low coverage',
  }])
  const none = summary([], 'No compass data')

  function names(dives: { file: LogFile }[]): string[] {
    return dives.map(({ file }) => file.name)
  }

  test('newest first, not the best scoring one', () => {
    const dives = [
      { file: log('00000001.BIN', 3 * DAY_MINUTES), summary: full() },
      { file: log('00000002.BIN', 2 * DAY_MINUTES), summary: level },
      { file: log('00000003.BIN', DAY_MINUTES), summary: none },
      { file: log('00000004.BIN', 0), summary: null },
    ]
    expect(names(usableDives(dives))).toEqual(['00000002.BIN', '00000001.BIN'])
    expect(bestLog(dives)?.file.name).toBe('00000001.BIN')
  })

  test('by start date when the log has one, otherwise by file time', () => {
    // copied to the vehicle today, recorded a year ago
    const old = { file: log('00000001.BIN', 0), summary: full(NOW - 365 * DAY) }
    const recent = { file: log('00000002.BIN', 2 * DAY_MINUTES), summary: full() }
    const dated = { file: log('00000003.BIN', 3 * DAY_MINUTES), summary: full(NOW - DAY) }
    expect(diveTime(old)).toBe(NOW - 365 * DAY)
    expect(diveTime(recent)).toBe(NOW - 2 * DAY)
    expect(names(usableDives([old, recent, dated]))).toEqual(['00000003.BIN', '00000002.BIN', '00000001.BIN'])
  })

  test('older than 30 days is stale', () => {
    function dive(msAgo: number): { file: LogFile, summary: LogSummary } {
      return { file: log('00000001.BIN', 0), summary: full(NOW - msAgo) }
    }
    expect(STALE_DIVE_MS).toBe(30 * DAY)
    expect(isStaleDive(dive(STALE_DIVE_MS), NOW)).toBe(false)
    expect(isStaleDive(dive(STALE_DIVE_MS + 1), NOW)).toBe(true)
    expect(isStaleDive(dive(DAY), NOW)).toBe(false)
    expect(isStaleDive({ file: log('00000001.BIN', 31 * DAY_MINUTES), summary: null }, NOW)).toBe(true)
  })
})
