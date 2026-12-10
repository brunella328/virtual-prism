/**
 * Tests — AddPostModal
 *
 * Epic:     brunella328/virtual-prism#4（聊天發文）
 * Sub-task: brunella328/my-first-business#593 — AC1 入口
 *
 * 聊天發文入口以外的 case 是迴歸測試：確認加入口沒有動到原本的生成流程。
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, fireEvent, cleanup } from '@testing-library/react'
import AddPostModal from './AddPostModal'

afterEach(cleanup)

type Overrides = Partial<React.ComponentProps<typeof AddPostModal>>

function setup(overrides: Overrides = {}) {
  const props = {
    date: '2026-12-20',
    onConfirm: vi.fn(),
    onCancel: vi.fn(),
    loading: false,
    ...overrides,
  }
  render(<AddPostModal {...props} />)
  return props
}

const chatEntry = () => screen.queryByRole('button', { name: /聊天發文/ })


describe('聊天發文入口（AC1）', () => {

  it('傳入 onChatPost 時顯示入口', () => {
    setup({ onChatPost: vi.fn() })
    expect(chatEntry()).toBeTruthy()
  })

  it('入口說明不出圖、走 AI 問答', () => {
    setup({ onChatPost: vi.fn() })
    expect(chatEntry()!.textContent).toContain('不出圖')
    expect(chatEntry()!.textContent).toContain('AI 問答')
  })

  it('點擊呼叫 onChatPost', () => {
    const onChatPost = vi.fn()
    setup({ onChatPost })
    fireEvent.click(chatEntry()!)
    expect(onChatPost).toHaveBeenCalledTimes(1)
  })

  it('點擊不會觸發原本的生成流程', () => {
    const onChatPost = vi.fn()
    const { onConfirm, onCancel } = setup({ onChatPost })
    fireEvent.click(chatEntry()!)
    expect(onConfirm).not.toHaveBeenCalled()
    expect(onCancel).not.toHaveBeenCalled()
  })

  it('未傳 onChatPost 時不顯示入口（向後相容）', () => {
    setup()
    expect(chatEntry()).toBeNull()
  })

  it('loading 時入口 disabled', () => {
    const onChatPost = vi.fn()
    setup({ onChatPost, loading: true })
    const entry = chatEntry() as HTMLButtonElement
    expect(entry.disabled).toBe(true)
    fireEvent.click(entry)
    expect(onChatPost).not.toHaveBeenCalled()
  })

  it('入口不在內容類型選項裡面', () => {
    /** 那 5 個類型按「生成」會當場出圖，聊天發文不走那條路，不能混在同一組。 */
    setup({ onChatPost: vi.fn() })
    const typeButtons = screen.getAllByRole('button')
      .filter(b => /知識分享|娛樂互動|產品推廣|社群互動|個人故事/.test(b.textContent || ''))
    expect(typeButtons).toHaveLength(5)
    expect(typeButtons.some(b => /聊天發文/.test(b.textContent || ''))).toBe(false)
  })
})


describe('原有生成流程（迴歸）', () => {

  it('仍渲染 5 種內容類型', () => {
    setup({ onChatPost: vi.fn() })
    for (const label of ['知識分享', '娛樂互動', '產品推廣', '社群互動', '個人故事']) {
      expect(screen.getByRole('button', { name: new RegExp(label) })).toBeTruthy()
    }
  })

  it('點生成把 hint 與內容類型交回呼叫端', () => {
    const { onConfirm } = setup({ onChatPost: vi.fn() })
    fireEvent.change(screen.getByPlaceholderText(/偏好描述/), {
      target: { value: '戶外氛圍' },
    })
    fireEvent.click(screen.getByRole('button', { name: /知識分享/ }))
    fireEvent.click(screen.getByRole('button', { name: '生成' }))
    expect(onConfirm).toHaveBeenCalledWith('戶外氛圍', null, 'educational')
  })

  it('預設內容類型取 persona 的第一個', () => {
    const { onConfirm } = setup({ personaContentTypes: ['promotional'], onChatPost: vi.fn() })
    fireEvent.click(screen.getByRole('button', { name: '生成' }))
    expect(onConfirm).toHaveBeenCalledWith('', null, 'promotional')
  })

  it('沒有 persona 預設時內容類型為 null', () => {
    const { onConfirm } = setup({ onChatPost: vi.fn() })
    fireEvent.click(screen.getByRole('button', { name: '生成' }))
    expect(onConfirm).toHaveBeenCalledWith('', null, null)
  })

  it('點取消呼叫 onCancel', () => {
    const { onCancel, onConfirm } = setup({ onChatPost: vi.fn() })
    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    expect(onCancel).toHaveBeenCalledTimes(1)
    expect(onConfirm).not.toHaveBeenCalled()
  })

  it('loading 時生成按鈕顯示生成中並 disabled', () => {
    const { onConfirm } = setup({ loading: true, onChatPost: vi.fn() })
    const generate = screen.getByRole('button', { name: /生成中/ }) as HTMLButtonElement
    expect(generate.disabled).toBe(true)
    fireEvent.click(generate)
    expect(onConfirm).not.toHaveBeenCalled()
  })

  it('顯示目標日期', () => {
    setup({ date: '2026-12-20', onChatPost: vi.fn() })
    expect(screen.getByText(/12月20日/)).toBeTruthy()
  })
})
