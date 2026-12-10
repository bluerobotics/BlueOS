import {
  beforeEach, describe, expect, mock, test,
} from 'bun:test'

import decode from '@/utils/deviceid_decoder'

const store = {
  values: {} as Record<string, number>,
  parameter(name: string): { name: string, value: number } | undefined {
    const value = this.values[name]
    return value === undefined ? undefined : { name, value }
  },
}
mock.module('@/store/autopilot', () => ({ default: store }))
const {
  calibrationBitmask, compassFromPrioritySlot, compassPriorityChangePending, compassPrioritySlot, reconcileSelection,
} = await import('./compassPriority')

const DEV_IDS = {
  COMPASS_DEV_ID: 97539,
  COMPASS_DEV_ID2: 131874,
  COMPASS_DEV_ID3: 263178,
  COMPASS_DEV_ID4: 97283,
}
const compasses = Object.entries(DEV_IDS).map(([name, value]) => decode(name, value))
const [first, second, third, fourth] = compasses

beforeEach(() => {
  store.values = { ...DEV_IDS }
})

describe('compassPrioritySlot', () => {
  test('follows COMPASS_PRIOn_ID', () => {
    store.values.COMPASS_PRIO1_ID = DEV_IDS.COMPASS_DEV_ID3
    store.values.COMPASS_PRIO2_ID = DEV_IDS.COMPASS_DEV_ID
    store.values.COMPASS_PRIO3_ID = DEV_IDS.COMPASS_DEV_ID2
    expect(compasses.map(compassPrioritySlot)).toEqual([1, 2, 0, undefined])
    expect(compassFromPrioritySlot(compasses, 0)).toBe(third)
    expect(compassFromPrioritySlot(compasses, 1)).toBe(first)
    expect(compassFromPrioritySlot(compasses, 2)).toBe(second)
  })

  test('has no slot for a compass outside PRIO1..3', () => {
    store.values.COMPASS_PRIO1_ID = DEV_IDS.COMPASS_DEV_ID
    store.values.COMPASS_PRIO2_ID = 0
    store.values.COMPASS_PRIO3_ID = DEV_IDS.COMPASS_DEV_ID3
    expect(compassPrioritySlot(first)).toBe(0)
    expect(compassPrioritySlot(second)).toBeUndefined()
    expect(compassPrioritySlot(third)).toBe(2)
    expect(compassFromPrioritySlot(compasses, 1)).toBeUndefined()
  })

  test('falls back to the DEV_ID slot without COMPASS_PRIOn_ID', () => {
    expect(compasses.map(compassPrioritySlot)).toEqual([0, 1, 2, undefined])
    expect(compassFromPrioritySlot(compasses, 1)).toBe(second)
  })

  test('has no slot for DEV_ID4 and above in the fallback', () => {
    expect(fourth.deviceIdNumber).toBe(4)
    expect(compassPrioritySlot(fourth)).toBeUndefined()
    expect(compassFromPrioritySlot(compasses, 3)).toBeUndefined()
  })
})

