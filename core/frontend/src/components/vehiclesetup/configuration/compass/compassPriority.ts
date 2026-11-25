import autopilot_data from '@/store/autopilot'
import { Dictionary } from '@/types/common'
import { deviceId } from '@/utils/deviceid_decoder'

// ArduPilot has this many compass priority slots (COMPASS_PRIO1_ID..COMPASS_PRIO3_ID)
const PRIORITY_SLOTS = 3

// COMPASS_USEn, calibration masks (MAV_CMD_DO_START/ACCEPT/CANCEL_MAG_CAL,
// MAV_CMD_FIXED_MAG_CAL_YAW), and MAG_CAL_PROGRESS/MAG_CAL_REPORT compass_id
// are indexed by priority slot (COMPASS_PRIOn_ID), not by DEV_ID slot:
// see _use_for_yaw in libraries/AP_Compass/AP_Compass.h / AP_Compass.cpp,
// and _start_calibration_mask, _accept_calibration_mask, send_mag_cal_report
// and mag_cal_fixed_yaw in libraries/AP_Compass/AP_Compass_Calibration.cpp.
// Firmwares older than 4.1 and single-compass builds have no COMPASS_PRIOn_ID,
// so COMPASS_USEn and calibration follow the DEV_ID slot.
export function compassPrioritySlot(compass: deviceId): number | undefined {
  const prio_params = Array.from(
    { length: PRIORITY_SLOTS },
    (_, i) => autopilot_data.parameter(`COMPASS_PRIO${i + 1}_ID`),
  )
  if (prio_params.some((param) => param !== undefined)) {
    const index = prio_params.findIndex((param) => param?.value === compass.paramValue)
    return index === -1 ? undefined : index
  }
  return compass.deviceIdNumber >= 1 && compass.deviceIdNumber <= PRIORITY_SLOTS
    ? compass.deviceIdNumber - 1
    : undefined
}

export function compassFromPrioritySlot(compasses: deviceId[], slot: number): deviceId | undefined {
  return compasses.find((compass) => compassPrioritySlot(compass) === slot)
}

// A compass promoted into PRIO1..3 is selected by default, like on mount, and one that left them is unselected.
// Returns undefined when the selection does not change.
export function reconcileSelection(
  selected: string[],
  new_slots: Dictionary<number | undefined>,
  old_slots: Dictionary<number | undefined>,
): string[] | undefined {
  const valid_devices = selected.filter((param) => new_slots[param] !== undefined)
  const entered_devices = Object.keys(new_slots).filter((param) => new_slots[param] !== undefined
    && old_slots[param] === undefined && !valid_devices.includes(param))
  if (valid_devices.length === selected.length && entered_devices.length === 0) {
    return undefined
  }
  return [...valid_devices, ...entered_devices]
}

export function calibrationBitmask(selected: string[], slots: Dictionary<number | undefined>): number {
  return selected.reduce((acc, param) => {
    const slot = slots[param]
    return slot === undefined ? acc : acc | 1 << slot
  }, 0)
}

// ArduPilot applies COMPASS_PRIOn_ID changes at boot: it closes gaps in them, reorders
// COMPASS_DEV_ID* to follow them, and then zeroes the COMPASS_DEV_IDn of undetected compasses while keeping their
// COMPASS_PRIOn_ID (Compass::init in libraries/AP_Compass/AP_Compass.cpp). So after boot a slot with a compass in
// COMPASS_DEV_IDn normally has the same COMPASS_PRIOn_ID, and a slot with COMPASS_DEV_IDn at 0 tells nothing.
// Until the reboot both calibrations address compasses by the boot-time slot order: _start_calibration refuses a slot
// whose priority changed, but mag_cal_fixed_yaw does not check and calibrates whichever compass the slot held at boot
// (libraries/AP_Compass/AP_Compass_Calibration.cpp).
// A compass first detected at boot gets its priority (_update_priority_list) and COMPASS_DEV_IDn slot
// (register_compass) separately, which can also show up here until the next reboot; such a false positive costs one
// reboot, which the calibration dialogs then offer.
// With a calibration bitmask only its slots are checked, as the other slots are not calibrated.
export function compassPriorityChangePending(bitmask?: number): boolean {
  return Array.from({ length: PRIORITY_SLOTS }, (_, i) => i).some((i) => {
    if (bitmask !== undefined && !(bitmask & 1 << i)) {
      return false
    }
    const priority = autopilot_data.parameter(`COMPASS_PRIO${i + 1}_ID`)
    const dev_id = autopilot_data.parameter(i === 0 ? 'COMPASS_DEV_ID' : `COMPASS_DEV_ID${i + 1}`)?.value ?? 0
    return priority !== undefined && dev_id !== 0 && priority.value !== dev_id
  })
}
