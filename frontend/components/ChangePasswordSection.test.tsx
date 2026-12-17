/**
 * Tests — 設定頁修改密碼（my-first-business#646）
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent } from '@testing-library/react'

const mocks = vi.hoisted(() => ({ changePassword: vi.fn() }))
vi.mock('@/lib/account', () => ({ changePassword: mocks.changePassword }))

import ChangePasswordSection from './ChangePasswordSection'

const input = (label: string) => screen.getByLabelText(label) as HTMLInputElement
const submit = () => screen.getByRole('button', { name: '更新密碼' }) as HTMLButtonElement

function fill(current: string, next: string, confirm: string) {
  fireEvent.change(input('目前的密碼'), { target: { value: current } })
  fireEvent.change(input('新密碼'), { target: { value: next } })
  fireEvent.change(input('再輸入一次新密碼'), { target: { value: confirm } })
}

beforeEach(() => {
  mocks.changePassword.mockReset()
})
afterEach(cleanup)

describe('ChangePasswordSection', () => {
  it('stays disabled until all three fields are filled', () => {
    render(<ChangePasswordSection />)
    expect(submit().disabled).toBe(true)
    fill('Old-passw0rd', 'New-passw0rd', '')
    expect(submit().disabled).toBe(true)
    fill('Old-passw0rd', 'New-passw0rd', 'New-passw0rd')
    expect(submit().disabled).toBe(false)
  })

  it('does not send when the two new passwords differ', () => {
    render(<ChangePasswordSection />)
    fill('Old-passw0rd', 'New-passw0rd', 'New-passw0rd-typo')
    fireEvent.click(submit())
    expect(screen.getByText('兩次輸入的密碼不一樣')).toBeTruthy()
    expect(mocks.changePassword).not.toHaveBeenCalled()
  })

  it('sends current and new password, shows the result and clears the fields', async () => {
    mocks.changePassword.mockResolvedValue({ message: '密碼已更新，其他裝置已登出。' })
    render(<ChangePasswordSection />)
    fill('Old-passw0rd', 'New-passw0rd', 'New-passw0rd')
    fireEvent.click(submit())
    expect(await screen.findByText('密碼已更新，其他裝置已登出。')).toBeTruthy()
    expect(mocks.changePassword).toHaveBeenCalledWith('Old-passw0rd', 'New-passw0rd')
    expect([input('目前的密碼'), input('新密碼'), input('再輸入一次新密碼')].map(i => i.value)).toEqual(['', '', ''])
  })

  it('shows the server reason and keeps what was typed', async () => {
    mocks.changePassword.mockRejectedValue(new Error('目前的密碼錯誤，密碼沒有變更'))
    render(<ChangePasswordSection />)
    fill('Wrong-passw0rd', 'New-passw0rd', 'New-passw0rd')
    fireEvent.click(submit())
    expect(await screen.findByText('目前的密碼錯誤，密碼沒有變更')).toBeTruthy()
    expect(input('新密碼').value).toBe('New-passw0rd')
    expect(submit().disabled).toBe(false)
  })
})
