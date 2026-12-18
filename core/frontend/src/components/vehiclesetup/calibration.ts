import { Sample } from '@eclipse-zenoh/zenoh-ts'
import { t } from 'ttag'

import zenoh from '@/libs/zenoh'
import back_axios from '@/utils/api'

export enum CalibrationKind {
  GYROSCOPE = 'gyroscope',
  BAROMETER = 'barometer',
  ACCELEROMETER = 'accelerometer',
  SIMPLE_ACCELEROMETER = 'simple_accelerometer',
  BOARD_LEVEL = 'board_level',
  COMPASS = 'compass',
  LARGE_VEHICLE_COMPASS = 'large_vehicle_compass',
}

export enum CalibrationStatus {
  RUNNING = 'running',
  WAITING_FOR_POSITION = 'waiting_for_position',
  DONE = 'done',
  FAILED = 'failed',
  CANCELLED = 'cancelled',
  // The autopilot answered something the backend doesn't know, e.g. a value a newer firmware added
  UNKNOWN = 'unknown',
}

export enum PoseKey {
  LEVEL = 'level',
  LEFT = 'left',
  RIGHT = 'right',
  NOSE_DOWN = 'nose_down',
  NOSE_UP = 'nose_up',
  BACK = 'back',
}

// Mirrors the backend's ReasonCode, plus SERVICE_RESTARTED that only the frontend can tell
export enum ReasonCode {
  REFUSED = 'refused',
  CANCEL_REFUSED = 'cancel_refused',
  CONFIRMATION_REFUSED = 'confirmation_refused',
  CONFIRMATION_LOST = 'confirmation_lost',
  COMPASS_FAILED = 'compass_failed',
  AUTOPILOT_FAILED = 'autopilot_failed',
  UNKNOWN_POSITION = 'unknown_position',
  WAITING_UNTIL_REBOOT = 'waiting_until_reboot',
  TIMED_OUT = 'timed_out',
  UNREACHABLE = 'unreachable',
  SERVICE_STOPPED = 'service_stopped',
  SERVICE_RESTARTED = 'service_restarted',
  INTERNAL_ERROR = 'internal_error',
}

type ReasonParams = Record<string, string | number>

export interface Reason {
  code: ReasonCode
  params: ReasonParams
}

export interface CalibrationSession {
  job_id: string
  calibration: CalibrationKind
  status: CalibrationStatus
  position: PoseKey | null
  progress: number | null
  fitness: Record<string, number>
  reasons: Reason[]
  reboot_required: boolean
}

export interface StartCalibration {
  calibration: CalibrationKind
  compass_mask?: number
  latitude?: number
  longitude?: number
}

const API_URL = '/vehicle-setup/v1.0'
const POLL_INTERVAL_MS = 5000

function isFinished(session: CalibrationSession | null): boolean {
  return [CalibrationStatus.DONE, CalibrationStatus.FAILED, CalibrationStatus.CANCELLED, CalibrationStatus.UNKNOWN]
    .includes(session?.status as CalibrationStatus)
}

export function isRunning(session: CalibrationSession | null): boolean {
  return session !== null && !isFinished(session)
}

// null means the backend has no job of this kind, e.g. after it restarted. A job that was running then ended without
// a final state, so it shows as failed instead of running forever
export function resolveSession(
  last: CalibrationSession | null,
  session: CalibrationSession | null,
): CalibrationSession | null {
  if (session !== null || last === null || !isRunning(last)) {
    return session
  }
  const reasons = [{ code: ReasonCode.SERVICE_RESTARTED, params: {} }]
  return {
    ...last, status: CalibrationStatus.FAILED, position: null, reasons,
  }
}

// The backend's refusals (409) and its answer to a signal for a job that ended (404)
const REFUSAL_TEXTS: Record<string, (params: ReasonParams) => string> = {
  busy: () => t`another calibration is running`,
  armed: () => t`the vehicle is armed`,
  vehicle_unreadable: ({ detail }) => t`could not read the vehicle's state: ${detail}`,
  unsupported_autopilot: ({ autopilot }) => {
    if (autopilot) {
      return t`calibration isn't supported on ${autopilot}`
    }
    return t`calibration isn't supported on this autopilot`
  },
  unknown_job: () => t`the calibration is no longer running`,
}

