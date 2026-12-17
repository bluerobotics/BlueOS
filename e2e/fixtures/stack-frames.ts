// Turns a stack captured in the frontend into readable frames. The frontend is a production build, its scripts point
// to source maps with the original sources, so frames show the original file, line and enclosing function. A script
// without a map keeps its minified frame.
import { APIRequestContext } from '@playwright/test'

export interface Frame {
  // The original function, or the minified one when the script has no map
  function?: string
  file: string
  line: number
  column: number
  mapped: boolean
}

interface SourceMap {
  sources: string[]
  contents: (string[] | undefined)[]
  // Per generated line, five numbers per segment: generated column, source, line, column and name, -1 when missing
  lines: number[][]
}

// V8 frames, only the ones from a page script: the recorder's own frames and native ones have no http URL
const FRAME = /^\s*at (?:async )?(?:(.+?) \()?(https?:\/\/[^\s()]+?):(\d+):(\d+)\)?\s*$/

// Plumbing between a component and the socket, the frames above it say who wrote
const PLUMBING = [/node_modules\//, /^vite\//, /libs\/MAVLink2Rest\//]

const BASE64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
const DIGITS = new Map([...BASE64].map((char, index) => [char.charCodeAt(0), index]))

// One per script for the whole run, a map is several megabytes
const maps = new Map<string, Promise<SourceMap | undefined>>()

function decodeMappings(mappings: string): number[][] {
  const lines: number[][] = []
  let segments: number[] = []
  let fields: number[] = []
  let [generated, source, line, column, name] = [0, 0, 0, 0, 0]
  let [value, scale] = [0, 1]
  const endSegment = () => {
    if (!fields.length) {
      return
    }
    generated += fields[0]
    if (fields.length >= 4) {
      source += fields[1]
      line += fields[2]
      column += fields[3]
    }
    if (fields.length >= 5) {
      name += fields[4]
    }
    segments.push(generated, fields.length >= 4 ? source : -1, line, column, fields.length >= 5 ? name : -1)
    fields = []
  }
  for (let index = 0; index < mappings.length; index++) {
    const char = mappings.charCodeAt(index)
    if (char === 44) {
      endSegment()
    } else if (char === 59) {
      endSegment()
      lines.push(segments)
      segments = []
      generated = 0
    } else {
      const digit = DIGITS.get(char) ?? 0
      value += (digit & 31) * scale
      if (digit & 32) {
        scale *= 32
      } else {
        // The lowest bit is the sign
        fields.push(value % 2 ? -Math.floor(value / 2) : value / 2)
        value = 0
        scale = 1
      }
    }
  }
  endSegment()
  lines.push(segments)
  return lines
}

async function fetchMap(request: APIRequestContext, scriptUrl: string): Promise<SourceMap | undefined> {
  const script = await request.get(scriptUrl)
  if (!script.ok()) {
    return undefined
  }
  const comment = (await script.text()).slice(-2000).match(/\/\/[#@] sourceMappingURL=([^\s'"]+)\s*$/)
  if (!comment) {
    return undefined
  }
  const response = await request.get(new URL(comment[1], scriptUrl).href)
  if (!response.ok()) {
    return undefined
  }
  const raw = await response.json()
  if (typeof raw?.mappings !== 'string' || !Array.isArray(raw.sources)) {
    return undefined
  }
  return {
    sources: raw.sources.map((source: string) => source.replace(/^(\.\.\/)+/, '')),
    contents: (raw.sourcesContent ?? []).map((content: string | null) => content?.split('\n')),
    lines: decodeMappings(raw.mappings),
  }
}

function loadMap(request: APIRequestContext, scriptUrl: string): Promise<SourceMap | undefined> {
  let map = maps.get(scriptUrl)
  if (!map) {
    map = fetchMap(request, scriptUrl).catch(() => undefined)
    maps.set(scriptUrl, map)
  }
  return map
}

const indent = (line: string) => line.length - line.trimStart().length
const KEYWORDS = new Set(['if', 'for', 'while', 'switch', 'catch', 'return', 'function', 'with', 'else'])

function definedName(line: string): string | undefined {
  const patterns = [
    /\bfunction\s*\*?\s*([$\w]+)\s*\(/,
    /([$\w]+)\s*[:=]\s*(?:async\s+)?function\b/,
    /([$\w]+)\s*[:=]\s*(?:async\s+)?(?:\([^)]*\)|[$\w]+)\s*(?::\s*[^=]+?)?=>/,
  ]
  for (const pattern of patterns) {
    const name = line.match(pattern)?.[1]
    if (name && !KEYWORDS.has(name)) {
      return name
    }
  }
  // Method shorthand, as in Vue options and classes. A call with a callback, like setTimeout(() => {, is not one
  if (/=>|\bfunction\b/.test(line)) {
    return undefined
  }
  const method = line.match(/^\s*(?:(?:async|static|public|private|protected|get|set)\s+)*(?:'([^']+)'|"([^"]+)"|([$\w]+))\s*\(.*\)\s*(?::[^{]+)?\{\s*$/)
  const name = method?.[1] ?? method?.[2] ?? method?.[3]
  return name && !KEYWORDS.has(name) ? name : undefined
}

// The closest definition that encloses the line, the line itself included: indented less than every line between
// them. Inside a Vue watch or computed block the name gets that prefix, a watcher is named after what it watches
function enclosingFunction(lines: string[], target: number): string | undefined {
  let lowest = Infinity
  for (let index = Math.min(target, lines.length - 1); index >= 0; index--) {
    const line = lines[index]
    if (!line.trim()) {
      continue
    }
    const name = indent(line) < lowest ? definedName(line) : undefined
    if (name) {
      const parent = lines.slice(0, index).reverse().find((above) => above.trim() && indent(above) < indent(line))
      const group = parent?.match(/^\s*(watch|computed)\s*:\s*\{/)?.[1]
      return group ? `${group} ${name}` : name
    }
    lowest = Math.min(lowest, indent(line))
  }
  return undefined
}

async function resolve(request: APIRequestContext, name: string | undefined, url: string, line: number, column: number)
  : Promise<Frame> {
  const minified: Frame = { function: name, file: new URL(url).pathname, line, column, mapped: false }
  const map = await loadMap(request, url)
  const segments = map?.lines[line - 1]
  if (!map || !segments) {
    return minified
  }
  // The last segment at or before the column, V8 counts from 1 and maps from 0
  let found = -1
  for (let low = 0, high = segments.length / 5 - 1; low <= high;) {
    const middle = (low + high) >> 1
    if (segments[middle * 5] <= column - 1) {
      found = middle
      low = middle + 1
    } else {
      high = middle - 1
    }
  }
  const source = found < 0 ? -1 : segments[found * 5 + 1]
  if (source < 0) {
    return minified
  }
  const original = segments[found * 5 + 2]
  const content = map.contents[source]
  return {
    function: content ? enclosingFunction(content, original) : undefined,
    file: map.sources[source],
    line: original + 1,
    column: segments[found * 5 + 3] + 1,
    mapped: true,
  }
}

export async function resolveStack(request: APIRequestContext, stack: string): Promise<Frame[]> {
  const frames = stack.split('\n').map((line) => line.match(FRAME)).filter((match) => match !== null)
  return Promise.all(frames.map(([, name, url, line, column]) => resolve(request, name, url, Number(line), Number(column))
    .catch(() => ({ function: name, file: url, line: Number(line), column: Number(column), mapped: false }))))
}

// The frames that say who wrote, without the libraries and the MAVLink plumbing. All of them when nothing else is left
export function topFrames(frames: Frame[], count = 4): Frame[] {
  const meaningful = frames.filter((frame) => !PLUMBING.some((pattern) => pattern.test(frame.file)))
  return (meaningful.length ? meaningful : frames).slice(0, count)
}

// setLights (lights.vue:123), index files keep their folder to stay distinct
export function showFrame(frame: Frame, fullPath = false): string {
  const parts = frame.file.split('/')
  const short = /^index\./.test(parts.at(-1) ?? '') ? parts.slice(-2).join('/') : parts.at(-1)
  // A minified script is one long line, only the column tells where
  const where = fullPath || !frame.mapped ? `${fullPath ? frame.file : short}:${frame.line}:${frame.column}`
    : `${short}:${frame.line}`
  return frame.function ? `${frame.function} (${where})` : where
}
