/**
 * Tests — 聊天發文 publish 頁的參考圖上傳
 *
 * Epic:     brunella328/virtual-prism#4 — AC5
 * Sub-task: brunella328/my-first-business#598
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react'

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  back: vi.fn(),
  apiGet: vi.fn(),
  apiUpload: vi.fn(),
  apiDelete: vi.fn(),
}))

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: mocks.push, back: mocks.back }),
  useParams: () => ({ sessionId: 'sess-1' }),
}))

vi.mock('@/lib/api', async () => ({
  ApiError: (await vi.importActual<typeof import('@/lib/api')>('@/lib/api')).ApiError,
  apiGet: mocks.apiGet,
  apiUpload: mocks.apiUpload,
  apiDelete: mocks.apiDelete,
  apiHeaders: (extra?: Record<string, string>) => ({ ...(extra ?? {}) }),
}))

import PublishPage from './page'

const IMAGE_URL = 'https://res.cloudinary.com/test_cloud/image/upload/v1/refs/ref.jpg'

function aFile(name = 'ref.jpg', type = 'image/jpeg') {
  return new File([new Uint8Array([0xff, 0xd8, 0xff])], name, { type })
}

function fileInput(): HTMLInputElement {
  const input = document.querySelector('input[type="file"]')
  if (!input) throw new Error('找不到檔案輸入欄位')
  return input as HTMLInputElement
}

/** 等草稿載入完成（fetching 結束後才會渲染表單） */
async function renderPage() {
  render(<PublishPage />)
  await waitFor(() => expect(screen.getByText('確認排程')).toBeTruthy())
}

beforeEach(() => {
  mocks.push.mockReset()
  mocks.back.mockReset()
  mocks.apiGet.mockReset().mockResolvedValue({ status: 'done', draft_text: '整理好的長文', image_url: null })
  mocks.apiUpload.mockReset().mockResolvedValue({ image_url: IMAGE_URL })
  mocks.apiDelete.mockReset().mockResolvedValue({ image_url: null })
})

afterEach(cleanup)


describe('參考圖上傳（AC5）', () => {

  it('顯示選填的上傳區', async () => {
    await renderPage()
    expect(screen.getByText(/選擇圖片/)).toBeTruthy()
    expect(screen.getByText(/選填/)).toBeTruthy()
  })

  it('上限寫在畫面上', async () => {
    await renderPage()
    expect(screen.getByText(/10 MB/)).toBeTruthy()
  })

  it('選檔後上傳並顯示預覽', async () => {
    await renderPage()
    fireEvent.change(fileInput(), { target: { files: [aFile()] } })

    await waitFor(() => {
      const img = screen.getByAltText('參考圖') as HTMLImageElement
      expect(img.src).toBe(IMAGE_URL)
    })
  })

  it('上傳打到該 session 的 image endpoint，且帶著選到的檔案', async () => {
    await renderPage()
    const file = aFile()
    fireEvent.change(fileInput(), { target: { files: [file] } })

    await waitFor(() => expect(mocks.apiUpload).toHaveBeenCalledTimes(1))
    const [path, form] = mocks.apiUpload.mock.calls[0]
    expect(path).toBe('/api/chat-sessions/sess-1/image')
    expect(form).toBeInstanceOf(FormData)
    expect((form as FormData).get('image')).toBe(file)
  })

  it('沒選檔就不上傳', async () => {
    await renderPage()
    fireEvent.change(fileInput(), { target: { files: [] } })
    expect(mocks.apiUpload).not.toHaveBeenCalled()
  })

  it('載入時還原已存在的參考圖', async () => {
    mocks.apiGet.mockResolvedValue({ status: 'done', draft_text: '草稿', image_url: IMAGE_URL })
    await renderPage()

    const img = screen.getByAltText('參考圖') as HTMLImageElement
    expect(img.src).toBe(IMAGE_URL)
    expect(screen.queryByText(/選擇圖片/)).toBeNull()
  })

  it('可移除已上傳的參考圖', async () => {
    mocks.apiGet.mockResolvedValue({ status: 'done', draft_text: '草稿', image_url: IMAGE_URL })
    await renderPage()

    fireEvent.click(screen.getByRole('button', { name: /移除/ }))

    await waitFor(() => expect(screen.queryByAltText('參考圖')).toBeNull())
    expect(mocks.apiDelete).toHaveBeenCalledWith('/api/chat-sessions/sess-1/image')
    expect(screen.getByText(/選擇圖片/)).toBeTruthy()
  })

  it('上傳失敗顯示訊息，但不擋住排程', async () => {
    mocks.apiUpload.mockRejectedValue(new Error('API Error: 502'))
    await renderPage()

    fireEvent.change(fileInput(), { target: { files: [aFile()] } })

    await waitFor(() => expect(screen.getByText(/參考圖上傳失敗/)).toBeTruthy())
    const publish = screen.getByRole('button', { name: /確認排程/ }) as HTMLButtonElement
    expect(publish.disabled).toBe(false)
  })

  it('被限流時顯示後端說明的原因（#634）', async () => {
    const { ApiError } = await vi.importActual<typeof import('@/lib/api')>('@/lib/api')
    mocks.apiUpload.mockRejectedValue(new ApiError('上傳參考圖次數已達上限（每分鐘最多 10 次），請 30 秒後再試', 429, 30))
    await renderPage()
    fireEvent.change(fileInput(), { target: { files: [aFile()] } })
    await waitFor(() => expect(screen.getByText(/上傳參考圖次數已達上限（每分鐘最多 10 次），請 30 秒後再試/)).toBeTruthy())
    expect(screen.getByText('確認排程')).toBeTruthy()
  })

  it('上傳失敗後不顯示預覽', async () => {
    mocks.apiUpload.mockRejectedValue(new Error('API Error: 413'))
    await renderPage()

    fireEvent.change(fileInput(), { target: { files: [aFile()] } })

    await waitFor(() => expect(screen.getByText(/參考圖上傳失敗/)).toBeTruthy())
    expect(screen.queryByAltText('參考圖')).toBeNull()
  })

  it('移除失敗顯示訊息且保留原圖', async () => {
    mocks.apiGet.mockResolvedValue({ status: 'done', draft_text: '草稿', image_url: IMAGE_URL })
    mocks.apiDelete.mockRejectedValue(new Error('API Error: 500'))
    await renderPage()

    fireEvent.click(screen.getByRole('button', { name: /移除/ }))

    await waitFor(() => expect(screen.getByText(/移除失敗/)).toBeTruthy())
    expect(screen.getByAltText('參考圖')).toBeTruthy()
  })
})


