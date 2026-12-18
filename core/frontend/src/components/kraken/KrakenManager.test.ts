import { AxiosError, AxiosRequestConfig, AxiosResponse, CanceledError } from 'axios'
import { afterEach, expect, test } from 'bun:test'

import frontend from '@/store/frontend'
import back_axios from '@/utils/api'

import kraken from './KrakenManager'

const STALL_MS = 300

// Answers like a browser request: `timeout` counts from the send until the end of the body, the bytes of the body
// arrive at the times of `arrivals` (ms after the send) and each one is reported to onDownloadProgress.
function browserAdapter(arrivals: number[], body: unknown) {
  return (config: AxiosRequestConfig): Promise<AxiosResponse> => new Promise((resolve, reject) => {
    const timers: Array<ReturnType<typeof setTimeout>> = []
    const stop = (): void => timers.forEach(clearTimeout)
    const fail = (error: Error): void => { stop(); reject(error) }
    if (config.timeout) {
      timers.push(setTimeout(
        () => fail(new AxiosError(`timeout of ${config.timeout}ms exceeded`, AxiosError.ECONNABORTED)),
        config.timeout,
      ))
    }
    config.signal?.addEventListener('abort', () => fail(new CanceledError()))
    arrivals.forEach((at, index) => timers.push(setTimeout(() => {
      (config.onDownloadProgress as (event: { loaded: number }) => void)?.({ loaded: index + 1 })
      if (index === arrivals.length - 1) {
        stop()
        resolve({
          data: body, status: 200, statusText: 'OK', headers: {}, config,
        } as AxiosResponse)
      }
    }, at)))
  })
}

const defaultAdapter = back_axios.defaults.adapter

async function withAdapter(adapter: ReturnType<typeof browserAdapter>, run: () => Promise<void>): Promise<void> {
  back_axios.defaults.adapter = adapter as never
  frontend.setBackendStatusRequest(Promise.resolve({ status: 204 } as AxiosResponse))
  await run()
}

afterEach(() => {
  back_axios.defaults.adapter = defaultAdapter
  // The /status answer is cached by back_axios, the other test files expect it not to be.
  frontend.setBackendOffline(true)
})

test('a catalog that arrives slowly but keeps arriving is not cut at the timeout', async () => {
  const body = [{ versions: {} }, { versions: {} }]
  await withAdapter(browserAdapter([100, 200, 300, 400, 500], body), async () => {
    const catalog = await kraken.fetchConsolidatedManifests(STALL_MS)
    expect(catalog).toHaveLength(2)
  })
})

test('a catalog that stops arriving is cut after the timeout with no new byte', async () => {
  await withAdapter(browserAdapter([100, 200, 5000], []), async () => {
    const started = Date.now()
    await expect(kraken.fetchConsolidatedManifests(STALL_MS)).rejects.toThrow()
    expect(Date.now() - started).toBeGreaterThanOrEqual(STALL_MS + 100)
    expect(Date.now() - started).toBeLessThan(2000)
  })
})

test('a catalog that does not start to arrive is cut at the timeout', async () => {
  await withAdapter(browserAdapter([5000], []), async () => {
    const started = Date.now()
    await expect(kraken.fetchConsolidatedManifests(STALL_MS)).rejects.toThrow()
    expect(Date.now() - started).toBeLessThan(STALL_MS + 300)
  })
})