// Refusals come as a code, validation errors as FastAPI's list of them (only a frontend bug sends those). Anything
// else (offline, a timeout, nginx's 502 while the service restarts) means the service can't take commands
function errorMessage(error: unknown): string {
  const { response } = error as { response?: { data?: { detail?: unknown } } }
  const detail = response?.data?.detail
  if (Array.isArray(detail)) {
    return detail.map((item) => item?.msg ?? `${item}`).join(', ')
  }
  const { code, params } = (detail ?? {}) as { code?: unknown, params?: ReasonParams }
  if (typeof code === 'string') {
    return REFUSAL_TEXTS[code]?.(params ?? {}) ?? code
  }
  return t`the vehicle setup service is not available`
}

// The autopilot's answers worded for the user; one this version doesn't know shows as the autopilot sent it
const RESULT_TEXTS: Record<string, () => string> = {
  MAV_RESULT_TEMPORARILY_REJECTED: () => t`temporarily rejected`,
  MAV_RESULT_DENIED: () => t`denied`,
  MAV_RESULT_UNSUPPORTED: () => t`unsupported`,
  MAV_RESULT_FAILED: () => t`failed`,
  MAV_RESULT_CANCELLED: () => t`cancelled`,
  MAG_CAL_FAILED: () => t`failed`,
  MAG_CAL_BAD_ORIENTATION: () => t`bad orientation`,
  MAG_CAL_BAD_RADIUS: () => t`bad radius`,
  MAG_CAL_FAILED_ORIENTATION: () => t`bad orientation`,
  MAG_CAL_FAILED_RADIUS: () => t`bad radius`,
  MAG_CAL_FAILED_OFFSETS: () => t`offsets too large`,
  MAG_CAL_FAILED_DIAG_SCALING: () => t`scale factors out of range`,
  MAG_CAL_FAILED_RESIDUALS_HIGH: () => t`fit residuals too high`,
}

function resultText(result: string | number | undefined): string {
  return RESULT_TEXTS[`${result}`]?.() ?? `${result}`
}

// Functions, so each text is looked up in the language of the moment it shows
const REASON_TEXTS: Record<ReasonCode, (params: ReasonParams) => string> = {
  [ReasonCode.REFUSED]: ({ result }) => {
    const answer = resultText(result)
    return t`the autopilot answered: ${answer}`
  },
  [ReasonCode.CANCEL_REFUSED]: ({ result }) => {
    const answer = resultText(result)
    return t`the autopilot refused to cancel: ${answer}`
  },
  [ReasonCode.CONFIRMATION_REFUSED]: ({ result }) => {
    const answer = resultText(result)
    return t`the autopilot refused the position: ${answer}`
  },
  [ReasonCode.CONFIRMATION_LOST]: () => t`the autopilot didn't receive the confirmation`,
  [ReasonCode.COMPASS_FAILED]: ({ compass_id, result }) => {
    const answer = resultText(result)
    return t`compass ${compass_id}: ${answer}`
  },
  [ReasonCode.AUTOPILOT_FAILED]: () => t`the autopilot reported a failure`,
  [ReasonCode.UNKNOWN_POSITION]: ({ position }) => t`the autopilot asked for an unknown position ${position}`,
  [ReasonCode.WAITING_UNTIL_REBOOT]: () => t`the autopilot keeps waiting for a position until it reboots`,
  [ReasonCode.TIMED_OUT]: () => t`timed out`,
  [ReasonCode.UNREACHABLE]: ({ detail }) => t`could not reach the autopilot: ${detail}`,
  [ReasonCode.SERVICE_STOPPED]: () => t`the vehicle setup service stopped`,
  [ReasonCode.SERVICE_RESTARTED]: () => t`the vehicle setup service restarted`,
  [ReasonCode.INTERNAL_ERROR]: ({ detail }) => t`internal error: ${detail}`,
}

// A code from a newer backend shows as it came
export function reasonsText(reasons: Reason[]): string {
  return reasons.map(({ code, params }) => REASON_TEXTS[code]?.(params) ?? code).join('; ')
}

