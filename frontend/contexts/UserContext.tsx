'use client'
/**
 * UserContext — 全域使用者狀態
 *
 * 規則：
 * - Pages / components 只呼叫 useUser()，不直接碰 localStorage
 * - 任何 auth 狀態變更（login / logout）必須透過此 context
 * - storage.ts 是唯一的 localStorage 入口
 */
import { createContext, useContext, useState, useEffect, useCallback, type ReactNode } from 'react'
import { storage } from '@/lib/storage'
import { apiHeaders } from '@/lib/api'

const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface UserState {
  userId: string | null      // UUID（平台帳號）
  email: string | null
  appearancePrompt: string
}

export interface UserContextType extends UserState {
  isAuthenticated: boolean
  isLoading: boolean
  /** Email + password 登入 */
  loginWithEmail: (email: string, password: string) => Promise<void>
  /** Email + password 註冊，成功後回傳後端 message（需 email 驗證） */
  registerWithEmail: (email: string, password: string) => Promise<string>
  /** 登出：清除 HttpOnly cookie via backend + localStorage */
  logout: () => Promise<void>
  setAppearancePrompt: (prompt: string) => void
}

// ---------------------------------------------------------------------------
// Context
// ---------------------------------------------------------------------------

const UserContext = createContext<UserContextType | null>(null)

export function UserProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<UserState>({
    userId: null,
    email: null,
    appearancePrompt: '',
  })
  const [isLoading, setIsLoading] = useState(true)

  useEffect(() => {
    let cancelled = false
    const stored = {
      userId: storage.getUserId(),
      email: storage.getEmail(),
      appearancePrompt: storage.getAppearancePrompt(),
    }

    // localStorage 沒有登入資料：不用問後端
    if (!stored.userId) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- localStorage 只有瀏覽器有，放在 render 會與預渲染不一致
      setState(stored)
      setIsLoading(false)
      return
    }

    // localStorage 只是「上次登入的是誰」的快取，真正的登入狀態在 HttpOnly cookie。
    // cookie 過期而快取還在時，每個資料端點都會回 401——先向後端確認，
    // 確認完才把 isLoading 放掉，頁面就不會帶著失效的登入狀態去打 API。
    fetch(`${API_URL}/api/auth/me`, { credentials: 'include', headers: apiHeaders() })
      .then(async res => {
        if (cancelled) return
        if (res.status === 401) {
          storage.clearAll()
          setState({ userId: null, email: null, appearancePrompt: '' })
          return
        }
        if (!res.ok) { setState(stored); return }
        // 以後端為準：快取裡若是另一個帳號，資料端點會因為 id 對不上而回 403
        const me = await res.json()
        if (me.uuid !== stored.userId || me.email !== stored.email) {
          storage.setUserId(me.uuid)
          storage.setEmail(me.email)
        }
        setState({ ...stored, userId: me.uuid, email: me.email })
      })
      // 後端暫時連不上不等於登出，保留快取
      .catch(() => { if (!cancelled) setState(stored) })
      .finally(() => { if (!cancelled) setIsLoading(false) })

    return () => { cancelled = true }
  }, [])

  const loginWithEmail = useCallback(async (email: string, password: string) => {
    const res = await fetch(`${API_URL}/api/auth/login`, {
      method: 'POST',
      credentials: 'include',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ email, password }),
    })
    if (!res.ok) {
      const err = await res.json()
      throw new Error(err.detail || 'Login failed')
    }
    const data = await res.json()
    storage.setUserId(data.uuid)
    storage.setEmail(data.email)
    setState(prev => ({ ...prev, userId: data.uuid, email: data.email }))
  }, [])

  const registerWithEmail = useCallback(async (email: string, password: string): Promise<string> => {
    const res = await fetch(`${API_URL}/api/auth/register`, {
      method: 'POST',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ email, password }),
    })
    if (!res.ok) {
      const err = await res.json()
      throw new Error(err.detail || 'Registration failed')
    }
    const data = await res.json()
    return data.message as string
  }, [])

  const logout = useCallback(async () => {
    await fetch(`${API_URL}/api/auth/logout`, { method: 'POST', credentials: 'include', headers: apiHeaders() }).catch(() => {})
    storage.clearAll()
    setState({ userId: null, email: null, appearancePrompt: '' })
  }, [])

  const setAppearancePrompt = useCallback((prompt: string) => {
    storage.setAppearancePrompt(prompt)
    setState(prev => ({ ...prev, appearancePrompt: prompt }))
  }, [])

  return (
    <UserContext.Provider value={{
      ...state,
      isAuthenticated: !!state.userId && !!state.email,
      isLoading,
      loginWithEmail,
      registerWithEmail,
      logout,
      setAppearancePrompt,
    }}>
      {children}
    </UserContext.Provider>
  )
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

export function useUser(): UserContextType {
  const ctx = useContext(UserContext)
  if (!ctx) throw new Error('useUser() must be used inside <UserProvider>')
  return ctx
}
