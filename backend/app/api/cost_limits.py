"""
登入後依使用者限流的上限表（my-first-business#624、#634）

所有會花錢（Claude、Replicate、Cloudinary）的端點都在這裡登記，改數字只改這裡。
每個動作可以有多個時間窗，全部都要通過才放行；先檢查短的窗，被擋下時不會
占用長的窗的次數。

計數存在記憶體（沒設 REDIS_URL 時），每次部署歸零。
"""
MINUTE = 60
DAY = 24 * 60 * 60

# name: (給使用者看的動作名稱, [(次數上限, 時間窗秒數), ...])
COST_LIMITS: dict[str, tuple[str, list[tuple[int, int]]]] = {
    "analyze-appearance": ("分析參考圖", [(5, MINUTE)]),
    "generate-schedule":  ("批次生成排程", [(2, MINUTE)]),
    "regenerate":         ("一鍵重繪", [(3, MINUTE), (30, DAY)]),
    "create-persona":     ("建立 Persona", [(3, MINUTE), (10, DAY)]),
    "confirm-persona":    ("確認 Persona", [(3, MINUTE), (10, DAY)]),
    "create-chat":        ("建立聊天", [(5, MINUTE), (30, DAY)]),
    "synthesize":         ("合成草稿", [(3, MINUTE), (30, DAY)]),
    "chat-image":         ("上傳參考圖", [(10, MINUTE), (60, DAY)]),
    # 不花錢，但要驗密碼：防止拿登入狀態猜密碼（#642）
    "delete-account":     ("刪除帳號", [(5, MINUTE), (10, DAY)]),
    "change-password":    ("修改密碼", [(5, MINUTE), (10, DAY)]),
}

_PERIOD = {MINUTE: "每分鐘", DAY: "每天"}


def period_label(window: int) -> str:
    return _PERIOD.get(window, f"每 {window} 秒")


def wait_label(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds} 秒"
    if seconds < 3600:
        return f"{-(-seconds // 60)} 分鐘"
    return f"{-(-seconds // 3600)} 小時"
