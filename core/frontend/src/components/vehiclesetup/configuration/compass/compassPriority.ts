import autopilot_data from '@/store/autopilot'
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
// ArduPilot only applies a COMPASS_PRIOn_ID change at boot, so until the autopilot
// restarts the slot computed here (from the new parameter values) can point at a
// different compass than the one the firmware is using.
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
