import {
  describe, expect, mock, test,
} from 'bun:test'

const request = mock()
mock.module('@/utils/api', () => ({ default: request, isBackendOffline: () => false }))

const { default: wifi } = await import('@/store/wifi')

describe('wifi store fetchRfkillStatus', () => {
  test('gets /rfkill and keeps the answer in rfkill_status', async () => {
    const status = { soft_blocked: true, hard_blocked: false }
    request.mockResolvedValueOnce({ data: status })

    expect(await wifi.fetchRfkillStatus()).toEqual(status)
    expect(wifi.rfkill_status).toEqual(status)
    expect(request.mock.calls[0][0].url).toBe('/wifi-manager/v1.0/rfkill')
  })

  test('rejects and keeps the last status when the request fails', async () => {
    const status = { soft_blocked: false, hard_blocked: false }
    wifi.setRfkillStatus(status)
    request.mockRejectedValueOnce(new Error('offline'))

    await expect(wifi.fetchRfkillStatus()).rejects.toThrow('offline')
    expect(wifi.rfkill_status).toEqual(status)
  })
})
