/**
 * lib/csp.js 的測試。
 *
 * 重點不是「dev 有 unsafe-eval」，而是「production 絕不能有」。
 * dev 的放寬是必要之惡（Fast Refresh 需要 eval），但一旦有人把它
 * 搬到共用路徑上，production 就跟著破功，而這種事不會有人察覺。
 * 所以 production 那幾條是這個檔案存在的理由。
 */

import { describe, expect, it } from 'vitest'

// eslint-disable-next-line @typescript-eslint/no-require-imports
const { buildCsp, buildSecurityHeaders } = require('./csp.js')

const API = 'https://api.example.test'

type Header = { key: string; value: string }

function directives(csp: string): Map<string, string> {
  return new Map(
    csp.split('; ').map((d) => {
      const i = d.indexOf(' ')
      return i === -1 ? [d, ''] : [d.slice(0, i), d.slice(i + 1)]
    }),
  )
}

describe('buildCsp — production 不得放寬', () => {
  const csp = buildCsp({ apiUrl: API, isDev: false })

  it('script-src 不含 unsafe-eval', () => {
    expect(directives(csp).get('script-src')).toBe("'self' 'unsafe-inline'")
  })

  it('整份 CSP 任何位置都不出現 unsafe-eval', () => {
    // 不只看 script-src：避免有人把 eval 放寬加到 default-src 之類的地方
    expect(csp).not.toContain('unsafe-eval')
  })

  it('production CSP 與加入 dev 分支前逐字相同（迴歸保護）', () => {
    expect(buildCsp({ apiUrl: 'http://localhost:8000', isDev: false })).toBe(
      "default-src 'self'; " +
        "script-src 'self' 'unsafe-inline'; " +
        "style-src 'self' 'unsafe-inline'; " +
        "img-src 'self' data: blob: https://res.cloudinary.com https://*.replicate.delivery; " +
        "font-src 'self'; " +
        "connect-src 'self' http://localhost:8000; " +
        "frame-ancestors 'none'; " +
        "base-uri 'self'; " +
        "form-action 'self'",
    )
  })
})

describe('buildCsp — dev 僅放寬 eval', () => {
  const dev = buildCsp({ apiUrl: API, isDev: true })

  it('script-src 含 unsafe-eval（Fast Refresh 需要）', () => {
    expect(directives(dev).get('script-src')).toBe(
      "'self' 'unsafe-inline' 'unsafe-eval'",
    )
  })

  it('除了 script-src，其餘 directive 與 production 完全一致', () => {
    const prod = directives(buildCsp({ apiUrl: API, isDev: false }))
    const d = directives(dev)

    expect([...d.keys()]).toEqual([...prod.keys()])
    for (const [name, value] of prod) {
      if (name === 'script-src') continue
      expect(d.get(name), `directive ${name} 不該因為 dev 而改變`).toBe(value)
    }
  })
})

describe('buildCsp — apiUrl', () => {
  it('connect-src 帶入傳入的 apiUrl', () => {
    expect(
      directives(buildCsp({ apiUrl: API, isDev: false })).get('connect-src'),
    ).toBe(`'self' ${API}`)
  })
})

describe('buildSecurityHeaders', () => {
  it('兩種模式的安全標頭組成相同，只有 CSP 會變', () => {
    const prod: Header[] = buildSecurityHeaders({ apiUrl: API, isDev: false })
    const dev: Header[] = buildSecurityHeaders({ apiUrl: API, isDev: true })

    expect(dev.map((h) => h.key)).toEqual(prod.map((h) => h.key))
    for (let i = 0; i < prod.length; i++) {
      if (prod[i].key === 'Content-Security-Policy') continue
      expect(dev[i]).toEqual(prod[i])
    }
  })

  it('保留其餘安全標頭', () => {
    const headers = new Map(
      (buildSecurityHeaders({ apiUrl: API, isDev: false }) as Header[]).map(
        (h) => [h.key, h.value],
      ),
    )
    expect(headers.get('X-Frame-Options')).toBe('DENY')
    expect(headers.get('X-Content-Type-Options')).toBe('nosniff')
    expect(headers.get('Referrer-Policy')).toBe('strict-origin-when-cross-origin')
    expect(headers.get('Permissions-Policy')).toBe(
      'camera=(), microphone=(), geolocation=()',
    )
  })
})

describe('next.config.js', () => {
  it('把安全標頭套用在所有路徑上', async () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const cfg = require('../next.config.js')
    const rules = await cfg.headers()

    expect(rules).toHaveLength(1)
    expect(rules[0].source).toBe('/(.*)')
    expect(
      rules[0].headers.some(
        (h: Header) => h.key === 'Content-Security-Policy',
      ),
    ).toBe(true)
  })

  it('只匯出設定物件——附加匯出會讓 Next 發出 Unrecognized key 警告', () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const cfg = require('../next.config.js')
    expect(Object.keys(cfg)).toEqual(['headers'])
  })
})
