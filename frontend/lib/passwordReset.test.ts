/**
 * Tests — 忘記密碼／重設密碼 API（my-first-business#641）
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { requestPasswordReset, resetPassword, validateNewPassword } from './passwordReset'

function respond(status: number, body?: unknown) {
  const fetchMock = vi.fn(() => Promise.resolve(new Response(body === undefined ? null : JSON.stringify(body), { status })))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => vi.unstubAllGlobals())

describe('requestPasswordReset', () => {
  it('posts the email and returns the server message', async () => {
    const f = respond(200, { message: '如果這個 Email 有註冊…' })
    await expect(requestPasswordReset('a@example.com')).resolves.toEqual({ message: '如果這個 Email 有註冊…' })
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toMatch(/\/api\/auth\/forgot-password$/)
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body as string)).toEqual({ email: 'a@example.com' })
  })

  it('shows the 429 message from the server', async () => {
    respond(429, { error: 'rate_limit_exceeded', detail: '請求過於頻繁，請稍後再試' })
    await expect(requestPasswordReset('a@example.com')).rejects.toThrow('請求過於頻繁，請稍後再試')
  })

  it('a 422 (detail is a list) becomes a readable message', async () => {
    respond(422, { detail: [{ msg: 'value is not a valid email address' }] })
    await expect(requestPasswordReset('bad')).rejects.toThrow('申請失敗，請確認 Email 格式後再試')
  })

  it('a network failure becomes a readable message', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new TypeError('Failed to fetch'))))
    await expect(requestPasswordReset('a@example.com')).rejects.toThrow('連線失敗')
  })
})

describe('resetPassword', () => {
  it('posts token and password', async () => {
    const f = respond(200, { message: '密碼已更新，請用新密碼登入。' })
    await resetPassword('tok', 'New-passw0rd')
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toMatch(/\/api\/auth\/reset-password$/)
    expect(JSON.parse(init.body as string)).toEqual({ token: 'tok', password: 'New-passw0rd' })
  })

  it('shows the expired-link message from the server', async () => {
    respond(400, { detail: '重設連結無效或已過期，請重新申請' })
    await expect(resetPassword('tok', 'New-passw0rd')).rejects.toThrow('重設連結無效或已過期')
  })

  it('an error without a body falls back to a generic message', async () => {
    respond(500)
    await expect(resetPassword('tok', 'New-passw0rd')).rejects.toThrow('重設失敗，請稍後再試')
  })
})

describe('validateNewPassword', () => {
  it.each([
    ['short', 'short', '密碼至少需要 8 個字元'],
    ['Long-enough1', 'Different-1', '兩次輸入的密碼不一樣'],
    ['Long-enough1', 'Long-enough1', null],
  ])('%s / %s', (pw, confirm, expected) => {
    expect(validateNewPassword(pw, confirm)).toBe(expected)
  })
})
