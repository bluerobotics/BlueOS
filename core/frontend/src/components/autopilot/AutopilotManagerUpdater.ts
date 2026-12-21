import { AxiosResponse } from 'axios'
import { SemVer } from 'semver'
import { t } from 'ttag'

import Notifier from '@/libs/notifier'
import autopilot_data from '@/store/autopilot'
import autopilot from '@/store/autopilot_manager'
import { Firmware, SITLFrame, Vehicle } from '@/types/autopilot'
import { Dictionary } from '@/types/common'
import { autopilot_service } from '@/types/frontend_services'
import back_axios from '@/utils/api'
import { sleep } from '@/utils/helper_functions'

const notifier = new Notifier(autopilot_service)

// The autopilot manager may restart while installing, give it time to come back before giving up
const INSTALL_FOLLOW_ATTEMPTS = 5
const INSTALL_FOLLOW_RETRY_DELAY_MS = 2000
// A whole install can't be bounded, it is given up when no new log line arrives for this long
const INSTALL_INACTIVITY_TIMEOUT_MS = 120000

export interface FirmwareInstallLog {
  stream: string
  data: string
}

export function parseFirmwareInstallLines(lines: string[]): FirmwareInstallLog[] {
  return lines.filter((line) => line.trim()).flatMap((line) => {
    try {
      return [JSON.parse(line) as FirmwareInstallLog]
    } catch (error) {
      console.error('Failed to parse firmware install log line:', line, error)
      return []
    }
  })
}

// The backend ends every install stream with a control line, 'done' on success or 'error' on failure
export function firmwareInstallResult(logs: FirmwareInstallLog[]): string | null {
  const last_log = logs.last()
  return last_log?.stream === 'control' ? last_log.data : null
}

export function lastFirmwareInstallError(logs: FirmwareInstallLog[]): string | undefined {
  return logs.filter((log) => log.stream === 'stderr').last()?.data
}

// Aborting `signal` only stops reading, the install keeps running on the backend
export async function readFirmwareInstallStream(
  response: Response,
  on_logs: (logs: FirmwareInstallLog[]) => void,
  signal?: AbortSignal,
): Promise<FirmwareInstallLog[]> {
  const reader = response.body?.getReader()
  if (!reader) {
    throw new Error('No response body')
  }
  function cancel(): void {
    reader?.cancel().catch(() => undefined)
  }
  if (signal?.aborted) {
    cancel()
  }
  signal?.addEventListener('abort', cancel)
  const decoder = new TextDecoder()
  const all_logs: FirmwareInstallLog[] = []
  let buffer = ''
  try {
    // eslint-disable-next-line no-constant-condition
    while (true) {
      const { done, value } = await reader.read()
      if (signal?.aborted) {
        throw new Error('Stopped reading the firmware install stream')
      }
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true })
      const lines = buffer.split('\n')
      // Keep the last incomplete line in the buffer until the stream ends
      buffer = done ? '' : lines.pop() ?? ''
      const logs = parseFirmwareInstallLines(lines)
      if (logs.length > 0) {
        all_logs.push(...logs)
        on_logs(logs)
      }
      if (done) {
        return all_logs
      }
    }
  } finally {
    signal?.removeEventListener('abort', cancel)
  }
}

async function installHttpErrorMessage(response: Response): Promise<string> {
  if (response.status === 423) {
    return t`Another firmware installation is already in progress.`
  }
  const body = await response.json().catch(() => null)
  if (typeof body?.detail === 'string') {
    return body.detail
  }
  return response.statusText || `HTTP ${response.status}`
}

async function followInstallAfterDisconnect(
  on_logs: (logs: FirmwareInstallLog[]) => void,
  signal?: AbortSignal,
  on_replay?: () => void,
): Promise<FirmwareInstallLog[]> {
  for (let attempt = 0; attempt < INSTALL_FOLLOW_ATTEMPTS && !signal?.aborted; attempt += 1) {
    await sleep(INSTALL_FOLLOW_RETRY_DELAY_MS)
    const response = await fetch(`${autopilot.API_URL_V2}/install_firmware_progress`, { signal })
      .catch(() => null)
    // 404 means no installation is running anymore, and finished installs are not replayed
    if (response?.status === 404) {
      throw new Error(
        t`Lost connection to the autopilot manager, check the firmware version after the autopilot restarts.`,
      )
    }
    if (response?.ok) {
      // The progress stream replays the whole install log
      on_replay?.()
      const logs = await readFirmwareInstallStream(response, on_logs, signal).catch(() => null)
      if (logs !== null) {
        return logs
      }
    } else {
      response?.body?.cancel().catch(() => undefined)
    }
  }
  if (signal?.aborted) {
    throw new Error('Stopped following the firmware install')
  }
  throw new Error(t`Could not communicate with the autopilot manager.`)
}

