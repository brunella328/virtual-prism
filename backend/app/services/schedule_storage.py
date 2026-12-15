"""
Schedule Storage Service
------------------------
每個 persona 的發文排程存為獨立 JSON 檔案：
  data/schedules/{persona_id}.json

⚠️ 注意：兩個寫入端產生的欄位組合不同，沒有單一統一 schema。
   以 2026-12-11 的實際程式與 data/schedules/ 實際資料為準（#610 核對過）。

共同欄位
--------
  post_id       uuid-v4，唯一識別
  day           display/ordering index。一般貼文由 LLM 輸出；聊天發文為 None
  date          "2026-02-28"
  scene         場景描述；聊天發文固定為 "chat_post"
  caption        文案
  image_url     Cloudinary URL，可為 None
  image_prompt  完整生圖 prompt；聊天發文為 None
  scene_prompt  英文場景描述；聊天發文為 None
  status        見下方「實際會出現的 status」
  scheduled_at  排程時間（ISO 8601）或 None
  hashtags      list[str]

一般貼文專有（life_stream_service.generate_*）
---------------------------------------------
  seed          生圖 seed；生圖失敗時為 -1

聊天發文專有（api/chat_sessions.py 的 publish）
----------------------------------------------
  session_id    來源 chat session
  content_type  固定 "chat_post"

實際會出現的 status
-------------------
  draft         一般貼文產出後的初始狀態
  scheduled     聊天發文 publish 後、或一般貼文設定排程後

前端另有 regenerating（重繪中）與 shared（已分享）兩個狀態，
由前端自行管理，不一定回寫到這裡。

已移除的 IG 時代欄位（#611）
---------------------------
IG 整合與 APScheduler 已於 f7789a0 移除，以下欄位曾被寫入為 None，
現已不再寫入，且舊資料在 load_schedule 時由 _strip_vestigial_fields 惰性剝除：

  job_id        原為 APScheduler job UUID
  published_at  原為實際發布時間
  ig_media_id   原為 IG 回傳的 media_id
  error_message 原為發布失敗原因

⚠️ 剝除只作用於值為 None 的欄位。f7789a0 之前 IG 還能運作，既有資料可能
   存在帶著真實 ig_media_id / published_at 的歷史貼文；那是該貼文的歷史
   事實，會原封不動保留。

注意：ChatSession 模型上另有同名的 error_message，那是 session 層級的欄位，
仍在使用，與貼文記錄上的無關。
"""
import json
import uuid
import fcntl
import logging
import os
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, List, Optional

STORAGE_DIR = Path(__file__).parent.parent.parent / "data" / "schedules"
logger = logging.getLogger(__name__)


class ScheduleCorruptError(RuntimeError):
    """排程檔存在但讀不懂。絕不可當成空排程，否則下一次寫入會把所有貼文蓋掉。"""


# ---------------------------------------------------------------------------
# 檔案鎖（my-first-business#628）
# ---------------------------------------------------------------------------
# 每份排程一個鎖檔 .{persona_id}.lock，用 fcntl.flock 互斥：跨執行緒、跨程序都有效。
# flock 對同一程序內不同的 fd 也會互斥，所以巢狀呼叫（例如 editing_schedule
# 裡面又呼叫 load_schedule）必須可重入，否則會自己鎖死——用 thread-local 記錄。
_held = threading.local()


@contextmanager
def _locked(persona_id: str) -> Iterator[None]:
    depth = getattr(_held, "depth", None)
    if depth is None:
        depth = _held.depth = {}
    if depth.get(persona_id):
        depth[persona_id] += 1
        try:
            yield
        finally:
            depth[persona_id] -= 1
        return

    _ensure_dir()
    with open(STORAGE_DIR / f".{persona_id}.lock", "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        depth[persona_id] = 1
        try:
            yield
        finally:
            depth[persona_id] = 0
            fcntl.flock(fh, fcntl.LOCK_UN)


def _atomic_write(path: Path, text: str) -> None:
    """先寫同目錄的暫存檔、fsync，再 os.replace。

    程序在任何時間點被停掉，path 不是舊的完整內容就是新的完整內容，
    不會只剩半個檔案；失敗時不留暫存檔。
    """
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass  # 有些檔案系統不支援對目錄 fsync；replace 本身已是原子的


def _ensure_dir():
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)


def _assign_missing_post_ids(posts: List[dict]) -> tuple[List[dict], bool]:
    """舊資料向後兼容：補丁缺少 post_id 的 post，回傳 (posts, was_modified)。"""
    modified = False
    for post in posts:
        if not post.get("post_id"):
            post["post_id"] = str(uuid.uuid4())
            modified = True
    return posts, modified


# IG 整合與 APScheduler 已於 f7789a0 移除，這些欄位不再有任何寫入端或讀取端。
# 新貼文已不含它們；舊資料在 load_schedule 時惰性剝除（#611）。
VESTIGIAL_FIELDS = ("job_id", "published_at", "ig_media_id", "error_message")


def _strip_vestigial_fields(posts: List[dict]) -> tuple[List[dict], bool]:
    """
    舊資料向後兼容：剝除 IG 時代的殘留欄位，回傳 (posts, was_modified)。

    ⚠️ 只剝除值為 None 的欄位。

    f7789a0 之前 IG 整合還能運作，所以既有資料可能存在帶著「真實」
    ig_media_id / published_at 的歷史貼文。那些是該貼文的歷史事實，
    無條件剝除會把它們毀掉，所以這裡只清掉 None——現行程式寫的全是 None，
    目的照樣達成，萬一哪裡有真實的發布記錄則原封不動保留。

    注意：這裡處理的是「貼文記錄」上的 error_message。
    ChatSession 模型上的同名欄位是 session 層級的，仍在使用，與此無關。
    """
    modified = False
    for post in posts:
        for field in VESTIGIAL_FIELDS:
            if field in post and post[field] is None:
                del post[field]
                modified = True
    return posts, modified


