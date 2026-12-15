/**
 * Tests — 排程時間的本地時間轉換（my-first-business#617）
 */
import { describe, it, expect } from 'vitest'
import { toDatetimeLocalValue, datetimeLocalToIso, formatScheduledTime } from './datetime'

describe('toDatetimeLocalValue', () => {
  it('用當地時間的年月日時分，不是 UTC', () => {
    const d = new Date(2026, 11, 20, 7, 5)   // 當地 12/20 07:05
    expect(toDatetimeLocalValue(d)).toBe('2026-12-20T07:05')
  })

  it('個位數補零', () => {
    expect(toDatetimeLocalValue(new Date(2026, 0, 3, 9, 4))).toBe('2026-01-03T09:04')
  })

  it('輸入框讀回來是同一個時刻', () => {
    const d = new Date(2026, 11, 20, 23, 59)
    expect(new Date(toDatetimeLocalValue(d)).getTime()).toBe(d.getTime())
  })
})

describe('datetimeLocalToIso', () => {
  it('台灣時區：帶 +08:00，日期維持使用者選的那天', () => {
    expect(datetimeLocalToIso('2026-12-20T07:30', 480)).toBe('2026-12-20T07:30:00+08:00')
  })

  it('凌晨的時間不會被換成 UTC 的前一天', () => {
    const iso = datetimeLocalToIso('2026-12-20T00:15', 480)
    expect(iso.slice(0, 10)).toBe('2026-12-20')
    expect(new Date(iso).toISOString()).toBe('2026-12-19T16:15:00.000Z')
  })

  it('負的與非整點時區', () => {
    expect(datetimeLocalToIso('2026-12-20T07:30', -300)).toBe('2026-12-20T07:30:00-05:00')
    expect(datetimeLocalToIso('2026-12-20T07:30', 330)).toBe('2026-12-20T07:30:00+05:30')
    expect(datetimeLocalToIso('2026-12-20T07:30', 0)).toBe('2026-12-20T07:30:00+00:00')
  })

  it('預設用瀏覽器時區，且代表同一個時刻', () => {
    const value = '2026-12-20T07:30'
    const iso = datetimeLocalToIso(value)
    expect(iso).toMatch(/^2026-12-20T07:30:00[+-]\d{2}:\d{2}$/)
    expect(new Date(iso).getTime()).toBe(new Date(value).getTime())
  })

  it('已帶秒數的值不重複補秒', () => {
    expect(datetimeLocalToIso('2026-12-20T07:30:45', 480)).toBe('2026-12-20T07:30:45+08:00')
  })
})

describe('formatScheduledTime', () => {
  it('顯示當地的月日與時分', () => {
    const iso = datetimeLocalToIso('2026-12-20T07:05')
    expect(formatScheduledTime(iso)).toBe('12月20日 07:05')
  })
})
