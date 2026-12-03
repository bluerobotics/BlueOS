// Finds the autopilot logs, summarizes them in a web worker (caching the
// summaries of logs that won't change) and fits the chosen one
import type {
  FitOptions, FitResult, LatLon, LogScore, LogSummary, SummaryLocation,
} from '@bluerobotics/magfit'
import { logScore } from '@bluerobotics/magfit'
import { StatusCodes } from 'http-status-codes'

import filebrowser from '@/libs/filebrowser'
import type { FilebrowserFile } from '@/types/filebrowser'
import back_axios from '@/utils/api'

import { getCachedSummary, putCachedSummary } from './logCache'
import {
  autoCandidates, cacheKey, isClosedLog, LOG_FOLDERS, SCAN_BUDGET_MS, shouldStartScan, toLogFile,
} from './selection'
import type { LogFile, WorkerRequest, WorkerResponse } from './types'

export type ScanStatus = 'queued' | 'scanning' | 'done' | 'error' | 'cancelled' | 'skipped'

// Why a log was not scanned: larger than MAX_SCAN_SIZE, or the automatic scan ran out of time
export type SkipReason = 'too-large' | 'budget'

export interface ScanEntry {
  file: LogFile
  status: ScanStatus
  bytesRead: number
  summary: LogSummary | null
  score: LogScore | null
  error: string | null
  cached: boolean
  // For skipped entries
  skip: SkipReason | null
}

const RESOLVED: ScanStatus[] = ['done', 'error', 'cancelled', 'skipped']

type Job = Extract<WorkerRequest, { action: 'summarize' | 'fit' }>
type JobRequest = Job extends infer T ? T extends Job ? Omit<T, 'id'> : never : never

// Absolute, the worker resolves relative URLs against its own script
async function rawUrl(file: LogFile): Promise<string> {
  return new URL(await filebrowser.singleFileRelativeURL(file), window.location.origin).href
}

// Not filebrowser.fetchFolder(), it notifies an error for the dataflash logs folder missing (there are none yet)
async function fetchFolderItems(folder: string): Promise<FilebrowserFile[]> {
  try {
    const response = await back_axios({
      method: 'get',
      url: `/file-browser/api/resources${folder}`,
      timeout: 10000,
      headers: { 'X-Auth': await filebrowser.filebrowserToken() },
    })
    return response.data?.items ?? []
  } catch (error) {
    if ((error as { response?: { status?: number } })?.response?.status === StatusCodes.NOT_FOUND) {
      return []
    }
    throw error
  }
}

export interface FolderError {
  folder: string
  message: string
}

interface PendingJob {
  request: Job
  resolve: (response: WorkerResponse) => void
  onProgress: (fraction: number) => void
}

export default class LogScanner {
  files: LogFile[] = []

  entries: ScanEntry[] = []

  folderErrors: FolderError[] = []

  scanning = false

  private worker: Worker | null = null

  private nextId = 1

  private pending = new Map<number, PendingJob>()

  private cancelled = false

  // The fit job in the worker, also when its result is ignored (cancelFit())
  private fitId: number | null = null

  // cacheKey() of the log of fitId
  private fitKey: string | null = null

  // The worker is computing the fit of fitId, its log is read
  private fitComputing = false

  // Resolves once the job of fitId has answered
  private fitDone: Promise<unknown> = Promise.resolve()

  // Incremented by cancelFit(), a fit started before gets cancelled
  private fitGeneration = 0

  private scanDone: Promise<void> = Promise.resolve()

  constructor(private readonly onChange: () => void) {}

  get candidateCount(): number {
    return this.entries.length
  }

  // Candidates scanned, failed, cancelled or skipped
  get resolvedCount(): number {
    return this.entries.filter((entry) => RESOLVED.includes(entry.status)).length
  }

  // Logs of both folders, a missing folder (e.g. there are no dataflash logs yet) has none
  async listLogs(): Promise<LogFile[]> {
    const folders = await Promise.allSettled(LOG_FOLDERS.map((folder) => fetchFolderItems(folder)))
    this.folderErrors = []
    this.files = folders.flatMap((result, index) => {
      const folder = LOG_FOLDERS[index]
      if (result.status === 'rejected') {
        this.folderErrors.push({ folder, message: (result.reason as Error)?.message ?? String(result.reason) })
        return []
      }
      return result.value.map((item) => toLogFile(item, folder)).filter((file): file is LogFile => file !== null)
    })
    this.entries = []
    this.onChange()
    return this.files
  }

