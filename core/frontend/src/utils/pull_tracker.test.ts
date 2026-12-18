import { expect, test } from 'bun:test'

import PullTracker from './pull_tracker'

test('a warning line reaches the warning callback and does not stop the pull', () => {
  const warnings: string[] = []
  const errors: string[] = []
  let ready = 0
  const tracker = new PullTracker(
    () => { ready += 1 },
    (error) => errors.push(error),
    (warning) => warnings.push(warning),
  )

  tracker.digestStreamFragment('{"warning": "Pull failed, using the local image: no route"}')

  expect(warnings).toEqual(['Pull failed, using the local image: no route'])
  expect(errors).toEqual([])
  expect(ready).toBe(0)
})
