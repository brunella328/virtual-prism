/**
 * Tests — analyzeAppearance（my-first-business#624）
 *
 * 之前 onboarding 直接 res.json() 取 appearance，不看狀態碼：
 * 被限流（429）時外觀分析被無聲略過，照樣往下建 Persona。
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { analyzeAppearance } from './appearance'

const APPEARANCE = {
  facial_features: 'oval', skin_tone: 'medium', hair: 'black', body: 'slim', style: 'casual', image_prompt: 'p',
}

function respond(status: number, body: unknown, headers: Record<string, string> = {}) {
  const fetchMock = vi.fn().mockResolvedValue(
    new Response(body === undefined ? 'not json' : JSON.stringify(body), { status, headers }),
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const files = () => [new File([new Uint8Array([1])], 'face.jpg', { type: 'image/jpeg' })]

afterEach(() => vi.unstubAllGlobals())

describe('成功', () => {
  it('回傳 appearance', async () => {
    respond(200, { appearance: APPEARANCE })
    await expect(analyzeAppearance(files())).resolves.toEqual(APPEARANCE)
  })

  it('帶登入 cookie、用 POST 送出所有圖片', async () => {
    const fetchMock = respond(200, { appearance: APPEARANCE })
    await analyzeAppearance([...files(), ...files()])
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toMatch(/\/api\/genesis\/analyze-appearance$/)
    expect(init.method).toBe('POST')
    expect(init.credentials).toBe('include')
    expect((init.body as FormData).getAll('images')).toHaveLength(2)
  })
})

describe('失敗時一律丟錯，不讓呼叫端無聲略過', () => {
  it('被限流：說明要等多久', async () => {
    respond(429, { detail: '請求過於頻繁，請稍後再試' }, { 'Retry-After': '60' })
    await expect(analyzeAppearance(files())).rejects.toThrow('分析參考圖太頻繁，請1 分鐘後再試')
  })

  it('被限流但沒有 Retry-After', async () => {
    respond(429, { detail: '請求過於頻繁，請稍後再試' })
    await expect(analyzeAppearance(files())).rejects.toThrow('分析參考圖太頻繁，請稍後再試')
  })

  it('Claude 達到上限（detail 是物件）：顯示後端的說明', async () => {
    respond(429, { detail: { error: 'API_RATE_LIMIT', message: '⏳ Claude API 達到速率限制，請稍後再試（約 1-2 分鐘）' } })
    await expect(analyzeAppearance(files())).rejects.toThrow('Claude API 達到速率限制')
  })

  it('未登入', async () => {
    respond(401, { detail: 'Not authenticated' })
    await expect(analyzeAppearance(files())).rejects.toThrow('登入已過期')
  })

  it('其他錯誤：顯示後端的 detail', async () => {
    respond(400, { detail: '最多上傳 3 張圖片' })
    await expect(analyzeAppearance(files())).rejects.toThrow('最多上傳 3 張圖片')
  })

  it('回應不是 JSON：顯示狀態碼', async () => {
    respond(502, undefined)
    await expect(analyzeAppearance(files())).rejects.toThrow('外觀分析失敗（502）')
  })

  it('200 但沒有 appearance：也要丟錯', async () => {
    respond(200, {})
    await expect(analyzeAppearance(files())).rejects.toThrow('沒有回傳結果')
  })
})