  // Summarizes the newest logs (autoCandidates()), newest first, skipping the too large ones. Cached summaries
  // take no time, after SCAN_BUDGET_MS no more logs are summarized but the newest one, the rest are not scanned.
  async scanAuto(fallbackLocation: LatLon | null): Promise<void> {
    if (this.scanning) {
      return
    }
    this.entries = autoCandidates(this.files).map(({ file, skip }): ScanEntry => ({
      file,
      status: skip === null ? 'queued' : 'skipped',
      bytesRead: 0,
      summary: null,
      score: null,
      error: null,
      cached: false,
      skip,
    }))
    const files = this.entries.filter((entry) => entry.skip === null).map((entry) => entry.file)
    await this.scanFiles(files, fallbackLocation, SCAN_BUDGET_MS)
  }

  // Summarizes again the scanned logs whose location is the fallback one or missing, or that failed
  async rescanWithLocation(fallbackLocation: LatLon): Promise<void> {
    if (this.scanning) {
      return
    }
    const files = this.entries.filter((entry) => {
      if (entry.status === 'done') {
        const location = entry.summary?.location ?? null
        return location === null || location.source === 'fallback'
      }
      return entry.status === 'error' || entry.status === 'cancelled'
    }).map((entry) => entry.file)
    await this.scanFiles(files, fallbackLocation, SCAN_BUDGET_MS)
  }

  // Summarizes a log whatever its size, e.g. one the automatic scan skipped
  async scanOnDemand(file: LogFile, fallbackLocation: LatLon | null): Promise<void> {
    if (this.scanning) {
      return
    }
    await this.scanFiles([file], fallbackLocation, null)
  }

  // Resolves once the scan in progress, if any, has finished
  idle(): Promise<void> {
    return this.scanDone
  }

  // budgetMs: no more uncached logs are summarized after this, but the first one always is. Null for no limit.
  private scanFiles(files: LogFile[], fallbackLocation: LatLon | null, budgetMs: number | null): Promise<void> {
    this.scanDone = this.runScan(files, fallbackLocation, budgetMs)
    return this.scanDone
  }

  private async runScan(files: LogFile[], fallbackLocation: LatLon | null, budgetMs: number | null): Promise<void> {
    files.forEach((file) => this.update(file, { status: 'queued', error: null, skip: null }))
    this.scanning = true
    this.cancelled = false
    this.onChange()
    const start = Date.now()
    try {
      for (const file of files) {
        if (this.cancelled) {
          this.update(file, { status: 'cancelled' })
          continue
        }
        const summary = await this.cachedSummary(file, fallbackLocation)
        if (summary !== null) {
          this.done(file, summary, true)
          continue
        }
        if (budgetMs !== null && !shouldStartScan({
          elapsedMs: Date.now() - start, budgetMs, isNewestUsable: file === files[0], skip: null,
        })) {
          this.update(file, { status: 'skipped', skip: 'budget' })
          continue
        }
        await this.summarize(file, fallbackLocation)
      }
    } finally {
      this.scanning = false
      this.onChange()
    }
  }

  cancel(): void {
    this.cancelled = true
    for (const id of this.pending.keys()) {
      this.worker?.postMessage({ action: 'cancel', id } as WorkerRequest)
    }
  }

  // The fit in progress, if any, rejects as cancelled. nextKey: cacheKey() of the log fitted next, null to just stop.
  // For the same log the worker's job goes on and its result is ignored: the worker keeps the log it reads for the
  // next fit, which waits for the job to answer. Otherwise, while the log is read, the read is aborted and the worker
  // answers cancelled. computeFit is synchronous and doesn't see a cancel message, so then the worker is replaced,
  // which also drops the log it kept and sends the summaries in progress again.
  cancelFit(nextKey: string | null = null): void {
    this.fitGeneration += 1
    const id = this.fitId
    if (id === null || nextKey !== null && nextKey === this.fitKey) {
      return
    }
    this.fitId = null
    this.fitKey = null
    this.fitDone = Promise.resolve()
    if (this.fitComputing) {
      this.restartWorker()
    } else {
      this.worker?.postMessage({ action: 'cancel', id } as WorkerRequest)
    }
  }

  // The worker drops the log it kept for refits
  release(): void {
    this.worker?.postMessage({ action: 'release' } as WorkerRequest)
  }

