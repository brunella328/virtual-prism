"""
Chat Sessions API — full CRUD + synthesize flow
"""
import asyncio
from datetime import datetime, timezone
import json
import logging
import os
import re

import anthropic
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from typing import Optional

from app.api.auth import get_current_user
from app.api.deps import assert_owns_persona, cost_limit
from app.models.chat_session import ChatSession
from app.services.chat_session_storage import (
    save_session,
    load_session,
    update_session,
    delete_session,
)

logger = logging.getLogger(__name__)
router = APIRouter()

client_anthropic = anthropic.AsyncAnthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

# 參考圖上限：與前端提示一致
MAX_IMAGE_BYTES = 10 * 1024 * 1024

QUESTION_PROMPT_TEMPLATE = """你是一個專業的寫作教練，擅長幫助社群媒體創作者整理思路、產出真實有共鳴的內容。

用戶想寫一篇關於「{topic}」的社群貼文。

請生成 5 到 10 個引導問題，幫助他們深入思考這個話題，整理出獨特的個人觀點與故事細節。

要求：
- 問題要具體、有深度，能引發真實的個人回憶或感受
- 涵蓋不同角度：起因、過程、感受、收穫、對讀者的啟發
- 全部使用繁體中文
- 以 JSON 陣列格式回傳，不要有其他說明文字

範例格式：
["問題1", "問題2", "問題3"]"""


def _check_session_owner(session: ChatSession, current_user: dict) -> None:
    # 沒有 user_id 的 session 不屬於任何人，也就不屬於你——不放行
    if session.user_id != current_user["uuid"]:
        raise HTTPException(status_code=403, detail="Access denied")


class CreateChatSessionRequest(BaseModel):
    persona_id: str
    topic: str


@router.post("/chat-sessions")
async def create_chat_session(
    req: CreateChatSessionRequest,
    current_user: dict = Depends(cost_limit("create-chat")),
):
    """T1: 用戶輸入話題 → Claude Haiku 生成引導問題 → 回傳問題清單"""
    if not req.topic.strip():
        raise HTTPException(status_code=400, detail="話題不能為空")
    if not req.persona_id.strip():
        raise HTTPException(status_code=400, detail="persona_id 不能為空")
    # publish 會把貼文寫進這個 persona 的排程，所以只能是自己的
    assert_owns_persona(req.persona_id, current_user)

    prompt = QUESTION_PROMPT_TEMPLATE.format(topic=req.topic.strip())

    try:
        response = await client_anthropic.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=1024,
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.RateLimitError:
        raise HTTPException(
            status_code=429,
            detail={
                "error": "API_RATE_LIMIT",
                "message": "⏳ Claude API 達到速率限制，請稍後再試（約 1-2 分鐘）",
            },
        )
    except Exception as e:
        logger.error(f"Claude API error: {type(e).__name__}: {e}")
        raise HTTPException(
            status_code=500,
            detail={"error": "CLAUDE_ERROR", "message": "AI 服務暫時無法使用，請稍後再試"},
        )

    raw_text = response.content[0].text.strip()
    try:
        questions = json.loads(raw_text)
        if not isinstance(questions, list):
            raise ValueError("Not a list")
    except (json.JSONDecodeError, ValueError):
        match = re.search(r'\[.*?\]', raw_text, re.DOTALL)
        if match:
            try:
                questions = json.loads(match.group())
            except json.JSONDecodeError:
                questions = []
        else:
            questions = []

    questions = [q for q in questions if isinstance(q, str) and q.strip()]
    if not questions:
        logger.warning(f"Claude returned no parseable questions. Raw: {raw_text[:200]}")
        raise HTTPException(
            status_code=500,
            detail={"error": "PARSE_ERROR", "message": "AI 回傳格式異常，請再試一次"},
        )

    session = ChatSession(
        persona_id=req.persona_id,
        user_id=current_user["uuid"],
        topic=req.topic.strip(),
        questions=questions,
    )
    try:
        save_session(session)
    except Exception as e:
        logger.error(f"Failed to save chat session: {e}")

    return {
        "session_id": session.id,
        "questions": questions,
    }


