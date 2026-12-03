import type {
  FitOptions, FitResult, LatLon, LogKind, LogSummary, SummaryLocation,
} from '@bluerobotics/magfit'

export interface LogFile {
  path: string
  name: string
  folder: string
  kind: LogKind
  size: number
  // Unix time in ms
  modified: number
}

// Messages of magfit.worker.ts, the protocol of UAVLogViewer's
// src/tools/parsers/logsummary.worker.js for logs read over HTTP, plus fitting
export type WorkerRequest = {
  action: 'summarize'
  id: number
  url: string
  name: string
  size: number
  fallbackLocation: LatLon | null
} | {
  action: 'fit'
  id: number
  url: string
  path: string
  size: number
  kind: LogKind
  // identifies the log contents, the last read log is kept for refits
  key: string
  location: SummaryLocation
  options: FitOptions
  // Of the log's summary, otherwise the autopilot's
  vehicle: string | null
} | {
  action: 'cancel'
  id: number
} | {
  // drops the log kept for refits
  action: 'release'
}

export type WorkerResponse = { id: number, progress: number }
  // A fit's log is read, computeFit starts and no longer sees a cancel message
  | { id: number, computing: true }
  | { id: number, summary: LogSummary }
  | { id: number, fit: FitResult }
  | { id: number, error: string }
  | { id: number, cancelled: true }
