# Test fixtures

## wilson-boat-2026-12-02.json

A snapshot of the `FitResult` that `@bluerobotics/magfit` (v0.1.0) computes for a dataflash log, not the log
itself. `wilsonBoat.test.ts` loads it and checks only the calibration plan BlueOS builds from it.

### The log

`wilson-boat-2026-12-02.bin` from UAVLogViewer (`Williangalvani/UAVLogViewer`,
`test/testlogfiles/wilson-boat-2026-12-02.bin` at `45bf1e6`). The vehicle's owner agreed to publish it.

The vehicle is an ArduRover 4.7.0 boat on a Navigator. It was never armed: it was rolled and pitched by hand
with logging while disarmed, with a GPS fix near 48.43, -123.37.

What is wrong in it:

- The calibrations of slots 1 and 2 are swapped: slot 1 (IIS2MDC, `COMPASS_DEV_ID` 1580553, external) has the
  calibration of slot 2 (MMC5983, 1245450, internal) and the other way around. Slot 3 is an external RM3100
  (1122353).
- The slot 1 orientation is wrong, it fits far better with rotation 8 (Roll180).
- The battery current is a constant -133 A while `COMPASS_MOTCT` is 2 with non-zero `COMPASS_MOT` params, so
  the logged field has motor compensation from a bogus current.

The raw log and the assertions on its fit live in the magfit-js package
([Williangalvani/magfit-js](https://github.com/Williangalvani/magfit-js)), in `src/tests/fixtures/` and
`src/tests/wilsonBoat.test.ts`.

### Regenerating the snapshot

From a magfit-js checkout at the version BlueOS depends on (currently `v0.1.0`, see `@bluerobotics/magfit` in
`core/frontend/package.json`), run the same fit as `src/tests/wilsonBoat.test.ts` and write the result over this
file:

```sh
git -C magfit-js checkout v0.1.0
cd magfit-js && bun install
cat > snapshot.ts <<'EOF'
import { computeFit } from './src/fit'
import extractFitLog from './src/fitData'
import { defaultFitOptions, partialFitOptions } from './src/selection'
import { LogReader, summarizeLog } from './src/vendor/tools/parsers/summarizeLog'

const LOG = 'wilson-boat-2026-12-02.bin'

async function fileReader(url: URL): Promise<LogReader> {
  const bytes = await (await fetch(url)).arrayBuffer()
  return { size: bytes.byteLength, read: (start, end) => Promise.resolve(bytes.slice(start, end)) }
}

const reader = await fileReader(new URL(`./src/tests/fixtures/${LOG}`, import.meta.url))
const summary = await summarizeLog(reader, LOG, { fallbackLocation: null })
if (summary === null || summary.location === null) {
  throw new Error('The log has no location')
}
const options = defaultFitOptions(summary) ?? partialFitOptions(summary)
const log = await extractFitLog(reader, 'dataflash', {})
if (options === null || log === null) {
  throw new Error('The log can not be fitted')
}
const result = computeFit(LOG, log, summary.location, options, summary.vehicle ?? null)
await Bun.write(process.argv[2], JSON.stringify(result, null, 2))
EOF
bun snapshot.ts /path/to/BlueOS/core/frontend/src/libs/magfit/tests/fixtures/wilson-boat-2026-12-02.json
```

`JSON.stringify` writes `NaN` (the `rmsError` of a failed fit candidate) as `null`; the plan does not read it.
