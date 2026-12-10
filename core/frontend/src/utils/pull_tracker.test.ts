import { expect, test } from 'bun:test'

import PullTracker from './pull_tracker'

function setup(): { errors: string[], ready: number, tracker: PullTracker } {
  const state = { errors: [] as string[], ready: 0, tracker: undefined as unknown as PullTracker }
  state.tracker = new PullTracker(() => { state.ready += 1 }, (error) => { state.errors.push(error) })
  return state
}

test('an error line without id after progress lines reports the error', () => {
  const state = setup()
  state.tracker.digestStreamFragment(
    '{"status":"Pulling fs layer","id":"abc"}{"error":"unauthorized","errorDetail":{"message":"unauthorized"}}',
  )

  expect(state.errors).toEqual(['Error: unauthorized'])
  expect(state.ready).toBe(0)
})

test('an error line with an id still reports the error', () => {
  const state = setup()
  state.tracker.digestStreamFragment('{"id":"abc","error":"boom"}')

  expect(state.errors).toEqual(['Error: boom'])
})

test('an error line with a null errorDetail reports the error text', () => {
  const state = setup()
  state.tracker.digestStreamFragment('{"error":"unauthorized","errorDetail":null}')

  expect(state.errors).toEqual(['Error: unauthorized'])
})

test('progress lines report no error', () => {
  const state = setup()
  state.tracker.digestStreamFragment(
    '{"status":"Pulling fs layer","id":"abc"}{"status":"Downloaded newer image for x"}',
  )

  expect(state.errors).toEqual([])
  expect(state.ready).toBe(1)
})
