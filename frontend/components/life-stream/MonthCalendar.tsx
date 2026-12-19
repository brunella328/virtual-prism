'use client'
import { useState, useMemo, useEffect } from 'react'

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface DayContent {
  post_id: string
  day: number
  date: string
  scene: string
  caption: string
  scene_prompt?: string
  image_url?: string
  image_prompt?: string
  seed: number
  status: 'draft' | 'shared' | 'approved' | 'published' | 'rejected' | 'regenerating' | 'scheduled'
  hashtags?: string[]
  scheduledAt?: string
  scheduled_at?: string   // backend field name (snake_case)
}

interface MonthCalendarProps {
  schedule: DayContent[]
  onAddPost: (date: string) => void          // trigger AddPostModal
  onSelectPost: (post: DayContent) => void   // open detail panel
  focusDate?: string                         // YYYY-MM-DD，切換到該月份
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

const WEEKDAYS = ['日', '一', '二', '三', '四', '五', '六']

/**
 * 狀態的顏色與標籤——圖例與色點都從這裡產生，是唯一來源。
 *
 * 先前圖例與顏色對應各寫一份，於是漂移成：圖例列著永遠不會出現的
 * 「已核准」(approved) 和「已發布」(published)，而真正會出現的 shared
 * 沒有顏色、掉進灰色 fallback，使得已分享的貼文和草稿長得一模一樣。
 *
 * 這裡只列實際會被寫入的狀態（盤過每個寫入端）：
 *   draft        life_stream_service、dashboard 重繪結束
 *   scheduled    api/chat_sessions.py 的 publish 端點
 *   shared       dashboard 的 Web Share 成功後
 *   regenerating dashboard 重繪進行中
 * 其餘（approved / published / rejected / failed）無任何寫入端，
 * 系統也沒有自動發布機制，故不列。要新增狀態就加在這裡，圖例會自動跟上。
 *
 * 標籤沿用 dashboard 的 STATUS_LABEL 詞彙，避免兩處叫法不同。
 */
const STATUS_STYLE = {
  draft:        { label: '草稿',   dot: 'bg-gray-400' },
  scheduled:    { label: '已排程', dot: 'bg-purple-500' },
  shared:       { label: '已分享', dot: 'bg-blue-500' },
  regenerating: { label: '重繪中', dot: 'bg-yellow-400' },
} as const satisfies Record<string, { label: string; dot: string }>

export const STATUS_LEGEND = Object.entries(STATUS_STYLE).map(
  ([status, { label, dot }]) => ({ status, label, color: dot }),
)

function statusDot(status: string): string {
  return STATUS_STYLE[status as keyof typeof STATUS_STYLE]?.dot ?? 'bg-gray-400'
}

function toDateStr(year: number, month: number, day: number): string {
  return `${year}-${String(month + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`
}

function getDaysInMonth(year: number, month: number): number {
  return new Date(year, month + 1, 0).getDate()
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export default function MonthCalendar({ schedule, onAddPost, onSelectPost, focusDate }: MonthCalendarProps) {
  const today = new Date()
  const [viewYear, setViewYear] = useState(today.getFullYear())
  const [viewMonth, setViewMonth] = useState(today.getMonth())

  useEffect(() => {
    if (!focusDate) return
    const d = new Date(focusDate + 'T00:00:00')
    // eslint-disable-next-line react-hooks/set-state-in-effect -- 外部指定要看的日期時才跳月份，之後使用者仍可自己換月
    setViewYear(d.getFullYear())
    setViewMonth(d.getMonth())
  }, [focusDate])

  const todayStr = toDateStr(today.getFullYear(), today.getMonth(), today.getDate())

  // Group posts by date
  const postsByDate = useMemo(() => {
    const map = new Map<string, DayContent[]>()
    for (const post of schedule) {
      const list = map.get(post.date) ?? []
      list.push(post)
      map.set(post.date, list)
    }
    return map
  }, [schedule])

  // Build calendar grid: leading nulls + date strings
  const daysInMonth = getDaysInMonth(viewYear, viewMonth)
  const firstWeekday = new Date(viewYear, viewMonth, 1).getDay()
  const cells: (string | null)[] = [
    ...Array(firstWeekday).fill(null),
    ...Array.from({ length: daysInMonth }, (_, i) =>
      toDateStr(viewYear, viewMonth, i + 1)
    ),
  ]

  // Month navigation
  const prevMonth = () => {
    if (viewMonth === 0) { setViewYear(y => y - 1); setViewMonth(11) }
    else setViewMonth(m => m - 1)
  }
  const nextMonth = () => {
    if (viewMonth === 11) { setViewYear(y => y + 1); setViewMonth(0) }
    else setViewMonth(m => m + 1)
  }

  const monthLabel = `${viewYear} 年 ${viewMonth + 1} 月`

  return (
    <div className="space-y-3">
      {/* Month navigation */}
      <div className="flex items-center justify-between">
        <button
          onClick={prevMonth}
          className="p-2 rounded-lg hover:bg-gray-100 text-gray-500"
        >
          ‹
        </button>
        <h2 className="font-semibold text-base">{monthLabel}</h2>
        <button
          onClick={nextMonth}
          className="p-2 rounded-lg hover:bg-gray-100 text-gray-500"
        >
          ›
        </button>
      </div>

      {/* Weekday headers */}
      <div className="grid grid-cols-7 text-center">
        {WEEKDAYS.map(d => (
          <div key={d} className="text-xs text-gray-400 py-1">{d}</div>
        ))}
      </div>

      {/* Calendar grid */}
      <div className="grid grid-cols-7 gap-1">
        {cells.map((dateStr, idx) => {
          if (!dateStr) return <div key={`pad-${idx}`} />

          const posts = postsByDate.get(dateStr) ?? []
          const isToday = dateStr === todayStr
          const isPast = dateStr < todayStr
          const dayNum = parseInt(dateStr.slice(8), 10)
          const canAdd = posts.length < 3

          return (
            <div
              key={dateStr}
              className={`
                rounded-lg border min-h-[72px] p-1 flex flex-col gap-0.5 cursor-pointer
                transition-colors
                ${isToday ? 'border-black bg-gray-50' : 'border-gray-100 hover:border-gray-300'}
                ${isPast && posts.length === 0 ? 'opacity-40' : ''}
              `}
              onClick={() => {
                if (posts.length === 0 && canAdd) {
                  onAddPost(dateStr)
                }
              }}
            >
              {/* Day number */}
              <div className="flex items-center justify-between px-0.5">
                <span className={`text-xs font-medium ${isToday ? 'text-black' : 'text-gray-500'}`}>
                  {dayNum}
                </span>
                {canAdd && posts.length > 0 && (
                  <button
                    onClick={e => { e.stopPropagation(); onAddPost(dateStr) }}
                    className="text-gray-300 hover:text-gray-600 text-xs leading-none"
                    title="新增貼文"
                  >
                    +
                  </button>
                )}
              </div>

              {/* Post thumbnails */}
              {posts.length > 0 && (
                <div className={`grid gap-0.5 flex-1 ${posts.length === 1 ? 'grid-cols-1' : 'grid-cols-3'}`}>
                  {posts.map(post => (
                    <div
                      key={post.post_id}
                      onClick={e => { e.stopPropagation(); onSelectPost(post) }}
                      className="relative aspect-square rounded overflow-hidden bg-gray-200 hover:ring-2 hover:ring-black"
                    >
                      {post.image_url ? (
                        <img
                          src={post.image_url}
                          alt={post.scene}
                          className="w-full h-full object-cover"
                        />
                      ) : (
                        <div className="w-full h-full flex items-center justify-center text-gray-400 text-[10px]">
                          {post.status === 'regenerating' ? '...' : '?'}
                        </div>
                      )}
                      {/* Status dot */}
                      <span className={`absolute bottom-0.5 right-0.5 w-1.5 h-1.5 rounded-full ${statusDot(post.status)}`} />
                    </div>
                  ))}
                </div>
              )}

              {/* Empty day hint */}
              {posts.length === 0 && !isPast && (
                <div className="flex-1 flex items-center justify-center text-gray-200 text-xs">
                  +
                </div>
              )}
            </div>
          )
        })}
      </div>

      {/* Legend */}
      <div className="flex gap-4 text-xs text-gray-400 pt-1">
        {STATUS_LEGEND.map(({ label, color }) => (
          <div key={label} className="flex items-center gap-1">
            <span className={`w-2 h-2 rounded-full inline-block ${color}`} />
            {label}
          </div>
        ))}
      </div>
    </div>
  )
}
