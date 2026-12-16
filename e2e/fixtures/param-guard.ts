// Watches the autopilot parameters around each test: a full list before and after, and every write the autopilot
// echoes in between, so a test fails on any parameter change or write it did not declare. Each echoed write is
// matched with what the frontend sent, recorded with its stack inside the page, to tell who wrote it.
// PARAM_GUARD=report only logs and attaches the diff, to survey what a test changes.
import { writeFile } from 'node:fs/promises'

import { BrowserContext, Page, TestInfo } from '@playwright/test'

import { resolveStack, showFrame, topFrames } from '@/fixtures/stack-frames'
import { expect, test as base } from '@/fixtures/vehicle'

export { expect }

export type ParamExpectation = number | { near: number, tolerance: number } | 'changed'
  | ((value: number, before: number | undefined) => boolean)
type Params = Record<string, number>
type Entry = { name: string, value: number, time: number }
type Change = { name: string, before?: number, after?: number }
type Transport = 'ws' | 'fetch' | 'xhr'
// A PARAM_SET or PARAM_REQUEST_READ as the frontend sent it, recorded in the page
interface Send {
  id: string
  type: 'PARAM_SET' | 'PARAM_REQUEST_READ'
  name: string
  value: number
  index?: number
  time: number
  stack: string
  transport: Transport
  // The page path, the frontend is a single page app
  url: string
  // Sent on a socket that was not open, the browser drops it
  dropped?: string
}
// A write or a send, ready to read: the line and what it is made of
interface Write extends Entry {
  line: string
  source: 'UI' | 'backend/autopilot'
  page?: string
  transport?: Transport
  // What the UI sent, when the autopilot stored something else
  sent?: number
  // Up to 4 frames that say who wrote, then the whole stack from the page scripts
  at?: string[]
  stack?: string[]
}

interface Recorder {
  writes: Entry[]
  gaps: { from: number, to?: number }[]
  snapshot(): Promise<Params>
}

declare global {
  interface Window {
    paramGuard: Recorder
  }
}

// Parameters that change by themselves. Only matched by name, a write to anything else is still reported
export const DEFAULT_VOLATILE: RegExp[] = [
  // Vehicle statistics, the autopilot updates STAT_RUNTIME and echoes it every 30 seconds
  /^STAT_/,
  // ArduSub (sensors.cpp) recalibrates the barometers on its own whenever it reads an altitude above 0,
  // as after a calibration, and echoes BARO*_GND_PRESS every 10 seconds
  /^BARO\d_GND_PRESS$/,
]

const enforce = process.env.PARAM_GUARD !== 'report'
// Two full lists and the time a test takes to settle, kept out of the test timeout
const GUARD_TIMEOUT = 180_000
// A by-name PARAM_REQUEST_READ is answered with the same PARAM_VALUE as a write, index 65535 included
const REPLY_WINDOW = 5_000
// The pages and the observer share the clock, the echo can be stamped a bit before the send got its own stamp
const CLOCK_SKEW = 1_000
// Unlikely names on the page globals
const SENDS_KEY = '__e2eParamGuardSends'
const SENDS_BINDING = '__e2eParamGuardSend'

