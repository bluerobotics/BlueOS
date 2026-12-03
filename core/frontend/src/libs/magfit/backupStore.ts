// Where the pre-apply backup is kept: on the vehicle (Bag of Holding), so Undo works from any browser, with a copy
// in this browser for when the vehicle's storage can't be reached
import { CalibrationBackup, parseBackup, sameVehicleUid } from './apply'

export type BackupSource = 'vehicle' | 'browser'

// As store/bag: getData is null if the path is missing, undefined if the backend can't be reached
export interface BagStore {
  getData(path: string): Promise<Record<string, unknown> | null | undefined>
  setData(path: string, payload?: Record<string, unknown>): Promise<boolean>
}

// The browser copy of a backup that was also saved on the vehicle
export interface LocalBackup extends CalibrationBackup {
  onVehicle?: boolean
}

export interface LocalStore {
  // Whether it was saved
  save(key: string, backup: LocalBackup): boolean
  // Whatever is stored, it is validated
  load(key: string): unknown
  clear(key: string): void
}

export interface VehicleId {
  systemId: number
  // vehicleUid(), null if unknown
  vehicleUid: string | null
}

export interface LoadedBackup {
  backup: CalibrationBackup | null
  // null without a backup
  source: BackupSource | null
  bagAvailable: boolean
  // A browser backup of a vehicle without a uid: another vehicle with the same system id may have made it
  unconfirmedVehicle: boolean
}

// Of AUTOPILOT_VERSION: uid2 if set, otherwise uid if set (often 0 on Linux boards like Navigator), otherwise null
export function vehicleUid(message: unknown): string | null {
  const { uid, uid2 } = (message ?? {}) as { uid?: unknown, uid2?: unknown }
  if (Array.isArray(uid2) && uid2.every((byte) => Number.isInteger(byte) && byte >= 0 && byte <= 255)
    && uid2.some((byte) => byte !== 0)) {
    return uid2.map((byte: number) => byte.toString(16).padStart(2, '0')).join('')
  }
  const text = typeof uid === 'number' || typeof uid === 'bigint' || typeof uid === 'string' ? String(uid) : ''
  return /^\d+$/.test(text) && !/^0+$/.test(text) ? text : null
}

export function backupPath(systemId: number): string {
  return `magfit.calibration_backup.${systemId}`
}

// Autopilots often share a system id (most keep 1). The uid may only be known later, until then it is 'unknown'.
export function localBackupKey(systemId: number, uid: string | null): string {
  return `blueos-magfit-backup.${systemId}.${uid ?? 'unknown'}`
}

// Where this vehicle's browser copy may be when its key has none: the unknown uid key while the uid was not known,
// then the keys of older versions (by system id, by uid, by system id while the uid was unknown)
function fallbackKeys({ systemId, vehicleUid: uid }: VehicleId): string[] {
  const keys = [
    ...uid === null ? [] : [localBackupKey(systemId, null)],
    `blueos-magfit-backup.${systemId}`,
    ...uid === null ? [] : [`blueos-magfit-backup.${uid}`],
    `blueos-magfit-backup.sysid-${systemId}`,
  ]
  return [...new Set(keys)]
}

// A stored backup of another autopilot: it has a uid, and not this one (also when this one is unknown). Its key is
// never written or cleared.
function otherUid(raw: unknown, uid: string | null): boolean {
  const stored = parseBackup(raw)
  return stored !== null && stored.vehicleUid !== null && stored.vehicleUid !== uid
}

export const browserStore: LocalStore = {
  save(key, backup) {
    try {
      localStorage.setItem(key, JSON.stringify(backup))
      return true
    } catch (error) {
      console.warn('Failed to save the compass calibration backup', error)
      return false
    }
  },
  load(key) {
    try {
      return JSON.parse(localStorage.getItem(key) ?? 'null')
    } catch {
      return null
    }
  },
  clear(key) {
    try {
      localStorage.removeItem(key)
    } catch {
      // nothing to clear
    }
  },
}

function forVehicle(backup: CalibrationBackup | null, id: VehicleId): CalibrationBackup | null {
  return backup && backup.systemId === id.systemId && sameVehicleUid(backup.vehicleUid, id.vehicleUid) ? backup : null
}

async function getData(bag: BagStore, path: string): Promise<Record<string, unknown> | null | undefined> {
  try {
    return await bag.getData(path)
  } catch {
    return undefined
  }
}

async function setData(bag: BagStore, path: string, payload: Record<string, unknown>): Promise<boolean> {
  try {
    return await bag.setData(path, payload)
  } catch {
    return false
  }
}

