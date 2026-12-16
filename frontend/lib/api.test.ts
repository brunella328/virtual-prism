/**
 * Tests — API 錯誤訊息（my-first-business#634）
 *
 * 429 時後端的 detail 是給使用者看的中文（動作、上限、要等多久），要原樣顯示；
 * 其他錯誤維持 "API Error: <status>"。
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { ApiError, apiPost, errorFromResponse } from './api'

function res(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(typeof body === 'string' ? body : JSON.stringify(body), { status, headers })
}

describe('errorFromResponse', () => {
  it('429 uses the backend detail and Retry-After', async () => {
    const err = await errorFromResponse(
      res(429, { detail: '一鍵重繪次數已達上限（每分鐘最多 3 次），請 40 秒後再試' }, { 'Retry-After': '40' }),
    )
    expect(err).toBeInstanceOf(ApiError)
    expect(err.message).toBe('一鍵重繪次數已達上限（每分鐘最多 3 次），請 40 秒後再試')
    expect(err.status).toBe(429)
    expect(err.retryAfter).toBe(40)
  })

  it('429 without a usable detail still explains itself', async () => {
    expect((await errorFromResponse(res(429, 'Too Many Requests'))).message).toBe('操作太頻繁，請稍後再試')
    expect((await errorFromResponse(res(429, { detail: { error: 'x' } }))).message).toBe('操作太頻繁，請稍後再試')
  })

  it('other errors keep the status-code message', async () => {
    const err = await errorFromResponse(res(500, { detail: 'boom' }))
    expect(err.message).toBe('API Error: 500')
    expect(err.status).toBe(500)
    expect(err.retryAfter).toBeUndefined()
  })
})

describe('api helpers', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('apiPost rejects with the 429 message', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => res(429, { detail: '建立聊天次數已達上限（每天最多 30 次），請 3 小時後再試' })))
    await expect(apiPost('/api/chat-sessions', {})).rejects.toMatchObject({
      status: 429,
      message: '建立聊天次數已達上限（每天最多 30 次），請 3 小時後再試',
    })
  })

  it('apiPost still returns JSON on success', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => res(200, { ok: true })))
    await expect(apiPost('/x', {})).resolves.toEqual({ ok: true })
  })
})
