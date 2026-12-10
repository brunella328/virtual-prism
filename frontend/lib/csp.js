/**
 * Content-Security-Policy 與其餘安全標頭的組裝。
 *
 * 之所以獨立成一個模組而不是寫在 next.config.js 裡：
 *   1. next.config.js 只能匯出設定物件——附加其他匯出會讓 Next 發出
 *      "Unrecognized key(s) in object" 警告。
 *   2. 抽出來才能被 lib/csp.test.ts 直接對兩種模式斷言，尤其是
 *      「production 不得含 unsafe-eval」那條。dev 的放寬若沒有測試把關，
 *      哪天漏進 production 不會有人發現。
 *
 * 用 CommonJS (.js) 是因為 next.config.js 要 require 它。
 */

/**
 * @param {{ apiUrl: string, isDev: boolean }} opts
 * @returns {string} 單行 CSP（換行會讓部分瀏覽器／proxy 解析錯誤）
 */
function buildCsp({ apiUrl, isDev }) {
  // Fast Refresh（next/dist/compiled/@next/react-refresh-utils）需要 eval。
  // 少了這個，dev 下不只 HMR 失效：EvalError 會在 main-app.js 模組初始化時
  // 拋出並中斷整個 chunk，連 hydration 都不會發生，於是 SSR 回傳 null 的
  // client-only 頁面（如 app/settings/page.tsx:79）會永遠空白。
  // production build 不載入 react-refresh，因此絕不放寬。
  const scriptSrc = isDev
    ? "script-src 'self' 'unsafe-inline' 'unsafe-eval'"
    : "script-src 'self' 'unsafe-inline'"

  return [
    "default-src 'self'",
    // Next.js App Router requires unsafe-inline for hydration scripts
    scriptSrc,
    // Tailwind utility classes and Next.js inject inline styles
    "style-src 'self' 'unsafe-inline'",
    // self  — Next.js self-hosts Google Fonts at /_next/static/
    // data: — URL.createObjectURL previews in onboarding/dashboard
    // blob: — Web Share API image blobs
    // Cloudinary — reference face uploads (cloudinary_service.py)
    // replicate.delivery — AI-generated image CDN
    `img-src 'self' data: blob: https://res.cloudinary.com https://*.replicate.delivery`,
    // Fonts are self-hosted by next/font/google at build time
    "font-src 'self'",
    // Fetch calls go only to our own backend
    `connect-src 'self' ${apiUrl}`,
    // Prevent this app from being embedded in iframes
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
  ].join('; ')
}

/**
 * @param {{ apiUrl: string, isDev: boolean }} opts
 * @returns {{ key: string, value: string }[]}
 */
function buildSecurityHeaders({ apiUrl, isDev }) {
  return [
    { key: 'Content-Security-Policy',   value: buildCsp({ apiUrl, isDev }) },
    { key: 'X-Frame-Options',           value: 'DENY' },
    { key: 'X-Content-Type-Options',    value: 'nosniff' },
    { key: 'Referrer-Policy',           value: 'strict-origin-when-cross-origin' },
    { key: 'Permissions-Policy',        value: 'camera=(), microphone=(), geolocation=()' },
  ]
}

module.exports = { buildCsp, buildSecurityHeaders }
