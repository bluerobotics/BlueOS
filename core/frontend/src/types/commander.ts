export enum ShutdownType {
  Reboot = 'reboot',
  PowerOff = 'poweroff',
}

export interface ReturnStruct {
  stdout: string
  stderr: string
  return_code: number
}

export interface RaspiCameraLegacyResponse {
  enabled: boolean
  configurable: boolean
}

export type LogCategory = 'autopilot' | 'telemetry' | 'streamed_binlogs' | 'system'

export interface LogCategorySummary {
  /** Files in the requested time range */
  files: number
  bytes: number
  /** Files regardless of the time range */
  total_files: number
  total_bytes: number
  /** Newest modification time of all files, unix seconds from the vehicle clock */
  newest: number | null
}

export type LogsSummary = Record<LogCategory, LogCategorySummary>

export interface LogsQuery {
  categories: LogCategory[]
  /** Only files modified at or after this unix time, in seconds */
  since?: number
  /** Only files modified in the last `max_age` seconds, according to the vehicle clock */
  max_age?: number
}

export interface LogsDownloadCheck {
  files: number
  bytes: number
}
