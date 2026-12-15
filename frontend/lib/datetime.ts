/**
 * 排程時間的本地時間轉換。
 *
 * <input type="datetime-local"> 的值是「使用者當地時間、不帶時區」的字串。
 * 不可用 toISOString() 來產生或解讀它：那是 UTC，在台灣會差 8 小時，
 * 而且後端用時間字串的日期決定貼文落在月曆哪一天，早上的排程會跑到前一天。
 */

const pad = (n: number) => String(n).padStart(2, '0')

/** Date → datetime-local 輸入框的值（當地時間 "YYYY-MM-DDTHH:mm"） */
export function toDatetimeLocalValue(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/**
 * datetime-local 的值 → 帶當地時區的 ISO 8601（"2026-12-20T07:30:00+08:00"）。
 * 日期部分維持使用者選的那一天。
 *
 * offsetMinutes 是當地時間比 UTC 快幾分鐘（台灣 480），預設取瀏覽器在該時刻的時區。
 */
export function datetimeLocalToIso(
  value: string,
  offsetMinutes: number = -new Date(value).getTimezoneOffset(),
): string {
  const withSeconds = value.length === 16 ? `${value}:00` : value
  const sign = offsetMinutes < 0 ? '-' : '+'
  const abs = Math.abs(offsetMinutes)
  return `${withSeconds}${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`
}

/** 排程時間的顯示文字，例如「12月20日 07:30」 */
export function formatScheduledTime(iso: string): string {
  const d = new Date(iso)
  return `${d.getMonth() + 1}月${d.getDate()}日 ${pad(d.getHours())}:${pad(d.getMinutes())}`
}
