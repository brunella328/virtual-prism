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
    mocks.apiGet.mockResolvedValueOnce({ status: 'questioning' }).mockResolvedValue({ status: 'done', draft_text: '草稿' })
    render(<SynthesizePage />)
    expect(await screen.findByDisplayValue('草稿', {}, { timeout: 4000 })).toBeTruthy()
  }, 8000)
})

// ── #636：載入時先看狀態、失敗可重試、卡住會逾時 ─────────────────────────────

const regenButton = () => screen.getAllByRole('button').find(b => /重新生成/.test(b.textContent ?? ''))

describe('SynthesizePage on load (#636)', () => {
  it('a finished draft is shown without synthesizing again', async () => {
    mocks.apiGet.mockResolvedValue({ status: 'done', draft_text: '已經好的草稿' })
    render(<SynthesizePage />)
    expect(await screen.findByDisplayValue('已經好的草稿')).toBeTruthy()
    expect(mocks.apiPost).not.toHaveBeenCalled()
  })

  it('a synthesis already running is waited for, not triggered twice', async () => {
    mocks.apiGet.mockResolvedValueOnce({ status: 'synthesizing' }).mockResolvedValue({ status: 'done', draft_text: '跑完的草稿' })
    render(<SynthesizePage />)
    expect(await screen.findByDisplayValue('跑完的草稿', {}, { timeout: 4000 })).toBeTruthy()
    expect(mocks.apiPost).not.toHaveBeenCalled()
  }, 8000)

  it('a fresh session triggers synthesis once', async () => {
    mocks.apiPost.mockResolvedValue({ status: 'synthesizing' })
    mocks.apiGet.mockResolvedValue({ status: 'questioning' })
    render(<SynthesizePage />)
    await waitFor(() => expect(mocks.apiPost).toHaveBeenCalledTimes(1))
    expect(mocks.apiPost).toHaveBeenCalledWith('/api/chat-sessions/sess-1/synthesize', {})
  })

  it('a failed synthesis shows the error, and 重新生成 actually retries', async () => {
    mocks.apiGet.mockResolvedValue({ status: 'error', error_message: 'AI 生成失敗，請重試' })
    render(<SynthesizePage />)
    expect(await screen.findByText('AI 生成失敗，請重試')).toBeTruthy()
    expect(mocks.apiPost).not.toHaveBeenCalled()

    mocks.apiPost.mockResolvedValue({ status: 'synthesizing' })
    fireEvent.click(regenButton()!)
    await waitFor(() => expect(mocks.apiPost).toHaveBeenCalledTimes(1))
    expect(await screen.findByText(/AI 正在為你整理思路/)).toBeTruthy()
  })

  it('polling gives up after the timeout and offers a retry', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    mocks.apiGet.mockResolvedValue({ status: 'synthesizing' })
    render(<SynthesizePage />)
    await vi.advanceTimersByTimeAsync(10_000)
    expect(screen.queryByText(/生成時間過長/)).toBeNull()
    await vi.advanceTimersByTimeAsync(200_000)
    expect(await screen.findByText(/生成時間過長，請重新生成/)).toBeTruthy()
    expect(regenButton()).toBeTruthy()
  })
})
