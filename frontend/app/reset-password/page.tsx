'use client'

import { Suspense, useState } from 'react'
import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import { MIN_PASSWORD_LENGTH, resetPassword, validateNewPassword } from '@/lib/passwordReset'

function ResetPasswordInner() {
  const token = useSearchParams().get('token') ?? ''
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [done, setDone] = useState('')

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    const invalid = validateNewPassword(password, confirm)
    if (invalid) {
      setError(invalid)
      return
    }
    setError('')
    setLoading(true)
    try {
      const { message } = await resetPassword(token, password)
      setDone(message || '密碼已更新，請用新密碼登入。')
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '重設失敗')
    } finally {
      setLoading(false)
    }
  }

  if (!token) {
    return (
      <Card title="重設連結不完整">
        <p className="text-sm text-gray-500">請直接點信裡的按鈕，或重新申請一封重設信。</p>
        <Link href="/forgot-password" className="block text-center bg-black text-white rounded-lg py-2 text-sm font-medium hover:bg-gray-800">
          重新申請
        </Link>
      </Card>
    )
  }

  if (done) {
    return (
      <Card title="密碼已更新">
        <p className="text-sm text-green-700 bg-green-50 border border-green-200 rounded-xl p-4">{done}</p>
        <p className="text-xs text-gray-500">為了安全，其他裝置上的登入都已登出。</p>
        <Link href="/login" className="block text-center bg-black text-white rounded-lg py-2 text-sm font-medium hover:bg-gray-800">
          前往登入
        </Link>
      </Card>
    )
  }

  const linkExpired = error.includes('無效或已過期')

  return (
    <Card title="設定新密碼">
      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label htmlFor="password" className="block text-sm font-medium text-gray-700 mb-1">新密碼</label>
          <input
            id="password"
            type="password"
            required
            autoComplete="new-password"
            value={password}
            onChange={e => setPassword(e.target.value)}
            className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-black"
            placeholder={`至少 ${MIN_PASSWORD_LENGTH} 個字元`}
          />
        </div>
        <div>
          <label htmlFor="confirm" className="block text-sm font-medium text-gray-700 mb-1">再輸入一次</label>
          <input
            id="confirm"
            type="password"
            required
            autoComplete="new-password"
            value={confirm}
            onChange={e => setConfirm(e.target.value)}
            className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-black"
          />
        </div>
        {error && (
          <p className="text-sm text-red-500">
            {error}
            {linkExpired && (
              <> <Link href="/forgot-password" className="underline">重新申請</Link></>
            )}
          </p>
        )}
        <button
          type="submit"
          disabled={loading}
          className="w-full bg-black text-white rounded-lg py-2 text-sm font-medium hover:bg-gray-800 disabled:opacity-50"
        >
          {loading ? '更新中...' : '更新密碼'}
        </button>
      </form>
    </Card>
  )
}

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <main className="min-h-screen flex items-center justify-center bg-gray-50">
      <div className="w-full max-w-sm bg-white rounded-2xl shadow-sm p-8 space-y-6">
        <h1 className="text-2xl font-bold text-center">{title}</h1>
        {children}
      </div>
    </main>
  )
}

export default function ResetPasswordPage() {
  return (
    <Suspense>
      <ResetPasswordInner />
    </Suspense>
  )
}
