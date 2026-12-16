/**
 * Tests — 設定頁刪除帳號（my-first-business#642）
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'

const mocks = vi.hoisted(() => ({ deleteAccount: vi.fn() }))
vi.mock('@/lib/account', () => ({ deleteAccount: mocks.deleteAccount }))

import DeleteAccountSection from './DeleteAccountSection'

const submitButton = () => screen.getByRole('button', { name: '永久刪除帳號' }) as HTMLButtonElement

function openAndFill(password: string, tick: boolean) {
  fireEvent.click(screen.getByRole('button', { name: '我要刪除帳號' }))
  fireEvent.change(screen.getByLabelText('輸入密碼確認'), { target: { value: password } })
  if (tick) fireEvent.click(screen.getByLabelText('我了解刪除後無法復原'))
}

beforeEach(() => {
  mocks.deleteAccount.mockReset()
})
afterEach(cleanup)

describe('DeleteAccountSection', () => {
  it('says what will be deleted, including the backup delay', () => {
    render(<DeleteAccountSection onDeleted={vi.fn()} />)
    expect(screen.getByText(/無法復原/)).toBeTruthy()
    expect(screen.getByText(/備份中的資料會在約 2 天內/)).toBeTruthy()
  })

  it('needs both the password and the checkbox before it can be sent', () => {
    render(<DeleteAccountSection onDeleted={vi.fn()} />)
    openAndFill('', true)
    expect(submitButton().disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('輸入密碼確認'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByLabelText('我了解刪除後無法復原'))   // 取消勾選
    expect(submitButton().disabled).toBe(true)
    fireEvent.submit(submitButton().closest('form')!)
    expect(mocks.deleteAccount).not.toHaveBeenCalled()
  })

  it('sends the password and then hands over to onDeleted', async () => {
    mocks.deleteAccount.mockResolvedValue({ message: '帳號與資料已刪除' })
    const onDeleted = vi.fn()
    render(<DeleteAccountSection onDeleted={onDeleted} />)
    openAndFill('My-passw0rd', true)
    fireEvent.click(submitButton())
    await waitFor(() => expect(onDeleted).toHaveBeenCalledTimes(1))
    expect(mocks.deleteAccount).toHaveBeenCalledWith('My-passw0rd')
  })

  it('a wrong password shows the error and keeps the account', async () => {
    mocks.deleteAccount.mockRejectedValue(new Error('密碼錯誤，帳號沒有刪除'))
    const onDeleted = vi.fn()
    render(<DeleteAccountSection onDeleted={onDeleted} />)
    openAndFill('wrong', true)
    fireEvent.click(submitButton())
    expect(await screen.findByText('密碼錯誤，帳號沒有刪除')).toBeTruthy()
    expect(onDeleted).not.toHaveBeenCalled()
    expect(submitButton().disabled).toBe(false)
  })

  it('cancel closes the form and forgets the password', () => {
    render(<DeleteAccountSection onDeleted={vi.fn()} />)
    openAndFill('secret', true)
    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    fireEvent.click(screen.getByRole('button', { name: '我要刪除帳號' }))
    expect((screen.getByLabelText('輸入密碼確認') as HTMLInputElement).value).toBe('')
  })
})