// This vehicle's browser copies under the fallback keys, but not another autopilot's
function clearFallbacks(id: VehicleId, local: LocalStore): void {
  for (const key of fallbackKeys(id)) {
    const raw = local.load(key)
    if (forVehicle(parseBackup(raw), id) !== null && !otherUid(raw, id.vehicleUid)) {
      local.clear(key)
    }
  }
}

// The browser copy is saved first, it is all there is if the vehicle's storage fails. Null if neither was saved.
export async function saveCalibrationBackup(
  backup: CalibrationBackup,
  bag: BagStore,
  local: LocalStore,
): Promise<BackupSource | null> {
  const key = localBackupKey(backup.systemId, backup.vehicleUid)
  const writable = !otherUid(local.load(key), backup.vehicleUid)
  const savedLocally = writable && local.save(key, backup)
  if (!await setData(bag, backupPath(backup.systemId), { ...backup })) {
    return savedLocally ? 'browser' : null
  }
  // An older browser copy, without the mark, would be taken for a newer browser only backup
  if (!writable || !local.save(key, { ...backup, onVehicle: true })) {
    if (writable) {
      local.clear(key)
    }
    clearFallbacks(backup, local)
  }
  return 'vehicle'
}

// The stored browser copy. Without one under the vehicle's key, the first fallback key with one is moved there. The
// other fallback copies are removed, so they can't come back once the current one is cleared. Not the unknown uid
// key's when the vehicle's key has one: it may be newer, or the only copy of another autopilot that never got a uid.
function loadLocal(id: VehicleId, local: LocalStore): unknown {
  const key = localBackupKey(id.systemId, id.vehicleUid)
  const current = local.load(key)
  const writable = !otherUid(current, id.vehicleUid)
  let raw = forVehicle(parseBackup(current), id) === null ? null : current
  const keepUnknown = raw !== null
  for (const fallback of fallbackKeys(id)) {
    if (keepUnknown && fallback === localBackupKey(id.systemId, null)) {
      continue
    }
    const old = local.load(fallback)
    if (forVehicle(parseBackup(old), id) === null) {
      continue
    }
    const movable = !otherUid(old, id.vehicleUid)
    if (raw === null) {
      raw = old
      if (!movable || !writable || !local.save(key, old as LocalBackup)) {
        continue
      }
    } else if (!movable) {
      continue
    }
    local.clear(fallback)
  }
  return raw
}

export async function loadCalibrationBackup(id: VehicleId, bag: BagStore, local: LocalStore): Promise<LoadedBackup> {
  const data = await getData(bag, backupPath(id.systemId))
  const raw = loadLocal(id, local)
  const stored = forVehicle(parseBackup(raw), id)
  if (data === undefined) {
    return {
      backup: stored,
      source: stored ? 'browser' : null,
      bagAvailable: false,
      unconfirmedVehicle: stored !== null && (id.vehicleUid === null || stored.vehicleUid === null),
    }
  }
  const onBag = forVehicle(parseBackup(data), id)
  // Only a backup the vehicle never had, the copy of one it had was undone or replaced elsewhere. Without a uid it
  // can't be told from another vehicle's. A merge keeps the date, so a browser copy as old as the vehicle's is the
  // newer one: it was saved when the vehicle's storage failed.
  const browserOnly = stored && id.vehicleUid !== null && (raw as LocalBackup).onVehicle !== true ? stored : null
  if (browserOnly && (onBag === null || browserOnly.date >= onBag.date)) {
    return {
      backup: browserOnly, source: 'browser', bagAvailable: true, unconfirmedVehicle: browserOnly.vehicleUid === null,
    }
  }
  return {
    backup: onBag, source: onBag ? 'vehicle' : null, bagAvailable: true, unconfirmedVehicle: false,
  }
}

// Returns whether the copies that can be reached were cleared. If the vehicle's backup is still there, the browser
// copy is kept too, it is the same backup. Without Bag of Holding the browser copy is all there is to clear. Another
// autopilot's browser copies are left alone.
export async function clearCalibrationBackup(id: VehicleId, bag: BagStore, local: LocalStore): Promise<boolean> {
  const path = backupPath(id.systemId)
  // Bag of Holding can't remove a path, an empty entry is no backup
  if (!await setData(bag, path, {})) {
    const left = await getData(bag, path)
    if (left !== undefined && forVehicle(parseBackup(left), id) !== null) {
      return false
    }
  }
  const key = localBackupKey(id.systemId, id.vehicleUid)
  if (!otherUid(local.load(key), id.vehicleUid)) {
    local.clear(key)
  }
  clearFallbacks(id, local)
  return true
}
