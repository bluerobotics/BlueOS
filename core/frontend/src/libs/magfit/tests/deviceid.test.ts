import { describe, expect, test } from 'bun:test'

import decode, { BUS_TYPE } from '@/utils/deviceid_decoder'

function makeDevId(busType: number, bus: number, address: number, devtype: number): number {
  return busType | bus << 3 | address << 8 | devtype << 16
}

function compassName(devId: number): string | undefined {
  return decode('COMPASS_DEV_ID', devId).deviceName
}

describe('compass device ID decoding', () => {
  test('bus fields', () => {
    expect(decode('COMPASS_DEV_ID3', 1122353)).toMatchObject({
      busType: BUS_TYPE.I2C, bus: 6, address: '20', devtype: 0x11, deviceIdNumber: 3, paramValue: 1122353,
    })
  })

  test('the Wilson boat compasses', () => {
    expect(compassName(1580553)).toBe('IIS2MDC')
    expect(compassName(1245450)).toBe('MMC5983')
    expect(compassName(1122353)).toBe('RM3100')
  })

  test('compass types', () => {
    expect(compassName(makeDevId(1, 1, 0x1E, 0x19))).toBe('LIS2MDL')
    expect(compassName(makeDevId(1, 1, 0x30, 0x1A))).toBe('AF9838')
    expect(compassName(makeDevId(1, 1, 0x0C, 0x1B))).toBe('AK09940A')
    expect(compassName(makeDevId(1, 1, 0x40, 0x30))).toBe('UNKNOWN')
  })

  test('compasses whose device type is not a sensor type are named by bus', () => {
    // SITL's default COMPASS_DEV_ID, a DroneCAN compass on node 125
    expect(compassName(97539)).toBe('DroneCAN')
    expect(compassName(makeDevId(3, 1, 10, 2))).toBe('DroneCAN')
    expect(compassName(makeDevId(5, 0, 1, 0))).toBe('MSP')
    expect(compassName(makeDevId(6, 2, 0, 0))).toBe('ExternalAHRS')
  })
})
