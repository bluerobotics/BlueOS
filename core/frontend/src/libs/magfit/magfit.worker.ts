// Summarizes and fits logs read over HTTP, one message at a time. Posts
// { id, progress } (fraction of the log read) while reading, { id, computing: true }
// before a fit is computed, and then one of { id, summary }, { id, fit },
// { id, error } or { id, cancelled: true }.
import type { FitLog } from '@bluerobotics/magfit'
import { computeFit } from '@bluerobotics/magfit'
import { extractFitLog, httpRangeReader, summarizeLog } from '@bluerobotics/magfit/parse'

import type { WorkerRequest, WorkerResponse } from './types'

const scope = globalThis as unknown as Worker
const controllers = new Map<number, AbortController>()
let lastLog: { key: string, log: FitLog } | null = null

function post(message: WorkerResponse): void {
  scope.postMessage(message)
}

async function handle(request: Extract<WorkerRequest, { action: 'summarize' | 'fit' }>, signal: AbortSignal):
  Promise<WorkerResponse> {
  const { id } = request
  const reader = httpRangeReader(request.url, request.size, signal)
  const progress = {
    onProgress: (fraction: number) => post({ id, progress: fraction }),
    isCancelled: () => signal.aborted,
  }
  if (request.action === 'summarize') {
    const summary = await summarizeLog(reader, request.name, {
      ...progress, fallbackLocation: request.fallbackLocation,
    })
    return summary === null ? { id, cancelled: true } : { id, summary }
  }
  if (lastLog?.key !== request.key) {
    lastLog = null
    const log = await extractFitLog(reader, request.kind, progress)
    if (log === null) {
      return { id, cancelled: true }
    }
    lastLog = { key: request.key, log }
  }
  post({ id, computing: true })
  return { id, fit: computeFit(request.path, lastLog.log, request.location, request.options, request.vehicle) }
}

scope.addEventListener('message', async (event: MessageEvent<WorkerRequest>) => {
  const request = event.data
  if (request?.action === 'cancel') {
    controllers.get(request.id)?.abort()
    return
  }
  if (request?.action === 'release') {
    lastLog = null
    return
  }
  if (request?.action !== 'summarize' && request?.action !== 'fit') {
    return
  }
  const controller = new AbortController()
  controllers.set(request.id, controller)
  try {
    post(await handle(request, controller.signal))
  } catch (error) {
    post(controller.signal.aborted
      ? { id: request.id, cancelled: true }
      : { id: request.id, error: (error as Error).message ?? String(error) })
  } finally {
    controllers.delete(request.id)
  }
})
