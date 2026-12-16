'use client'

import { useState } from 'react'
import { deleteAccount } from '@/lib/account'

/**
 * 設定頁的刪除帳號區塊（my-first-business#642）
 *
 * 要再輸入一次密碼、勾選「無法復原」才能送出。成功後由 onDeleted 清掉本機的
 * 登入狀態並離開頁面。
 */
export default function DeleteAccountSection({ onDeleted }: { onDeleted: () => void | Promise<void> }) {
  const [open, setOpen] = useState(false)
  const [password, setPassword] = useState('')
  const [understood, setUnderstood] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  async function handleDelete(e: React.FormEvent) {
    e.preventDefault()
    if (!password || !understood) return
    setError('')
    setLoading(true)
    try {
      await deleteAccount(password)
      await onDeleted()
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '刪除失敗')
      setLoading(false)
    }
  }

  return (
    <section className="border border-red-200 rounded-2xl p-6 space-y-3">
      <h2 className="text-sm font-semibold text-red-500 uppercase tracking-wide">刪除帳號</h2>
      <p className="text-sm text-gray-500">
        刪除後，帳號、Persona、排程與貼文、聊天草稿和已上傳的圖片都會一併刪除，無法復原。
        系統備份中的資料會在約 2 天內隨備份輪替自動消失。
      </p>

      {!open ? (
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="text-sm text-red-500 border border-red-200 rounded-lg px-4 py-2 hover:bg-red-50"
        >
          我要刪除帳號
        </button>
      ) : (
        <form onSubmit={handleDelete} className="space-y-3">
          <div>
            <label htmlFor="delete-password" className="block text-sm font-medium text-gray-700 mb-1">
              輸入密碼確認
            </label>
            <input
              id="delete-password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={e => setPassword(e.target.value)}
              className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-red-400"
            />
          </div>
          <label className="flex items-start gap-2 text-sm text-gray-600">
            <input type="checkbox" checked={understood} onChange={e => setUnderstood(e.target.checked)} className="mt-0.5" />
            我了解刪除後無法復原
          </label>
          {error && <p className="text-sm text-red-500">{error}</p>}
          <div className="flex gap-3">
            <button
              type="submit"
              disabled={loading || !password || !understood}
              className="flex-1 bg-red-600 text-white rounded-lg py-2 text-sm font-medium hover:bg-red-700 disabled:opacity-40"
            >
              {loading ? '刪除中...' : '永久刪除帳號'}
            </button>
            <button
              type="button"
              onClick={() => { setOpen(false); setPassword(''); setUnderstood(false); setError('') }}
              disabled={loading}
              className="px-4 border border-gray-200 rounded-lg text-sm text-gray-500 hover:text-black"
            >
              取消
            </button>
          </div>
        </form>
      )}
    </section>
  )
}
