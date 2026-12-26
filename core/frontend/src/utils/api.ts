import axios, { AxiosInstance } from 'axios'

import frontend from '@/store/frontend'

const backend_offline_error = new Error('Backend is offline')
backend_offline_error.name = 'BackendOffline'
export { backend_offline_error }

export const isBackendOffline = (error: any): boolean => {
  if (error === backend_offline_error) { return true }
  if (error.message === 'Network Error') { return true }
  return false
}

// Every back_axios call used to hit /status first, which piled up under normal polling.
// Any answer from the backend keeps the online result fresh for 3s (same cadence as BackendStatusChecker.vue's
// UI poll; that component only reads frontend.backend_offline -- it does not hit /status itself).
const STATUS_TTL_MS = 3000
// Same as most requests: the check must not be stricter than the request it holds back.
const STATUS_TIMEOUT_MS = 10000

let last_answer_at = Date.now()

function markOnline(): void {
  last_answer_at = Date.now()
  if (frontend.backend_offline) {
    frontend.setBackendOffline(false)
  }
}

// One shared check. A failed check only means offline when no request got an answer while it ran, because on a
// slow link the check can time out while the backend answers other requests.
function checkStatus(): Promise<void> {
  if (frontend.backend_status_request === null) {
    const started_at = Date.now()
    // Backend status verification through /status endpoint should always return a 204 status-code.
    const check = axios.get(frontend.backend_status_url, { timeout: STATUS_TIMEOUT_MS })
      .then((response) => response.status === 204, () => false)
      .then((online) => {
        if (online) {
          markOnline()
        } else if (last_answer_at < started_at) {
          frontend.setBackendOffline(true)
        }
      })
      .finally(() => {
        frontend.setBackendStatusRequest(null)
      })
    frontend.setBackendStatusRequest(check)
  }
  return frontend.backend_status_request as Promise<void>
}

const axios_backend_instance: AxiosInstance = axios.create()
axios_backend_instance.interceptors.request.use(async (config) => {
  if (!frontend.backend_offline && (Date.now() - last_answer_at) < STATUS_TTL_MS) {
    return config
  }

  const check = checkStatus()
  if (!frontend.backend_offline) {
    // Still online: refresh /status in the background, but do not block this request.
    return config
  }

  await check
  if (frontend.backend_offline) {
    // Throw dedicated error so services can differentiate between offline backend and other kind of errors
    throw backend_offline_error
  }
  return config
}, (error) => Promise.reject(error))

// Any answer proves the backend is online, also an error answer such as a 404.
axios_backend_instance.interceptors.response.use((response) => {
  markOnline()
  return response
}, (error) => {
  if (error.response) {
    markOnline()
  }
  return Promise.reject(error)
})

export default axios_backend_instance
