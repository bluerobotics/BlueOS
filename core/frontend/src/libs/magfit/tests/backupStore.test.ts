import { describe, expect, test } from 'bun:test'

import type { CalibrationBackup } from '../apply'
import {
  backupPath, BagStore, browserStore, clearCalibrationBackup, loadCalibrationBackup, LocalBackup, localBackupKey,
  LocalStore, saveCalibrationBackup, VehicleId, vehicleUid,
} from '../backupStore'

const UID = '0123abcd'

function backup(systemId = 1, offset = 20, uid: string | null = UID, date = 0): CalibrationBackup {
  return {
    version: 1,
    date,
    systemId,
    vehicleUid: uid,
    log: '00000042.BIN',
    devIds: { COMPASS_DEV_ID: 97539 },
    params: { COMPASS_OFS_X: offset },
    applied: { COMPASS_OFS_X: 120 },
  }
}

function id(systemId = 1, uid: string | null = UID): VehicleId {
  return { systemId, vehicleUid: uid }
}

class FakeBag implements BagStore {
  data: Record<string, unknown> = {}

  sets: string[] = []

  // 'offline' as store/bag when the backend can't be reached, 'failing' for an unexpected failure, 'read-only' when
  // it answers but setting fails
  constructor(private readonly failure: 'offline' | 'failing' | 'read-only' | null = null) {}

  async getData(path: string): Promise<Record<string, unknown> | null | undefined> {
    if (this.failure === 'failing') {
      throw new Error('network')
    }
    if (this.failure === 'offline') {
      return undefined
    }
    return path in this.data ? this.data[path] as Record<string, unknown> : null
  }

  async setData(path: string, payload: Record<string, unknown> = {}): Promise<boolean> {
    this.sets.push(path)
    if (this.failure === 'failing') {
      throw new Error('network')
    }
    if (this.failure === 'offline' || this.failure === 'read-only') {
      return false
    }
    this.data[path] = JSON.parse(JSON.stringify(payload))
    return true
  }
}

interface FakeLocal extends LocalStore {
  stored: Record<string, LocalBackup>
  cleared: string[]
}

// full: saving fails, as with the storage quota exceeded
function fakeLocal(full = false): FakeLocal {
  const local: FakeLocal = {
    stored: {},
    cleared: [],
    save: (key, value) => {
      if (!full) {
        local.stored[key] = JSON.parse(JSON.stringify(value))
      }
      return !full
    },
    load: (key) => local.stored[key] ?? null,
    clear: (key) => {
      delete local.stored[key]
      local.cleared.push(key)
    },
  }
  return local
}

describe('vehicleUid', () => {
  test('uid2 when set, otherwise uid, otherwise unknown', () => {
    const uid2 = [0, 1, 0xab, ...new Array(15).fill(0)]
    expect(vehicleUid({ uid: 42, uid2 })).toBe('0001ab000000000000000000000000000000')
    expect(vehicleUid({ uid: 42, uid2: new Array(18).fill(0) })).toBe('42')
    expect(vehicleUid({ uid: 42 })).toBe('42')
    expect(vehicleUid({ uid: BigInt('18446744073709551615') })).toBe('18446744073709551615')
    expect(vehicleUid({ uid: 0, uid2: new Array(18).fill(0) })).toBe(null)
    expect(vehicleUid({ uid: 0 })).toBe(null)
  })

  test('unknown without a valid message', () => {
    expect(vehicleUid(undefined)).toBe(null)
    expect(vehicleUid({})).toBe(null)
    expect(vehicleUid({ uid: -1 })).toBe(null)
    expect(vehicleUid({ uid: 'x', uid2: [300] })).toBe(null)
  })
})

