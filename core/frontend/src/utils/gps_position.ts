import { EkfStatusFlags } from '@/libs/MAVLink2Rest/mavlink2rest-ts/messages/mavlink2rest-enum'

interface GlobalPosition {
  lat: number
  lon: number
}

export interface EkfStatus {
  flags: {
    bits: number
  }
}

export function ekf_position_missing(
  global_position: GlobalPosition | undefined,
  ekf_status: EkfStatus | undefined,
): boolean {
  if (global_position === undefined) {
    return false
  }

  // GCS_MAVLINK::send_global_position_int ignores AP_AHRS::get_location failures and repeats the last location.
  // It is zeroed until the EKF has an origin, while EKF_POS_HORIZ_ABS catches a position lost later.
  const { lat, lon } = global_position
  if (lat === 0 && lon === 0) {
    return true
  }
  if (ekf_status === undefined) {
    return false
  }

  return (ekf_status.flags.bits & EkfStatusFlags.EKF_POS_HORIZ_ABS) === 0
}

export function fresh_ekf_status(
  ekf_status: EkfStatus | undefined,
  ekf_status_date: Date | undefined,
  now: Date,
  max_age_ms: number,
): EkfStatus | undefined {
  if (ekf_status_date === undefined || now.getTime() - ekf_status_date.getTime() > max_age_ms) {
    return undefined
  }
  return ekf_status
}
