/**
 * 守門測試 — 正式網站不放開發用的頁面（my-first-business#645）
 *
 * `/debug`（顯示 localStorage、打 localhost:8000）與 `/poc/model-comparison` 曾經
 * 隨正式網站一起部署、任何人都打得開。後端的開發工具端點在正式環境回 404，
 * 頁面本身也不該對外。要做開發用的畫面，放在 `npm run dev` 才會用到的地方，
 * 不要放進 app/。
 */
import { describe, it, expect } from 'vitest'
import { readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'

const APP_DIR = join(__dirname)
const DEV_ONLY = /^(debug|poc|dev|test|sandbox|playground)$/i

function routeSegments(dir: string): string[] {
  return readdirSync(dir).flatMap(name => {
    const full = join(dir, name)
    if (!statSync(full).isDirectory() || name === 'node_modules') return []
    return [name, ...routeSegments(full)]
  })
}

describe('app/ has no dev-only pages', () => {
  it('no route segment looks like a dev tool', () => {
    expect(routeSegments(APP_DIR).filter(s => DEV_ONLY.test(s))).toEqual([])
  })

  it('the pattern catches the pages that used to ship', () => {
    expect(['debug', 'poc', 'Dev'].every(s => DEV_ONLY.test(s))).toBe(true)
    expect(['dashboard', 'settings', 'reset-password'].some(s => DEV_ONLY.test(s))).toBe(false)
  })
})
