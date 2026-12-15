import { expect, test } from 'bun:test'

import { FirmwareVehicleType } from '../src/types/autopilot'
import { MotorPwmType, servoFunctionUsesTrim } from '../src/types/autopilot/servo-function'

interface TrimCase {
  functionName?: string
  motPwmType?: number
  vehicleType?: FirmwareVehicleType | null
  expected: boolean
}

const CASES: TrimCase[] = [
  // ArduSub motors use Trim only when MOT_PWM_TYPE is PWMAngle
  {
    functionName: 'Motor1',
    motPwmType: MotorPwmType.Normal,
    vehicleType: FirmwareVehicleType.ArduSub,
    expected: false,
  },
  {
    functionName: 'Motor1',
    motPwmType: MotorPwmType.PWMRange,
    vehicleType: FirmwareVehicleType.ArduSub,
    expected: false,
  },
  {
    functionName: 'Motor1',
    motPwmType: MotorPwmType.PWMAngle,
    vehicleType: FirmwareVehicleType.ArduSub,
    expected: true,
  },
  {
    functionName: 'Motor12',
    motPwmType: MotorPwmType.PWMAngle,
    vehicleType: FirmwareVehicleType.ArduSub,
    expected: true,
  },

  // ArduRover motors are angle-style and keep Trim across PWM types
  {
    functionName: 'Motor1',
    motPwmType: MotorPwmType.Normal,
    vehicleType: FirmwareVehicleType.ArduRover,
    expected: true,
  },
  {
    functionName: 'Motor4',
    motPwmType: MotorPwmType.PWMRange,
    vehicleType: FirmwareVehicleType.ArduRover,
    expected: true,
  },
  {
    functionName: 'Motor1',
    motPwmType: MotorPwmType.Normal,
    vehicleType: null,
    expected: true,
  },

  // Functions that ignore SERVOn_TRIM
  { functionName: 'RCPassThru', expected: false },
  { functionName: 'Lights1', expected: false },
  { functionName: 'Lights2', expected: false },
  { functionName: 'CameraFocus', expected: false },
  { functionName: 'CAM_FOCUS', expected: false },
  { functionName: 'CameraISO', expected: false },
  { functionName: 'CameraAperture', expected: false },
  { functionName: 'CameraShutterSpeed', expected: false },
  { functionName: 'VideoSwitch', expected: false },
  { functionName: 'Mount1Yaw', expected: false },
  { functionName: 'Mount1Pitch', expected: false },
  { functionName: 'Mount1Roll', expected: false },
  { functionName: 'Mount1Retract', expected: false },
  { functionName: 'Mount2Pitch', expected: false },
  { functionName: 'Mount2Retract', expected: false },
  { functionName: 'MountPan', expected: false },
  { functionName: 'MountTilt', expected: false },
  { functionName: 'MountRoll', expected: false },
  { functionName: 'Gripper', expected: false },
  { functionName: 'RCIN1', expected: false },
  { functionName: 'RCIN16', expected: false },
  { functionName: 'RCIN1/Pitch', expected: false },
  { functionName: 'RCIN7/CameraPan', expected: false },
  { functionName: 'SERVOn_MIN', expected: false },
  { functionName: 'SERVOn_MAX', expected: false },

  // Angle-style and Trim-using functions keep Trim
  { functionName: 'SERVOn_TRIM', expected: true },
  { functionName: 'RCIN1Scaled', expected: true },
  { functionName: 'RCIN16Scaled', expected: true },
  { functionName: 'RCIN1_MAPPED', expected: true },
  { functionName: 'Script1', expected: true },
  { functionName: 'Scripting16', expected: true },
  { functionName: 'Actuator1', expected: true },
  { functionName: 'Actuator6', expected: true },
  { functionName: 'Throttle', expected: true },
  { functionName: 'ThrottleLeft', expected: true },
  { functionName: 'ThrottleRight', expected: true },
  { functionName: 'GroundSteering', expected: true },
  { functionName: 'Aileron', expected: true },
  { functionName: undefined, expected: true },
]

test('servoFunctionUsesTrim matches ArduPilot trim usage', () => {
  for (const {
    functionName, motPwmType, vehicleType, expected,
  } of CASES) {
    expect(servoFunctionUsesTrim(functionName, motPwmType, vehicleType)).toBe(expected)
  }
})
