/**
 * Tests — PostSchedulePanel（my-first-business#617）
 *
 * 一般貼文之前沒有排程入口，只有聊天發文能設時間。
 * 另外要守住一句話：排程不會自動發布，畫面上必須講清楚。
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react'
import PostSchedulePanel from './PostSchedulePanel'
import { datetimeLocalToIso } from '@/lib/datetime'

// 當地時間 2026-12-15 10:00
const NOW = new Date(2026, 11, 15, 10, 0)

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

type Overrides = Partial<React.ComponentProps<typeof PostSchedulePanel>>

function setup(overrides: Overrides = {}) {
  const props = {
    scheduledAt: null,
    isScheduled: false,
    postDate: '2026-12-20',
    onSchedule: vi.fn(),
    onCancel: vi.fn(),
    ...overrides,
  }
  render(<PostSchedulePanel {...props} />)
  return props
}

const input = () => screen.getByLabelText('排程時間') as HTMLInputElement
const submit = () => screen.getByRole('button', { name: /設定排程|更新時間/ }) as HTMLButtonElement
const cancel = () => screen.queryByRole('button', { name: '取消排程' })


describe('尚未排程的貼文', () => {

  it('有時間輸入框與「設定排程」按鈕', () => {
    setup()
    expect(input().type).toBe('datetime-local')
    expect(submit().textContent).toBe('設定排程')
  })

  it('預設是貼文那天中午（當地時間）', () => {
    setup({ postDate: '2026-12-20' })
    expect(input().value).toBe('2026-12-20T12:00')
  })

  it('貼文日期已過時，預設改為明天此刻', () => {
    setup({ postDate: '2026-12-01' })
    expect(input().value).toBe('2026-12-16T10:00')
  })

  it('不能選過去：min 是現在的當地時間', () => {
    setup()
    expect(input().min).toBe('2026-12-15T10:00')
  })

  it('沒有「取消排程」', () => {
    setup()
    expect(cancel()).toBeNull()
  })

  it('送出的是帶當地時區的 ISO 時間，日期就是使用者選的那天', async () => {
    const props = setup()
    fireEvent.change(input(), { target: { value: '2026-12-21T07:30' } })
    fireEvent.click(submit())

    await waitFor(() => expect(props.onSchedule).toHaveBeenCalledTimes(1))
    const sent = (props.onSchedule as ReturnType<typeof vi.fn>).mock.calls[0][0] as string
    expect(sent).toBe(datetimeLocalToIso('2026-12-21T07:30'))
    expect(sent.slice(0, 10)).toBe('2026-12-21')
    expect(sent).toMatch(/[+-]\d{2}:\d{2}$/)
  })

  it('選了過去的時間：不能送出並顯示提示', () => {
    const props = setup()
    fireEvent.change(input(), { target: { value: '2026-12-14T09:00' } })
    expect(submit().disabled).toBe(true)
    expect(screen.getByText('請選擇未來的時間')).toBeTruthy()
    fireEvent.click(submit())
    expect(props.onSchedule).not.toHaveBeenCalled()
  })

  it('清空時間後不能送出', () => {
    setup()
    fireEvent.change(input(), { target: { value: '' } })
    expect(submit().disabled).toBe(true)
  })
})


describe('已排程的貼文', () => {
  const scheduledAt = datetimeLocalToIso('2026-12-20T07:30')

  it('顯示目前的排程時間（當地時間）', () => {
    setup({ isScheduled: true, scheduledAt })
    expect(screen.getByText('12月20日 07:30')).toBeTruthy()
    expect(input().value).toBe('2026-12-20T07:30')
  })

  it('按鈕是「更新時間」，時間沒改時不能送出', () => {
    setup({ isScheduled: true, scheduledAt })
    expect(submit().textContent).toBe('更新時間')
    expect(submit().disabled).toBe(true)
  })

  it('改時間後可以送出新的時間', async () => {
    const props = setup({ isScheduled: true, scheduledAt })
    fireEvent.change(input(), { target: { value: '2026-12-22T19:00' } })
    fireEvent.click(submit())
    await waitFor(() =>
      expect(props.onSchedule).toHaveBeenCalledWith(datetimeLocalToIso('2026-12-22T19:00'))
    )
  })

  it('可以取消排程', async () => {
    const props = setup({ isScheduled: true, scheduledAt })
    fireEvent.click(cancel()!)
    await waitFor(() => expect(props.onCancel).toHaveBeenCalledTimes(1))
    expect(props.onSchedule).not.toHaveBeenCalled()
  })

  it('舊資料用 UTC（Z）寫的時間也能正確顯示成當地時間', () => {
    const utc = new Date(2026, 11, 20, 7, 30).toISOString()
    setup({ isScheduled: true, scheduledAt: utc })
    expect(input().value).toBe('2026-12-20T07:30')
  })

  it('有殘留時間但狀態不是已排程：當成未排程', () => {
    setup({ isScheduled: false, scheduledAt })
    expect(submit().textContent).toBe('設定排程')
    expect(cancel()).toBeNull()
    expect(screen.queryByText(/已排程：/)).toBeNull()
  })
})


describe('送出期間', () => {
  it('等後端回應時按鈕停用，避免重複送出', async () => {
    let resolve!: () => void
    const onSchedule = vi.fn(() => new Promise<void>(r => { resolve = r }))
    setup({ onSchedule })

    fireEvent.click(submit())
    await waitFor(() => expect(submit().disabled).toBe(true))
    fireEvent.click(submit())
    expect(onSchedule).toHaveBeenCalledTimes(1)

    resolve()
    await waitFor(() => expect(submit().disabled).toBe(false))
  })
})


describe('不得承諾做不到的事', () => {
  // 後端沒有任何發布排程器；排程只是月曆標記。
  it('明講系統不會自動發布', () => {
    setup()
    expect(screen.getByText(/系統不會自動發布/)).toBeTruthy()
  })

  it('沒有「將自動發布」「到時間會發布」這類字眼', () => {
    setup({ isScheduled: true, scheduledAt: datetimeLocalToIso('2026-12-20T07:30') })
    const text = document.body.textContent ?? ''
    // 「不會自動發布」是允許的那一句，其餘出現「自動發布」都算承諾
    expect(text).not.toMatch(/將自動發布|(?<!不)會自動發布|自動發送|到時間會發布/)
  })
})