describe('原有排程流程（迴歸）', () => {

  it('載入草稿內容', async () => {
    await renderPage()
    expect(screen.getByText('整理好的長文')).toBeTruthy()
  })

  it('草稿為空時不能排程', async () => {
    mocks.apiGet.mockResolvedValue({ status: 'done', draft_text: '', image_url: null })
    await renderPage()
    const publish = screen.getByRole('button', { name: /確認排程/ }) as HTMLButtonElement
    expect(publish.disabled).toBe(true)
  })

  it('草稿載入失敗顯示錯誤', async () => {
    mocks.apiGet.mockRejectedValue(new Error('API Error: 404'))
    await renderPage()
    expect(screen.getByText(/無法載入草稿/)).toBeTruthy()
  })

  it('返回編輯呼叫 router.back', async () => {
    await renderPage()
    fireEvent.click(screen.getByRole('button', { name: /返回編輯/ }))
    expect(mocks.back).toHaveBeenCalledTimes(1)
  })
})

/**
 * Sub-task: brunella328/my-first-business#605
 *
 * 這裡鎖的是「頁面不得再承諾它做不到的事」。
 * IG 整合已於 f7789a0 整個移除，而且從來就沒有自動發布者——
 * main.py 的背景排程器只有備份與 session 清理。
 * 排程只是把貼文寫進內容日曆，發布是使用者自己用 Web Share 做的。
 */
describe('排程說明文案不得承諾做不到的事（#605）', () => {
  it('整頁不出現 Instagram', async () => {
    await renderPage()
    expect(document.body.textContent).not.toMatch(/Instagram/i)
  })

  it('整頁不出現 IG', async () => {
    await renderPage()
    // 用字界避免誤判（例如中文裡湊巧相鄰的字母）
    expect(document.body.textContent).not.toMatch(/\bIG\b/)
  })

  it('不以肯定句承諾自動發布', async () => {
    await renderPage()
    const text = document.body.textContent ?? ''
    // 只抓承諾的句式。文案本身會出現「系統不會自動發布」，
    // 單純比對「自動發布」會把否認也一起判成違規，
    // 所以用否定後向斷言排除前面帶「不」的情形。
    expect(text).not.toMatch(/(?<!不)會自動發布/)
    expect(text).not.toMatch(/自動發布到/)
  })

  it('說明排程後貼文會進內容日曆', async () => {
    await renderPage()
    expect(screen.getByText(/排進內容日曆/)).toBeTruthy()
  })

  it('明確告知需自行分享', async () => {
    await renderPage()
    const text = screen.getByText(/排進內容日曆/).textContent ?? ''
    expect(text).toMatch(/不會自動發布/)
    expect(text).toMatch(/分享/)
  })
})


/**
 * Sub-task: brunella328/my-first-business#617
 *
 * 排程時間原本用 toISOString() 產生與送出，那是 UTC：
 *   - 輸入框預設值在台灣會早 8 小時
 *   - 後端用時間字串的日期決定月曆位置，早上 8 點前的排程會落在前一天
 */
describe('排程時間用使用者當地時間（#617）', () => {
  const timeInput = () => document.querySelector('input[type="datetime-local"]') as HTMLInputElement

  afterEach(() => vi.unstubAllGlobals())

  it('預設值是明天的當地此刻，不是 UTC', async () => {
    await renderPage()
    const expected = new Date()
    expected.setDate(expected.getDate() + 1)
    const shown = new Date(timeInput().value)

    // 只比時刻差：台灣時區下 UTC 寫法會差 8 小時；逐欄比會在整點交界時誤報
    expect(Math.abs(shown.getTime() - expected.getTime())).toBeLessThan(2 * 60 * 1000)
  })

  it('送出的時間帶當地時區，日期就是使用者選的那天', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)
    await renderPage()

    fireEvent.change(timeInput(), { target: { value: '2027-01-05T00:15' } })
    fireEvent.click(screen.getByRole('button', { name: /確認排程/ }))

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
    const body = JSON.parse(fetchMock.mock.calls[0][1].body)
    expect(body.scheduled_at).toMatch(/^2027-01-05T00:15:00[+-]\d{2}:\d{2}$/)
    expect(new Date(body.scheduled_at).getTime()).toBe(new Date('2027-01-05T00:15').getTime())
  })
})
