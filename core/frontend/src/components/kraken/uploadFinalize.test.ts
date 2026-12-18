import { expect, test } from 'bun:test'

import applyFinalizeSuccess from '@/utils/upload_finalize'

test('a finished finalize sets the success phase first, then the success text', () => {
  const calls: string[] = []
  const target = {
    setInstallFromFilePhase: (phase: string) => calls.push(`phase=${phase}`),
    set install_from_file_status_text(text: string) {
      calls.push(`text=${text}`)
    },
  }

  applyFinalizeSuccess(target as never)

  expect(calls).toEqual(['phase=success', 'text=Extension installed successfully'])
})
