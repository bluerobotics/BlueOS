import axios, { AxiosRequestConfig, AxiosResponse } from 'axios'
import { expect, spyOn, test } from 'bun:test'

import frontend from '@/store/frontend'
import back_axios from '@/utils/api'

import kraken from './KrakenManager'

interface Call { method?: string, url: string, data?: any }

async function withBackend(run: (calls: Call[]) => Promise<void>): Promise<void> {
  const calls: Call[] = []
  function adapter(config: AxiosRequestConfig): Promise<never> {
    const data = typeof config.data === 'string' ? JSON.parse(config.data) : config.data
    calls.push({ method: config.method, url: config.url ?? '', data })
    return Promise.resolve({
      data: [], status: 200, statusText: 'OK', headers: {}, config,
    } as never)
  }
  const defaultAdapter = axios.defaults.adapter
  const backDefaultAdapter = back_axios.defaults.adapter
  // back_axios copied the adapter when it was created, so it needs its own override.
  axios.defaults.adapter = adapter
  back_axios.defaults.adapter = adapter
  try {
    frontend.setBackendStatusRequest(Promise.resolve({ status: 204 } as AxiosResponse))
    await run(calls)
  } finally {
    axios.defaults.adapter = defaultAdapter
    back_axios.defaults.adapter = backDefaultAdapter
    // back_axios remembers an online answer for 3 s, and that would make the next test file skip its /status check
    frontend.setBackendOffline(true)
  }
}

test('extension URLs encode the identifier and the tag', async () => {
  const id = 'a/b?c#d'
  const tag = '1.0/../x'
  await withBackend(async (calls) => {
    await kraken.enableExtension(id, tag)
    await kraken.disableExtension(id)
    await kraken.uninstallExtension(id)
    await kraken.restartExtension(id)
    await kraken.updateExtensionToVersion(id, tag, () => undefined)
    const enc = 'a%2Fb%3Fc%23d'
    expect(calls.map((call) => call.url)).toEqual([
      `/kraken/v2.0/extension/${enc}/1.0%2F..%2Fx/enable`,
      `/kraken/v2.0/extension/${enc}/disable`,
      `/kraken/v2.0/extension/${enc}`,
      `/kraken/v2.0/extension/${enc}/restart`,
      `/kraken/v2.0/extension/${enc}/1.0%2F..%2Fx`,
    ])
  })
})

test('install and finalize send an object for null permissions', async () => {
  const extension = {
    identifier: 'ab.cd', name: 'n', docker: 'd', tag: 't', permissions: null, user_permissions: null,
  } as any
  await withBackend(async (calls) => {
    await kraken.installExtension(extension, () => undefined)
    await kraken.finalizeExtension(extension, 'temp', () => undefined)
    expect(calls).toHaveLength(2)
    for (const call of calls) {
      expect(call.data.permissions).toBe('{}')
      expect(call.data.user_permissions).toBe('')
    }
  })
})

test('install and finalize reject invalid permissions and send nothing', async () => {
  const warn = spyOn(console, 'warn').mockImplementation(() => undefined)
  const extension: any = {
    identifier: 'ab.cd', name: 'n', docker: 'd', tag: 't', permissions: '{bad', user_permissions: null,
  }
  await withBackend(async (calls) => {
    await expect(kraken.installExtension(extension, () => undefined)).rejects.toThrow('Invalid permissions')
    await expect(kraken.finalizeExtension(extension, 'temp', () => undefined)).rejects.toThrow('Invalid permissions')
    expect(calls).toEqual([])
  })
  warn.mockRestore()
})
