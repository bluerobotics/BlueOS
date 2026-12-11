import axios, { AxiosRequestConfig } from 'axios'
import {
  afterEach, beforeEach, expect, jest, test,
// eslint-disable-next-line import/no-unresolved
} from 'bun:test'

import frontend from '@/store/frontend'
import type { InstalledExtensionData } from '@/types/kraken'
import back_axios from '@/utils/api'

import { finalizeExtension, updateExtensionToVersion } from './KrakenManager'

function noop(): void {
  // intentionally empty
}

interface Captured {
  signal: AbortSignal
  timeout?: number
  onDownloadProgress: (event: object) => void
  resolve: (data?: string) => void
  reject: (error: Error) => void
}
let captured: Captured | undefined

function adapter(config: AxiosRequestConfig): Promise<unknown> {
  const response = {
    data: '', status: 200, statusText: 'OK', headers: {}, config,
  }
  if (config.url === '/status') {
    return Promise.resolve({ ...response, status: 204 })
  }
  return new Promise((resolve, reject) => {
    captured = config as unknown as Captured
    config.signal?.addEventListener('abort', () => reject(new Error('canceled')))
    captured.resolve = (data = '') => resolve({ ...response, data })
    captured.reject = reject
  })
}
const defaultAdapter = axios.defaults.adapter
const backDefaultAdapter = back_axios.defaults.adapter

beforeEach(() => {
  // back_axios copied the adapter when it was created, so it needs its own override.
  axios.defaults.adapter = adapter as never
  back_axios.defaults.adapter = adapter as never
})

afterEach(() => {
  axios.defaults.adapter = defaultAdapter
  back_axios.defaults.adapter = backDefaultAdapter
  // back_axios skips the /status check for 3 s after an online result, which would leak into other test files.
  frontend.setBackendOffline(true)
  jest.useRealTimers()
  captured = undefined
})

async function started(call: () => Promise<void>): Promise<{ result: Promise<unknown>, config: Captured }> {
  const result = call().then(() => 'ok', (error) => error)
  // the request is issued after a few promise ticks, so wait for it instead of counting them
  for (let tick = 0; tick < 100 && !captured; tick += 1) {
    await Promise.resolve()
  }
  if (!captured) {
    throw new Error('the request was never issued')
  }
  return { result, config: captured }
}

test('aborts only after 120 s without progress, with a readable message', async () => {
  jest.useFakeTimers()
  const { result, config } = await started(() => updateExtensionToVersion('a.b', '1', noop))
  for (let i = 0; i < 5; i += 1) {
    jest.advanceTimersByTime(100000)
    config.onDownloadProgress({})
  }
  expect(config.signal.aborted).toBe(false)
  jest.advanceTimersByTime(119999)
  expect(config.signal.aborted).toBe(false)
  jest.advanceTimersByTime(1)
  expect(config.signal.aborted).toBe(true)
  expect((await result as Error).message).toBe('No data from the vehicle for 120 s, aborted')
})

test('clears the timer on success', async () => {
  jest.useFakeTimers()
  const { result, config } = await started(() => updateExtensionToVersion('a.b', '1', noop))
  config.resolve()
  expect(await result).toBe('ok')
  expect(jest.getTimerCount()).toBe(0)
})

test('finalizeExtension is covered by the watchdog and has no wall-clock timeout', async () => {
  jest.useFakeTimers()
  const extension = {
    identifier: 'a.b', name: 'n', docker: 'd', tag: 't',
  } as InstalledExtensionData
  const { result, config } = await started(() => finalizeExtension(extension, 'tmp', noop))
  // axios fills in its default of 0, which means no timeout
  expect(config.timeout).toBeFalsy()
  jest.advanceTimersByTime(120000)
  expect((await result as Error).message).toContain('No data from the vehicle')
})

test('finalizeExtension fails when the stream holds an error frame', async () => {
  jest.useFakeTimers()
  const { result, config } = await started(() => finalizeExtension({} as InstalledExtensionData, 'tmp', noop))
  config.resolve('{"fragment": 0, "status": 500, "data": null, "error": "boom"}|\n\n|')
  expect((await result as Error).message).toBe('boom')
})

test('a real request error is not reported as an idle timeout', async () => {
  jest.useFakeTimers()
  const { result, config } = await started(() => updateExtensionToVersion('a.b', '1', noop))
  config.reject(new Error('Request failed with status code 500'))
  expect((await result as Error).message).toBe('Request failed with status code 500')
  expect(jest.getTimerCount()).toBe(0)
})
