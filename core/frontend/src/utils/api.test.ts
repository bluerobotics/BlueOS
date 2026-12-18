import axios, { AxiosRequestConfig } from 'axios'
import {
  afterAll, afterEach, expect, setSystemTime, test,
} from 'bun:test'

import frontend from '@/store/frontend'

import back_axios, { backend_offline_error, isBackendOffline } from './api'

const defaultAdapter = axios.defaults.adapter
const backDefaultAdapter = back_axios.defaults.adapter

afterAll(() => { setSystemTime() })

afterEach(() => {
  axios.defaults.adapter = defaultAdapter
  back_axios.defaults.adapter = backDefaultAdapter
  frontend.setBackendOffline(false)
  frontend.setBackendStatusRequest(null)
})

interface Backend {
  sent: string[]
  statusConfigs: AxiosRequestConfig[]
  failStatus: () => Promise<void>
  passStatus: () => Promise<void>
  answer: (url: string, status: number) => Promise<void>
}

const tick = (): Promise<void> => new Promise((resolve) => { setTimeout(resolve, 5) })

// Every call except /status waits until `answer` settles it. The /status check waits for failStatus or passStatus.
function useBackend(): Backend {
  // The online result of an earlier test would skip the check, so move the clock past it.
  setSystemTime(new Date(Date.now() + 3600000))
  const sent: string[] = []
  const statusConfigs: AxiosRequestConfig[] = []
  const pending: Record<string, (status: number) => void> = {}
  let settleStatus: (online: boolean) => void = () => {}
  function adapter(config: AxiosRequestConfig): Promise<never> {
    sent.push(config.url ?? '')
    if (config.url === frontend.backend_status_url) {
      statusConfigs.push(config)
      return new Promise((resolve, reject) => {
        settleStatus = (online) => (online
          ? resolve({ status: 204, headers: {}, config } as never)
          : reject(new Error('timeout of 10000ms exceeded')))
      })
    }
    return new Promise((resolve, reject) => {
      pending[config.url ?? ''] = (status) => {
        const response = { data: 'ok', status, headers: {}, config }
        if (status === 0) { reject(new Error('timeout of 10000ms exceeded')) } else if (status < 400) { resolve(response as never) } else { reject(Object.assign(new Error('failed'), { response })) }
      }
    })
  }
  // back_axios copied the adapter when it was created, so it needs its own override.
  axios.defaults.adapter = adapter
  back_axios.defaults.adapter = adapter
  return {
    sent,
    statusConfigs,
    failStatus: async () => { settleStatus(false); await tick() },
    passStatus: async () => { settleStatus(true); await tick() },
    answer: async (url, status) => { pending[url](status); await tick() },
  }
}

test('the /status check is sent with a 10 s timeout', async () => {
  const backend = useBackend()
  back_axios.get('/a').catch(() => {})
  await tick()
  expect(backend.sent).toEqual([frontend.backend_status_url, '/a'])
  expect(backend.statusConfigs[0].timeout).toBe(10000)
})

test('a failed check keeps the flag false when a request got an answer during the check', async () => {
  const backend = useBackend()
  const first = back_axios.get('/a')
  await tick()
  // The clock is frozen, so move it to make the answer later than the start of the check.
  setSystemTime(new Date(Date.now() + 10))
  await backend.answer('/a', 200)
  await first
  await backend.failStatus()
  expect(frontend.backend_offline).toBe(false)
  back_axios.get('/b').catch(() => {})
  await tick()
  expect(backend.sent).toContain('/b')
})

test('a failed check with no answer sets the flag, and the next request is not sent', async () => {
  const backend = useBackend()
  back_axios.get('/a').catch(() => {})
  await tick()
  await backend.failStatus()
  expect(frontend.backend_offline).toBe(true)

  const next = back_axios.get('/b')
  const failure = next.catch((error) => error)
  await tick()
  await backend.failStatus()
  const error = await failure
  expect(error).toBe(backend_offline_error)
  expect(isBackendOffline(error)).toBe(true)
  expect(backend.sent).not.toContain('/b')
})

test('requests sent while offline share one check', async () => {
  const backend = useBackend()
  frontend.setBackendOffline(true)
  const failures = [back_axios.get('/a'), back_axios.get('/b')].map((request) => request.catch((error) => error))
  await tick()
  await backend.failStatus()
  expect(await Promise.all(failures)).toEqual([backend_offline_error, backend_offline_error])
  expect(backend.statusConfigs).toHaveLength(1)
})

test('an error with no answer does not clear the offline flag', async () => {
  const backend = useBackend()
  const first = back_axios.get('/a').catch((error) => error)
  await tick()
  await backend.failStatus()
  expect(frontend.backend_offline).toBe(true)
  await backend.answer('/a', 0)
  await first
  expect(frontend.backend_offline).toBe(true)
})

test('a request that waits for the check is sent when the check passes', async () => {
  const backend = useBackend()
  frontend.setBackendOffline(true)
  const next = back_axios.get('/b')
  await tick()
  expect(backend.sent).toEqual([frontend.backend_status_url])
  await backend.passStatus()
  expect(frontend.backend_offline).toBe(false)
  expect(backend.sent).toEqual([frontend.backend_status_url, '/b'])
  await backend.answer('/b', 200)
  expect((await next).data).toBe('ok')
})

test('a 404 answer clears the offline flag', async () => {
  const backend = useBackend()
  const first = back_axios.get('/a').catch((error) => error)
  await tick()
  await backend.failStatus()
  expect(frontend.backend_offline).toBe(true)
  await backend.answer('/a', 404)
  await first
  expect(frontend.backend_offline).toBe(false)
})

test('only a network error or the offline error counts as offline', () => {
  expect(isBackendOffline(backend_offline_error)).toBe(true)
  expect(isBackendOffline(new Error('Network Error'))).toBe(true)
  expect(isBackendOffline({ code: 'ECONNABORTED', message: 'timeout of 10000ms exceeded' })).toBe(false)
})

test('a recent answer does not let a request through while the flag is set', async () => {
  const backend = useBackend()
  const first = back_axios.get('/a')
  await tick()
  await backend.answer('/a', 200)
  await first
  frontend.setBackendOffline(true)
  back_axios.get('/b').catch(() => {})
  await tick()
  expect(backend.sent).not.toContain('/b')
})
