/**
 * 刪除帳號（my-first-business#642）
 */
import { postForMessage } from './passwordReset'

export function deleteAccount(password: string) {
  return postForMessage('/api/auth/delete-account', { password }, '刪除失敗，請稍後再試')
}