// Runs in every frame of the context before its scripts, so the frontend only ever sees the wrapped methods. It wraps
// the three ways the frontend talks to mavlink2rest: the websocket, and POSTs through fetch or axios, which uses
// XMLHttpRequest. Recording never throws and never changes what is sent. Each send goes to Node at once through the
// binding, which survives navigations and closed pages, and stays in a page global the guard also reads before diffing
function installSendRecorder(key: string, binding: string): void {
  const global = window as unknown as Record<string, unknown>
  if (global[key]) {
    return
  }
  const sends: Send[] = []
  // Not enumerable, the frontend never sees it when it walks window
  Object.defineProperty(global, key, { value: sends })
  const prefix = Math.random().toString(36).slice(2)
  let count = 0

  const capture = () => {
    const limit = Error.stackTraceLimit
    // The Vue scheduler and axios add a dozen frames before the component
    Error.stackTraceLimit = 50
    const stack = new Error().stack ?? ''
    Error.stackTraceLimit = limit
    return { stack, time: Date.now() }
  }
  const record = (body: unknown, transport: Transport, dropped?: string, captured?: { stack: string, time: number }) => {
    try {
      if (typeof body !== 'string' || !body.includes('"PARAM_')) {
        return
      }
      const message = JSON.parse(body)?.message
      if (message?.type !== 'PARAM_SET' && message?.type !== 'PARAM_REQUEST_READ') {
        return
      }
      const id = message.param_id
      const send: Send = {
        id: `${prefix}-${count++}`,
        type: message.type,
        name: (Array.isArray(id) ? id.join('') : String(id ?? '')).split('\0')[0],
        value: Number(message.param_value),
        index: message.param_index,
        ...captured ?? capture(),
        transport,
        url: location.pathname,
        dropped,
      }
      sends.push(send)
      const deliver = global[binding]
      if (typeof deliver === 'function') {
        Promise.resolve(deliver(send)).catch(() => undefined)
      }
    } catch {
      // A broken recorder must not break the page, the guard still has the echo
    }
  }
  type Method = (this: any, ...args: any[]) => any
  const wrap = (owner: object, method: string, make: (original: Method) => Method) => {
    try {
      const descriptor = Object.getOwnPropertyDescriptor(owner, method)
      if (typeof descriptor?.value === 'function') {
        Object.defineProperty(owner, method, { ...descriptor, value: make(descriptor.value) })
      }
    } catch {
      // Left unwrapped, its writes show as made by the backend
    }
  }

  const states = ['connecting', 'open', 'closing', 'closed']
  wrap(WebSocket.prototype, 'send', (original) => function (this: WebSocket, ...args) {
    record(args[0], 'ws', this.readyState === WebSocket.OPEN ? undefined : `socket ${states[this.readyState]}`)
    return original.apply(this, args)
  })
  wrap(window, 'fetch', (original) => function (this: unknown, ...args) {
    try {
      const [input, init] = args
      if (init?.body !== undefined) {
        record(init.body, 'fetch')
      } else if (input instanceof Request && input.body) {
        // The body of a Request only reads asynchronously, the stack has to be taken now
        const captured = capture()
        input.clone().text().then((text) => record(text, 'fetch', undefined, captured), () => undefined)
      }
    } catch {
      // Sent anyway
    }
    return original.apply(this, args)
  })
  wrap(XMLHttpRequest.prototype, 'send', (original) => function (this: XMLHttpRequest, ...args) {
    record(args[0], 'xhr')
    return original.apply(this, args)
  })
}

// Runs inside the observer page, so the socket is the browser's own and Node needs no WebSocket
function startRecorder(): Promise<void> {
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws'
  const url = `${scheme}://${location.host}/mavlink2rest/ws/mavlink?filter=PARAM_VALUE`
  const writes: Entry[] = []
  const gaps: { from: number, to?: number }[] = []
  let socket: WebSocket | undefined
  let onList: ((index: number, count: number, name: string, value: number) => void) | undefined
  let onWrite: ((name: string, value: number) => void) | undefined
  // Function declarations are not serialized with the recorder, so this is a copy of decodeName
  const decode = (id: unknown) => (Array.isArray(id) ? id.join('') : String(id)).split('\0')[0]

  const requestList = () => {
    if (socket?.readyState !== WebSocket.OPEN) {
      return
    }
    socket.send(JSON.stringify({
      header: { system_id: 255, component_id: 0, sequence: 0 },
      message: { type: 'PARAM_REQUEST_LIST', target_system: 1, target_component: 1 },
    }))
  }

  const connect = () => new Promise<void>((resolve, reject) => {
    const opened = new WebSocket(url)
    socket = opened
    opened.onopen = () => {
      const gap = gaps.at(-1)
      if (gap && gap.to === undefined) {
        gap.to = Date.now()
      }
      resolve()
    }
    opened.onerror = () => reject(new Error(`could not connect to ${url}`))
    // Writes echoed while disconnected are lost, the gap is reported with the diff
    opened.onclose = () => {
      if (gaps.at(-1)?.to !== undefined || !gaps.length) {
        gaps.push({ from: Date.now() })
      }
      setTimeout(() => connect().catch(() => undefined), 1000)
    }
    opened.onmessage = (event) => {
      let packet
      try {
        packet = JSON.parse(String(event.data))
      } catch {
        return
      }
      const message = packet?.message
      if (message?.type !== 'PARAM_VALUE' || packet.header?.system_id !== 1 || packet.header?.component_id !== 1) {
        return
      }
      const name = decode(message.param_id)
      if (message.param_index === 65535) {
        writes.push({ name, value: message.param_value, time: Date.now() })
        onWrite?.(name, message.param_value)
      } else {
        onList?.(message.param_index, message.param_count, name, message.param_value)
      }
    }
  })

  const snapshot = () => new Promise<Params>((resolve, reject) => {
    if (onList) {
      reject(new Error('a parameter snapshot is already running'))
      return
    }
    const values = new Map<number, [string, number]>()
    const indices = new Map<string, number>()
    let count = 0
    const started = Date.now()
    let lastNew = started
    const done = (error?: Error) => {
      clearInterval(timer)
      onList = undefined
      onWrite = undefined
      if (error) {
        reject(error)
      } else {
        resolve(Object.fromEntries(values.values()))
      }
    }
    onList = (index, total, name, value) => {
      // A different count means the autopilot restarted with other parameters, start over
      if (total !== count) {
        values.clear()
        indices.clear()
        count = total
      }
      if (index >= count) {
        return
      }
      if (!values.has(index)) {
        lastNew = Date.now()
      }
      values.set(index, [name, value])
      indices.set(name, index)
      if (values.size === count) {
        done()
      }
    }
    // A write after its parameter arrived would leave the snapshot stale
    onWrite = (name, value) => {
      const index = indices.get(name)
      if (index !== undefined) {
        values.set(index, [name, value])
      }
    }
    const timer = setInterval(() => {
      if (Date.now() - started > 60_000) {
        done(new Error(`only ${values.size} of ${count || '?'} parameters arrived in 60 seconds`))
      } else if (Date.now() - lastNew > 5_000) {
        // The autopilot drops a list request while it is busy, or the stream lost some messages
        lastNew = Date.now()
        requestList()
      }
    }, 500)
    requestList()
  })

  window.paramGuard = { writes, gaps, snapshot }
  return connect()
}