export type AlertType = 'info' | 'success' | 'warning' | 'error'

// One wording per status, so every card and dialog says the same
const STATUS_TEXTS: Record<CalibrationStatus, { type: AlertType, text: (reasons: string) => string }> = {
  [CalibrationStatus.RUNNING]: { type: 'info', text: () => t`Calibrating...` },
  [CalibrationStatus.WAITING_FOR_POSITION]: { type: 'info', text: () => t`Calibrating...` },
  [CalibrationStatus.DONE]: { type: 'success', text: () => t`Calibration done` },
  [CalibrationStatus.FAILED]: { type: 'error', text: (reasons) => t`Calibration failed: ${reasons}` },
  [CalibrationStatus.CANCELLED]: {
    type: 'warning',
    text: (reasons) => {
      if (reasons) {
        return t`Calibration cancelled: ${reasons}`
      }
      return t`Calibration cancelled`
    },
  },
  [CalibrationStatus.UNKNOWN]: {
    type: 'error',
    text: (reasons) => t`Calibration ended in an unknown state: ${reasons}`,
  },
}

export interface CalibrationDisplay {
  // null before a run shows here, and once the user dismisses a finished one
  session: CalibrationSession | null
  calibrating: boolean
  // The last command's error, for views that show it next to texts of their own
  error: string
  // What to show: the error, else the session's status; empty with nothing to show
  text: string
  type: AlertType | undefined
}

export const NO_DISPLAY: CalibrationDisplay = {
  session: null, calibrating: false, error: '', text: '', type: undefined,
}

export function display(session: CalibrationSession | null, error: string, dismissed: boolean): CalibrationDisplay {
  const calibrating = isRunning(session)
  const shown = dismissed && !calibrating ? null : session
  if (error) {
    return {
      session: shown, calibrating, error, text: t`Command failed: ${error}`, type: 'error',
    }
  }
  if (shown === null) {
    return NO_DISPLAY
  }
  const { type, text } = STATUS_TEXTS[shown.status]
  return {
    session: shown, calibrating, error, text: text(reasonsText(shown.reasons)), type,
  }
}

// What a job looks like from its start reply until the backend publishes its first state
export function startedSession(job_id: string, calibration: CalibrationKind): CalibrationSession {
  return {
    job_id,
    calibration,
    status: CalibrationStatus.RUNNING,
    position: null,
    progress: null,
    fitness: {},
    reasons: [],
    reboot_required: false,
  }
}

interface Reply {
  job_id?: string
  error?: string
  // The backend has no such job, e.g. it restarted since this page last read the state
  gone?: boolean
}

// Replies say accepted, with the job's id, or refused; every other state comes from the state topics
async function command(name: string, data: object): Promise<Reply> {
  try {
    const response = await back_axios({
      method: 'post', url: `${API_URL}/command/${name}`, data, timeout: 10000,
    })
    return { job_id: response.data?.job_id }
  } catch (error) {
    const { response } = error as { response?: { status?: number } }
    return { error: errorMessage(error), gone: response?.status === 404 }
  }
}

type Listener = (session: CalibrationSession | null) => void

async function current(name: string): Promise<CalibrationSession | null> {
  const response = await back_axios({ method: 'get', url: `${API_URL}/state/${name}`, timeout: 10000 })
  return response.data
}

// Subscribes before reading the current value, so a change in between isn't lost: the read only fills in what came
// before. Without zenoh the page still gets the current value, just no updates.
function listen(name: string, listener: Listener): () => void {
  let heard = false
  let stopped = false
  function deliver(session: CalibrationSession | null): void {
    if (!stopped) {
      listener(session)
    }
  }
  const subscriber = zenoh.subscriber(`vehicle-setup/state/${name}`, async (sample: Sample) => {
    try {
      const session = JSON.parse(sample.payload().toString()) as CalibrationSession | null
      heard = true
      deliver(session)
    } catch (error) {
      console.error('Invalid vehicle-setup state:', error)
    }
  }).catch((error) => {
    console.error(`Could not subscribe to vehicle-setup state ${name}:`, error)
    return null
  })
  subscriber
    .then(() => current(name))
    .then((session) => {
      if (!heard) {
        deliver(session)
      }
    })
    .catch((error) => console.error(`Could not read vehicle-setup state ${name}:`, error))
  return () => {
    stopped = true
    subscriber.then((active) => active?.undeclare()).catch(() => undefined)
  }
}

