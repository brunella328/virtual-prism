'use client'
import { useState } from 'react'
import { toDatetimeLocalValue, datetimeLocalToIso, formatScheduledTime } from '@/lib/datetime'

interface PostSchedulePanelProps {
  /** 目前的排程時間（ISO 8601）；沒排程時為空 */
  scheduledAt?: string | null
  /** 貼文是否處於已排程狀態 */
  isScheduled: boolean
  /** 貼文目前在月曆上的日期（"YYYY-MM-DD"），用來決定預設時間 */
  postDate: string
  /** 設定或修改排程；參數是帶當地時區的 ISO 8601 */
  onSchedule: (scheduledAtIso: string) => Promise<void> | void
  /** 取消排程 */
  onCancel: () => Promise<void> | void
}

/** 預設時間：貼文那天中午；已經過了就用明天此刻 */
function defaultValue(postDate: string, now: Date): string {
  const noon = new Date(`${postDate}T12:00`)
  if (!Number.isNaN(noon.getTime()) && noon.getTime() > now.getTime()) {
    return toDatetimeLocalValue(noon)
  }
  const tomorrow = new Date(now)
  tomorrow.setDate(tomorrow.getDate() + 1)
  return toDatetimeLocalValue(tomorrow)
}

/**
 * 貼文面板裡的排程區塊（my-first-business#617）。
 *
 * 排程只是提醒與月曆標記：系統不會在時間到時自動發布，
 * 這件事必須寫在畫面上，不能讓使用者以為設了就會發出去。
 */
export default function PostSchedulePanel({
  scheduledAt, isScheduled, postDate, onSchedule, onCancel,
}: PostSchedulePanelProps) {
  const current = isScheduled && scheduledAt ? scheduledAt : null
  const [value, setValue] = useState(() =>
    current ? toDatetimeLocalValue(new Date(current)) : defaultValue(postDate, new Date())
  )
  const [busy, setBusy] = useState(false)

  const now = new Date()
  const picked = value ? new Date(value) : null
  const inPast = !!picked && picked.getTime() <= now.getTime()
  const unchanged = !!current && !!picked && picked.getTime() === new Date(current).getTime()
  const canSubmit = !!value && !inPast && !unchanged && !busy

  const run = async (action: () => Promise<void> | void) => {
    setBusy(true)
    try { await action() } finally { setBusy(false) }
  }

  return (
    <div className="border-t pt-4 space-y-3">
      <p className="text-xs font-semibold text-gray-400 uppercase tracking-wide">排程</p>

      {current && (
        <p className="text-sm text-purple-700">
          已排程：<span className="font-semibold">{formatScheduledTime(current)}</span>
        </p>
      )}

      <div className="flex gap-2">
        <input
          type="datetime-local"
          aria-label="排程時間"
          value={value}
          min={toDatetimeLocalValue(now)}
          onChange={e => setValue(e.target.value)}
          disabled={busy}
          className="flex-1 border rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-gray-300 disabled:opacity-40"
        />
        <button
          onClick={() => run(() => onSchedule(datetimeLocalToIso(value)))}
          disabled={!canSubmit}
          className="px-4 py-2 border rounded-lg text-sm hover:bg-gray-50 disabled:opacity-40"
        >
          {current ? '更新時間' : '設定排程'}
        </button>
      </div>

      {inPast && <p className="text-xs text-amber-600">請選擇未來的時間</p>}

      {current && (
        <button
          onClick={() => run(onCancel)}
          disabled={busy}
          className="text-xs text-red-400 hover:text-red-600 disabled:opacity-40"
        >
          取消排程
        </button>
      )}

      <p className="text-xs text-gray-400">
        排程是提醒與月曆標記。系統不會自動發布，時間到了請自己按下方的「分享到社交平台」。
      </p>
    </div>
  )
}
