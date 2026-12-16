/**
 * Tests — 合成草稿頁被限流時（my-first-business#634）
 *
 * 429 時後端沒有開始合成，頁面不可卡在「生成中」，也不可默默顯示舊草稿。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react'

const mocks = vi.hoisted(() => ({ apiGet: vi.fn(), apiPost: vi.fn(), apiPatch: vi.fn(), push: vi.fn() }))

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: mocks.push }),
  useParams: () => ({ sessionId: 'sess-1' }),
}))

vi.mock('@/lib/api', async () => ({
  ApiError: (await vi.importActual<typeof import('@/lib/api')>('@/lib/api')).ApiError,
  apiGet: mocks.apiGet,
  apiPost: mocks.apiPost,
  apiPatch: mocks.apiPatch,
}))

import { ApiError } from '@/lib/api'
import SynthesizePage from './page'

const LIMIT_MSG = '合成草稿次數已達上限（每分鐘最多 3 次），請 40 秒後再試'

beforeEach(() => {
  mocks.apiGet.mockReset()
  mocks.apiPost.mockReset()
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('SynthesizePage', () => {
  it('shows the rate-limit message instead of spinning', async () => {
    mocks.apiPost.mockRejectedValue(new ApiError(LIMIT_MSG, 429, 40))
    mocks.apiGet.mockResolvedValue({ status: 'questioning' })
    render(<SynthesizePage />)
    expect(await screen.findByText(LIMIT_MSG)).toBeTruthy()
  })

  it('regenerating from a finished draft does not silently show the old draft when limited', async () => {
    mocks.apiPost.mockResolvedValueOnce({ status: 'synthesizing' })
    mocks.apiGet.mockResolvedValue({ status: 'done', draft_text: '舊的草稿' })
    render(<SynthesizePage />)
    expect(await screen.findByDisplayValue('舊的草稿')).toBeTruthy()

    mocks.apiPost.mockRejectedValueOnce(new ApiError(LIMIT_MSG, 429, 40))
    const regen = screen.getAllByRole('button').find(b => /重新|再生成|重來/.test(b.textContent ?? ''))
    expect(regen, '找不到重新生成按鈕').toBeTruthy()
    fireEvent.click(regen!)
    expect(await screen.findByText(LIMIT_MSG)).toBeTruthy()
    await new Promise(r => setTimeout(r, 50))
    expect(screen.queryByDisplayValue('舊的草稿')).toBeNull()
  })

  it('other synthesize errors keep the old behaviour (polling decides)', async () => {
    mocks.apiPost.mockRejectedValue(new ApiError('API Error: 500', 500))
    mocks.apiGet.mockResolvedValue({ status: 'done', draft_text: '草稿' })
    render(<SynthesizePage />)
    expect(await screen.findByDisplayValue('草稿')).toBeTruthy()
  })
})
