/**
 * Tests — UserContext 啟動時向後端確認登入狀態
 *
 * Sub-task: brunella328/my-first-business#615
 *
 * localStorage 只是「上次登入的是誰」的快取，真正的登入狀態在 HttpOnly cookie。
 * 後端所有資料端點都要登入之後，cookie 過期而快取還在的使用者會看到一個
 * 每個請求都 401 的壞掉的 dashboard。這裡鎖住：啟動時先問 /api/auth/me，
 * 確認完才把 isLoading 放掉。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, cleanup, waitFor } from '@testing-library/react'

import { UserProvider, useUser, type UserContextType } from './UserContext'

const STORED = { uuid: '11111111-1111-4111-8111-111111111111', email: 'me@example.com' }

let seen: UserContextType[] = []

function Probe() {
  seen.push(useUser())
  return null
}

function renderProvider() {
  seen = []
  render(<UserProvider><Probe /></UserProvider>)
}

const latest = () => seen[seen.length - 1]

function mockMe(response: Partial<Response> | Error) {
  const fetchMock = vi.fn(() =>
    response instanceof Error ? Promise.reject(response) : Promise.resolve(response as Response),
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function rememberLogin() {
  localStorage.setItem('vp_user_id', STORED.uuid)
  localStorage.setItem('vp_email', STORED.email)
}

beforeEach(() => localStorage.clear())
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('UserProvider — 啟動時確認登入狀態', () => {
  it('沒有快取的登入資料時不打後端', async () => {
    const fetchMock = mockMe({ ok: true, status: 200 })
    renderProvider()

    await waitFor(() => expect(latest().isLoading).toBe(false))
    expect(fetchMock).not.toHaveBeenCalled()
    expect(latest().isAuthenticated).toBe(false)
  })

  it('cookie 還有效：維持登入', async () => {
    rememberLogin()
    const fetchMock = mockMe({ ok: true, status: 200, json: async () => STORED })
    renderProvider()

    await waitFor(() => expect(latest().isLoading).toBe(false))
    expect(latest().isAuthenticated).toBe(true)
    expect(latest().userId).toBe(STORED.uuid)

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toMatch(/\/api\/auth\/me$/)
    expect(init.credentials).toBe('include')   // 沒帶 cookie 就永遠是 401
  })

  it('cookie 過期（401）：清掉快取並視為未登入', async () => {
    rememberLogin()
    mockMe({ ok: false, status: 401 })
    renderProvider()

    await waitFor(() => expect(latest().isLoading).toBe(false))
    expect(latest().isAuthenticated).toBe(false)
    expect(latest().userId).toBeNull()
    expect(localStorage.getItem('vp_user_id')).toBeNull()
    expect(localStorage.getItem('vp_email')).toBeNull()
  })

  it('確認完成之前不會先宣稱已登入', async () => {
    rememberLogin()
    mockMe({ ok: false, status: 401 })
    renderProvider()

    await waitFor(() => expect(latest().isLoading).toBe(false))
    // 頁面的 guard 是「isLoading 結束後看 isAuthenticated」——
    // 任何一次 render 出現「載入完成且已登入」，頁面就會帶著失效的登入去打 API
    expect(seen.some(s => !s.isLoading && s.isAuthenticated)).toBe(false)
  })

  it('後端連不上：保留快取，不把使用者登出', async () => {
    rememberLogin()
    mockMe(new TypeError('Failed to fetch'))
    renderProvider()

    await waitFor(() => expect(latest().isLoading).toBe(false))
    expect(latest().isAuthenticated).toBe(true)
    expect(localStorage.getItem('vp_user_id')).toBe(STORED.uuid)
  })

  it('後端回 5xx：保留快取，不把使用者登出', async () => {
    rememberLogin()
    mockMe({ ok: false, status: 503 })
    renderProvider()

    await waitFor(() => expect(latest().isLoading).toBe(false))
    expect(latest().isAuthenticated).toBe(true)
  })

  it('快取裡是另一個帳號：以後端的身分為準', async () => {
    rememberLogin()
    const actual = { uuid: '22222222-2222-4222-8222-222222222222', email: 'other@example.com' }
    mockMe({ ok: true, status: 200, json: async () => actual })
    renderProvider()

    await waitFor(() => expect(latest().isLoading).toBe(false))
    expect(latest().userId).toBe(actual.uuid)
    expect(latest().email).toBe(actual.email)
    expect(localStorage.getItem('vp_user_id')).toBe(actual.uuid)
  })
})
