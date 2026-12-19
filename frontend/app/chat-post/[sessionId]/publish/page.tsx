"use client";

import { useState, useEffect } from "react";
import { useRouter, useParams } from "next/navigation";
import { apiGet, apiHeaders, apiUpload, apiDelete, ApiError } from "@/lib/api";
import { toDatetimeLocalValue, datetimeLocalToIso } from "@/lib/datetime";

const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export default function PublishPage() {
  const router = useRouter();
  const params = useParams();
  const sessionId = params.sessionId as string;

  const [draft, setDraft] = useState("");
  const [scheduledAt, setScheduledAt] = useState("");
  const [loading, setLoading] = useState(false);
  const [fetching, setFetching] = useState(true);
  const [error, setError] = useState("");

  // 參考圖（選填，Epic AC5）
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [imageError, setImageError] = useState("");

  // 從 session 讀草稿
  useEffect(() => {
    apiGet(`/api/chat-sessions/${sessionId}/draft`)
      .then((data) => {
        setDraft(data.draft_text ?? "");
        setImageUrl(data.image_url ?? null);
      })
      .catch(() => setError("無法載入草稿"))
      .finally(() => setFetching(false));
  }, [sessionId]);

  // 預設排程時間：明天同一時間
  useEffect(() => {
    const tomorrow = new Date();
    tomorrow.setDate(tomorrow.getDate() + 1);
    tomorrow.setSeconds(0, 0);
    // eslint-disable-next-line react-hooks/set-state-in-effect -- 「明天」依瀏覽器時間，放在 render 會與伺服器預渲染不一致
    setScheduledAt(toDatetimeLocalValue(tomorrow));
  }, []);

  const handleImageSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";          // 讓同一個檔案能再次選取
    if (!file) return;

    setUploading(true);
    setImageError("");
    try {
      const form = new FormData();
      form.append("image", file);
      const data = await apiUpload(`/api/chat-sessions/${sessionId}/image`, form);
      setImageUrl(data.image_url);
    } catch (err) {
      // 參考圖是選填的，上傳失敗不該擋住排程
      setImageError(
        err instanceof ApiError && err.status === 429
          ? `${err.message}；也可以不加參考圖直接排程`
          : "參考圖上傳失敗，可直接排程或稍後再試"
      );
    } finally {
      setUploading(false);
    }
  };

  const handleImageRemove = async () => {
    setUploading(true);
    setImageError("");
    try {
      await apiDelete(`/api/chat-sessions/${sessionId}/image`);
      setImageUrl(null);
    } catch {
      setImageError("移除失敗，請重試");
    } finally {
      setUploading(false);
    }
  };

  const handlePublish = async () => {
    if (!draft.trim() || !scheduledAt) return;
    setLoading(true);
    setError("");

    try {
      const res = await fetch(`${API}/api/chat-sessions/${sessionId}/publish`, {
        method: "POST",
        credentials: "include",
        headers: apiHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({
          final_text: draft,
          scheduled_at: datetimeLocalToIso(scheduledAt),
        }),
      });

      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail ?? "發布失敗");
      }

      router.push("/dashboard");
    } catch {
      setError("排程失敗，請重試");
    } finally {
      setLoading(false);
    }
  };

  if (fetching) {
    return (
      <main className="min-h-screen bg-gray-950 text-white flex items-center justify-center">
        <p className="text-gray-400">載入中...</p>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-gray-950 text-white flex flex-col items-center p-6 pt-12">
      <div className="w-full max-w-2xl">
        <h2 className="text-lg font-semibold mb-1">確認排程</h2>
        <p className="text-gray-500 text-sm mb-6">選擇時間後，貼文會排進內容日曆。系統不會自動發布，屆時請到內容頁分享。</p>

        {/* 草稿預覽 */}
        <div className="bg-gray-800/60 border border-gray-700 rounded-2xl p-5 mb-6">
          <p className="text-gray-400 text-xs mb-2 uppercase tracking-wide">草稿內容</p>
          <p className="text-white text-sm leading-relaxed whitespace-pre-wrap line-clamp-6">{draft}</p>
        </div>

        {/* 參考圖（選填） */}
        <div className="mb-6">
          <label className="block text-sm font-medium text-gray-300 mb-2">
            參考圖{" "}
            <span className="text-gray-500 font-normal">（選填，作為圖文風格參考）</span>
          </label>

          {imageUrl ? (
            <div className="flex items-center gap-3 bg-gray-800 border border-gray-700 rounded-xl p-3">
              <img
                src={imageUrl}
                alt="參考圖"
                className="h-16 w-16 object-cover rounded-lg"
              />
              <span className="flex-1 text-xs text-gray-400">已上傳</span>
              <button
                onClick={handleImageRemove}
                disabled={uploading}
                className="text-xs text-gray-400 hover:text-red-400 disabled:opacity-40"
              >
                {uploading ? "處理中…" : "移除 ✕"}
              </button>
            </div>
          ) : (
            <label className="block cursor-pointer rounded-xl border border-dashed border-gray-700 px-4 py-5 text-center text-sm text-gray-500 transition-colors hover:border-gray-500 hover:bg-gray-800/40">
              {uploading ? "上傳中…" : "選擇圖片（上限 10 MB）"}
              <input
                type="file"
                accept="image/*"
                className="hidden"
                disabled={uploading}
                onChange={handleImageSelect}
              />
            </label>
          )}

          {imageError && <p className="mt-2 text-xs text-amber-400">{imageError}</p>}
        </div>

        {/* 排程時間選擇 */}
        <div className="mb-6">
          <label className="block text-sm font-medium text-gray-300 mb-2">
            排程時間
          </label>
          <input
            type="datetime-local"
            value={scheduledAt}
            onChange={(e) => setScheduledAt(e.target.value)}
            min={toDatetimeLocalValue(new Date())}
            className="w-full bg-gray-800 border border-gray-700 rounded-xl px-4 py-3 text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
          />
        </div>

        {error && <p className="text-red-400 text-sm mb-4">{error}</p>}

        <div className="flex gap-3">
          <button
            onClick={() => router.back()}
            className="px-5 py-3 bg-gray-800 hover:bg-gray-700 text-gray-400 rounded-xl text-sm transition-colors"
            disabled={loading}
          >
            返回編輯
          </button>
          <button
            onClick={handlePublish}
            disabled={!draft.trim() || !scheduledAt || loading}
            className="flex-1 bg-purple-600 hover:bg-purple-500 disabled:opacity-50 text-white font-semibold py-3 rounded-xl transition-colors"
          >
            {loading ? "排程中..." : "確認排程 ✓"}
          </button>
        </div>
      </div>
    </main>
  );
}