export interface CalibrationView {
  show(display: CalibrationDisplay): void
  // A run is going on that the view didn't show, e.g. one started before a page reload
  resume?(): void
  // The run the view showed ended done
  succeeded?(): void
  // The run the view showed ended with changes the autopilot only applies after a reboot
  rebootRequired(): void
}

/**
 * Runs one calibration kind for a view: follows the backend's state on that kind's own topic (the current snapshot
 * right after subscribing, then every change), sends the commands, and works out what to show.
 */
export class CalibrationController {
  private last: CalibrationSession | null = null

  private error = ''

  // A finished run only shows until dismissed, or not at all if it finished before the page loaded
  private dismissed = true

  private updates = 0

  // The job a start reply named, until a state of it arrives; the backend keeps serving the last job until then
  private started: string | null = null

  private readonly unlisten: () => void

  private readonly poll: ReturnType<typeof setInterval>

  constructor(
    private readonly kind: CalibrationKind,
    private readonly view: CalibrationView,
  ) {
    this.unlisten = listen(`calibration/${kind}`, (session) => this.update(session))
    // zenoh drops the samples published while zenohd restarts, and the backend's restart may be one of them
    this.poll = setInterval(() => {
      if (isRunning(this.last)) {
        this.refresh()
      }
    }, POLL_INTERVAL_MS)
  }

  async start(options: Omit<StartCalibration, 'calibration'> = {}): Promise<boolean> {
    this.dismissed = false
    const reply = await command('calibrate', { ...options, calibration: this.kind })
    if (reply.job_id && reply.job_id !== this.last?.job_id) {
      this.started = reply.job_id
      this.last = startedSession(reply.job_id, this.kind)
    }
    return this.settle(reply)
  }

  async confirm(): Promise<boolean> {
    return this.settle(await this.signal('confirm_position'))
  }

  async cancel(): Promise<boolean> {
    return this.settle(await this.signal('cancel'))
  }

  dismiss(): void {
    this.dismissed = true
    this.error = ''
    this.render()
  }

  stop(): void {
    this.unlisten()
    clearInterval(this.poll)
  }

  // Whether the backend took the command
  private settle(reply: Reply): boolean {
    this.error = reply.error ?? ''
    this.render()
    if (reply.gone) {
      this.refresh()
    }
    return !this.error
  }

  private render(): void {
    this.view.show(display(this.last, this.error, this.dismissed))
  }

  // A sample heard while reading is newer than what the read returns
  private refresh(): void {
    const { updates } = this
    current(`calibration/${this.kind}`)
      .then((session) => {
        if (this.updates === updates) {
          this.update(session)
        }
      })
      .catch((error) => console.error(`Could not read vehicle-setup state calibration/${this.kind}:`, error))
  }

  private signal(name: string): Promise<Reply> {
    const job_id = this.last?.job_id
    return job_id ? command(name, { job_id }) : Promise.resolve({ error: t`no calibration is running` })
  }

  private update(received: CalibrationSession | null): void {
    this.updates += 1
    if (this.started !== null && received !== null && received.job_id !== this.started) {
      return
    }
    this.started = null
    const session = resolveSession(this.last, received)
    // null until the first job of this kind
    if (session === null) {
      return
    }
    const previous = this.last
    const hidden = this.dismissed && !isRunning(previous)
    if (isRunning(previous) && isFinished(session) && session.reboot_required) {
      this.view.rebootRequired()
    }
    if (isRunning(session)) {
      this.dismissed = false
    }
    // A new status supersedes an error from before it, e.g. the busy refusal of a click while the last run ended
    if (session.job_id !== previous?.job_id || session.status !== previous?.status) {
      this.error = ''
    }
    this.last = session
    this.render()
    if (hidden && isRunning(session)) {
      this.view.resume?.()
    }
    if (isRunning(previous) && session.status === CalibrationStatus.DONE) {
      this.view.succeeded?.()
    }
  }
}
