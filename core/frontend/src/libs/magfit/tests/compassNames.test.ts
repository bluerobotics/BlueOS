import { describe, expect, test } from 'bun:test'

import {
  compassChip, compassTitle, logCompassNames, priorityOrder,
} from '../compassNames'

const CHIPS: Record<number, string> = { 100: 'MMC5883', 200: 'AK09916', 300: 'IST8310' }

function chipName(devId: number): string | null {
  return CHIPS[devId] ?? null
}

const VEHICLE_COMPASSES = [{ devId: 100, slot: 1 }, { devId: 200, slot: 2 }]

describe('priorityOrder', () => {
  test('by COMPASS_PRIOn_ID, compasses in no priority slot last', () => {
    const compasses = [{ devId: 100, slot: 1 }, { devId: 200, slot: 2 }, { devId: 300, slot: 3 }]
    const order = priorityOrder(compasses, { COMPASS_PRIO1_ID: 200, COMPASS_PRIO2_ID: 100, COMPASS_PRIO3_ID: 0 })
    expect(order.map(({ devId }) => devId)).toEqual([200, 100, 300])
  })
})

describe('logCompassNames', () => {
  test('matching compasses are named by priority and internal/external, in priority order', () => {
    const names = logCompassNames(
      [1, 2],
      { COMPASS_DEV_ID: 100, COMPASS_DEV_ID2: 200 },
      VEHICLE_COMPASSES,
      {
        COMPASS_PRIO1_ID: 200, COMPASS_PRIO2_ID: 100, COMPASS_EXTERNAL: 1, COMPASS_EXTERN2: 0,
      },
      chipName,
    )
    expect(names).toEqual([
      {
        instance: 2, title: 'Compass 1 (internal)', chip: 'AK09916', onVehicle: true,
      },
      {
        instance: 1, title: 'Compass 2 (external)', chip: 'MMC5883', onVehicle: true,
      },
    ])
  })

  test('compasses not on the vehicle are named so, after the matching ones', () => {
    const names = logCompassNames(
      [1, 2, 3],
      { COMPASS_DEV_ID: 300, COMPASS_DEV_ID2: 100, COMPASS_DEV_ID3: 0 },
      VEHICLE_COMPASSES,
      { COMPASS_PRIO1_ID: 100, COMPASS_PRIO2_ID: 200, COMPASS_EXTERNAL: 1 },
      chipName,
    )
    expect(names).toEqual([
      {
        instance: 2, title: 'Compass 1 (external)', chip: 'MMC5883', onVehicle: true,
      },
      {
        instance: 1, title: 'Not on this vehicle (IST8310)', chip: 'IST8310', onVehicle: false,
      },
      {
        instance: 3, title: 'Not on this vehicle', chip: null, onVehicle: false,
      },
    ])
  })

  test('titles are unique when a log instance number matches a vehicle priority', () => {
    const names = logCompassNames(
      [1, 2],
      { COMPASS_DEV_ID: 300, COMPASS_DEV_ID2: 100 },
      VEHICLE_COMPASSES,
      { COMPASS_PRIO1_ID: 100, COMPASS_PRIO2_ID: 200, COMPASS_EXTERNAL: 0 },
      chipName,
    )
    const titles = names.map(({ title }) => title)
    expect(titles).toEqual(['Compass 1 (internal)', 'Not on this vehicle (IST8310)'])
    expect(new Set(titles).size).toBe(titles.length)
  })

  test('titles are unique when the same title repeats', () => {
    const names = logCompassNames(
      [1, 2, 3],
      { COMPASS_DEV_ID: 300, COMPASS_DEV_ID2: 300, COMPASS_DEV_ID3: 400 },
      VEHICLE_COMPASSES,
      { COMPASS_PRIO1_ID: 100, COMPASS_PRIO2_ID: 200 },
      chipName,
    )
    expect(names.map(({ title }) => title)).toEqual([
      'Not on this vehicle (IST8310) 1', 'Not on this vehicle (IST8310) 2', 'Not on this vehicle',
    ])
  })

  test('a vehicle compass logged twice keeps unique titles', () => {
    const names = logCompassNames(
      [1, 2],
      { COMPASS_DEV_ID: 100, COMPASS_DEV_ID2: 100 },
      VEHICLE_COMPASSES,
      { COMPASS_PRIO1_ID: 100, COMPASS_PRIO2_ID: 200, COMPASS_EXTERNAL: 1 },
      chipName,
    )
    const titles = names.map(({ title }) => title)
    expect(new Set(titles).size).toBe(titles.length)
  })
})

describe('compassTitle and compassChip', () => {
  const names = logCompassNames(
    [1, 2],
    { COMPASS_DEV_ID: 300, COMPASS_DEV_ID2: 100 },
    VEHICLE_COMPASSES,
    { COMPASS_PRIO1_ID: 100, COMPASS_PRIO2_ID: 200, COMPASS_EXTERNAL: 0 },
    chipName,
  )

  test('the log title, the instance without one', () => {
    expect(compassTitle(names, 2)).toBe('Compass 1 (internal)')
    expect(compassTitle(names, 1)).toBe('Not on this vehicle (IST8310)')
    expect(compassTitle(names, 5)).toBe('Compass 5')
  })

  test('the chip only for compasses on the vehicle, the others have it in their title', () => {
    expect(compassChip(names, 2)).toBe('MMC5883')
    expect(compassChip(names, 1)).toBe(null)
    expect(compassChip(names, 5)).toBe(null)
  })
})
