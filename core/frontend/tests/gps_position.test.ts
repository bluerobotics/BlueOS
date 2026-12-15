import { expect, test } from 'bun:test'

import { EkfStatusFlags } from '../src/libs/MAVLink2Rest/mavlink2rest-ts/messages/mavlink2rest-enum'
import { ekf_position_missing, fresh_ekf_status } from '../src/utils/gps_position'

const position_with_origin = { lat: -271234567, lon: 1491234567 }
const time_limit_message = 20000

function ekf_status(flags: number) {
  return { flags: { bits: flags } }
}

test('does not warn when the absolute horizontal position flag is set', () => {
  expect(ekf_position_missing(position_with_origin, ekf_status(EkfStatusFlags.EKF_POS_HORIZ_ABS))).toBe(false)
})

test('warns when the absolute horizontal position flag is cleared after the origin is set', () => {
  expect(ekf_position_missing(position_with_origin, ekf_status(0))).toBe(true)
})

test('does not add a warning before the first EKF status report', () => {
  expect(ekf_position_missing(position_with_origin, undefined)).toBe(false)
})

test('does not warn for a stale EKF status report', () => {
  const report = fresh_ekf_status(ekf_status(0), new Date(0), new Date(time_limit_message + 1), time_limit_message)
  expect(ekf_position_missing(position_with_origin, report)).toBe(false)
})

test('warns for an EKF status report at the age limit', () => {
  const report = fresh_ekf_status(ekf_status(0), new Date(0), new Date(time_limit_message), time_limit_message)
  expect(ekf_position_missing(position_with_origin, report)).toBe(true)
})

test('does not use an EKF status report without a date', () => {
  expect(fresh_ekf_status(ekf_status(0), undefined, new Date(0), time_limit_message)).toBeUndefined()
})

test('keeps warning when the zeroed position shows the origin is not set', () => {
  expect(ekf_position_missing({ lat: 0, lon: 0 }, undefined)).toBe(true)
})
