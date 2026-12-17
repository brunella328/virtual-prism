from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form

from app.api.uploads import read_optional_image
from pydantic import BaseModel
from typing import Optional
import anthropic
import logging
from app.services import life_stream_service, users_storage
from app.api.auth import get_current_user
from app.api.deps import assert_owns_persona, require_persona_owner, cost_limit

router = APIRouter()
logger = logging.getLogger(__name__)

POST_QUOTA = 3  # 每帳號生成圖文總上限

class GenerateScheduleRequest(BaseModel):
    # persona 已移除：後端直接從 persona_storage 讀取，前端不需傳入
    appearance_prompt: Optional[str] = ""

class GeneratePostRequest(BaseModel):
    date: str  # ISO format: "2026-03-15"
    appearance_prompt: Optional[str] = ""

class RegenerateRequest(BaseModel):
    scene_prompt: str           # 原始場景描述（Claude 生成的 scene_prompt）
    instruction: Optional[str] = ""
    persona_id: Optional[str] = None

@router.post("/generate-schedule/{persona_id}")
async def generate_schedule(
    persona_id: str,
    req: GenerateScheduleRequest,
    current_user: dict = Depends(require_persona_owner),
    _rate_limit: dict = Depends(cost_limit("generate-schedule")),
):
    """T6: 根據人設自動規劃 SCHEDULE_DAYS 天圖文內容（含生圖）"""
    _verify_persona(persona_id)
    # 一整批要 SCHEDULE_DAYS 篇，生成前先預扣（#635）；剩的不夠就不生成
    batch_size = life_stream_service.SCHEDULE_DAYS
    _reserve_or_403(current_user["uuid"], batch_size, batch=True)
    produced = 0
    try:
        result = await life_stream_service.generate_weekly_schedule(
            persona_id=persona_id,
            appearance_prompt=req.appearance_prompt or "",
        )
        produced = len(result["schedule"])
        return result
    except ValueError as e:
        # Persona 不存在或 JSON 格式錯誤
        logger.error(f"ValueError in generate_schedule: {e}")
        raise HTTPException(status_code=400, detail=f"❌ 人設資料錯誤：{str(e)}")
    except anthropic.RateLimitError as e:
        # Claude API rate limit
        logger.error(f"Claude RateLimitError: {e}")
        raise HTTPException(
            status_code=429, 
            detail="⏳ Claude API 達到使用上限（每分鐘 50,000 tokens）。請等待 1-2 分鐘後重試。"
        )
    except anthropic.APIError as e:
        # 其他 Claude API 錯誤
        logger.error(f"Claude APIError: {e}")
        raise HTTPException(status_code=500, detail=f"❌ Claude API 錯誤：{str(e)}")
    except RuntimeError as e:
        # Replicate API 錯誤或其他運行時錯誤
        error_msg = str(e)
        if "Rate limited" in error_msg or "429" in error_msg:
            logger.error(f"Replicate rate limit: {e}")
            raise HTTPException(
                status_code=429,
                detail="⏳ Replicate API 達到使用上限。請等待 1-2 分鐘後重試。"
            )
        else:
            logger.error(f"RuntimeError in generate_schedule: {e}")
            raise HTTPException(status_code=500, detail=f"❌ 生圖失敗：{error_msg}")
    except Exception as e:
        # 未預期的錯誤
        logger.exception(f"Unexpected error in generate_schedule: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"❌ 系統錯誤：{str(e)}。請檢查後端日誌或聯繫開發者。"
        )
    finally:
        # 依實際產出篇數計費：失敗全退，少產出退差額
        users_storage.refund_posts(current_user["uuid"], batch_size - produced)

def _reserve_or_403(user_uuid: str, count: int, batch: bool = False) -> None:
    """生成前在鎖內預扣額度；不夠就 403，什麼都不扣（#635）。"""
    try:
        users_storage.reserve_posts(user_uuid, count, POST_QUOTA)
    except users_storage.QuotaExceeded as e:
        if e.remaining <= 0:
            detail = f"已達生成上限（{POST_QUOTA} 篇）。感謝使用 Virtual Prism！"
        else:
            detail = f"剩餘額度 {e.remaining} 篇，不足以批次生成 {count} 篇，請改用單篇新增。"
        raise HTTPException(status_code=403, detail=detail)


def _verify_persona(persona_id: str):
    """確認 persona_id 合法（非空字串即可）。"""
    if not persona_id or persona_id.strip() == "":
        raise HTTPException(status_code=400, detail="persona_id is required")


@router.post("/generate-post/{persona_id}")
async def generate_post(
    persona_id: str,
    date: str = Form(...),
    appearance_prompt: str = Form(""),
    user_hint: str = Form(""),
    content_type: Optional[str] = Form(None),
    reference_image: Optional[UploadFile] = File(None),
    current_user: dict = Depends(require_persona_owner),
):
    """月曆模式：為指定日期生成單篇貼文（append，不覆蓋現有排程）
    
    Args:
        content_type: 內容類型（educational/entertainment/promotional/engagement/personal_story），
                     若無傳入則使用 Persona 預設 content_types[0]
    """
    _verify_persona(persona_id)
    from datetime import date as date_type
    # 驗證日期格式
    try:
        date_type.fromisoformat(date)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"日期格式錯誤，請使用 YYYY-MM-DD：{date}")
    # 驗證 content_type（若提供）
    if content_type:
        allowed_types = ['educational', 'entertainment', 'promotional', 'engagement', 'personal_story']
        if content_type not in allowed_types:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid content_type: {content_type}. Allowed: {', '.join(allowed_types)}"
            )
    # 驗證每日上限（3 篇）
    from app.services.schedule_storage import load_schedule
    existing = load_schedule(persona_id)
    day_count = sum(1 for p in existing if p.get("date") == date)
    if day_count >= 3:
        raise HTTPException(status_code=422, detail=f"{date} 已達每日上限（3 篇）")
    # 參考圖也是便宜的檢查：大小、類型不對就不預扣（#644）
    data = await read_optional_image(reference_image)
    # 便宜的檢查都過了，花錢（上傳、Claude、Replicate）之前先預扣 1 篇（#635）
    _reserve_or_403(current_user["uuid"], 1)
    produced = 0
    try:
        ref_url = ""
        if data is not None:
            from app.services.cloudinary_service import upload_file_bytes
            ref_url = await upload_file_bytes(data, folder="virtual_prism/refs")
        post = await life_stream_service.generate_single_post(
            persona_id=persona_id,
            date=date,
            appearance_prompt=appearance_prompt or "",
            user_hint=user_hint or "",
            reference_image_url=ref_url,
            content_type=content_type,
        )
        produced = 1
        return post
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception(f"generate_post error: {e}")
        raise HTTPException(status_code=500, detail=f"生成失敗：{str(e)}")
    finally:
        users_storage.refund_posts(current_user["uuid"], 1 - produced)


