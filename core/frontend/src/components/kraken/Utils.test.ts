import { expect, test } from 'bun:test'

import { getContainerStatus } from './Utils'

const HOUR = 3600

test.each([
  ['Up 17 hours (healthy)', ' (healthy)'],
  ['Up 3 minutes (unhealthy)', ' (unhealthy)'],
  ['Up 5 seconds (health: starting)', ' (health: starting)'],
])('keeps the health text of "%s" next to the uptime', (status, suffix) => {
  expect(getContainerStatus({ status, uptime_seconds: 4 * HOUR })).toBe(`Up 4h 0m${suffix}`)
})

test('shows only the uptime when the container has no health check', () => {
  expect(getContainerStatus({ status: 'Up 17 hours', uptime_seconds: 4 * HOUR })).toBe('Up 4h 0m')
})

test('falls back to the Docker text without an uptime', () => {
  expect(getContainerStatus({ status: 'Up 17 hours (healthy)' })).toBe('Up 17 hours (healthy)')
  expect(getContainerStatus(undefined)).toBe('N/A')
})
