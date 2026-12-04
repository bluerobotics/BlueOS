// The part of bun:test the magfit tests use, so they are type checked without adding bun-types
declare module 'bun:test' {
  interface Matchers<R = void> {
    not: Matchers<R>
    resolves: Matchers<Promise<void>>
    rejects: Matchers<Promise<void>>
    toBe(expected: unknown): R
    toBeCloseTo(expected: number, digits?: number): R
    toBeGreaterThan(expected: number | bigint): R
    toBeGreaterThanOrEqual(expected: number | bigint): R
    toBeLessThan(expected: number | bigint): R
    toBeLessThanOrEqual(expected: number | bigint): R
    toBeNaN(): R
    toBeNull(): R
    toBeUndefined(): R
    toContain(expected: unknown): R
    toContainEqual(expected: unknown): R
    toEqual(expected: unknown): R
    toMatch(expected: string | RegExp): R
    toMatchObject(expected: object): R
    toStartWith(expected: string): R
    toThrow(expected?: string | RegExp | Error | (new (...args: never[]) => Error)): R
  }

  interface Expect {
    (actual?: unknown): Matchers
    stringContaining(expected: string): unknown
    arrayContaining(expected: unknown[]): unknown
    stringMatching(expected: string | RegExp): unknown
  }

  type TestFn<T extends unknown[]> = (...args: T) => void | Promise<unknown>

  interface Test {
    (label: string, fn: TestFn<[]>, timeout?: number): void
    // %s in the label is replaced with the case
    each<T>(cases: readonly T[]): (label: string, fn: TestFn<T extends unknown[] ? T : [T]>) => void
  }

  export const expect: Expect
  export const test: Test
  export function describe(label: string, fn: () => void): void
}
