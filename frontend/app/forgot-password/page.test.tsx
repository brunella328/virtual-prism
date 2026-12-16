/**
 * Tests — 忘記密碼頁（my-first-business#641）
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent } from '@testing-library/react'

const mocks = vi.hoisted(() => ({ requestPasswordReset: vi.fn() }))
vi.mock('@/lib/passwordReset', () => ({ requestPasswordReset: mocks.requestPasswordReset }))

import ForgotPasswordPage from './page'

function submit(email: string) {
  fireEvent.change(screen.getByLabelText('Email'), { target: { value: email } })
  fireEvent.click(screen.getByRole('button', { name: '寄送重設信' }))
}

beforeEach(() => {
  mocks.requestPasswordReset.mockReset()
})
afterEach(cleanup)

describe('ForgotPasswordPage', () => {
  it('shows the server message after sending', async () => {
    mocks.requestPasswordReset.mockResolvedValue({ message: '如果這個 Email 有註冊，重設密碼的信已經寄出。' })
    render(<ForgotPasswordPage />)
    submit('a@example.com')
    expect(await screen.findByText('如果這個 Email 有註冊，重設密碼的信已經寄出。')).toBeTruthy()
    expect(mocks.requestPasswordReset).toHaveBeenCalledWith('a@example.com')
    expect(screen.queryByRole('button', { name: '寄送重設信' })).toBeNull()
  })

  it('shows errors and keeps the form', async () => {
    mocks.requestPasswordReset.mockImplementation(() => Promise.reject(new Error('請求過於頻繁，請稍後再試')))
    render(<ForgotPasswordPage />)
    submit('a@example.com')
    expect(await screen.findByText('請求過於頻繁，請稍後再試')).toBeTruthy()
    expect(screen.getByRole('button', { name: '寄送重設信' })).toBeTruthy()
  })
})
