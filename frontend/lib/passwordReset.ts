/**
 * 忘記密碼／重設密碼的 API（my-first-business#641），刪除帳號也共用這裡的 POST（#642）
 *
 * 這兩個端點還沒登入就會用到，錯誤訊息直接是後端給使用者看的中文 detail
 * （400 連結無效、429 太頻繁）；422（格式錯）的 detail 是陣列，換成通用訊息。
 */
import { apiHeaders } from './api'

const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'

export const MIN_PASSWORD_LENGTH = 8

export async function postForMessage(path: string, body: unknown, fallback: string): Promise<{ message: string }> {
  let res: Response
  try {
    res = await fetch(`${API_URL}${path}`, {
      method: 'POST',
      credentials: 'include',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(body),
    })
  } catch {
    throw new Error('連線失敗，請檢查網路後再試')
  }
  let data: { message?: unknown; detail?: unknown } = {}
  try {
    data = await res.json()
  } catch {
    // 沒有 body 的錯誤，用 fallback
  }
  if (!res.ok) {
    throw new Error(typeof data.detail === 'string' && data.detail ? data.detail : fallback)
  }
  return { message: typeof data.message === 'string' ? data.message : '' }
}

export function requestPasswordReset(email: string) {
  return postForMessage('/api/auth/forgot-password', { email }, '申請失敗，請確認 Email 格式後再試')
}

export function resetPassword(token: string, password: string) {
  return postForMessage('/api/auth/reset-password', { token, password }, '重設失敗，請稍後再試')
}

/** 送出前在前端先檢查，與後端規則相同；回傳錯誤訊息，沒問題回 null。 */
export function validateNewPassword(password: string, confirm: string): string | null {
  if (password.length < MIN_PASSWORD_LENGTH) return `密碼至少需要 ${MIN_PASSWORD_LENGTH} 個字元`
  if (password !== confirm) return '兩次輸入的密碼不一樣'
  return null
}
