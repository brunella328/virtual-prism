"""
Rate limiter 的計數儲存：Redis（有設 REDIS_URL 時）或單一 process 的記憶體。

三種用法：
  - app/main.py 的 middleware：依客戶端 IP 計數（註冊、登入，還沒登入所以只能看 IP）
  - app/api/deps.py 的 cost_limit：登入之後依使用者 uuid 計數（上限表在 app/api/cost_limits.py）
  - app/api/auth.py 的登入：依 Email 計數，每次嘗試先記一筆、成功就 clear，所以留下的都是失敗（#643）
"""
import logging
import math
import os
import threading
import time
import uuid as _uuid
from collections import defaultdict

logger = logging.getLogger(__name__)

# Try to connect to Redis; fall back to in-memory if REDIS_URL is absent or unreachable.
_redis = None
_redis_url = os.getenv("REDIS_URL", "")
if _redis_url:
    try:
        import redis as _redis_module
        _redis = _redis_module.from_url(_redis_url, decode_responses=True, socket_connect_timeout=2)
        _redis.ping()
        logger.info("Rate limiter: connected to Redis at %s", _redis_url.split("@")[-1])
    except Exception as exc:
        logger.warning("Rate limiter: Redis unavailable (%s) — falling back to in-memory", exc)
        _redis = None
else:
    logger.info("Rate limiter: REDIS_URL not set — using in-memory store")

# In-memory fallback store (single-process only)
_rate_store: dict = defaultdict(list)
# 同步端點跑在 threadpool：檢查與記錄要一起做，否則同時進來的請求都會在記錄前通過檢查
_memory_lock = threading.Lock()


def is_rate_limited(key: str, max_req: int, window: int) -> bool:
    """
    Sliding-window rate check.
    Returns True if the request should be rejected (limit exceeded).
    Uses Redis sorted-set when available, in-memory list otherwise.
    """
    if _redis is not None:
        now = time.time()
        pipe = _redis.pipeline()
        pipe.zremrangebyscore(key, "-inf", now - window)   # evict stale entries
        pipe.zcard(key)                                     # count remaining
        _, count = pipe.execute()
        if count >= max_req:
            return True
        # Allow — record this request
        _redis.zadd(key, {str(_uuid.uuid4()): now})
        _redis.expire(key, window + 1)
        return False
    with _memory_lock:
        now = time.monotonic()
        _rate_store[key] = [t for t in _rate_store[key] if now - t < window]
        if len(_rate_store[key]) >= max_req:
            return True
        _rate_store[key].append(now)
        return False


def retry_after(key: str, window: int) -> int:
    """被擋下之後還要等幾秒，才會有一筆舊紀錄滑出時間窗（至少 1 秒）。"""
    if _redis is not None:
        oldest = _redis.zrange(key, 0, 0, withscores=True)
        if not oldest:
            return 1
        remaining = window - (time.time() - oldest[0][1])
    else:
        entries = _rate_store.get(key) or []
        if not entries:
            return 1
        remaining = window - (time.monotonic() - min(entries))
    return max(1, math.ceil(remaining))

def clear(key: str) -> None:
    """清掉一個 key 的所有紀錄。"""
    if _redis is not None:
        _redis.delete(key)
        return
    with _memory_lock:
        _rate_store.pop(key, None)


def backend_name() -> str:
    return "redis" if _redis is not None else "memory"