def save_schedule(persona_id: str, posts: List[dict]) -> None:
    """整份覆寫排程（原子寫入）。要改既有排程請用 editing_schedule / append_posts，
    不要自己 load 再 save。寫入前確保每篇有 post_id（不 mutate 原始 list）。"""
    _ensure_dir()
    posts_to_save = []
    for post in posts:
        p = {**post}
        if not p.get("post_id"):
            p["post_id"] = str(uuid.uuid4())
        posts_to_save.append(p)
    data = {
        "persona_id": persona_id,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "posts": posts_to_save,
    }
    text = json.dumps(data, ensure_ascii=False, indent=2)
    with _locked(persona_id):
        _atomic_write(STORAGE_DIR / f"{persona_id}.json", text)


def load_schedule(persona_id: str) -> List[dict]:
    """讀取排程。舊資料自動補丁 post_id、剝除 IG 時代殘留欄位並回寫。
    不存在時回傳空陣列；存在但讀不懂時丟 ScheduleCorruptError。"""
    path = STORAGE_DIR / f"{persona_id}.json"
    with _locked(persona_id):
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            posts = data.get("posts", [])
            if not isinstance(posts, list):
                raise ValueError("posts is not a list")
        except (ValueError, AttributeError, UnicodeDecodeError) as exc:
            # 之前這裡回傳 []，下一次寫入就把空排程寫回去，所有貼文永久消失。
            logger.error("Schedule file for persona %s is unreadable (%s); leaving it untouched", persona_id, exc)
            raise ScheduleCorruptError(f"schedule for {persona_id} is unreadable") from exc
        posts, ids_added = _assign_missing_post_ids(posts)
        posts, vestigial_stripped = _strip_vestigial_fields(posts)
        if ids_added or vestigial_stripped:
            save_schedule(persona_id, posts)
        return posts


@contextmanager
def editing_schedule(persona_id: str) -> Iterator[List[dict]]:
    """在鎖內讀出排程讓呼叫端就地修改，離開時寫回；區塊內丟例外就不寫。

        with editing_schedule(pid) as posts:
            posts.append(new_post)

    區塊內不可 await：鎖是同步的，持有期間會擋住 event loop。
    """
    with _locked(persona_id):
        posts = load_schedule(persona_id)
        yield posts
        save_schedule(persona_id, posts)


def append_posts(persona_id: str, new_posts: List[dict]) -> None:
    """把新貼文接在既有排程後面。"""
    with editing_schedule(persona_id) as posts:
        posts.extend(new_posts)


def get_post(persona_id: str, post_id: str) -> Optional[dict]:
    """回傳單篇貼文，找不到時回傳 None。"""
    for post in load_schedule(persona_id):
        if post.get("post_id") == post_id:
            return post
    return None


def update_post_fields(persona_id: str, post_id: str, **kwargs) -> bool:
    """通用欄位更新（可一次更新多個欄位）。value=None 表示刪除該欄位。"""
    with editing_schedule(persona_id) as posts:
        for post in posts:
            if post.get("post_id") == post_id:
                for k, v in kwargs.items():
                    if v is None:
                        post.pop(k, None)
                    else:
                        post[k] = v
                return True
    return False


def update_post_status(persona_id: str, post_id: str, status: str) -> bool:
    """更新單篇貼文狀態（實際會出現的是 draft / scheduled，見模組說明）"""
    return update_post_fields(persona_id, post_id, status=status)


def update_post_content(persona_id: str, post_id: str, caption: str, scene_prompt: str) -> bool:
    """更新單篇貼文的文案與重繪方向"""
    return update_post_fields(persona_id, post_id, caption=caption, scene_prompt=scene_prompt)


def scheduled_local_date(scheduled_at: str) -> str:
    """排程時間落在月曆的哪一天（"YYYY-MM-DD"）。格式不合法時丟 ValueError。

    取的是字串自己帶的時區的日期：前端送 "+08:00" 就是台灣當天，
    不會因為換算成 UTC 而跑到前一天。
    """
    if not isinstance(scheduled_at, str) or not scheduled_at.strip():
        raise ValueError("scheduled_at is empty")
    # Python 3.9 的 fromisoformat 不認得結尾的 "Z"
    parsed = datetime.fromisoformat(scheduled_at.strip().replace("Z", "+00:00"))
    return parsed.date().isoformat()


def set_post_schedule(persona_id: str, post_id: str, scheduled_at: Optional[str]) -> Optional[dict]:
    """設定或取消一篇貼文的排程，回傳更新後的貼文；找不到回 None。

    排程只是月曆上的標記，系統不會在時間到時自動發布。

    - 給時間：status → scheduled，date 移到排程當天（格式不合法丟 ValueError）
    - 給 None：移除 scheduled_at；原本是 scheduled 的退回 draft，date 不動
    """
    new_date = scheduled_local_date(scheduled_at) if scheduled_at is not None else None

    with editing_schedule(persona_id) as posts:
        for post in posts:
            if post.get("post_id") != post_id:
                continue
            if scheduled_at is None:
                post.pop("scheduled_at", None)
                if post.get("status") == "scheduled":
                    post["status"] = "draft"
            else:
                post["scheduled_at"] = scheduled_at
                post["status"] = "scheduled"
                post["date"] = new_date
            return dict(post)
    return None


def update_post_image(persona_id: str, post_id: str, image_url: str, image_prompt: str) -> bool:
    """套用重繪結果：更新 image_url 與 image_prompt"""
    return update_post_fields(persona_id, post_id, image_url=image_url, image_prompt=image_prompt)
