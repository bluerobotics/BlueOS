import { expect, test } from 'bun:test'

import { MAVLinkType, MavType } from '../src/libs/MAVLink2Rest/mavlink2rest-ts/messages/mavlink2rest-enum'
import GroundStationActivity from '../src/utils/ground_station'

const header = { system_id: 255, component_id: 190, sequence: 1 }
const heartbeat = { type: MAVLinkType.HEARTBEAT, mavtype: { type: MavType.MAV_TYPE_GCS } }
const control = { type: MAVLinkType.MANUAL_CONTROL, target: 42 }

test('only a ground station heartbeat indicates a station and it expires without new packets', () => {
  const activity = new GroundStationActivity()
  const vehicle = { ...heartbeat, mavtype: { type: MavType.MAV_TYPE_SUBMARINE } }
  activity.receive({ header, message: vehicle }, 42, 0)
  expect(activity.status(42, 0).heartbeat).toBeUndefined()

  activity.receive({ header, message: heartbeat }, 42, 100)
  expect(activity.status(42, 3000).heartbeat?.system_id).toBe(255)
  expect(activity.status(42, 3100).heartbeat).toBeUndefined()
})

test('manual input is specific to this vehicle and expires independently of the heartbeat', () => {
  const activity = new GroundStationActivity()
  activity.receive({ header, message: heartbeat }, 42, 0)
  activity.receive({ header, message: { ...control, target: 7 } }, 42, 100)
  expect(activity.status(42, 100).control).toBeUndefined()

  const sender = { ...header, system_id: 254, component_id: 191 }
  activity.receive({ header: sender, message: control }, 42, 200)
  expect(activity.status(42, 300).control).toMatchObject({ system_id: 254, component_id: 191 })
  expect(activity.status(7, 300).control).toBeUndefined()
  expect(activity.status(42, 1200).control).toBeUndefined()
  expect(activity.status(42, 1200).heartbeat?.system_id).toBe(255)
})

test('a manual control message alone does not identify a ground station', () => {
  const activity = new GroundStationActivity()
  activity.receive({ header, message: control }, 42, 0)
  expect(activity.status(42, 500).control?.system_id).toBe(255)
  expect(activity.status(42, 500).heartbeat).toBeUndefined()
})
