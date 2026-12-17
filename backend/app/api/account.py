"""
登入後的帳號操作：刪除帳號（my-first-business#642）、修改密碼（#646）

兩個都要登入，且要再輸入一次密碼：被偷走的 cookie 不能直接把帳號刪掉或換掉密碼。
依使用者限流，避免拿登入狀態猜密碼。

放在獨立模組：要用 deps.cost_limit，而 deps 依賴 auth.get_current_user，
寫在 auth.py 會循環 import。
"""
import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app.api import auth
from app.api.deps import cost_limit
from app.services import account_deletion, users_storage

router = APIRouter()
logger = logging.getLogger(__name__)


class DeleteAccountRequest(BaseModel):
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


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


@router.post("/change-password")
async def change_password(
    body: ChangePasswordRequest,
    response: Response,
    current_user: dict = Depends(cost_limit("change-password")),
):
    # 便宜的檢查先做，不必為了一定會失敗的請求跑 bcrypt
    auth._validate_password(body.new_password)
    if body.new_password == body.current_password:
        raise HTTPException(status_code=400, detail="新密碼不能與目前的密碼相同")

    old_hash = current_user["hashed_password"]
    ok = await asyncio.to_thread(auth._verify_password, body.current_password, old_hash)
    if not ok:
        raise HTTPException(status_code=403, detail="目前的密碼錯誤，密碼沒有變更")

    new_hash = await asyncio.to_thread(auth._hash_password, body.new_password)
    user = users_storage.change_password(current_user["uuid"], old_hash, new_hash)
    if not user:
        raise HTTPException(status_code=409, detail="密碼剛剛已被變更，請重新登入")

    # 其他裝置（含可能被偷走的登入）全部登出；這個裝置換一張新的憑證，維持登入
    auth._set_auth_cookie(response, auth._create_token(user["uuid"]))
    auth.clear_rate_limit(auth._login_failure_key(user["email"]))
    return {"message": "密碼已更新，其他裝置已登出。"}
