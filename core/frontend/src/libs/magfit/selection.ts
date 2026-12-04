import type { FitResult, LogKind, LogSummary } from '@bluerobotics/magfit'
import {
  compassVerdict, defaultFitOptions, logScore, partialFitOptions, SUMMARY_VERSION, VERDICT,
} from '@bluerobotics/magfit'

import type { FilebrowserFile } from '@/types/filebrowser'

import type { LogFile } from './types'

export const LOG_FOLDERS = ['/ardupilot_logs/firmware/logs/', '/ardupilot_logs/logs/']
// Logs the automatic scan considers
export const AUTO_CANDIDATE_COUNT = 10
// Larger logs are only scanned on demand
export const MAX_SCAN_SIZE = 100 * 1024 * 1024
// Wall clock time of the automatic scan after which no more uncached logs are summarized
export const SCAN_BUDGET_MS = 30_000
// Smaller logs hardly have more than the format headers
export const MIN_LOG_SIZE = 64 * 1024
// Logs modified more recently than this may still be written to
export const ACTIVE_LOG_AGE_MS = 2 * 60 * 1000

const EXTENSIONS: Record<string, LogKind> = { '.bin': 'dataflash', '.tlog': 'tlog' }

export function toLogFile(file: FilebrowserFile, folder: string): LogFile | null {
  const kind = EXTENSIONS[file.extension?.toLowerCase()]
  const modified = Date.parse(file.modified)
  if (file.isDir || kind === undefined || !Number.isFinite(modified)) {
    return null
  }
  return {
    path: file.path, name: file.name, folder, kind, size: file.size, modified,
  }
}

function newestFirst(files: LogFile[]): LogFile[] {
  return [...files].sort((a, b) => b.modified - a.modified || a.path.localeCompare(b.path))
}

export type CandidateSkip = 'too-large' | null

export interface Candidate {
  file: LogFile
  skip: CandidateSkip
}

// Logs of the automatic scan, newest first: the AUTO_CANDIDATE_COUNT newest dataflash logs, or telemetry logs
// if there are no dataflash logs, never both
export function autoCandidates(files: LogFile[]): Candidate[] {
  const usable = files.filter((file) => file.size >= MIN_LOG_SIZE)
  const dataflash = usable.filter((file) => file.kind === 'dataflash')
  const logs = dataflash.length > 0 ? dataflash : usable.filter((file) => file.kind === 'tlog')
  return newestFirst(logs).slice(0, AUTO_CANDIDATE_COUNT)
    .map((file): Candidate => ({ file, skip: file.size > MAX_SCAN_SIZE ? 'too-large' : null }))
}

export interface ScanBudget {
  elapsedMs: number
  budgetMs: number
  // The newest candidate that is not skipped, always scanned
  isNewestUsable: boolean
  skip: CandidateSkip
}

// Whether the automatic scan summarizes a log that is not cached
export function shouldStartScan({
  elapsedMs, budgetMs, isNewestUsable, skip,
}: ScanBudget): boolean {
  if (skip !== null) {
    return false
  }
  return isNewestUsable || elapsedMs < budgetMs
}

// Whether a log won't change anymore, so its summary can be cached: not the
// newest log of its folder (that one may be the log being written) and not
// recently modified
export function isClosedLog(file: LogFile, files: LogFile[], now: number): boolean {
  if (now - file.modified < ACTIVE_LOG_AGE_MS) {
    return false
  }
  return files.some((other) => other.folder === file.folder && other.path !== file.path
    && other.modified > file.modified)
}

// SUMMARY_VERSION changes with the package's summaries, so the cached ones of older versions are not used
export function cacheKey(file: LogFile): string {
  return `${SUMMARY_VERSION}|${file.path}|${file.size}|${file.modified}`
}

// Dives older than this are flagged, the vehicle may have changed since
export const STALE_DIVE_MS = 30 * 24 * 60 * 60 * 1000

export interface Dive {
  file: LogFile
  summary: LogSummary | null
}

// When the dive started, the file modification time if the log has no date
export function diveTime(dive: Dive): number {
  return dive.summary?.startDate ?? dive.file.modified
}

export function isStaleDive(dive: Dive, now: number): boolean {
  return now - diveTime(dive) > STALE_DIVE_MS
}

// Trying older dives until one is Ready picks dives by their hold-out result, which makes a lucky Ready more likely.
// An older dive needs this much on the hold-out instead of VERDICT's thresholds.
export const AUTO_PICK_OLDER = {
  minHoldoutGain: 2 * VERDICT.minHoldoutGain,
  minHoldoutImprovement: 2 * VERDICT.minHoldoutImprovement,
}

// Whether the automatic pick stops at a dive: a compass is Ready, by AUTO_PICK_OLDER's thresholds too if the dive
// isn't the newest. result with applyFitChoices(result, {}).
export function diveAutoPickReady(result: FitResult, newest: boolean): boolean {
  return result.compasses.some((compass) => {
    if (compassVerdict(compass).kind !== 'ready') {
      return false
    }
    if (newest) {
      return true
    }
    const { before, after } = compass.holdout
    return before !== null && after !== null && 1 - after / before >= AUTO_PICK_OLDER.minHoldoutGain
      && before - after >= AUTO_PICK_OLDER.minHoldoutImprovement
  })
}

// Scanned dives a calibration can be fitted from, newest first, the order they are tried automatically
export function usableDives<T extends Dive>(dives: T[]): T[] {
  return dives.filter(({ summary }) => summary !== null && logScore(summary).score >= 0
    && (defaultFitOptions(summary) ?? partialFitOptions(summary)) !== null)
    .sort((a, b) => diveTime(b) - diveTime(a) || a.file.path.localeCompare(b.file.path))
}
