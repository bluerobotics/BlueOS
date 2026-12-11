import assert from 'node:assert/strict'
import test from 'node:test'

import { EkfStatusFlags } from '../src/libs/MAVLink2Rest/mavlink2rest-ts/messages/mavlink2rest-enum'
import { ekf_position_missing } from '../src/utils/gps_position'

const position_with_origin = { lat: -271234567, lon: 1491234567 }

function ekf_status(flags: number) {
  return { flags: { bits: flags } }
}

test('does not warn when the absolute horizontal position flag is set', () => {
  assert.equal(ekf_position_missing(position_with_origin, ekf_status(EkfStatusFlags.EKF_POS_HORIZ_ABS)), false)
})

test('warns when the absolute horizontal position flag is cleared after the origin is set', () => {
  assert.equal(ekf_position_missing(position_with_origin, ekf_status(0)), true)
})

test('does not add a warning before the first EKF status report', () => {
  assert.equal(ekf_position_missing(position_with_origin, undefined), false)
})

test('keeps warning when the zeroed position shows the origin is not set', () => {
  assert.equal(ekf_position_missing({ lat: 0, lon: 0 }, undefined), true)
})