function describe(expectation: ParamExpectation): string {
  if (typeof expectation === 'number') {
    return `${expectation}`
  }
  if (expectation === 'changed') {
    return 'any other value'
  }
  if (typeof expectation === 'function') {
    return expectation.name || 'a custom check'
  }
  return `${expectation.near} ± ${expectation.tolerance}`
}

// The autopilot sends float32 values widened to double
function sameValue(value: number, expected: number): boolean {
  return Math.abs(value - expected) <= 1e-4 + 1e-4 * Math.abs(expected)
}

function satisfies(expectation: ParamExpectation, after: number, before: number | undefined): boolean {
  if (typeof expectation === 'number') {
    return sameValue(after, expectation)
  }
  if (expectation === 'changed') {
    return after !== before
  }
  if (typeof expectation === 'function') {
    return expectation(after, before)
  }
  return Math.abs(after - expectation.near) <= expectation.tolerance
}

// float32 widened to double prints as 0.009999999776482582
function show(value: number | undefined): string {
  return value === undefined ? 'missing' : `${Number(value.toPrecision(7))}`
}

// The guard of each context, the binding is registered once per context and outlives a guard
const guards = new WeakMap<BrowserContext, ParamGuard>()
const recording = new WeakSet<BrowserContext>()

export class ParamGuard {
  private before: Params = {}
  private expected: Record<string, ParamExpectation> = {}
  private ignored: RegExp[] = [...DEFAULT_VOLATILE]
  private sends = new Map<string, Send>()
  private since = 0
  private verified = false

  private constructor(private context: BrowserContext, private observer: Page) {}

  static async start(context: BrowserContext): Promise<ParamGuard> {
    // The sends are taken where the frontend makes them, with their stacks. Playwright's websocket framesent and
    // request events see the same messages on the wire but not who sent them: the frontend has no worker, every frame
    // runs the init script, and the recorder notes a send on a closed socket, so they would add nothing
    if (!recording.has(context)) {
      recording.add(context)
      await context.exposeBinding(SENDS_BINDING, ({ context }, send: Send) => guards.get(context)?.receive(send))
      const args = [SENDS_KEY, SENDS_BINDING].map((arg) => JSON.stringify(arg)).join(', ')
      // Named, so its own frames are easy to tell from the frontend's
      await context.addInitScript({ content: `(${installSendRecorder})(${args})\n//# sourceURL=param-guard-sends.js` })
    }
    const observer = await context.newPage()
    // A tiny same-origin JSON, the socket needs the origin but not the frontend
    await observer.goto('/version-chooser/v1.0/version/current')
    await observer.evaluate(startRecorder)
    const guard = new ParamGuard(context, observer)
    guards.set(context, guard)
    return guard
  }

  private receive(send: Send): void {
    this.sends.set(send.id, send)
  }

  // The binding already brought most of them, a send made before the binding was ready only sits in its page
  private async collect(): Promise<Send[]> {
    const frames = this.context.pages().filter((page) => page !== this.observer && !page.isClosed())
      .flatMap((page) => page.frames())
    const lists = await Promise.all(frames.map((frame) => Promise.race([
      frame.evaluate((key) => (window as unknown as Record<string, Send[] | undefined>)[key] ?? [], SENDS_KEY),
      new Promise<Send[]>((resolve) => setTimeout(() => resolve([]), 5_000)),
    ]).catch(() => [] as Send[])))
    lists.flat().forEach((send) => this.receive(send))
    return [...this.sends.values()].filter(({ time }) => time >= this.since).sort((a, b) => a.time - b.time)
  }