describe('compassPriorityChangePending', () => {
  test('is pending when a priority differs from its DEV_ID', () => {
    store.values.COMPASS_PRIO1_ID = DEV_IDS.COMPASS_DEV_ID2
    store.values.COMPASS_PRIO2_ID = DEV_IDS.COMPASS_DEV_ID
    store.values.COMPASS_PRIO3_ID = DEV_IDS.COMPASS_DEV_ID3
    expect(compassPriorityChangePending()).toBe(true)
  })

  test('is pending when a priority was emptied while its DEV_ID holds a compass', () => {
    store.values.COMPASS_PRIO1_ID = DEV_IDS.COMPASS_DEV_ID
    store.values.COMPASS_PRIO2_ID = 0
    store.values.COMPASS_PRIO3_ID = DEV_IDS.COMPASS_DEV_ID3
    expect(compassPriorityChangePending()).toBe(true)
  })

  test('is not pending when a priority compass was not detected', () => {
    store.values.COMPASS_DEV_ID2 = 0
    store.values.COMPASS_PRIO1_ID = DEV_IDS.COMPASS_DEV_ID
    store.values.COMPASS_PRIO2_ID = DEV_IDS.COMPASS_DEV_ID2
    store.values.COMPASS_PRIO3_ID = DEV_IDS.COMPASS_DEV_ID3
    expect(compassPriorityChangePending()).toBe(false)
  })

  test('is not pending when the priorities match the DEV_IDs', () => {
    store.values.COMPASS_PRIO1_ID = DEV_IDS.COMPASS_DEV_ID
    store.values.COMPASS_PRIO2_ID = DEV_IDS.COMPASS_DEV_ID2
    store.values.COMPASS_PRIO3_ID = DEV_IDS.COMPASS_DEV_ID3
    expect(compassPriorityChangePending()).toBe(false)
  })

  test('is not pending without COMPASS_PRIOn_ID', () => {
    expect(compassPriorityChangePending()).toBe(false)
  })

  test('is not pending when the emptied priority is not in the bitmask', () => {
    store.values.COMPASS_PRIO1_ID = DEV_IDS.COMPASS_DEV_ID
    store.values.COMPASS_PRIO2_ID = 0
    store.values.COMPASS_PRIO3_ID = DEV_IDS.COMPASS_DEV_ID3
    expect(compassPriorityChangePending(0b101)).toBe(false)
    expect(compassPriorityChangePending(0)).toBe(false)
  })

  test('is pending when the bitmask covers a changed priority', () => {
    store.values.COMPASS_PRIO1_ID = DEV_IDS.COMPASS_DEV_ID2
    store.values.COMPASS_PRIO2_ID = DEV_IDS.COMPASS_DEV_ID
    store.values.COMPASS_PRIO3_ID = DEV_IDS.COMPASS_DEV_ID3
    expect(compassPriorityChangePending(0b011)).toBe(true)
    expect(compassPriorityChangePending(0b010)).toBe(true)
  })

  test('is not pending when the bitmask covers only unchanged priorities', () => {
    store.values.COMPASS_PRIO1_ID = DEV_IDS.COMPASS_DEV_ID2
    store.values.COMPASS_PRIO2_ID = DEV_IDS.COMPASS_DEV_ID
    store.values.COMPASS_PRIO3_ID = DEV_IDS.COMPASS_DEV_ID3
    expect(compassPriorityChangePending(0b100)).toBe(false)
  })

  test('checks every priority without a bitmask', () => {
    store.values.COMPASS_PRIO1_ID = DEV_IDS.COMPASS_DEV_ID
    store.values.COMPASS_PRIO2_ID = DEV_IDS.COMPASS_DEV_ID2
    store.values.COMPASS_PRIO3_ID = DEV_IDS.COMPASS_DEV_ID
    expect(compassPriorityChangePending()).toBe(true)
    expect(compassPriorityChangePending(0b011)).toBe(false)
  })
})

describe('reconcileSelection', () => {
  const slots = {
    COMPASS_DEV_ID: 0, COMPASS_DEV_ID2: 1, COMPASS_DEV_ID3: 2, COMPASS_DEV_ID4: undefined,
  }

  test('selects a compass promoted into PRIO1..3', () => {
    const promoted = {
      ...slots, COMPASS_DEV_ID3: undefined, COMPASS_DEV_ID4: 2,
    }
    expect(reconcileSelection(['COMPASS_DEV_ID', 'COMPASS_DEV_ID2', 'COMPASS_DEV_ID3'], promoted, slots))
      .toEqual(['COMPASS_DEV_ID', 'COMPASS_DEV_ID2', 'COMPASS_DEV_ID4'])
  })

  test('unselects a compass demoted out of PRIO1..3', () => {
    const demoted = { ...slots, COMPASS_DEV_ID2: undefined }
    expect(reconcileSelection(['COMPASS_DEV_ID', 'COMPASS_DEV_ID2', 'COMPASS_DEV_ID3'], demoted, slots))
      .toEqual(['COMPASS_DEV_ID', 'COMPASS_DEV_ID3'])
  })

  test('keeps a manually unselected compass that stays in PRIO1..3 unselected', () => {
    const reordered = {
      ...slots, COMPASS_DEV_ID: 1, COMPASS_DEV_ID2: 0, COMPASS_DEV_ID3: undefined, COMPASS_DEV_ID4: 2,
    }
    expect(reconcileSelection(['COMPASS_DEV_ID', 'COMPASS_DEV_ID3'], reordered, slots))
      .toEqual(['COMPASS_DEV_ID', 'COMPASS_DEV_ID4'])
  })

  test('returns undefined when the selection does not change', () => {
    const reordered = { ...slots, COMPASS_DEV_ID: 1, COMPASS_DEV_ID2: 0 }
    expect(reconcileSelection(['COMPASS_DEV_ID', 'COMPASS_DEV_ID3'], reordered, slots)).toBeUndefined()
    expect(reconcileSelection([], slots, slots)).toBeUndefined()
  })
})

describe('calibrationBitmask', () => {
  test('sets the priority slot bits of the selected compasses', () => {
    const slots = {
      COMPASS_DEV_ID: 2, COMPASS_DEV_ID2: 0, COMPASS_DEV_ID3: 1, COMPASS_DEV_ID4: undefined,
    }
    expect(calibrationBitmask(['COMPASS_DEV_ID', 'COMPASS_DEV_ID2', 'COMPASS_DEV_ID3'], slots)).toBe(0b111)
    expect(calibrationBitmask(['COMPASS_DEV_ID', 'COMPASS_DEV_ID4'], slots)).toBe(0b100)
    expect(calibrationBitmask(['COMPASS_DEV_ID4'], slots)).toBe(0)
    expect(calibrationBitmask([], slots)).toBe(0)
  })
})