// Follows the install started by `start` until its end, even if the connection drops while the backend installs.
// Rejects with a displayable message on failure. Aborting `signal` stops following, the install keeps running.
export async function followFirmwareInstall(
  start: () => Promise<Response>,
  on_logs: (logs: FirmwareInstallLog[]) => void,
  signal?: AbortSignal,
  on_replay?: () => void,
): Promise<FirmwareInstallLog[]> {
  autopilot.setInstallingFirmware(true)
  try {
    const response = await start()
    if (!response.ok) {
      throw new Error(await installHttpErrorMessage(response))
    }
    try {
      return await readFirmwareInstallStream(response, on_logs, signal)
    } catch (error) {
      // The install keeps running on the backend when the connection drops, follow it again
      return await followInstallAfterDisconnect(on_logs, signal, on_replay)
    }
  } finally {
    autopilot.setInstallingFirmware(false)
  }
}

export async function fetchAutopilotSerialConfiguration(): Promise<void> {
  await back_axios({
    method: 'get',
    url: `${autopilot.API_URL}/serials`,
    timeout: 10000,
  })
    .then((response) => {
      const available_endpoints = response.data
      autopilot.setAutopilotSerialConfigurations(available_endpoints)
    })
    .catch((error) => {
      autopilot.setAutopilotSerialConfigurations([])
      notifier.pushBackError('AUTOPILOT_ENDPOINT_FETCH_FAIL', error)
    })
}

export async function fetchAvailableEndpoints(): Promise<void> {
  try {
    const response = await back_axios({
      method: 'get',
      url: `${autopilot.API_URL}/endpoints`,
      timeout: 10000,
    })
    const available_endpoints = response.data
    autopilot.setAvailableEndpoints(available_endpoints)
  } catch (error) {
    autopilot.setAvailableEndpoints([])
    notifier.pushBackError('AUTOPILOT_ENDPOINT_FETCH_FAIL', error)
  }
}
export async function fetchAvailableBoards(): Promise<void> {
  try {
    const response: AxiosResponse = await back_axios({
      method: 'get',
      url: `${autopilot.API_URL_V2}/available_boards`,
      timeout: 30000,
    })
    autopilot.setAvailableBoards(response.data)
  } catch (error) {
    autopilot.setAvailableBoards([])
    notifier.pushBackError('AUTOPILOT_BOARDS_FETCH_FAIL', error)
  }
}

export async function fetchCurrentBoard(): Promise<void> {
  await back_axios({
    method: 'get',
    url: `${autopilot.API_URL_V2}/board`,
    timeout: 30000,
  })
    .then((response) => {
      autopilot.setCurrentBoard(response.data)
    })
    .catch((error) => {
      autopilot.setCurrentBoard(null)
      notifier.pushBackError('AUTOPILOT_BOARD_FETCH_FAIL', error)
    })
}

export async function fetchFirmwareInfo(): Promise<void> {
  try {
    const response: AxiosResponse = await back_axios({
      method: 'get',
      url: `${autopilot.API_URL}/firmware_info`,
      timeout: 30000,
    })
    // Version comes out as a string, let's turn it into a SemVer object
    response.data.version = new SemVer(response.data.version)
    autopilot.setFirmwareInfo(response.data)
  } catch (error) {
    autopilot.setFirmwareInfo(null)
    notifier.pushBackError('AUTOPILOT_FIRM_INFO_FETCH_FAIL', error)
  }
}

