'use client'

import { useState } from 'react'
import { changePassword } from '@/lib/account'
import { validateNewPassword } from '@/lib/passwordReset'

/**
 * 設定頁的修改密碼區塊（my-first-business#646）
 *
 * 成功後後端讓其他裝置的登入失效，並給這個裝置一張新的憑證，所以不用重新登入。
 */
export default function ChangePasswordSection() {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [done, setDone] = useState('')

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    setDone('')
    const problem = validateNewPassword(next, confirm)
    if (problem) {
      setError(problem)
      return
    }
    setLoading(true)
    try {
      const { message } = await changePassword(current, next)
      setDone(message)
      setCurrent('')
      setNext('')
      setConfirm('')
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '修改失敗')
    } finally {
      setLoading(false)
    }
  }

  const field = 'w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-black'

  return (
    <section className="bg-white border border-gray-200 rounded-2xl p-6 space-y-3">
      <h2 className="text-sm font-semibold text-gray-400 uppercase tracking-wide">修改密碼</h2>
      <form onSubmit={handleSubmit} className="space-y-3">
        <div>
          <label htmlFor="current-password" className="block text-sm font-medium text-gray-700 mb-1">目前的密碼</label>
          <input id="current-password" type="password" autoComplete="current-password" value={current}
            onChange={e => setCurrent(e.target.value)} className={field} />
        </div>
        <div>
          <label htmlFor="new-password" className="block text-sm font-medium text-gray-700 mb-1">新密碼</label>
          <input id="new-password" type="password" autoComplete="new-password" value={next}
            onChange={e => setNext(e.target.value)} placeholder="至少 8 個字元，含大寫字母與數字" className={field} />
        </div>
        <div>
          <label htmlFor="confirm-new-password" className="block text-sm font-medium text-gray-700 mb-1">再輸入一次新密碼</label>
          <input id="confirm-new-password" type="password" autoComplete="new-password" value={confirm}
            onChange={e => setConfirm(e.target.value)} className={field} />
        </div>
        {error && <p className="text-sm text-red-500">{error}</p>}
        {done && <p className="text-sm text-green-600">{done}</p>}
        <button
          type="submit"
          disabled={loading || !current || !next || !confirm}
          className="w-full bg-black text-white rounded-lg py-2 text-sm font-medium hover:bg-gray-800 disabled:opacity-40"
        >
          {loading ? '更新中...' : '更新密碼'}
        </button>
      </form>
    </section>
  )
}
