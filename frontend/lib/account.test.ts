/**
 * Tests — 刪除帳號 API（my-first-business#642）
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { changePassword, deleteAccount } from './account'

afterEach(() => vi.unstubAllGlobals())

describe('deleteAccount', () => {
  it('posts the password with the login cookie', async () => {
    const f = vi.fn(() => Promise.resolve(new Response(JSON.stringify({ message: '帳號與資料已刪除' }), { status: 200 })))
    vi.stubGlobal('fetch', f)
    await expect(deleteAccount('pw')).resolves.toEqual({ message: '帳號與資料已刪除' })
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toMatch(/\/api\/auth\/delete-account$/)
    expect(init.credentials).toBe('include')
    expect(JSON.parse(init.body as string)).toEqual({ password: 'pw' })
  })

  it('shows the server reason on failure', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(new Response(JSON.stringify({ detail: '密碼錯誤，帳號沒有刪除' }), { status: 403 }))))
    await expect(deleteAccount('x')).rejects.toThrow('密碼錯誤，帳號沒有刪除')
  })
})

describe('changePassword', () => {
  it('posts both passwords with the login cookie', async () => {
    const f = vi.fn(() => Promise.resolve(new Response(JSON.stringify({ message: 'ok' }), { status: 200 })))
    vi.stubGlobal('fetch', f)
    await changePassword('old', 'new')
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toMatch(/\/api\/auth\/change-password$/)
    expect(init.credentials).toBe('include')
    expect(JSON.parse(init.body as string)).toEqual({ current_password: 'old', new_password: 'new' })
  })
})
