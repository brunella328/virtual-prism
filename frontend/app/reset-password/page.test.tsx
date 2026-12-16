/**
 * Tests — 重設密碼頁（my-first-business#641）
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent } from '@testing-library/react'

const mocks = vi.hoisted(() => ({ token: 'tok-123' as string | null, resetPassword: vi.fn() }))

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(mocks.token === null ? '' : `token=${mocks.token}`),
}))

vi.mock('@/lib/passwordReset', async () => ({
  ...(await vi.importActual<typeof import('@/lib/passwordReset')>('@/lib/passwordReset')),
  resetPassword: mocks.resetPassword,
}))

import ResetPasswordPage from './page'

function fill(pw: string, confirm: string) {
  fireEvent.change(screen.getByLabelText('新密碼'), { target: { value: pw } })
  fireEvent.change(screen.getByLabelText('再輸入一次'), { target: { value: confirm } })
  fireEvent.click(screen.getByRole('button', { name: '更新密碼' }))
}

beforeEach(() => {
  mocks.token = 'tok-123'
  mocks.resetPassword.mockReset()
})
afterEach(cleanup)

describe('ResetPasswordPage', () => {
  it('sends the token from the link with the new password, then points to login', async () => {
    mocks.resetPassword.mockResolvedValue({ message: '密碼已更新，請用新密碼登入。' })
    render(<ResetPasswordPage />)
    fill('New-passw0rd', 'New-passw0rd')
    expect(await screen.findByText('密碼已更新，請用新密碼登入。')).toBeTruthy()
    expect(mocks.resetPassword).toHaveBeenCalledWith('tok-123', 'New-passw0rd')
    expect(screen.getByRole('link', { name: '前往登入' }).getAttribute('href')).toBe('/login')
    expect(screen.getByText(/其他裝置上的登入都已登出/)).toBeTruthy()
  })

  it('checks the password before sending', () => {
    render(<ResetPasswordPage />)
    fill('short', 'short')
    expect(screen.getByText('密碼至少需要 8 個字元')).toBeTruthy()
    fill('New-passw0rd', 'Typo-passw0rd')
    expect(screen.getByText('兩次輸入的密碼不一樣')).toBeTruthy()
    expect(mocks.resetPassword).not.toHaveBeenCalled()
  })

  it('an expired link offers to request a new one', async () => {
    mocks.resetPassword.mockRejectedValue(new Error('重設連結無效或已過期，請重新申請'))
    render(<ResetPasswordPage />)
    fill('New-passw0rd', 'New-passw0rd')
    expect(await screen.findByText(/重設連結無效或已過期/)).toBeTruthy()
    expect(screen.getByRole('link', { name: '重新申請' }).getAttribute('href')).toBe('/forgot-password')
  })

  it('a link without a token does not show the form', () => {
    mocks.token = null
    render(<ResetPasswordPage />)
    expect(screen.getByText('重設連結不完整')).toBeTruthy()
    expect(screen.queryByLabelText('新密碼')).toBeNull()
  })
})
