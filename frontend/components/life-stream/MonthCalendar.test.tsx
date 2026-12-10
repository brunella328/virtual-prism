/**
 * Tests — MonthCalendar 的狀態圖例與色點
 *
 * Sub-task: brunella328/my-first-business#606
 *
 * 這裡鎖兩件事：
 *   1. 圖例只列真的會出現的狀態（先前列著永遠不會出現的「已核准」「已發布」）
 *   2. 色點與圖例來自同一來源，所以不可能再漂移
 *
 * 其中「shared 不得與 draft 同色」是本次修掉的實際 bug：shared 原本沒有
 * 對應顏色、掉進灰色 fallback，使得已分享的貼文和草稿在日曆上完全一樣。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, cleanup } from '@testing-library/react'

import MonthCalendar, { STATUS_LEGEND, type DayContent } from './MonthCalendar'

/** 用 focusDate 鎖定月份，測試才不受「今天是哪天」影響 */
const MONTH = '2026-07'
const FOCUS = `${MONTH}-15`

function aPost(day: number, status: DayContent['status']): DayContent {
  return {
    post_id: `post-${day}-${status}`,
    day,
    date: `${MONTH}-${String(day).padStart(2, '0')}`,
    scene: '場景',
    caption: '文案',
    seed: 1,
    status,
  }
}

function renderCalendar(schedule: DayContent[]) {
  const { container } = render(
    <MonthCalendar
      schedule={schedule}
      onAddPost={vi.fn()}
      onSelectPost={vi.fn()}
      focusDate={FOCUS}
    />,
  )
  return container
}

/** 貼文色點：絕對定位的小圓點（圖例的圓點是 inline-block，不會混到） */
function postDotClasses(container: HTMLElement): string[] {
  return Array.from(
    container.querySelectorAll('span.absolute.rounded-full'),
  ).map((el) => el.className)
}

function legendColorOf(status: string): string {
  const entry = STATUS_LEGEND.find((e) => e.status === status)
  if (!entry) throw new Error(`圖例沒有 ${status}`)
  return entry.color
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date(`${FOCUS}T12:00:00`))
})

afterEach(() => {
  vi.useRealTimers()
  cleanup()
})

describe('圖例只列真的會出現的狀態', () => {
  it('列出 draft / scheduled / shared / regenerating 四個', () => {
    expect(STATUS_LEGEND.map((e) => e.status)).toEqual([
      'draft',
      'scheduled',
      'shared',
      'regenerating',
    ])
  })

  it('標籤沿用 dashboard 的詞彙', () => {
    expect(STATUS_LEGEND.map((e) => e.label)).toEqual([
      '草稿',
      '已排程',
      '已分享',
      '重繪中',
    ])
  })

  it.each(['已核准', '已發布', '待發布'])(
    '不再出現「%s」——沒有任何寫入端，系統也不會自動發布',
    (gone) => {
      const container = renderCalendar([])
      expect(container.textContent).not.toContain(gone)
    },
  )

  it('畫面上的圖例文字與 STATUS_LEGEND 一致', () => {
    const container = renderCalendar([])
    for (const { label } of STATUS_LEGEND) {
      expect(container.textContent).toContain(label)
    }
  })
})

describe('色點與圖例同源，不會漂移', () => {
  it.each(STATUS_LEGEND.map((e) => [e.status, e.color] as const))(
    'status=%s 的色點用圖例同一個顏色 (%s)',
    (status, color) => {
      const container = renderCalendar([aPost(10, status as DayContent['status'])])
      const dots = postDotClasses(container)
      expect(dots).toHaveLength(1)
      expect(dots[0]).toContain(color)
    },
  )

  it('四種狀態的顏色互不相同', () => {
    const colors = STATUS_LEGEND.map((e) => e.color)
    expect(new Set(colors).size).toBe(colors.length)
  })
})

describe('已分享不得與草稿同色（#606 修的 bug）', () => {
  it('shared 與 draft 的圖例顏色不同', () => {
    expect(legendColorOf('shared')).not.toBe(legendColorOf('draft'))
  })

  it('同一天的 draft 與 shared 渲染出不同顏色的色點', () => {
    const container = renderCalendar([aPost(10, 'draft'), aPost(10, 'shared')])
    const dots = postDotClasses(container)
    expect(dots).toHaveLength(2)

    const draftColor = legendColorOf('draft')
    const sharedColor = legendColorOf('shared')
    expect(dots.some((c) => c.includes(draftColor))).toBe(true)
    expect(dots.some((c) => c.includes(sharedColor))).toBe(true)
  })

  it('shared 不會落到灰色 fallback', () => {
    const container = renderCalendar([aPost(10, 'shared')])
    expect(postDotClasses(container)[0]).not.toContain('bg-gray-400')
  })
})

describe('未知狀態', () => {
  it('落到灰色 fallback 而不是沒有顏色', () => {
    // 後端若哪天多出一個狀態，色點仍要畫得出來
    const odd = { ...aPost(10, 'draft'), status: 'something-new' as unknown as DayContent['status'] }
    const container = renderCalendar([odd])
    expect(postDotClasses(container)[0]).toContain('bg-gray-400')
  })
})
