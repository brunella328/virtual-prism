"""
Chat session cleanup — 清掉被放棄的聊天 session

AC7（brunella328/virtual-prism#4）要求 session 結束後不保留對話記錄。
正常結束由 POST /publish 當場刪除；這個排程負責使用者中途離開、
永遠不會走到 publish 的那些 session。

環境變數：
  CHAT_SESSION_TTL_HOURS               session 存活上限（預設 24）
  CHAT_SESSION_CLEANUP_INTERVAL_HOURS  清掃頻率（預設 6）
"""
import asyncio
import logging
import os

from app.services.chat_session_storage import purge_expired_sessions

logger = logging.getLogger(__name__)

TTL_HOURS = float(os.getenv("CHAT_SESSION_TTL_HOURS", "24"))
INTERVAL_HOURS = float(os.getenv("CHAT_SESSION_CLEANUP_INTERVAL_HOURS", "6"))


def run_cleanup() -> int:
    """跑一次清掃，回傳刪除數量。"""
    removed = purge_expired_sessions(TTL_HOURS)
    if removed:
        logger.info("Chat session cleanup: removed %d expired session(s)", removed)
    return removed


async def cleanup_scheduler() -> None:
    """
    長駐 asyncio 任務：每 INTERVAL_HOURS 清一次。
    掛在 FastAPI lifespan 上，關機時被 cancel。

    單次清掃失敗不讓排程本身死掉——否則一次暫時性的檔案系統錯誤
    就會讓清掃永久停擺，session 又開始無限堆積。
    """
    interval = INTERVAL_HOURS * 3600
    logger.info(
        "Chat session cleanup scheduler started — ttl=%sh, interval=%sh",
        TTL_HOURS, INTERVAL_HOURS,
    )
    while True:
        await asyncio.sleep(interval)
        try:
            run_cleanup()
        except Exception as e:
            logger.error("Chat session cleanup failed: %s: %s", type(e).__name__, e)