  // vehicle: of the log's summary, otherwise the autopilot's
  async fit(
    file: LogFile,
    location: SummaryLocation,
    options: FitOptions,
    vehicle: string | null,
    onProgress: (fraction: number) => void,
  ): Promise<FitResult> {
    const url = await rawUrl(file)
    const key = cacheKey(file)
    // a newer fit replaces it, so there is only one fit job at a time
    this.cancelFit(key)
    const generation = this.fitGeneration
    // A job of the same log still going on: the worker doesn't queue messages, a job sent now would read the log again.
    // This fit reuses the log that job reads, so its progress is this fit's.
    const inFlight = this.fitId === null ? undefined : this.pending.get(this.fitId)
    if (inFlight !== undefined) {
      inFlight.onProgress = onProgress
    }
    await this.fitDone
    if (generation !== this.fitGeneration) {
      throw new Error('Cancelled')
    }
    const { id, response: pending } = this.run({
      action: 'fit',
      url,
      path: file.path,
      size: file.size,
      kind: file.kind,
      key,
      location,
      options,
      vehicle,
    }, onProgress)
    this.fitId = id
    this.fitKey = key
    this.fitComputing = false
    this.fitDone = pending
    const response = await pending
    if (this.fitId === id) {
      this.fitId = null
      this.fitKey = null
    }
    if (generation !== this.fitGeneration) {
      throw new Error('Cancelled')
    }
    if ('fit' in response) {
      return response.fit
    }
    throw new Error('error' in response ? response.error : 'Cancelled')
  }

  dispose(): void {
    this.cancel()
    this.cancelFit()
    this.worker?.terminate()
    this.worker = null
    for (const job of this.pending.values()) {
      job.resolve({ id: 0, cancelled: true })
    }
    this.pending.clear()
  }

  // A log without a location may have one with the fallback now
  private async cachedSummary(file: LogFile, fallbackLocation: LatLon | null): Promise<LogSummary | null> {
    if (!isClosedLog(file, this.files, Date.now())) {
      return null
    }
    const summary = await getCachedSummary(cacheKey(file))
    return summary !== null && (summary.location !== null || fallbackLocation === null) ? summary : null
  }

  private async summarize(file: LogFile, fallbackLocation: LatLon | null): Promise<void> {
    const closed = isClosedLog(file, this.files, Date.now())
    this.update(file, { status: 'scanning' })
    try {
      const response = await this.run({
        action: 'summarize', url: await rawUrl(file), name: file.name, size: file.size, fallbackLocation,
      }, (fraction) => this.update(file, { bytesRead: Math.round(fraction * file.size) })).response
      if ('summary' in response) {
        this.done(file, response.summary, false)
        // the fallback location may be corrected later, only what comes from the log is cached
        if (closed && response.summary.location?.source !== 'fallback') {
          await putCachedSummary(cacheKey(file), file.path, response.summary)
        }
      } else if ('error' in response) {
        this.update(file, { status: 'error', error: response.error })
      } else {
        this.update(file, { status: 'cancelled' })
      }
    } catch (error) {
      this.update(file, { status: 'error', error: (error as Error).message })
    }
  }

  private done(file: LogFile, summary: LogSummary, cached: boolean): void {
    this.update(file, {
      status: 'done', bytesRead: file.size, summary: Object.freeze(summary), score: logScore(summary), cached,
    })
  }

  private update(file: LogFile, patch: Partial<ScanEntry>): void {
    this.entries = this.entries.map((entry) => {
      if (entry.file.path !== file.path) {
        return entry
      }
      return { ...entry, ...patch }
    })
    this.onChange()
  }

  private ensureWorker(): Worker {
    if (this.worker === null) {
      this.worker = new Worker(new URL('./magfit.worker.ts', import.meta.url), { type: 'module' })
      this.worker.onmessage = (event: MessageEvent<WorkerResponse>) => {
        const message = event.data
        const job = this.pending.get(message.id)
        if (job === undefined) {
          return
        }
        if ('progress' in message) {
          job.onProgress(message.progress)
          return
        }
        if ('computing' in message) {
          if (message.id === this.fitId) {
            this.fitComputing = true
          }
          return
        }
        this.pending.delete(message.id)
        job.resolve(message)
      }
      this.worker.onerror = (event: ErrorEvent) => {
        for (const [id, job] of this.pending.entries()) {
          job.resolve({ id, error: event.message || 'The log worker failed' })
        }
        this.pending.clear()
        this.worker?.terminate()
        this.worker = null
      }
    }
    return this.worker
  }

  // Fit jobs resolve as cancelled, summaries are sent again to the new worker unless the scan was cancelled
  private restartWorker(): void {
    this.worker?.terminate()
    this.worker = null
    const jobs = [...this.pending.entries()]
    this.pending.clear()
    for (const [id, job] of jobs) {
      if (job.request.action === 'fit' || this.cancelled) {
        job.resolve({ id, cancelled: true })
      } else {
        this.pending.set(id, job)
        this.ensureWorker().postMessage(job.request)
      }
    }
  }

  private run(request: JobRequest, onProgress: (fraction: number) => void):
    { id: number, response: Promise<WorkerResponse> } {
    const worker = this.ensureWorker()
    const id = this.nextId
    this.nextId += 1
    const job = { ...request, id } as Job
    const response = new Promise<WorkerResponse>((resolve) => {
      this.pending.set(id, { request: job, resolve, onProgress })
      worker.postMessage(job)
    })
    return { id, response }
  }
}