@router.get("/schedule/{persona_id}")
async def get_schedule(persona_id: str, _owner: dict = Depends(require_persona_owner)):
    """讀取排程（schedule_storage 為 source of truth）
    status / scheduled_at 均持久化在 JSON，不需 runtime cross-reference。
    """
    _verify_persona(persona_id)
    from app.services.schedule_storage import load_schedule
    posts = load_schedule(persona_id)
    return {"persona_id": persona_id, "posts": posts}


class UpdatePostStatusRequest(BaseModel):
    status: str  # draft / scheduled / shared


class UpdatePostContentRequest(BaseModel):
    caption: str
    scene_prompt: str


class UpdatePostImageRequest(BaseModel):
    image_url: str
    image_prompt: str


class UpdatePostScheduledAtRequest(BaseModel):
    scheduled_at: Optional[str]  # ISO 8601；null = 取消排程。欄位必填，不可省略


@router.patch("/schedule/{persona_id}/{post_id}/status")
async def update_post_status(
    persona_id: str,
    post_id: str,
    req: UpdatePostStatusRequest,
    _owner: dict = Depends(require_persona_owner),
):
    """更新單篇貼文狀態"""
    from app.services.schedule_storage import update_post_status
    ok = update_post_status(persona_id, post_id, req.status)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Post post_id={post_id} not found for persona {persona_id}")
    return {"ok": True, "post_id": post_id, "status": req.status}


@router.patch("/schedule/{persona_id}/{post_id}/content")
async def update_post_content(
    persona_id: str,
    post_id: str,
    req: UpdatePostContentRequest,
    _owner: dict = Depends(require_persona_owner),
):
    """更新單篇貼文的文案與重繪方向（scene_prompt）"""
    _verify_persona(persona_id)
    from app.services.schedule_storage import update_post_content
    ok = update_post_content(persona_id, post_id, req.caption, req.scene_prompt)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Post post_id={post_id} not found for persona {persona_id}")
    return {"ok": True, "post_id": post_id}


@router.patch("/schedule/{persona_id}/{post_id}/scheduled-at")
async def update_post_scheduled_at(
    persona_id: str,
    post_id: str,
    req: UpdatePostScheduledAtRequest,
    _owner: dict = Depends(require_persona_owner),
):
    """設定或取消排程時間。

    給時間 → status 變 scheduled、date 移到排程當天；給 null → 取消排程、退回 draft。
    排程只是月曆標記，時間到不會自動發布。
    """
    from app.services.schedule_storage import set_post_schedule
    try:
        post = set_post_schedule(persona_id, post_id, req.scheduled_at)
    except ValueError:
        raise HTTPException(status_code=422, detail="scheduled_at 必須是 ISO 8601 時間")
    if post is None:
        raise HTTPException(status_code=404, detail=f"Post post_id={post_id} not found for persona {persona_id}")
    return {
        "ok": True,
        "post_id": post_id,
        "scheduled_at": post.get("scheduled_at"),
        "status": post.get("status"),
        "date": post.get("date"),
    }


@router.patch("/schedule/{persona_id}/{post_id}/image")
async def update_post_image(
    persona_id: str,
    post_id: str,
    req: UpdatePostImageRequest,
    _owner: dict = Depends(require_persona_owner),
):
    """套用重繪結果：持久化新的 image_url 與 image_prompt"""
    _verify_persona(persona_id)
    from app.services.schedule_storage import update_post_image
    ok = update_post_image(persona_id, post_id, req.image_url, req.image_prompt)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Post post_id={post_id} not found for persona {persona_id}")
    return {"ok": True, "post_id": post_id}


@router.post("/regenerate/{content_id}")
async def regenerate(
    content_id: str,
    scene_prompt: str = Form(...),
    instruction: str = Form(""),
    persona_id: str = Form(""),
    reference_image: Optional[UploadFile] = File(None),
    current_user: dict = Depends(cost_limit("regenerate")),
):
    """一鍵重繪：用正確的 scene_prompt + face_image_url 重新生圖"""
    # persona_id 決定用誰的臉照與外觀 prompt，只能是自己的
    if persona_id:
        assert_owns_persona(persona_id, current_user)
    ref_url = ""
    data = await read_optional_image(reference_image)   # #644
    if data is not None:
        from app.services.cloudinary_service import upload_file_bytes
        ref_url = await upload_file_bytes(data, folder="virtual_prism/refs")
    return await life_stream_service.regenerate_content(
        content_id=content_id,
        scene_prompt=scene_prompt,
        instruction=instruction,
        persona_id=persona_id,
        reference_image_url=ref_url,
    )
