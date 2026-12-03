// IndexedDB cache of log summaries, keyed by path, size and modification time.
// Everything degrades to a cache miss if IndexedDB is not available.
import type { LogSummary } from '@bluerobotics/magfit'

const DB_NAME = 'blueos-magfit'
const DB_VERSION = 2
const STORE = 'summaries'

// Summaries of deleted logs are never read again, older or more entries than this are deleted when the cache opens
export const MAX_CACHE_AGE_MS = 90 * 24 * 60 * 60 * 1000
export const MAX_CACHE_ENTRIES = 200

interface CachedSummary {
  key: string
  path: string
  summary: LogSummary
  savedAt: number
}

let database: Promise<IDBDatabase | null> | null = null

function result<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
}

async function prune(db: IDBDatabase, now: number): Promise<void> {
  try {
    const store = db.transaction(STORE, 'readwrite').objectStore(STORE)
    const bySavedAt = store.index('savedAt')
    const cutoff = now - MAX_CACHE_AGE_MS
    const expired = await result(bySavedAt.getAllKeys(IDBKeyRange.upperBound(cutoff)))
    const total = await result(store.count())
    const excess = total - expired.length - MAX_CACHE_ENTRIES
    // oldest first
    const oldest = excess > 0 ? await result(bySavedAt.getAllKeys(IDBKeyRange.lowerBound(cutoff, true), excess)) : []
    for (const key of [...expired, ...oldest]) {
      store.delete(key)
    }
  } catch (error) {
    console.warn('MAGFit summary cache pruning failed:', error)
  }
}

function openDatabase(): Promise<IDBDatabase | null> {
  if (database === null) {
    database = new Promise((resolve) => {
      try {
        const request = indexedDB.open(DB_NAME, DB_VERSION)
        request.onupgradeneeded = (event) => {
          const db = request.result
          const store = event.oldVersion < 1
            ? db.createObjectStore(STORE, { keyPath: 'key' })
            : (request.transaction as IDBTransaction).objectStore(STORE)
          if (event.oldVersion < 1) {
            store.createIndex('path', 'path')
          }
          if (event.oldVersion < 2) {
            // the keys of version 1 have no SUMMARY_VERSION, they would never be read again
            store.clear()
            store.createIndex('savedAt', 'savedAt')
          }
        }
        request.onsuccess = () => {
          prune(request.result, Date.now())
          resolve(request.result)
        }
        request.onerror = () => resolve(null)
        request.onblocked = () => resolve(null)
      } catch (error) {
        console.warn('MAGFit summary cache unavailable:', error)
        resolve(null)
      }
    })
  }
  return database
}

export async function getCachedSummary(key: string): Promise<LogSummary | null> {
  try {
    const db = await openDatabase()
    if (db === null) {
      return null
    }
    const entry = await result<CachedSummary | undefined>(db.transaction(STORE).objectStore(STORE).get(key))
    return entry?.summary ?? null
  } catch (error) {
    console.warn('MAGFit summary cache read failed:', error)
    return null
  }
}

// Replaces any summary of an older version of the same log
export async function putCachedSummary(key: string, path: string, summary: LogSummary): Promise<void> {
  try {
    const db = await openDatabase()
    if (db === null) {
      return
    }
    const store = db.transaction(STORE, 'readwrite').objectStore(STORE)
    const stale = await result(store.index('path').getAllKeys(path))
    for (const staleKey of stale) {
      if (staleKey !== key) {
        store.delete(staleKey)
      }
    }
    await result(store.put({
      key, path, summary, savedAt: Date.now(),
    } as CachedSummary))
  } catch (error) {
    console.warn('MAGFit summary cache write failed:', error)
  }
}
