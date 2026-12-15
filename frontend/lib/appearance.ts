import { apiHeaders } from '@/lib/api'

const API = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'

export interface AppearanceData {
  facial_features: string
  skin_tone: string
  hair: string
  body: string
  style: string
  image_prompt: string
}

/** 錯誤回應的 detail 可能是字串，也可能是 { message } 物件（Claude 達到上限時） */
function detailMessage(body: unknown): string | null {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string' && detail) return detail
  const message = (detail as { message?: unknown } | null)?.message
  if (typeof message === 'string' && message) return message
  return null
}

/**
 * 上傳參考圖，取得 AI 反推的外觀描述。
 *
 * 失敗一律丟錯，不可回傳空值讓呼叫端繼續：之前 onboarding 沒檢查回應，
 * 被限流時外觀分析會被無聲略過，使用者完全不知道（my-first-business#624）。
 */
export async function analyzeAppearance(files: FileList | File[]): Promise<AppearanceData> {
  const formData = new FormData()
  Array.from(files).forEach(f => formData.append('images', f))

  const res = await fetch(`${API}/api/genesis/analyze-appearance`, {
    method: 'POST',
    credentials: 'include',
    headers: apiHeaders(),
    body: formData,
  })
  const body = await res.json().catch(() => null)

  if (res.status === 429) {
    // detail 是物件時是 Claude 自己達到上限，照後端的說明顯示；否則是我們的限流
    const upstream = (body as { detail?: unknown } | null)?.detail
    if (typeof upstream === 'object' && upstream !== null) {
      throw new Error(detailMessage(body) ?? 'AI 服務忙碌中，請稍後再試')
    }
    const wait = Number(res.headers.get('Retry-After'))
    const when = Number.isFinite(wait) && wait > 0 ? `${Math.ceil(wait / 60)} 分鐘後` : '稍後'
    throw new Error(`分析參考圖太頻繁，請${when}再試`)
  }
  if (res.status === 401) throw new Error('登入已過期，請重新登入')
  if (!res.ok) throw new Error(detailMessage(body) ?? `外觀分析失敗（${res.status}）`)

  const appearance = (body as { appearance?: AppearanceData } | null)?.appearance
  if (!appearance) throw new Error('外觀分析沒有回傳結果，請重試')
  return appearance
}
