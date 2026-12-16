/**
 * Tests — 設定頁刪除帳號後的導頁（my-first-business#642）
 *
 * 登出清掉狀態時，「沒登入就去 /login」的效果曾搶先導頁，蓋掉 /login?deleted=1，
 * 使用者看不到「帳號已刪除」的提示。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor, act } from '@testing-library/react'
import { useSyncExternalStore } from 'react'

const mocks = vi.hoisted(() => {
  let state = { userId: 'u-1' as string | null, email: 'me@example.com' as string | null }
  const listeners = new Set<() => void>()
  return {
    push: vi.fn(),
    replace: vi.fn(),
    store: {
      get: () => state,
      set: (next: typeof state) => { state = next; listeners.forEach(l => l()) },
      subscribe: (l: () => void) => { listeners.add(l); return () => listeners.delete(l) },
    },
  }
})

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: mocks.push, replace: mocks.replace }) }))
vi.mock('@/components/Navbar', () => ({ default: () => null }))
vi.mock('@/components/DeleteAccountSection', () => ({
  default: ({ onDeleted }: { onDeleted: () => Promise<void> }) => <button onClick={() => onDeleted()}>fake-delete</button>,
}))
vi.mock('@/contexts/UserContext', () => ({
  useUser: () => {
    const s = useSyncExternalStore(mocks.store.subscribe, mocks.store.get)
    return {
      ...s,
      isLoading: false,
      logout: async () => { mocks.store.set({ userId: null, email: null }) },
    }
  },
}))

import SettingsPage from './page'

beforeEach(() => {
  mocks.push.mockReset()
  mocks.replace.mockReset()
  mocks.store.set({ userId: 'u-1', email: 'me@example.com' })
})
afterEach(cleanup)

describe('SettingsPage after deleting the account', () => {
  it('goes to the login page with the deleted notice, and nothing overrides it', async () => {
    render(<SettingsPage />)
    await act(async () => { fireEvent.click(screen.getByText('fake-delete')) })
    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith('/login?deleted=1'))
    expect(mocks.push).not.toHaveBeenCalled()
  })

  it('a plain logged-out visit still redirects to login', async () => {
    mocks.store.set({ userId: null, email: null })
    render(<SettingsPage />)
    await waitFor(() => expect(mocks.push).toHaveBeenCalledWith('/login'))
  })
})
