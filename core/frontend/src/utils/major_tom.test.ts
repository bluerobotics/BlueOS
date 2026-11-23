import axios, { AxiosRequestConfig } from 'axios'
import {
  afterEach, beforeEach, expect, test,
// eslint-disable-next-line import/no-unresolved
} from 'bun:test'

import frontend from '@/store/frontend'
import back_axios from '@/utils/api'
import { installOrUpdateMajorTom, MAJOR_TOM_INSTALL_URL } from '@/utils/major_tom'

interface Config {
  onDownloadProgress: (event: object) => void
}
let config: Config | undefined

function adapter(config_: AxiosRequestConfig): Promise<unknown> {
  const response = {
    data: '', status: 200, statusText: 'OK', headers: {}, config: config_,
  }
  if (config_.url === '/status') {
    return Promise.resolve({ ...response, status: 204 })
  }
  if (config_.url === MAJOR_TOM_INSTALL_URL) {
    return Promise.resolve({ ...response, data: { identifier: 'blueos.major_tom', docker: 'd', tag: 't' } })
  }
  config = config_ as unknown as Config
  return Promise.resolve(response)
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
  config = undefined
})

async function install(): Promise<object[]> {
  const received: object[] = []
  await installOrUpdateMajorTom((progress) => received.push(progress))
  return received
}

test('hands the native ProgressEvent to the caller', async () => {
  const received = await install()
  const native = { target: { response: 'data' } }
  config?.onDownloadProgress({ event: native })
  expect(received).toEqual([{ event: native }])
})

test('falls back to the event itself when axios provides no `.event`', async () => {
  const received = await install()
  const native = { target: { response: 'data' } }
  config?.onDownloadProgress(native)
  expect(received).toEqual([{ event: native }])
})
