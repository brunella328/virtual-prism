/**
 * 登入後的帳號操作：刪除帳號（my-first-business#642）、修改密碼（#646）
 */
import { postForMessage } from './passwordReset'

export function deleteAccount(password: string) {
  return postForMessage('/api/auth/delete-account', { password }, '刪除失敗，請稍後再試')
}

export function changePassword(currentPassword: string, newPassword: string) {
  return postForMessage(
    '/api/auth/change-password',
    { current_password: currentPassword, new_password: newPassword },
    '修改失敗，請稍後再試',
  )
}
