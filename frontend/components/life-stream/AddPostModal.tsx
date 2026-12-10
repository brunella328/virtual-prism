'use client'
import { useState } from 'react'

interface AddPostModalProps {
  date: string               // "2026-03-15"
  personaContentTypes?: string[]  // Persona 預設內容類型
  onConfirm: (hint: string, refImage: File | null, contentType: string | null) => void
  onCancel: () => void
  loading: boolean
  onChatPost?: () => void    // 聊天發文：離開 modal 走問答流程，未傳則不顯示入口
}

function formatDateLabel(dateStr: string): string {
  const d = new Date(dateStr + 'T00:00:00')
  return d.toLocaleDateString('zh-TW', { month: 'long', day: 'numeric', weekday: 'short' })
}

export default function AddPostModal({ date, personaContentTypes, onConfirm, onCancel, loading, onChatPost }: AddPostModalProps) {
  const [hint, setHint] = useState('')
  const [refImage, setRefImage] = useState<File | null>(null)
  const [refPreview, setRefPreview] = useState<string | null>(null)
  const [contentType, setContentType] = useState<string | null>(
    personaContentTypes && personaContentTypes.length > 0 ? personaContentTypes[0] : null
  )

  const contentTypeLabels: Record<string, string> = {
    educational: '📚 知識分享',
    entertainment: '🎉 娛樂互動',
    promotional: '📢 產品推廣',
    engagement: '💬 社群互動',
    personal_story: '📖 個人故事',
  }

  const contentTypeOptions = ['educational', 'entertainment', 'promotional', 'engagement', 'personal_story']

  return (
    <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50 p-4">
      <div className="bg-white rounded-2xl p-6 w-full max-w-sm space-y-4 shadow-xl">
        <div>
          <h3 className="font-bold text-lg">新增貼文</h3>
          <p className="text-gray-500 text-sm mt-1">
            為 <span className="font-medium text-black">{formatDateLabel(date)}</span> 生成一篇 AI 貼文？
          </p>
        </div>

        <p className="text-xs text-gray-400">
          AI 將根據你的人設自動規劃場景、文案並生成圖片，約需 30–60 秒。
        </p>

        <div>
          <label className="block text-xs font-medium mb-2 text-gray-600">
            內容類型 {personaContentTypes && personaContentTypes.length > 0 && (
              <span className="text-gray-400 font-normal">(預設: {contentTypeLabels[personaContentTypes[0]]})</span>
            )}
          </label>
          <div className="grid grid-cols-2 gap-1.5">
            {contentTypeOptions.map(type => {
              const isSelected = contentType === type
              return (
                <button
                  key={type}
                  type="button"
                  onClick={() => setContentType(type)}
                  disabled={loading}
                  className={`
                    px-2 py-1.5 rounded-lg text-xs font-medium transition-all
                    ${isSelected
                      ? 'bg-black text-white'
                      : 'border border-gray-300 hover:border-black hover:bg-gray-50'
                    }
                    disabled:opacity-50
                  `}
                >
                  {contentTypeLabels[type]}
                </button>
              )
            })}
          </div>
        </div>

        <div className="space-y-3">
          <input
            type="text"
            value={hint}
            onChange={e => setHint(e.target.value)}
            placeholder="偏好描述（選填）：戶外氛圍、穿白色..."
            className="w-full border rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-gray-300"
            disabled={loading}
          />

          <label className="block border border-dashed border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-400 cursor-pointer hover:bg-gray-50 text-center">
            {refPreview
              ? <img src={refPreview} alt="參考圖" className="h-16 mx-auto object-contain rounded" />
              : '上傳參考圖（選填）'}
            <input type="file" accept="image/*" className="hidden"
              disabled={loading}
              onChange={e => {
                const f = e.target.files?.[0] || null
                setRefImage(f)
                setRefPreview(f ? URL.createObjectURL(f) : null)
              }} />
          </label>
          {refImage && (
            <button
              onClick={() => { setRefImage(null); setRefPreview(null) }}
              className="text-xs text-gray-400 hover:text-red-500 w-full text-center"
            >
              移除參考圖 ✕
            </button>
          )}
        </div>

        <div className="flex gap-3">
          <button
            onClick={() => onConfirm(hint, refImage, contentType)}
            disabled={loading}
            className="flex-1 bg-black text-white py-2.5 rounded-xl text-sm font-medium hover:bg-gray-800 disabled:opacity-50 flex items-center justify-center gap-2"
          >
            {loading ? (
              <>
                <span className="animate-spin inline-block">🌈</span>
                生成中...
              </>
            ) : '生成'}
          </button>
          <button
            onClick={onCancel}
            disabled={loading}
            className="flex-1 border py-2.5 rounded-xl text-sm hover:bg-gray-50 disabled:opacity-40"
          >
            取消
          </button>
        </div>

        {onChatPost && (
          <div className="pt-3 border-t border-gray-100">
            <button
              type="button"
              onClick={onChatPost}
              disabled={loading}
              className="w-full rounded-xl border border-gray-200 px-3 py-2.5 text-left transition-all hover:border-black hover:bg-gray-50 disabled:opacity-40"
            >
              <span className="block text-sm font-medium">💬 聊天發文</span>
              <span className="block text-xs text-gray-400 mt-0.5">
                不出圖，由 AI 問答引導你整理成一篇長文
              </span>
            </button>
          </div>
        )}
      </div>
    </div>
  )
}