  async snapshot(): Promise<Params> {
    return this.observer.evaluate(() => window.paramGuard.snapshot())
  }

  async baseline(): Promise<void> {
    this.since = Date.now()
    await this.observer.evaluate(() => {
      window.paramGuard.writes.length = 0
      window.paramGuard.gaps.length = 0
    })
    this.before = await this.snapshot()
  }

  expect(changes: Record<string, ParamExpectation>): void {
    Object.assign(this.expected, changes)
  }

  ignore(...patterns: RegExp[]): void {
    this.ignored.push(...patterns)
  }

  private skipped(name: string): boolean {
    return name in this.expected || this.ignored.some((pattern) => pattern.test(name))
  }

  // SERVO9_FUNCTION = 181 (UI /vehicle/setup/configure/lights, ws) at setLights (lights.vue:119) <- watch ...
  private async attribute(entry: Entry, send?: Send): Promise<Write> {
    if (!send) {
      return { line: `${entry.name} = ${show(entry.value)} (backend/autopilot)`, ...entry, source: 'backend/autopilot' }
    }
    const stack = await resolveStack(this.context.request, send.stack).catch(() => [])
    const at = topFrames(stack).map((frame) => showFrame(frame))
    const sent = sameValue(send.value, entry.value) ? undefined : send.value
    const details = [`UI ${send.url}`, send.transport, sent === undefined ? '' : `sent ${show(sent)}`, send.dropped ?? '']
      .filter(Boolean).join(', ')
    return {
      line: `${entry.name} = ${show(entry.value)} (${details})${at.length ? ` at ${at.join(' <- ')}` : ', no frontend frame'}`,
      ...entry,
      source: 'UI',
      page: send.url,
      transport: send.transport,
      sent,
      at,
      stack: stack.map((frame) => showFrame(frame, true)),
    }
  }

  async diff() {
    const after = await this.snapshot()
    const { writes: echoes, gaps } = await this.observer.evaluate(() => {
      const { writes, gaps } = window.paramGuard
      return { writes, gaps }
    })
    const sends = await this.collect()
    const uiWrites = sends.filter(({ type }) => type === 'PARAM_SET')
    const uiReads = sends.filter(({ type, index }) => type === 'PARAM_REQUEST_READ'
      && (index === undefined || index < 0 || index === 65535))
    const before = this.before

    // Pairs each echo with what the UI sent just before it, a UI write first, then a read by name. The echo says
    // whether a write happened, a send only says who asked for it
    const pair = (candidates: Send[], echo: Entry, used: Set<Send>) => {
      const near = candidates.filter((send) => !used.has(send) && !send.dropped && send.name === echo.name
        && echo.time - send.time >= -CLOCK_SKEW && echo.time - send.time <= REPLY_WINDOW)
      const found = near.find((send) => sameValue(send.value, echo.value)) ?? near[0]
      if (found) {
        used.add(found)
      }
      return found
    }
    const usedWrites = new Set<Send>()
    const usedReads = new Set<Send>()
    const writes: Write[] = []
    const readReplies: Entry[] = []
    for (const echo of echoes) {
      const send = pair(uiWrites, echo, usedWrites)
      if (!send && pair(uiReads, echo, usedReads)) {
        readReplies.push(echo)
      } else {
        writes.push(await this.attribute(echo, send))
      }
    }
    const unechoed = await Promise.all(uiWrites.filter((send) => !usedWrites.has(send))
      .map(async (send) => ({ ...await this.attribute(send, send), counted: !this.skipped(send.name) })))

    const names = [...new Set([...Object.keys(before), ...Object.keys(after)])].sort()
    const changes: Change[] = names.filter((name) => before[name] !== after[name])
      .map((name) => ({ name, before: before[name], after: after[name] }))
    const expected = Object.entries(this.expected).map(([name, expectation]) => {
      const value = after[name]
      const ok = value !== undefined && satisfies(expectation, value, before[name])
      return { name, before: before[name], after: value, expected: describe(expectation), ok }
    })
    const reported = changes.filter(({ name }) => !this.skipped(name))
    return {
      mode: enforce ? 'enforce' : 'report',
      parameters: { before: Object.keys(before).length, after: Object.keys(after).length },
      expected,
      unexpectedChanges: reported.filter(({ before, after }) => before !== undefined && after !== undefined),
      unexpectedWrites: writes.filter(({ name }) => !this.skipped(name)).map(({ line }) => line),
      // Sent by the UI without an echo, only a problem for a parameter the test does not expect
      uiSentNoEcho: unechoed,
      appeared: reported.filter(({ before }) => before === undefined),
      disappeared: reported.filter(({ after }) => after === undefined),
      ignoredChanges: changes.filter(({ name }) => !(name in this.expected) && this.skipped(name)),
      ignored: this.ignored.map(String),
      writes,
      readReplies,
      uiReads: uiReads.map(({ name, time, url, transport }) => ({ name, time, page: url, transport })),
      gaps,
    }
  }

