"""
共用的授權 dependency

全域的 X-Api-Key 中介層（main.py）擋的是「不是我們前端發出的請求」，但那把 key
會打包進前端 bundle，等於公開——它不能當成任何人的身分證明。這裡的 dependency
才是真正的授權：

  get_current_user        登入（JWT HttpOnly cookie），定義在 app.api.auth
  require_persona_owner   登入，且 path 上的 persona_id 是自己的
  assert_owns_persona     同上，給 persona_id 來自 form／body 的端點用
  require_admin           獨立的管理金鑰，不出現在前端
  require_dev_tools       開發工具：要登入，production 一律 404

擁有者規則：PersonaCard 沒有擁有者欄位，系統的慣例是「一個帳號一個 persona，
persona_id 就是使用者的 uuid」。前端一直照這個慣例做，這裡把它變成強制。
"""
import hmac
import logging
import os

from fastapi import Depends, HTTPException, Request

from app.api.auth import get_current_user

logger = logging.getLogger(__name__)

ADMIN_KEY_HEADER = "X-Admin-Key"


def assert_owns_persona(persona_id: str, current_user: dict) -> None:
    """persona_id 不是登入者自己的就 403。

    不區分「不存在」與「不是你的」：兩者都回 403，不讓人用回應差異探測別人的 id。
    """
    if persona_id != current_user["uuid"]:
        raise HTTPException(status_code=403, detail="Access denied")


def require_persona_owner(
    persona_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """給 path 帶 {persona_id} 的端點用；回傳登入者。"""
    assert_owns_persona(persona_id, current_user)
    return current_user


def require_admin(request: Request) -> None:
    """Admin 端點：比對獨立的 ADMIN_API_KEY。

    fail closed——沒設定就整組停用，而不是退回去用公開的 API_SECRET_KEY。
    兩把 key 設成一樣等於沒設，同樣停用。
    """
    expected = os.getenv("ADMIN_API_KEY", "")
    if not expected:
        raise HTTPException(status_code=503, detail="Admin API is not configured")
    if hmac.compare_digest(expected.encode(), os.getenv("API_SECRET_KEY", "").encode()):
        logger.critical(
            "ADMIN_API_KEY equals API_SECRET_KEY — the latter ships in the frontend bundle. "
            "Admin API disabled until they differ."
        )
        raise HTTPException(status_code=503, detail="Admin API is not configured")

    provided = request.headers.get(ADMIN_KEY_HEADER, "")
    if not hmac.compare_digest(provided.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Unauthorized")


def require_dev_tools(current_user: dict = Depends(get_current_user)) -> dict:
    """開發工具（回測、模型比較）：會花生圖的錢又沒有額度，production 不開放。

    與 /api/auth/dev/* 同一套做法。回 404 而不是 403，不透露端點存在。
    """
    if os.getenv("ENV", "development") == "production":
        raise HTTPException(status_code=404, detail="Not found")
    return current_user


def cost_limit(name: str):
    """登入後依使用者 uuid 計數的限流，上限查 app/api/cost_limits.py。

    放在登入（與擁有者）檢查之後：未登入的請求在那裡就被擋下，
    不會占用任何人的額度；每位使用者各自計數，不會互相影響。
    """
    from app.api.cost_limits import COST_LIMITS, period_label, wait_label
    label, windows = COST_LIMITS[name]  # 名稱打錯在 import 時就失敗，不會變成沒有限流

    def dependency(current_user: dict = Depends(get_current_user)) -> dict:
        from app.services.rate_limiter import is_rate_limited, retry_after
        for max_requests, window in sorted(windows, key=lambda w: w[1]):
            key = f"rl:user:{name}:{window}:{current_user['uuid']}"
            if is_rate_limited(key, max_requests, window):
                wait = retry_after(key, window)
                raise HTTPException(
                    status_code=429,
                    detail=f"{label}次數已達上限（{period_label(window)}最多 {max_requests} 次），請 {wait_label(wait)}後再試",
                    headers={"Retry-After": str(wait)},
                )
        return current_user

    dependency.cost_limit_name = name  # 讓測試能確認每個花錢的端點都有掛上
    return dependency
