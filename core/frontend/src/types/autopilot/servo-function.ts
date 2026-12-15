import { FirmwareVehicleType } from '../autopilot'

export enum MotorPwmType {
  Normal = 0,
  OneShot = 1,
  OneShot125 = 2,
  Brushed = 3,
  DShot150 = 4,
  DShot300 = 5,
  DShot600 = 6,
  DShot1200 = 7,
  PWMRange = 8,
  PWMAngle = 9,
}

const NO_TRIM_FUNCTION_PATTERNS: RegExp[] = [
  /^rcpassthru$/,
  /^lights\d*$/,
  /^cam(era)?(focus|iso|aperture|shutterspeed)$/,
  /^videoswitch$/,
  /^mount\d*(pan|tilt|roll|yaw|pitch|retract)$/,
  /^gripper$/,
  /^rcin\d+(\/.*)?$/,
  /^servon(min|max)$/,
]

export function servoFunctionUsesTrim(
  functionName?: string,
  motPwmType?: number,
  firmwareVehicleType?: FirmwareVehicleType | null,
): boolean {
  if (!functionName) {
    return true
  }

  const normalized = functionName.toLowerCase().replace(/[\s_-]+/g, '')
  if (/^motor\d+$/.test(normalized)) {
    if (firmwareVehicleType === FirmwareVehicleType.ArduSub) {
      return motPwmType === MotorPwmType.PWMAngle
    }
    return true
  }

  return !NO_TRIM_FUNCTION_PATTERNS.some((pattern) => pattern.test(normalized))
}