export async function fetchVehicleType(): Promise<void> {
  try {
    const response: AxiosResponse = await back_axios({
      method: 'get',
      url: `${autopilot.API_URL}/vehicle_type`,
      timeout: 30000,
    })
    autopilot.setVehicleType(response.data)
  } catch (error) {
    autopilot.setVehicleType(null)
    notifier.pushBackError('AUTOPILOT_VEHICLE_TYPE_FETCH_FAIL', error)
  }
}

export async function fetchFirmwareVehicleType(): Promise<void> {
  try {
    const response: AxiosResponse = await back_axios({
      method: 'get',
      url: `${autopilot.API_URL}/firmware_vehicle_type`,
      timeout: 10000,
    })
    autopilot.setFirmwareVehicleType(response.data)
  } catch (error) {
    autopilot.setFirmwareVehicleType(null)
    notifier.pushBackError('AUTOPILOT_FIRMWARE_VEHICLE_TYPE_FETCH_FAIL', error)
  }
}

export async function fetchSitlFrame(): Promise<void> {
  try {
    const response: AxiosResponse = await back_axios({
      method: 'get',
      url: `${autopilot.API_URL}/sitl_frame`,
      timeout: 10000,
    })
    autopilot.setSitlFrame(response.data as SITLFrame)
  } catch (error) {
    autopilot.setSitlFrame(null)
    notifier.pushBackError('AUTOPILOT_SITL_FRAME_FETCH_FAIL', error)
  }
}

export async function availableFirmwares(vehicleType: Vehicle): Promise<Firmware[]> {
  return back_axios({
    method: 'get',
    url: `${autopilot.API_URL_V2}/available_firmwares`,
    timeout: 60000,
    params: {
      vehicle: vehicleType,
    },
  })
    .then((response) => response.data)
    .catch((error) => {
      const message = `Failed to fetch available firmwares for vehicle (${vehicleType}): ${error.message}`
      notifier.pushError('AUTOPILOT_FIRMWARE_AVAILABLES_FAIL', message)
      throw new Error(error)
    })
}

export async function installFirmwareFromUrl(
  url: URL,
  make_default: boolean | undefined,
  default_params?: Dictionary<number>,
): Promise<void> {
  const params = new URLSearchParams({ url: url.toString(), make_default: String(make_default ?? false) })
  const inactivity = new AbortController()
  let inactivity_timeout: ReturnType<typeof setTimeout> | undefined
  function restartInactivityTimeout(): void {
    clearTimeout(inactivity_timeout)
    inactivity_timeout = setTimeout(() => inactivity.abort(), INSTALL_INACTIVITY_TIMEOUT_MS)
  }
  function start(): Promise<Response> {
    restartInactivityTimeout()
    return fetch(`${autopilot.API_URL_V2}/install_firmware_from_url?${params}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ params: default_params ?? {} }),
      signal: inactivity.signal,
    })
  }
  const logs = await followFirmwareInstall(start, restartInactivityTimeout, inactivity.signal)
    .catch((error) => {
      const seconds = INSTALL_INACTIVITY_TIMEOUT_MS / 1000
      const reason = inactivity.signal.aborted
        ? new Error(t`The firmware installation sent no progress for ${seconds} seconds.`)
        : error
      const message = `Failed to install firmware from ${url}: ${reason.message}`
      notifier.pushError('AUTOPILOT_FIRMWARE_INSTALL_FAIL', message)
      throw new Error(reason)
    })
    .finally(() => clearTimeout(inactivity_timeout))
  if (firmwareInstallResult(logs) !== 'done') {
    throw new Error(lastFirmwareInstallError(logs) ?? 'Firmware installation did not complete')
  }
}

export async function restart(): Promise<void> {
  autopilot_data.reset()
  autopilot.setRestarting(true)
  return back_axios({
    method: 'post',
    url: `${autopilot.API_URL}/restart`,
    // Serial boards reboot over MAVLink and re-enumerate on USB; the backend waits for the board to
    // drop and come back before reopening the link, which can take tens of seconds.
    timeout: 60000,
  })
    .then((response) => response.data)
    .catch((error) => {
      notifier.pushBackError('AUTOPILOT_RESTART_FAIL', error)
      throw new Error(error)
    })
    .finally(() => {
      autopilot.setRestarting(false)
      autopilot_data.setRebootRequired(false)
    })
}