  private static format(diff: Awaited<ReturnType<ParamGuard['diff']>>): { problems: number, text: string } {
    const change = ({ name, before, after }: Change) => `${name}: ${show(before)} -> ${show(after)}`
    const time = (at?: number) => at ? new Date(at).toISOString() : 'the end'
    const sections: [string, string[]][] = [
      ['EXPECTED CHANGES MISSING OR WRONG', diff.expected.filter(({ ok }) => !ok)
        .map((expected) => `${change(expected)}, expected ${expected.expected}`)],
      ['UNEXPECTED CHANGES', diff.unexpectedChanges.map(change)],
      ['UNEXPECTED WRITES', diff.unexpectedWrites],
      ['APPEARED', diff.appeared.map(({ name, after }) => `${name} = ${show(after)}`)],
      ['DISAPPEARED', diff.disappeared.map(({ name, before }) => `${name} = ${show(before)}`)],
      ['RECORDER DISCONNECTED, WRITES MAY BE MISSING', diff.gaps.map(({ from, to }) => `${time(from)} to ${time(to)}`)],
    ]
    const unechoed = diff.uiSentNoEcho
    const problems = sections.reduce((sum, [, lines]) => sum + lines.length, 0)
      + unechoed.filter(({ counted }) => counted).length
    const ok = diff.expected.filter(({ ok }) => ok).map((expected) => `${change(expected)} (${expected.expected})`)
    const replies = [...new Set(diff.readReplies.map(({ name }) => name))].join(', ')
    const expected = new Set(diff.expected.map(({ name }) => name))
    const info: [string, string[]][] = [
      ['UI SENT, NO ECHO SEEN', unechoed
        .map(({ line, counted }) => counted ? line : `${line}, expected or ignored so only a warning`)],
      ['EXPECTED CHANGES OK', ok],
      ['EXPECTED WRITES', diff.writes.filter(({ name }) => expected.has(name)).map(({ line }) => line)],
      ['UI READS BY NAME, NOT COUNTED AS WRITES', replies ? [replies] : []],
    ]
    const text = [...sections, ...info]
      .filter(([, lines]) => lines.length)
      .map(([title, lines]) => [title, ...lines.map((line) => `  ${line}`)].join('\n'))
      .join('\n')
    return { problems, text }
  }

  // Also a file in the test results, the list reporter alone keeps no attachment
  private static async attach(testInfo: TestInfo, diff: object): Promise<void> {
    const path = testInfo.outputPath('param-diff.json')
    await writeFile(path, JSON.stringify(diff, null, 2))
    await testInfo.attach('param-diff', { path, contentType: 'application/json' })
  }

  async verify(testInfo: TestInfo = test.info()): Promise<void> {
    this.verified = true
    const diff = await this.diff()
    await ParamGuard.attach(testInfo, diff)
    const { problems, text } = ParamGuard.format(diff)
    if (!enforce) {
      console.log(`[param-guard] ${testInfo.titlePath.slice(1).join(' > ')}\n${text || '  no parameter changes'}`)
      return
    }
    if (problems) {
      throw new Error(`Parameter guard found ${problems} problem${problems > 1 ? 's' : ''}:\n${text}`)
    }
  }

  async finish(testInfo: TestInfo): Promise<void> {
    try {
      if (this.verified || testInfo.status === 'skipped') {
        return
      }
      if (testInfo.status === testInfo.expectedStatus) {
        await this.verify(testInfo)
        return
      }
      // The test already failed, a guard error on top would hide the real one
      const diff = await this.diff().catch((error: Error) => ({ error: error.message }))
      await ParamGuard.attach(testInfo, diff)
    } finally {
      await this.observer.close()
    }
  }
}

export const test = base.extend<{ params: ParamGuard }>({
  params: [async ({ context }, use, testInfo) => {
    const guard = await ParamGuard.start(context)
    await guard.baseline()
    await use(guard)
    await guard.finish(testInfo)
  }, { auto: true, timeout: GUARD_TIMEOUT }],
})
