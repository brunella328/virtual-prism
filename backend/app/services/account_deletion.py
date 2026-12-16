"""
刪除帳號與名下所有資料（my-first-business#642）

帳號名下的資料：
- data/users/{uuid}.json          帳號（Email、密碼雜湊、額度）
- data/personas/{uuid}.json       Persona（persona_id 就是 uuid）
- data/schedules/{uuid}.json      排程與貼文
- data/chat_sessions/*.json       聊天發文 session（user_id 或 persona_id 是 uuid）
- Cloudinary 圖片                  上面這些 JSON 裡出現的、屬於我們 cloud 的網址

刪除順序：先收集圖片 → 聊天 → 排程 → Persona → 最後才刪帳號檔。中途失敗時
帳號還在，可以用同一組帳密重試；每一步找不到檔案都算成功。圖片在本機資料刪完後
盡力刪除，失敗只記 log，不擋帳號刪除。

備份（data/backups）不改寫，刪除的資料最遲在備份輪替後消失（每 6 小時一份、
保留 BACKUP_KEEP_LOCAL 份）。
"""
import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Iterable, Iterator, Optional

from app.services import chat_session_storage, cloudinary_service, persona_storage, schedule_storage, users_storage

logger = logging.getLogger(__name__)

IMAGE_DELETE_CONCURRENCY = 5
IMAGE_DELETE_TIMEOUT_SECONDS = 30

_TRANSFORMATION = re.compile(r"^[a-z]{1,3}_[^/]*$")   # w_100,h_100、c_fill、f_auto……
_VERSION = re.compile(r"^v\d+$")


def public_id_from_url(url: str, cloud_name: str) -> Optional[str]:
    """https://res.cloudinary.com/{cloud}/image/upload/[轉換/][v123/]{public_id}.{ext} → public_id。

    只認我們自己的 cloud；別人的網址（例如使用者貼的風格參考圖）不動。
    """
    if not cloud_name:
        return None
    m = re.match(rf"^https?://res\.cloudinary\.com/{re.escape(cloud_name)}/image/upload/(.+)$", url.split("?")[0])
    if not m:
        return None
    parts = m.group(1).split("/")
    while parts and (_TRANSFORMATION.match(parts[0]) or "," in parts[0]):
        parts.pop(0)
    if parts and _VERSION.match(parts[0]):
        parts.pop(0)
    if not parts:
        return None
    path = "/".join(parts)
    return re.sub(r"\.[A-Za-z0-9]+$", "", path) or None


def _strings(value) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError:
        logger.warning(f"Unreadable JSON while collecting images for deletion: {path}")
        return None


def _owned_documents(user_uuid: str) -> Iterable:
    yield _read_json(users_storage.STORAGE_DIR / f"{user_uuid}.json")
    yield _read_json(persona_storage.STORAGE_DIR / f"{user_uuid}.json")
    yield _read_json(schedule_storage.STORAGE_DIR / f"{user_uuid}.json")
    if chat_session_storage.DATA_DIR.exists():
        for path in chat_session_storage.DATA_DIR.glob("*.json"):
            data = _read_json(path)
            if isinstance(data, dict) and user_uuid in (data.get("user_id"), data.get("persona_id")):
                yield data


def collect_image_ids(user_uuid: str) -> set:
    cloud = cloudinary_service.CLOUDINARY_CLOUD_NAME
    ids = set()
    for doc in _owned_documents(user_uuid):
        for s in _strings(doc):
            pid = public_id_from_url(s, cloud)
            if pid:
                ids.add(pid)
    return ids


def delete_local_data(user_uuid: str) -> dict:
    sessions = chat_session_storage.delete_sessions_owned_by(user_uuid)
    schedule = schedule_storage.delete_schedule(user_uuid)
    persona = persona_storage.delete_persona(user_uuid)
    user = users_storage.delete_user(user_uuid)   # 最後才刪：前面失敗時帳號還在，可以重試
    return {"chat_sessions": sessions, "schedule": schedule, "persona": persona, "user": user}


async def delete_images(public_ids: set) -> tuple[int, int]:
    """回傳（刪除成功張數, 失敗張數）。"""
    if not public_ids:
        return 0, 0
    sem = asyncio.Semaphore(IMAGE_DELETE_CONCURRENCY)

    async def one(pid: str) -> bool:
        async with sem:
            try:
                return await cloudinary_service.destroy_image(pid)
            except Exception as e:
                logger.error(f"Cloudinary destroy error for {pid}: {type(e).__name__}: {e}")
                return False

    try:
        results = await asyncio.wait_for(
            asyncio.gather(*(one(p) for p in sorted(public_ids))), IMAGE_DELETE_TIMEOUT_SECONDS
        )
    except asyncio.TimeoutError:
        logger.error(f"Cloudinary destroy timed out for {len(public_ids)} images")
        return 0, len(public_ids)
    ok = sum(1 for r in results if r)
    return ok, len(results) - ok
