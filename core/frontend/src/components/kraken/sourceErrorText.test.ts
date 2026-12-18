import { expect, test } from 'bun:test'

import sourceErrorText from './sourceErrorText'

const detail = 'Manifest source with name [x] and url [y] already exists'
const prefix = 'Unable to add manifest source'

function refused(status: number, data: unknown): Error {
  return Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data } })
}

test('shows the detail of a refused source', () => {
  expect(sourceErrorText(prefix, refused(409, { detail }))).toBe(`${prefix}: ${detail}`)
})

test.each([
  ['a list', [{ msg: 'field required' }]],
  ['an empty string', ''],
  ['no detail', {}],
])('keeps the error text when the detail is %s', (_, data) => {
  const error = refused(422, { detail: data })
  expect(sourceErrorText(prefix, error)).toBe(`${prefix}: ${error}`)
})

test('keeps the error text when the answer is not an object', () => {
  const error = refused(500, 'Internal Server Error')
  expect(sourceErrorText(prefix, error)).toBe(`${prefix}: ${error}`)
})

test('keeps the error text when the error has no response', () => {
  expect(sourceErrorText(prefix, new Error('Network Error'))).toBe(`${prefix}: Error: Network Error`)
})
