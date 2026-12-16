import json
import logging
import re
import os
import time
from datetime import datetime
from pathlib import Path
from app.models.chat_session import ChatSession
from app.services.atomic_file import atomic_write_json

logger = logging.getLogger(__name__)

DATA_DIR = Path("data/chat_sessions")

_UUID_RE = re.compile(
    r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
)


def _ensure_dir():
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def _validate_session_id(session_id: str) -> None:
    if not _UUID_RE.match(session_id):
        raise ValueError(f"Invalid session_id format")


def save_session(session: ChatSession) -> None:
    _ensure_dir()
    path = DATA_DIR / f"{session.id}.json"
    atomic_write_json(path, session.model_dump())


def load_session(session_id: str) -> ChatSession:
    _validate_session_id(session_id)
    path = DATA_DIR / f"{session_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"ChatSession {session_id} not found")
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return ChatSession(**data)


def update_session(session: ChatSession) -> None:
    save_session(session)


def delete_session(session_id: str) -> bool:
    """刪除 session 檔。回傳是否真的刪到東西（檔案不存在不視為錯誤）。"""
    _validate_session_id(session_id)
    path = DATA_DIR / f"{session_id}.json"
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


def _session_age_hours(path: Path) -> float:
    """
    以 created_at 判斷 session 年齡。

    讀不到或格式壞掉就退回檔案 mtime——壞掉的 session 檔本身沒有價值，
    不該因為無法判斷年齡而永久留著。
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            created_at = json.load(f).get("created_at")
        if created_at:
            # created_at 由 datetime.utcnow().isoformat() 產生，兩邊都是 naive UTC
            return (datetime.utcnow() - datetime.fromisoformat(created_at)).total_seconds() / 3600
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    try:
        return (time.time() - path.stat().st_mtime) / 3600
    except OSError:
        return 0.0


def purge_expired_sessions(max_age_hours: float) -> int:
    """
    刪除超過時限的 session，回傳刪除數量。

    用於清掉被放棄的 session（使用者中途離開，永遠不會走到 publish）。
    單一檔案出錯不影響其他檔案。
    """
    if not DATA_DIR.exists():
        return 0

    removed = 0
    for path in sorted(DATA_DIR.glob("*.json")):
        try:
            if _session_age_hours(path) >= max_age_hours:
                path.unlink()
                removed += 1
        except OSError as e:
            logger.warning("Could not purge chat session %s: %s", path.name, e)
    return removed


def delete_sessions_owned_by(user_uuid: str) -> int:
    """刪除這個帳號的所有聊天 session（刪除帳號用，#642）。

    user_id 是建立者；舊資料可能沒有 user_id，persona_id 等於 uuid 的也算。
    讀不出來的檔案不屬於任何可辨識的帳號，跳過不動。
    """
    if not DATA_DIR.exists():
        return 0
    deleted = 0
    for path in DATA_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if user_uuid in (data.get("user_id"), data.get("persona_id")):
            try:
                path.unlink()
                deleted += 1
            except FileNotFoundError:
                pass
    return deleted
