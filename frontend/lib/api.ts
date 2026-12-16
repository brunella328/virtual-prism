const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'
const API_KEY = process.env.NEXT_PUBLIC_API_SECRET_KEY || ''

// ---------------------------------------------------------------------------
// Shared header builder — always injects X-Api-Key when configured
// ---------------------------------------------------------------------------

export function apiHeaders(extra?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = {}
  if (API_KEY) headers['X-Api-Key'] = API_KEY
  if (extra) Object.assign(headers, extra)
  return headers
}

// ---------------------------------------------------------------------------
// Errors
// ---------------------------------------------------------------------------

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly retryAfter?: number) {
    super(message)
    this.name = 'ApiError'
  }
}

// 429 時後端的 detail 已經是給使用者看的中文（哪個動作、上限多少、還要等多久），
// 直接拿來當錯誤訊息；其他狀態維持原本的 "API Error: <status>"。
export async function errorFromResponse(res: Response): Promise<ApiError> {
  let detail: unknown
  try {
    detail = (await res.json())?.detail
  } catch {
    detail = undefined
  }
  const wait = Number(res.headers.get('Retry-After'))
  const retryAfter = Number.isFinite(wait) && wait > 0 ? wait : undefined
  const message =
    res.status === 429 && typeof detail === 'string' && detail
      ? detail
      : res.status === 429
        ? '操作太頻繁，請稍後再試'
        : `API Error: ${res.status}`
  return new ApiError(message, res.status, retryAfter)
}

// ---------------------------------------------------------------------------
// Generic helpers
// ---------------------------------------------------------------------------

export async function apiGet(path: string) {
  const res = await fetch(`${API_URL}${path}`, {
    credentials: 'include',
    headers: apiHeaders(),
  })
  if (!res.ok) throw await errorFromResponse(res)
  return res.json()
}

export async function apiPost(path: string, body: unknown) {
  const res = await fetch(`${API_URL}${path}`, {
    method: 'POST',
    credentials: 'include',
    headers: apiHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(body),
  })
  if (!res.ok) throw await errorFromResponse(res)
  return res.json()
}

export async function apiPatch(path: string, body: unknown) {
  const res = await fetch(`${API_URL}${path}`, {
    method: 'PATCH',
    credentials: 'include',
    headers: apiHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(body),
  })
  if (!res.ok) throw await errorFromResponse(res)
  return res.json()
}

export async function apiUpload(path: string, body: FormData) {
  // 不要自己設 Content-Type：multipart 的 boundary 必須由瀏覽器產生
  const res = await fetch(`${API_URL}${path}`, {
    method: 'POST',
    credentials: 'include',
    headers: apiHeaders(),
    body,
  })
  if (!res.ok) throw await errorFromResponse(res)
  return res.json()
}

export async function apiDelete(path: string) {
  const res = await fetch(`${API_URL}${path}`, {
    method: 'DELETE',
    credentials: 'include',
    headers: apiHeaders(),
  })
  if (!res.ok) throw await errorFromResponse(res)
  return res.json()
}
