import { expect, mock, test } from 'bun:test'

import autopilot from '@/store/autopilot_manager'
import { SerialEndpoint } from '@/types/autopilot'

// The wasm module of @/store/autopilot cannot start under `bun test`.
mock.module('@/store/autopilot', () => ({ default: {} }))
const { defaultSerialPlace } = await import('./AutopilotManagerUpdater')

test('defaultSerialPlace returns the port B endpoint', async () => {
  autopilot.setDefaultSerials([{ port: 'B', endpoint: '/dev/ttyS0' } as SerialEndpoint])
  expect(await defaultSerialPlace('192.168.2.1')).toBe('/dev/ttyS0')
})

test('defaultSerialPlace keeps a device path when port B is missing', async () => {
  autopilot.setDefaultSerials([{ port: 'C', endpoint: '/dev/ttyS1' } as SerialEndpoint])
  expect(await defaultSerialPlace('/dev/ttyAMA1')).toBe('/dev/ttyAMA1')
})

test('defaultSerialPlace empties an IP address when port B is missing', async () => {
  autopilot.setDefaultSerials([{ port: 'C', endpoint: '/dev/ttyS1' } as SerialEndpoint])
  expect(await defaultSerialPlace('192.168.2.1')).toBe('')
})
