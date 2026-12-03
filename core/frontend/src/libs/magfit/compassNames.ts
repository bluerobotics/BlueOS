// Names of the log's compasses as the compass setup page shows the vehicle's: priority and internal/external
import {
  devIdParamName, externalParamName, isNewParamFormat, MAX_COMPASSES,
} from '@bluerobotics/magfit'
import { t } from 'ttag'

export interface VehicleCompass {
  // COMPASS_DEV_ID value
  devId: number
  // n of COMPASS_DEV_IDn, the param set of its COMPASS_EXTERNn
  slot: number
}

export interface CompassName {
  instance: number
  title: string
  // Sensor name decoded from the logged COMPASS_DEV_ID, null if unknown
  chip: string | null
  // The logged COMPASS_DEV_ID is one of the vehicle's compasses
  onVehicle: boolean
}

// As ArdupilotMavlinkCompassSetup sorts them: by COMPASS_PRIOn_ID, compasses in no priority slot last
export function priorityOrder<T extends VehicleCompass>(
  compasses: T[],
  params: Record<string, number | undefined>,
): T[] {
  const priorities = Array.from({ length: MAX_COMPASSES }, (_, i) => params[`COMPASS_PRIO${i + 1}_ID`])
  function rank(compass: T): number {
    const index = priorities.indexOf(compass.devId)
    return index === -1 ? priorities.length : index
  }
  return [...compasses].sort((a, b) => rank(a) - rank(b))
}

// Repeated titles (the same chip twice in the log) are numbered
function uniqueTitles(names: CompassName[]): CompassName[] {
  const counts = new Map<string, number>()
  for (const { title } of names) {
    counts.set(title, (counts.get(title) ?? 0) + 1)
  }
  const seen = new Map<string, number>()
  return names.map((name) => {
    if ((counts.get(name.title) ?? 0) < 2) {
      return name
    }
    const number = (seen.get(name.title) ?? 0) + 1
    seen.set(name.title, number)
    return { ...name, title: `${name.title} ${number}` }
  })
}

export function compassTitle(names: CompassName[], instance: number): string {
  return names.find((name) => name.instance === instance)?.title ?? t`Compass ${instance}`
}

// Compasses not on the vehicle have the chip in their title
export function compassChip(names: CompassName[], instance: number): string | null {
  const name = names.find((other) => other.instance === instance)
  return name?.onVehicle ? name.chip : null
}

// Compasses whose logged COMPASS_DEV_ID is on the vehicle are named after their priority there, in priority
// order, the others are not on this vehicle, after them
export function logCompassNames(
  instances: number[],
  logParams: Record<string, number>,
  vehicleCompasses: VehicleCompass[],
  vehicleParams: Record<string, number | undefined>,
  chipName: (devId: number) => string | null,
): CompassName[] {
  const logNewFormat = isNewParamFormat(logParams)
  const newFormat = isNewParamFormat(vehicleParams)
  const ordered = priorityOrder(vehicleCompasses, vehicleParams)
  return uniqueTitles(instances.map((instance) => {
    const devId = logParams[devIdParamName(instance, logNewFormat)]
    const chip = devId ? chipName(devId) : null
    const index = devId ? ordered.findIndex((compass) => compass.devId === devId) : -1
    if (index === -1) {
      const title = chip ? t`Not on this vehicle (${chip})` : t`Not on this vehicle`
      return {
        name: {
          instance, title, chip, onVehicle: false,
        },
        rank: ordered.length + instance,
      }
    }
    const priority = index + 1
    const external = (vehicleParams[externalParamName(ordered[index].slot, newFormat)] ?? 0) > 0
    const title = external ? t`Compass ${priority} (external)` : t`Compass ${priority} (internal)`
    return {
      name: {
        instance, title, chip, onVehicle: true,
      },
      rank: index,
    }
  }).sort((a, b) => a.rank - b.rank).map(({ name }) => name))
}
