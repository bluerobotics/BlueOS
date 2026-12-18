import axios, { AxiosRequestConfig } from 'axios'
import { expect, test } from 'bun:test'

import back_axios from '@/utils/api'

import kraken from './KrakenManager'

const REFRESH_URL = '/kraken/v2.0/manifest/refresh'
const CONSOLIDATED_URL = '/kraken/v2.0/manifest/consolidated'

interface Host {
  requests: string[]
  catalog: { identifier: string, versions: Record<string, never> }[]
  // Answer of the refresh route: a promise lets a test hold the request.
  refresh: () => Promise<unknown>
  consolidated: () => Promise<unknown>
}

function newHost(): Host {
  return {
    requests: [],
    catalog: [{ identifier: 'old', versions: {} }],
    refresh: () => Promise.resolve({ status: 204, data: '' }),
    consolidated: () => Promise.resolve({ status: 200 }),
  }
}

// The host answers like kraken: the catalog changes when the refresh runs.
async function withHost(host: Host, test_body: () => Promise<void>): Promise<void> {
  function respond(config: AxiosRequestConfig, answer: unknown): Promise<never> {
    return Promise.resolve({
      data: '', statusText: '', headers: {}, config, ...(answer as object),
    } as never)
  }
  function adapter(config: AxiosRequestConfig): Promise<never> {
    const request = `${config.method?.toUpperCase()} ${config.url}`
    if (config.url === '/status') {
      return respond(config, { status: 204 })
    }
    host.requests.push(request)
    if (request === `POST ${REFRESH_URL}`) {
      return host.refresh().then(
        (answer) => {
          host.catalog = [{ identifier: 'new', versions: {} }]
          return respond(config, answer)
        },
        (error) => {
          // A failed source does not stop the others from being refreshed
          host.catalog = [{ identifier: 'new', versions: {} }]
          return Promise.reject(error)
        },
      )
    }
    if (request === `GET ${CONSOLIDATED_URL}`) {
      return host.consolidated().then(
        (answer) => respond(config, { status: 200, data: host.catalog, ...(answer as object) }),
      )
    }
    return Promise.reject(new Error(`unexpected request ${request}`))
  }
  const defaultAdapter = axios.defaults.adapter
  const backDefaultAdapter = back_axios.defaults.adapter
  // back_axios copied the adapter when it was created, so it needs its own override.
  axios.defaults.adapter = adapter
  back_axios.defaults.adapter = adapter
  try {
    await test_body()
  } finally {
    axios.defaults.adapter = defaultAdapter
    back_axios.defaults.adapter = backDefaultAdapter
  }
}

function badGateway(): Error {
  return Object.assign(new Error('Request failed with status code 502'), { response: { status: 502 } })
}

test('a refresh shows the catalog that the host changed', async () => {
  const host = newHost()
  await withHost(host, async () => {
    const before = await kraken.fetchConsolidatedManifests()
    expect(before.map((extension) => extension.identifier)).toEqual(['old'])

    const { manifest, refresh_error } = await kraken.refreshConsolidatedManifests()

    expect(refresh_error).toBeUndefined()
    expect(manifest.map((extension) => extension.identifier)).toEqual(['new'])
    expect(host.requests).toEqual([`GET ${CONSOLIDATED_URL}`, `POST ${REFRESH_URL}`, `GET ${CONSOLIDATED_URL}`])
  })
})

test('the list is read again only after the refresh answered', async () => {
  const host = newHost()
  let answer: ((value: unknown) => void) | undefined
  host.refresh = () => new Promise((resolve) => { answer = resolve })
  await withHost(host, async () => {
    const refreshing = kraken.refreshConsolidatedManifests()
    await new Promise((resolve) => { setTimeout(resolve, 10) })
    expect(host.requests).toEqual([`POST ${REFRESH_URL}`])

    answer?.({ status: 204, data: '' })
    await refreshing
    expect(host.requests).toEqual([`POST ${REFRESH_URL}`, `GET ${CONSOLIDATED_URL}`])
  })
})

test('a failed refresh still reads the list and returns the error', async () => {
  const host = newHost()
  host.refresh = () => Promise.reject(badGateway())
  await withHost(host, async () => {
    const { manifest, refresh_error } = await kraken.refreshConsolidatedManifests()

    expect(manifest.map((extension) => extension.identifier)).toEqual(['new'])
    expect((refresh_error as Error).message).toBe('Request failed with status code 502')
    expect(host.requests).toEqual([`POST ${REFRESH_URL}`, `GET ${CONSOLIDATED_URL}`])
  })
})

test('a list that cannot be read after the refresh rejects', async () => {
  const host = newHost()
  host.consolidated = () => Promise.reject(new Error('Network Error'))
  await withHost(host, async () => {
    await expect(kraken.refreshConsolidatedManifests()).rejects.toThrow('Network Error')
  })
})