describe('backupStore', () => {
  test('the vehicle system id is in the path, and with the uid in the browser key', () => {
    expect(backupPath(1)).toBe('magfit.calibration_backup.1')
    expect(backupPath(42)).toBe('magfit.calibration_backup.42')
    expect(localBackupKey(1, UID)).toBe('blueos-magfit-backup.1.0123abcd')
    expect(localBackupKey(3, 'other')).toBe('blueos-magfit-backup.3.other')
    expect(localBackupKey(1, null)).toBe('blueos-magfit-backup.1.unknown')
  })

  test('saved on the vehicle, with a copy in the browser', async () => {
    const bag = new FakeBag()
    const local = fakeLocal()
    expect(await saveCalibrationBackup(backup(7), bag, local)).toBe('vehicle')
    expect(bag.data['magfit.calibration_backup.7']).toEqual({ ...backup(7) })
    expect(local.stored[localBackupKey(7, UID)]).toEqual({ ...backup(7), onVehicle: true })
  })

  test.each(['offline', 'failing'] as const)('saved in the browser when Bag of Holding is %s', async (failure) => {
    const bag = new FakeBag(failure)
    const local = fakeLocal()
    expect(await saveCalibrationBackup(backup(), bag, local)).toBe('browser')
    expect(local.stored[localBackupKey(1, UID)]).toEqual(backup())
  })

  const failures = ['offline', 'failing', 'read-only'] as const
  test.each(failures)('saved nowhere when Bag of Holding is %s and the browser storage full', async (failure) => {
    expect(await saveCalibrationBackup(backup(), new FakeBag(failure), fakeLocal(true))).toBe(null)
  })

  test('saved on the vehicle when the browser storage is full', async () => {
    const bag = new FakeBag()
    expect(await saveCalibrationBackup(backup(), bag, fakeLocal(true))).toBe('vehicle')
    expect(bag.data[backupPath(1)]).toEqual({ ...backup() })
  })

  test('loads the vehicle backup before an older browser one', async () => {
    const bag = new FakeBag()
    const local = fakeLocal()
    bag.data[backupPath(1)] = { ...backup(1, 99, UID, 10) }
    local.save(localBackupKey(1, UID), backup(1, 20, UID, 5))
    expect(await loadCalibrationBackup(id(), bag, local)).toEqual({
      backup: backup(1, 99, UID, 10), source: 'vehicle', bagAvailable: true, unconfirmedVehicle: false,
    })
  })

  test('a newer browser only backup wins, as does one merged when the vehicle could not be reached', async () => {
    const bag = new FakeBag()
    const local = fakeLocal()
    bag.data[backupPath(1)] = { ...backup(1, 99, UID, 10) }
    local.save(localBackupKey(1, UID), backup(1, 20, UID, 20))
    expect((await loadCalibrationBackup(id(), bag, local)).backup).toEqual(backup(1, 20, UID, 20))
    local.save(localBackupKey(1, UID), backup(1, 20, UID, 10))
    expect((await loadCalibrationBackup(id(), bag, local)).source).toBe('browser')
    // a copy of what the vehicle had is not newer
    local.save(localBackupKey(1, UID), { ...backup(1, 20, UID, 20), onVehicle: true })
    expect((await loadCalibrationBackup(id(), bag, local)).source).toBe('vehicle')
  })

  test.each(['offline', 'failing'] as const)('loads the browser backup when Bag of Holding is %s', async (failure) => {
    const local = fakeLocal()
    local.save(localBackupKey(1, UID), backup(1))
    expect(await loadCalibrationBackup(id(), new FakeBag(failure), local)).toEqual({
      backup: backup(1), source: 'browser', bagAvailable: false, unconfirmedVehicle: false,
    })
    expect(await loadCalibrationBackup(id(), new FakeBag(failure), fakeLocal())).toEqual({
      backup: null, source: null, bagAvailable: false, unconfirmedVehicle: false,
    })
  })

  test('without a uid, a browser backup is only offered when Bag of Holding is unreachable', async () => {
    const local = fakeLocal()
    const unknown = id(1, null)
    local.save(localBackupKey(1, null), backup(1, 20, null))
    expect(await loadCalibrationBackup(unknown, new FakeBag('offline'), local)).toEqual({
      backup: backup(1, 20, null), source: 'browser', bagAvailable: false, unconfirmedVehicle: true,
    })
    expect(await loadCalibrationBackup(unknown, new FakeBag(), local)).toEqual({
      backup: null, source: null, bagAvailable: true, unconfirmedVehicle: false,
    })
  })

  test('another vehicle\'s backups are not offered', async () => {
    const bag = new FakeBag()
    const local = fakeLocal()
    bag.data[backupPath(1)] = { ...backup(1, 99, 'other') }
    expect((await loadCalibrationBackup(id(), bag, local)).backup).toBe(null)
    // a backup saved without the uid is from this vehicle's Bag of Holding
    bag.data[backupPath(1)] = { ...backup(1, 99, null) }
    expect((await loadCalibrationBackup(id(), bag, local)).backup).toEqual(backup(1, 99, null))
    // nor the browser copy of another uid with the same system id, under its key or this vehicle's
    local.save(localBackupKey(1, 'other'), backup(1, 20, 'other'))
    expect((await loadCalibrationBackup(id(), new FakeBag('offline'), local)).backup).toBe(null)
    local.save(localBackupKey(1, UID), backup(1, 20, 'other'))
    expect((await loadCalibrationBackup(id(), new FakeBag('offline'), local)).backup).toBe(null)
    // nor of another system id under this key
    local.save(localBackupKey(1, UID), backup(2))
    expect((await loadCalibrationBackup(id(), new FakeBag('offline'), local)).backup).toBe(null)
  })

  test('invalid or old backups are ignored', async () => {
    const bag = new FakeBag()
    const local = fakeLocal()
    const { version: _, ...unversioned } = backup()
    bag.data[backupPath(1)] = unversioned
    local.save(localBackupKey(1, UID), { ...backup(), params: { SERVO1_FUNCTION: 1 } } as unknown as LocalBackup)
    expect((await loadCalibrationBackup(id(), bag, local)).backup).toBe(null)
    expect((await loadCalibrationBackup(id(), new FakeBag('offline'), local)).backup).toBe(null)
  })

  test('without a vehicle backup, only a browser one that never was on it', async () => {
    const bag = new FakeBag()
    const local = fakeLocal()
    local.save(localBackupKey(1, UID), backup(1))
    expect(await loadCalibrationBackup(id(), bag, local)).toEqual({
      backup: backup(1), source: 'browser', bagAvailable: true, unconfirmedVehicle: false,
    })
    // The browser copy of a vehicle backup that was undone from another browser
    await saveCalibrationBackup(backup(1), bag, local)
    bag.data[backupPath(1)] = {}
    expect(await loadCalibrationBackup(id(), bag, local)).toEqual({
      backup: null, source: null, bagAvailable: true, unconfirmedVehicle: false,
    })
  })

  test('the browser copy of a vehicle backup is loaded without its mark', async () => {
    const bag = new FakeBag()
    const local = fakeLocal()
    await saveCalibrationBackup(backup(1), bag, local)
    expect(await loadCalibrationBackup(id(), new FakeBag('offline'), local)).toEqual({
      backup: backup(1), source: 'browser', bagAvailable: false, unconfirmedVehicle: false,
    })
  })

  test('clears the vehicle and the browser backups', async () => {
    const bag = new FakeBag()
    const local = fakeLocal()
    await saveCalibrationBackup(backup(3), bag, local)
    expect(await clearCalibrationBackup(id(3), bag, local)).toBe(true)
    expect(local.cleared).toEqual([localBackupKey(3, UID)])
    expect(local.stored).toEqual({})
    expect(await loadCalibrationBackup(id(3), bag, local)).toEqual({
      backup: null, source: null, bagAvailable: true, unconfirmedVehicle: false,
    })
  })

  test.each(['offline', 'failing'] as const)('clears the browser backup when Bag of Holding is %s', async (failure) => {
    const local = fakeLocal()
    local.save(localBackupKey(1, UID), backup())
    expect(await clearCalibrationBackup(id(), new FakeBag(failure), local)).toBe(true)
    expect(local.stored).toEqual({})
  })

  test('keeps the browser backup when the vehicle one could not be cleared', async () => {
    const bag = new FakeBag('read-only')
    const local = fakeLocal()
    bag.data[backupPath(1)] = { ...backup() }
    local.save(localBackupKey(1, UID), { ...backup(), onVehicle: true })
    expect(await clearCalibrationBackup(id(), bag, local)).toBe(false)
    expect(local.stored[localBackupKey(1, UID)]).toEqual({ ...backup(), onVehicle: true })
    expect(local.cleared).toEqual([])
  })

  test('cleared when the vehicle one could not be written but holds no backup of this vehicle', async () => {
    for (const left of [undefined, {}, { ...backup(1, 99, 'other') }]) {
      const bag = new FakeBag('read-only')
      const local = fakeLocal()
      if (left !== undefined) {
        bag.data[backupPath(1)] = left
      }
      local.save(localBackupKey(1, UID), backup())
      expect(await clearCalibrationBackup(id(), bag, local)).toBe(true)
      expect(local.stored).toEqual({})
    }
  })

  describe('another autopilot with the same system id', () => {
    const otherKey = localBackupKey(1, 'other')

    test('a save doesn\'t overwrite a key holding another uid\'s backup', async () => {
      const local = fakeLocal()
      // another uid's backup under this vehicle's own key
      local.stored[localBackupKey(1, UID)] = backup(1, 50, 'other')
      expect(await saveCalibrationBackup(backup(), new FakeBag('offline'), local)).toBe(null)
      expect(await saveCalibrationBackup(backup(), new FakeBag(), local)).toBe('vehicle')
      expect(local.stored).toEqual({ [localBackupKey(1, UID)]: backup(1, 50, 'other') })
      expect(local.cleared).toEqual([])
      // nor with the uid unknown
      local.stored[localBackupKey(1, null)] = backup(1, 50, 'other')
      expect(await saveCalibrationBackup(backup(1, 20, null), new FakeBag('offline'), local)).toBe(null)
      expect(local.stored[localBackupKey(1, null)]).toEqual(backup(1, 50, 'other'))
    })

    test('its backup is kept when saving and clearing this vehicle\'s', async () => {
      const local = fakeLocal()
      local.save(otherKey, backup(1, 50, 'other'))
      await saveCalibrationBackup(backup(), new FakeBag('offline'), local)
      expect(local.stored[otherKey]).toEqual(backup(1, 50, 'other'))
      expect(local.stored[localBackupKey(1, UID)]).toEqual(backup())
      expect(await clearCalibrationBackup(id(), new FakeBag(), local)).toBe(true)
      expect(local.stored).toEqual({ [otherKey]: backup(1, 50, 'other') })
    })

    test('clearing doesn\'t remove a key holding its backup', async () => {
      const local = fakeLocal()
      const sysKey = 'blueos-magfit-backup.1'
      local.save(localBackupKey(1, UID), backup(1, 50, 'other'))
      local.save(sysKey, backup(1, 40, 'other'))
      local.save(localBackupKey(1, null), backup(1, 30, 'other'))
      expect(await clearCalibrationBackup(id(), new FakeBag(), local)).toBe(true)
      // nor with the uid unknown, which any uid matches
      expect(await clearCalibrationBackup(id(1, null), new FakeBag(), local)).toBe(true)
      expect(local.cleared).toEqual([])
      expect(Object.keys(local.stored).sort()).toEqual([localBackupKey(1, UID), localBackupKey(1, null), sysKey].sort())
    })
  })

  describe('a browser copy saved while the uid was unknown', () => {
    test('is moved to the uid key once it is known', async () => {
      const local = fakeLocal()
      expect(await saveCalibrationBackup(backup(1, 20, null), new FakeBag('offline'), local)).toBe('browser')
      expect(Object.keys(local.stored)).toEqual([localBackupKey(1, null)])
      expect(await loadCalibrationBackup(id(), new FakeBag('offline'), local)).toEqual({
        backup: backup(1, 20, null), source: 'browser', bagAvailable: false, unconfirmedVehicle: true,
      })
      expect(local.stored).toEqual({ [localBackupKey(1, UID)]: backup(1, 20, null) })
    })

    test('the uid key is loaded first, the unknown uid copy is kept', async () => {
      for (const date of [50, 5]) {
        const local = fakeLocal()
        local.save(localBackupKey(1, UID), backup(1, 30, UID, 10))
        local.save(localBackupKey(1, null), backup(1, 20, null, date))
        local.save('blueos-magfit-backup.1', backup(1, 40, UID, 1))
        expect((await loadCalibrationBackup(id(), new FakeBag('offline'), local)).backup)
          .toEqual(backup(1, 30, UID, 10))
        // older version keys are still removed
        expect(local.stored).toEqual({
          [localBackupKey(1, UID)]: backup(1, 30, UID, 10),
          [localBackupKey(1, null)]: backup(1, 20, null, date),
        })
      }
    })

    test('with the uid still unknown, one of another uid is offered but not moved', async () => {
      const local = fakeLocal()
      local.save('blueos-magfit-backup.1', backup(1, 20, 'other'))
      expect((await loadCalibrationBackup(id(1, null), new FakeBag('offline'), local)).backup)
        .toEqual(backup(1, 20, 'other'))
      expect(Object.keys(local.stored)).toEqual(['blueos-magfit-backup.1'])
    })
  })

  test('saved on the vehicle only, older browser copies of the backup are removed', async () => {
    const bag = new FakeBag()
    const local = fakeLocal(true)
    // an older copy without the mark, of the same merged backup (same date)
    local.stored[localBackupKey(1, UID)] = backup(1, 20, UID, 5)
    local.stored[localBackupKey(1, null)] = backup(1, 10, null, 5)
    expect(await saveCalibrationBackup(backup(1, 99, UID, 5), bag, local)).toBe('vehicle')
    expect(local.stored).toEqual({})
    expect(await loadCalibrationBackup(id(), bag, local)).toEqual({
      backup: backup(1, 99, UID, 5), source: 'vehicle', bagAvailable: true, unconfirmedVehicle: false,
    })
  })

  describe('browser copies under the keys of older versions', () => {
    const uidKey = `blueos-magfit-backup.${UID}`
    const sysidKey = 'blueos-magfit-backup.sysid-1'
    const sysKey = 'blueos-magfit-backup.1'

    test.each([uidKey, sysidKey, sysKey])('are moved to the current key from %s', async (oldKey) => {
      const local = fakeLocal()
      const old = backup(1, 20, oldKey === sysidKey ? null : UID)
      local.save(oldKey, old)
      const loaded = await loadCalibrationBackup(id(), new FakeBag('offline'), local)
      expect(loaded.backup).toEqual(old)
      expect(local.stored).toEqual({ [localBackupKey(1, UID)]: old })
    })

    test('a browser only backup saved without the uid is found once it is known', async () => {
      const local = fakeLocal()
      local.save(sysidKey, backup(1, 20, null))
      expect(await loadCalibrationBackup(id(), new FakeBag(), local)).toEqual({
        backup: backup(1, 20, null), source: 'browser', bagAvailable: true, unconfirmedVehicle: true,
      })
    })

    test('the current key wins, the older copies are removed', async () => {
      const local = fakeLocal()
      local.save(localBackupKey(1, UID), backup(1, 30))
      local.save(sysidKey, backup(1, 20, null))
      local.save(uidKey, backup(1, 10))
      local.save(sysKey, backup(1, 15))
      expect((await loadCalibrationBackup(id(), new FakeBag('offline'), local)).backup).toEqual(backup(1, 30))
      expect(Object.keys(local.stored)).toEqual([localBackupKey(1, UID)])
    })

    test('another vehicle\'s are left alone', async () => {
      const local = fakeLocal()
      local.save(uidKey, backup(2))
      local.save(sysKey, backup(1, 20, 'other'))
      local.save(localBackupKey(1, UID), backup())
      expect((await loadCalibrationBackup(id(), new FakeBag('offline'), local)).backup).toEqual(backup())
      expect(Object.keys(local.stored).sort()).toEqual([uidKey, sysKey, localBackupKey(1, UID)].sort())
    })

    test('are kept if they can\'t be moved', async () => {
      const local = fakeLocal()
      local.stored[sysidKey] = backup(1, 20, null)
      const full: LocalStore = { ...local, save: () => false }
      expect((await loadCalibrationBackup(id(), new FakeBag('offline'), full)).backup).toEqual(backup(1, 20, null))
      expect(Object.keys(local.stored)).toEqual([sysidKey])
    })

    test('are cleared with the current one', async () => {
      const local = fakeLocal()
      local.save(localBackupKey(1, UID), backup())
      local.save(sysidKey, backup(1, 20, null))
      expect(await clearCalibrationBackup(id(), new FakeBag(), local)).toBe(true)
      expect(local.stored).toEqual({})
    })
  })

  describe('browserStore', () => {
    // With localStorage's setItem replaced while run
    function withStorage(setItem: (key: string, value: string) => void, run: () => void): void {
      const original = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
      Object.defineProperty(globalThis, 'localStorage', {
        configurable: true,
        value: { setItem, getItem: () => null, removeItem: () => undefined },
      })
      try {
        run()
      } finally {
        if (original) {
          Object.defineProperty(globalThis, 'localStorage', original)
        } else {
          delete (globalThis as { localStorage?: unknown }).localStorage
        }
      }
    }

    test('failures are reported for saving and ignored otherwise', () => {
      // bun has no localStorage, as a browser where it is disabled
      expect(browserStore.save(localBackupKey(1, UID), backup())).toBe(false)
      expect(browserStore.load(localBackupKey(1, UID))).toBe(null)
      expect(() => browserStore.clear(localBackupKey(1, UID))).not.toThrow()
    })

    test('a full storage is not saved', () => {
      withStorage(() => { throw new DOMException('Quota exceeded', 'QuotaExceededError') }, () => {
        expect(browserStore.save(localBackupKey(1, UID), backup())).toBe(false)
      })
      const saved: string[] = []
      withStorage((key) => { saved.push(key) }, () => {
        expect(browserStore.save(localBackupKey(1, UID), backup())).toBe(true)
      })
      expect(saved).toEqual([localBackupKey(1, UID)])
    })
  })
})