@router.get("/chat-sessions/{session_id}")
async def get_chat_session(
    session_id: str,
    current_user: dict = Depends(get_current_user),
):
    try:
        session = load_session(session_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(session, current_user)
    return session


class AnswerRequest(BaseModel):
    question_index: int
    answer: str


@router.post("/chat-sessions/{session_id}/answer")
async def submit_answer(
    session_id: str,
    body: AnswerRequest,
    current_user: dict = Depends(get_current_user),
):
    try:
        session = load_session(session_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(session, current_user)

    while len(session.answers) <= body.question_index:
        session.answers.append("")
    session.answers[body.question_index] = body.answer
    # 答案改了，舊草稿（或上次的失敗）已經不對應，回到問答狀態，
    # 草稿頁載入時才會重新合成（#636）
    if session.status in ("done", "error"):
        session.status = "questioning"
    update_session(session)

    return {
        "session_id": session_id,
        "question_index": body.question_index,
        "total_answered": len([a for a in session.answers if a]),
        "total_questions": len(session.questions),
    }


@router.post("/chat-sessions/{session_id}/synthesize", status_code=202)
async def synthesize_draft(
    session_id: str,
    current_user: dict = Depends(cost_limit("synthesize")),
):
    try:
        session = load_session(session_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(session, current_user)

    # error 可以重試；synthesizing 只有逾時（背景任務被部署中斷等）才能重來，
    # 還在跑的不重複觸發、不重複花錢（#636）
    if session.status == "synthesizing" and not _synthesis_is_stale(session):
        raise HTTPException(status_code=409, detail="草稿還在生成中，請稍候")
    if session.status not in ("questioning", "done", "error", "synthesizing"):
        raise HTTPException(status_code=409, detail=f"Session status is {session.status}")

    attempt = datetime.now(timezone.utc).isoformat()
    session.status = "synthesizing"
    session.error_message = None
    session.synthesis_started_at = attempt
    update_session(session)

    asyncio.create_task(_do_synthesize(session_id, attempt))
    return {"session_id": session_id, "status": "synthesizing"}


# Claude 呼叫的逾時要比「卡住」的判定短，否則逾時重試時舊任務可能還在跑
SYNTHESIS_CLAUDE_TIMEOUT_SECONDS = 120
SYNTHESIS_STALE_SECONDS = 180


def _synthesis_is_stale(session) -> bool:
    started = session.synthesis_started_at
    if not started:
        return True  # 舊資料沒有開始時間，無從判斷是否還在跑，允許重來
    try:
        started_at = datetime.fromisoformat(started)
    except ValueError:
        return True
    return (datetime.now(timezone.utc) - started_at).total_seconds() > SYNTHESIS_STALE_SECONDS


def _is_current_attempt(session, attempt: Optional[str]) -> bool:
    """重試之後才結束的舊任務不可蓋掉新的結果。"""
    return attempt is None or session.synthesis_started_at == attempt


async def _do_synthesize(session_id: str, attempt: Optional[str] = None):
    """背景合成任務（使用 async client，不阻塞 event loop）

    attempt 是觸發這次合成時寫進 session 的 synthesis_started_at；寫回結果前
    重新讀 session，不是同一次就丟掉結果（#636）。
    """
    try:
        session = load_session(session_id)

        qa_text = "\n".join(
            f"Q{i+1}: {q}\nA: {session.answers[i] if i < len(session.answers) else '（略過）'}"
            for i, q in enumerate(session.questions)
        )

        prompt = f"""你是一個專業的社群媒體內容創作者，擅長用真實、有溫度的文字打動讀者。

用戶想寫一篇關於「{session.topic}」的社群貼文，以下是 AI 引導的問答內容：

{qa_text}

請根據上方的問答，幫用戶整理成一篇完整的社群媒體長文貼文。要求：
- 字數約 300-500 字（繁體中文）
- 語氣真實、自然，像在跟朋友分享
- 有開頭吸引人的一句話
- 內容有深度，分享真實感受和具體細節
- 結尾有行動呼召或問題引發互動
- 不要加 hashtag，不要標題

只回傳貼文內容本身，不要其他說明。"""

        response = await client_anthropic.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=2048,
            messages=[{"role": "user", "content": prompt}],
            timeout=SYNTHESIS_CLAUDE_TIMEOUT_SECONDS,
        )

        session = load_session(session_id)
        if not _is_current_attempt(session, attempt):
            logger.info(f"Discarding superseded synthesis for session {session_id}")
            return
        session.draft_text = response.content[0].text.strip()
        session.error_message = None
        session.status = "done"
        update_session(session)

    except Exception as e:
        logger.error(f"Synthesize failed for session {session_id}: {type(e).__name__}: {e}")
        try:
            session = load_session(session_id)
            if not _is_current_attempt(session, attempt):
                return
            session.status = "error"
            session.error_message = "AI 生成失敗，請重試"
            update_session(session)
        except Exception:
            pass


@router.get("/chat-sessions/{session_id}/draft")
async def get_draft(
    session_id: str,
    current_user: dict = Depends(get_current_user),
):
    try:
        session = load_session(session_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(session, current_user)

    return {
        "session_id": session_id,
        "status": session.status,
        "draft_text": session.draft_text,
        "error_message": session.error_message,
        "image_url": session.image_url,
    }


class SaveDraftRequest(BaseModel):
    draft_text: str


@router.patch("/chat-sessions/{session_id}/draft")
async def save_draft(
    session_id: str,
    body: SaveDraftRequest,
    current_user: dict = Depends(get_current_user),
):
    try:
        session = load_session(session_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(session, current_user)

    session.draft_text = body.draft_text
    update_session(session)
    return {"session_id": session_id, "status": "saved"}


@router.post("/chat-sessions/{session_id}/image")
async def upload_reference_image(
    session_id: str,
    image: UploadFile = File(...),
    current_user: dict = Depends(cost_limit("chat-image")),
):
    """選填的參考圖，作為圖文風格參考（Epic AC5）。"""
    try:
        session = load_session(session_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(session, current_user)

    if not (image.content_type or "").lower().startswith("image/"):
        raise HTTPException(status_code=422, detail="只接受圖片檔案")

    # 只讀到上限 +1 就停，避免被超大檔案塞爆記憶體
    data = await image.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="圖片過大，上限 10 MB")
    if not data:
        raise HTTPException(status_code=422, detail="檔案是空的")

    # 與 life_stream.py 走同一條上傳路徑，不另寫一套
    from app.services.cloudinary_service import upload_file_bytes

    try:
        image_url = await upload_file_bytes(data, folder="virtual_prism/refs")
    except Exception as e:
        logger.error(
            f"Reference image upload failed for session {session_id}: {type(e).__name__}: {e}"
        )
        raise HTTPException(status_code=502, detail="圖片上傳失敗，請稍後再試")

    session.image_url = image_url
    update_session(session)
    return {"session_id": session_id, "image_url": image_url}


@router.delete("/chat-sessions/{session_id}/image")
async def delete_reference_image(
    session_id: str,
    current_user: dict = Depends(get_current_user),
):
    try:
        session = load_session(session_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(session, current_user)

    session.image_url = None
    update_session(session)
    return {"session_id": session_id, "image_url": None}


class PublishRequest(BaseModel):
    final_text: str
    scheduled_at: str  # ISO 8601


@router.post("/chat-sessions/{session_id}/publish")
async def publish_draft(
    session_id: str,
    body: PublishRequest,
    current_user: dict = Depends(get_current_user),
):
    import uuid
    from app.services.schedule_storage import append_posts, scheduled_local_date

    try:
        session = load_session(session_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(session, current_user)

    try:
        post_date = scheduled_local_date(body.scheduled_at)
    except ValueError:
        raise HTTPException(status_code=422, detail="scheduled_at 必須是 ISO 8601 時間")

    post_id = str(uuid.uuid4())

    new_post = {
        "post_id": post_id,
        "day": None,
        "date": post_date,
        "scene": "chat_post",
        "caption": body.final_text,
        "image_url": session.image_url,
        "image_prompt": None,
        "scene_prompt": None,
        "status": "scheduled",
        "scheduled_at": body.scheduled_at,
        "hashtags": [],
        "session_id": session_id,
        "content_type": "chat_post",
    }

    append_posts(session.persona_id, [new_post])

    # AC7：session 結束即清除，不保留對話記錄。
    # 貼文已寫進排程了，刪不掉不該讓這次 publish 失敗。
    try:
        delete_session(session_id)
    except Exception as e:
        logger.warning(
            f"Failed to delete chat session {session_id} after publish: {type(e).__name__}: {e}"
        )

    return {
        "post_id": post_id,
        "persona_id": session.persona_id,
        "scheduled_at": body.scheduled_at,
        "status": "scheduled",
    }
