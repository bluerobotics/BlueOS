import { describe, expect, test } from 'bun:test'

import { applyReasons, applyReasonText, compassBlockText } from '../applyReasons'

const DEV_ID_LINE = "Can't apply: this dive was recorded with different compasses than the ones on the vehicle now."

describe('applyReasons', () => {
  test('one line per distinct reason', () => {
    const reasons = applyReasons(['dev-id-changed', 'dev-id-changed', 'dev-id-changed'], 'dive')
    expect(reasons).toEqual([{ text: DEV_ID_LINE, error: true }])
  })

  test('the compasses not matching is the only reason, not that none is selected', () => {
    expect(applyReasons(['dev-id-changed', 'dev-id-changed', 'nothing-to-apply'], 'dive')).toEqual([
      { text: DEV_ID_LINE, error: true },
    ])
    expect(applyReasons(['nothing-to-apply'], 'dive')).toEqual([
      { text: 'No compass is selected to apply.', error: false },
    ])
  })

  test('orientation params are one reason', () => {
    // AHRS_ORIENTATION, COMPASS_ORIENT and COMPASS_EXTERN2 changed
    const reasons = applyReasons(['orientation-changed', 'orientation-changed', 'orientation-changed'], 'dive')
    expect(reasons.map(({ text }) => text)).toEqual([
      "Can't apply: the vehicle's orientation settings have changed since this dive. Record a new dive and try again.",
    ])
  })

  test('in the order they first appear, without param names', () => {
    const reasons = applyReasons([
      'armed', 'dev-id-changed', 'missing-param', 'dev-id-changed', 'armed', 'out-of-range',
    ], 'dive')
    expect(reasons.map(({ text }) => text)).toEqual([
      applyReasonText('armed', 'dive'),
      applyReasonText('dev-id-changed', 'dive'),
      applyReasonText('missing-param', 'dive'),
      applyReasonText('out-of-range', 'dive'),
    ])
    for (const { text, error } of reasons) {
      expect(text).not.toMatch(/COMPASS_|AHRS_/)
      expect(text).toStartWith("Can't apply: ")
      expect(error).toBe(true)
    }
  })

  test('waiting and choosing are not errors, nor prefixed', () => {
    const codes = ['writing', 'busy', 'location-needed', 'already-applied', 'orientation-choice'] as const
    const reasons = applyReasons([...codes], 'dive')
    for (const { text, error } of reasons) {
      expect(text).not.toContain("Can't apply")
      expect(error).toBe(false)
    }
  })

  test('plain sentences for the vehicle state and the UI', () => {
    expect(applyReasonText('armed', 'dive')).toBe("Can't apply: the vehicle is armed. Disarm it first.")
    expect(applyReasonText('reboot-pending', 'dive'))
      .toBe("Can't apply: the vehicle needs a reboot first. Reboot, then use a new dive.")
    expect(applyReasons(['compass-learn'], 'dive')).toEqual([{
      text: "Can't apply: compass learning is on and would overwrite the new calibration. "
        + 'Turn off Compass Learn first.',
      error: true,
    }])
    expect(applyReasonText('nothing-to-apply', 'dive')).toBe('No compass is selected to apply.')
    expect(applyReasonText('already-applied', 'dive')).toBe('The vehicle already has this calibration.')
    expect(applyReasons([], 'dive')).toEqual([])
  })
})

describe('compassBlockText', () => {
  test('short reasons next to a compass, without the Apply prefix or param names', () => {
    const codes = ['not-on-vehicle', 'dev-id-changed', 'no-dev-id', 'orientation-changed', 'missing-param'] as const
    for (const code of codes) {
      const text = compassBlockText(code, 'dive')
      expect(text).not.toContain("Can't apply")
      expect(text).not.toMatch(/COMPASS_|AHRS_/)
    }
    expect(compassBlockText('dev-id-changed', 'dive')).toBe("The vehicle's compasses changed since this dive.")
  })
})

describe('vehicle wording', () => {
  const NOUN_CODES = [
    'reboot-pending', 'no-dev-id', 'dev-id-changed', 'orientation-changed', 'location-needed',
  ] as const
  const BLOCK_CODES = ['not-on-vehicle', 'dev-id-changed', 'no-dev-id', 'orientation-changed'] as const

  test('a sentence per noun for the reasons about the recorded log', () => {
    for (const code of NOUN_CODES) {
      expect(applyReasonText(code, 'dive')).toContain('dive')
      expect(applyReasonText(code, 'run')).toContain('run')
      expect(applyReasonText(code, 'log')).toContain('log')
      expect(applyReasonText(code, 'run')).not.toContain('dive')
      expect(applyReasonText(code, 'log')).not.toContain('dive')
    }
    for (const code of BLOCK_CODES) {
      expect(compassBlockText(code, 'run')).toContain('run')
      expect(compassBlockText(code, 'log')).not.toContain('dive')
    }
    expect(applyReasonText('dev-id-changed', 'run'))
      .toBe("Can't apply: this run was recorded with different compasses than the ones on the vehicle now.")
  })

  test('the others are the same for every noun', () => {
    expect(applyReasonText('armed', 'run')).toBe(applyReasonText('armed', 'dive'))
    expect(compassBlockText('missing-param', 'log')).toBe(compassBlockText('missing-param', 'dive'))
  })
})
