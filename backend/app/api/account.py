"""
刪除帳號（my-first-business#642）

POST /api/auth/delete-account — 要登入，且要再輸入一次密碼：被偷走的 cookie
不能直接把帳號刪掉。依使用者限流，避免拿登入狀態猜密碼。

放在獨立模組：要用 deps.cost_limit，而 deps 依賴 auth.get_current_user，
寫在 auth.py 會循環 import。
"""
import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app.api import auth
from app.api.deps import cost_limit
from app.services import account_deletion

router = APIRouter()
logger = logging.getLogger(__name__)


class DeleteAccountRequest(BaseModel):
    password: str


@router.post("/delete-account")
async def delete_account(
    body: DeleteAccountRequest,
    response: Response,
    current_user: dict = Depends(cost_limit("delete-account")),
):
    ok = await asyncio.to_thread(auth._verify_password, body.password, current_user["hashed_password"])
    if not ok:
        raise HTTPException(status_code=403, detail="密碼錯誤，帳號沒有刪除")

    user_uuid = current_user["uuid"]
    image_ids = account_deletion.collect_image_ids(user_uuid)
    removed = account_deletion.delete_local_data(user_uuid)
    logger.info(f"Account {user_uuid} deleted: {removed}, {len(image_ids)} images queued")

    response.delete_cookie(key="token", path="/", samesite="none" if auth._IS_PRODUCTION else "lax")
    deleted, failed = await account_deletion.delete_images(image_ids)
    return {"message": "帳號與資料已刪除", "images_deleted": deleted, "images_failed": failed}
