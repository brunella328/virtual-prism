/**
 * Tests — 登入頁顯示後端的錯誤原因（my-first-business#643）
 *
 * 帳號被暫時鎖住時後端回 429 和原因（含「忘記密碼」可以解鎖）；登入頁要原樣顯示，
 * 使用者才知道要等或去重設密碼。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent } from '@testing-library/react'

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }))

import LoginPage from './page'
import { UserProvider } from '@/contexts/UserContext'

const LOCKED = '這個帳號登入失敗次數過多，已暫時鎖住。請 15 分鐘後再試，或用「忘記密碼」重設密碼後立刻登入。'

function respond(status: number, body: unknown) {
  vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(new Response(JSON.stringify(body), { status }))))
}

function submit() {
  render(<UserProvider><LoginPage /></UserProvider>)
  fireEvent.change(screen.getByPlaceholderText('you@example.com'), { target: { value: 'me@example.com' } })
  fireEvent.change(screen.getByPlaceholderText('至少 8 個字元'), { target: { value: 'whatever-pw' } })
  fireEvent.click(screen.getByRole('button', { name: '登入' }))
}

beforeEach(() => localStorage.clear())
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('LoginPage errors', () => {
  it('shows the lockout reason from a 429', async () => {
    respond(429, { detail: LOCKED })
    submit()
    expect(await screen.findByText(LOCKED)).toBeTruthy()
    expect(screen.getByRole('link', { name: '忘記密碼？' })).toBeTruthy()
  })

  it('shows the wrong-password reason from a 401', async () => {
    respond(401, { detail: 'Email 或密碼錯誤' })
    submit()
    expect(await screen.findByText('Email 或密碼錯誤')).toBeTruthy()
  })
})
