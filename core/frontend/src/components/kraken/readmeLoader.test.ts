import axios, { AxiosRequestConfig } from 'axios'
import {
  afterAll, expect, mock, setSystemTime, test,
} from 'bun:test'

import frontend from '@/store/frontend'
import back_axios from '@/utils/api'

import ReadmeLoader from './readmeLoader'

// The zenoh-ts wasm module cannot start under `bun test`.
mock.module('@eclipse-zenoh/zenoh-ts', () => ({ QueryTarget: {} }))
mock.module('@/libs/zenoh', () => ({ default: {} }))
const { default: kraken } = await import('./KrakenManager')

interface Deferred {
  resolve: (readme: string) => void
  reject: () => void
  promise: Promise<string>
}

function deferred(): Deferred {
  const result = {} as Deferred
  result.promise = new Promise<string>((resolve, reject) => {
    result.resolve = resolve
    result.reject = reject
  })
  return result
}

interface State {
  readmes: Record<string, string>
  loading: boolean
  error: boolean
}

function setup(): { state: State, loader: ReadmeLoader } {
  const state: State = { readmes: {}, loading: false, error: false }
  const loader = new ReadmeLoader({
    has: (key) => key in state.readmes,
    store: (key, readme) => { state.readmes[key] = readme },
    setLoading: (loading) => { state.loading = loading },
    setError: (error) => { state.error = error },
  })
  return { state, loader }
}

test('late failure of an earlier request for another version does not show an error', async () => {
  const { state, loader } = setup()
  const firstA = deferred()

  const loadingA = loader.load('a:1', () => firstA.promise)
  await loader.load('b:1', () => Promise.resolve('readme b'))
  firstA.reject()
  await loadingA

  expect(state.error).toBe(false)
  expect(state.loading).toBe(false)
  expect(state.readmes['b:1']).toBe('readme b')
})

test('a failure of the latest request shows an error', async () => {
  const { state, loader } = setup()
  await loader.load('a:1', () => Promise.reject(new Error('timeout')))

  expect(state.error).toBe(true)
  expect(state.loading).toBe(false)
  expect(state.readmes['a:1']).toBeUndefined()
})

test('a cached readme is not fetched again', async () => {
  const { state, loader } = setup()
  const fetcher = mock(() => Promise.resolve('readme a'))
  await loader.load('a:1', fetcher)
  await loader.load('a:1', fetcher)

  expect(fetcher).toHaveBeenCalledTimes(1)
  expect(state.readmes['a:1']).toBe('readme a')
})

test('the same version is fetched again after a failure', async () => {
  const { state, loader } = setup()
  await loader.load('a:1', () => Promise.reject(new Error('backend offline')))
  expect(state.error).toBe(true)

  await loader.load('a:1', () => Promise.resolve('readme a'))
  expect(state.error).toBe(false)
  expect(state.readmes['a:1']).toBe('readme a')
})

test('a version that is already being fetched is not fetched again', async () => {
  const { state, loader } = setup()
  const pendingA = deferred()
  const fetcher = mock(() => pendingA.promise)
  const pendingB = deferred()

  const loadings = [loader.load('a:1', fetcher), loader.load('a:1', fetcher)]
  const loadingB = loader.load('b:1', () => pendingB.promise)
  loadings.push(loader.load('a:1', fetcher))
  pendingB.resolve('readme b')
  await loadingB
  expect(state.loading).toBe(true)
  pendingA.resolve('readme a')
  await Promise.all(loadings)

  expect(fetcher).toHaveBeenCalledTimes(1)
  expect(state.loading).toBe(false)
  expect(state.readmes['a:1']).toBe('readme a')
})

test('two loads of one version share one failed fetch and show the error', async () => {
  const { state, loader } = setup()
  const pendingA = deferred()
  const fetcher = mock(() => pendingA.promise)

  const loadings = [loader.load('a:1', fetcher), loader.load('a:1', fetcher)]
  pendingA.reject()
  await Promise.all(loadings)
  expect(fetcher).toHaveBeenCalledTimes(1)
  expect(state.error).toBe(true)
  expect(state.loading).toBe(false)
})

afterAll(() => { setSystemTime() })

test('a readme request is not sent while the /status check fails with no answer, and is sent once it passes', async () => {
  const requests: string[] = []
  let settleStatus: ((online: boolean) => void) | undefined
  function adapter(config: AxiosRequestConfig): Promise<never> {
    requests.push(config.url ?? '')
    if (config.url === '/status') {
      return new Promise((resolve, reject) => {
        settleStatus = (online) => (online
          ? resolve({ status: 204, headers: {}, config } as never)
          : reject(new Error('timeout of 10000ms exceeded')))
      })
    }
    return Promise.resolve({
      data: 'readme', status: 200, statusText: 'OK', headers: {}, config,
    } as never)
  }
  const defaultAdapter = axios.defaults.adapter
  const backDefaultAdapter = back_axios.defaults.adapter
  // back_axios copied the adapter when it was created, so it needs its own override.
  axios.defaults.adapter = adapter
  back_axios.defaults.adapter = adapter
  try {
    const { state, loader } = setup()
    // An earlier test can leave a recent online result, which would skip the check.
    setSystemTime(new Date(Date.now() + 3600000))
    frontend.setBackendOffline(true)
    const loading = loader.load('a:1', () => kraken.fetchExtensionReadme('a', '1'))
    await new Promise((resolve) => { setTimeout(resolve, 10) })
    settleStatus?.(false)
    await loading

    expect(requests).toEqual(['/status'])
    expect(state.error).toBe(true)

    setSystemTime(new Date(Date.now() + 3600000))
    const second = loader.load('b:1', () => kraken.fetchExtensionReadme('a b', '1'))
    await new Promise((resolve) => { setTimeout(resolve, 10) })
    settleStatus?.(true)
    await second
    expect(requests.at(-1)).toBe('/kraken/v2.0/manifest/consolidated/a%20b/1/readme')
    expect(state.readmes['b:1']).toBe('readme')
  } finally {
    axios.defaults.adapter = defaultAdapter
    back_axios.defaults.adapter = backDefaultAdapter
    frontend.setBackendOffline(false)
  }
})
