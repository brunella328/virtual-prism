"""
Users Storage Service
---------------------
平台帳號存儲：data/users/{uuid}.json

Schema:
{
  "uuid": "...",
  "email": "...",
  "hashed_password": "...",
  "email_verified": false,
  "verification_token": "...",
  "posts_generated": 0,
  "created_at": "2026-03-10T...",
  "session_epoch": 0,                 # 重設密碼時 +1，舊的登入憑證全部失效（#641）
  "reset_token_hash": "...",          # 重設密碼碼的 SHA-256，原文只出現在信裡（#641）
  "reset_token_expires_at": 1700000000.0
}
"""
import json
from app.services.atomic_file import atomic_write_json
from app.services.file_lock import locked
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

STORAGE_DIR = Path(__file__).parent.parent.parent / "data" / "users"

_UUID_RE = re.compile(
    r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
)


def _ensure_dir():
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)


def _path(user_uuid: str) -> Path:
    if not _UUID_RE.match(user_uuid):
        raise ValueError(f"Invalid user UUID: {user_uuid!r}")
    return STORAGE_DIR / f"{user_uuid}.json"


def save_user(user: dict) -> None:
    _ensure_dir()
    atomic_write_json(_path(user["uuid"]), user)


def get_user_by_uuid(user_uuid: str) -> Optional[dict]:
    p = _path(user_uuid)
    if not p.exists():
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def get_user_by_email(email: str) -> Optional[dict]:
    _ensure_dir()
    for p in STORAGE_DIR.glob("*.json"):
        with open(p, encoding="utf-8") as f:
            user = json.load(f)
        if user.get("email", "").lower() == email.lower():
            return user
    return None


def create_user(email: str, hashed_password: str) -> dict:
    user = {
        "uuid": str(uuid.uuid4()),
        "email": email.lower(),
        "hashed_password": hashed_password,
        "email_verified": False,
        "verification_token": str(uuid.uuid4()),
        "posts_generated": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    save_user(user)
    return user


def verify_email(token: str) -> Optional[dict]:
    """找到對應 verification_token 的 user，標記為已驗證並清除 token"""
    _ensure_dir()
    for p in STORAGE_DIR.glob("*.json"):
        with open(p, encoding="utf-8") as f:
            user = json.load(f)
        if user.get("verification_token") == token:
            user["email_verified"] = True
            user["verification_token"] = None
            save_user(user)
            return user
    return None


def _locked(user_uuid: str):
    _ensure_dir()
    return locked(STORAGE_DIR / f".{_path(user_uuid).stem}.lock")


def increment_posts_generated(user_uuid: str, count: int = 1) -> Optional[dict]:
    with _locked(user_uuid):
        user = get_user_by_uuid(user_uuid)
        if not user:
            return None
        user["posts_generated"] = user.get("posts_generated", 0) + count
        save_user(user)
        return user


# ── 額度預扣（my-first-business#635）──────────────────────────────────────────
# 生成要 30 秒以上；「先檢查、生成完才扣」會讓同時送出的請求都看到舊的已用量而
# 全部通過。改成生成前在鎖內讀最新已用量、檢查並預扣，失敗或少產出時再退回。

class QuotaExceeded(Exception):
    def __init__(self, remaining: int, requested: int, quota: int):
        super().__init__(f"remaining {remaining} < requested {requested}")
        self.remaining = remaining
        self.requested = requested
        self.quota = quota


def reserve_posts(user_uuid: str, count: int, quota: int) -> None:
    """在鎖內預扣 count 篇；剩餘不足時丟 QuotaExceeded，什麼都不扣。"""
    with _locked(user_uuid):
        user = get_user_by_uuid(user_uuid)
        if not user:
            raise QuotaExceeded(0, count, quota)
        used = user.get("posts_generated", 0)
        remaining = max(0, quota - used)
        if remaining < count:
            raise QuotaExceeded(remaining, count, quota)
        user["posts_generated"] = used + count
        save_user(user)


def refund_posts(user_uuid: str, count: int) -> None:
    """退回預扣但沒用到的篇數（不會退到 0 以下）。"""
    if count <= 0:
        return
    with _locked(user_uuid):
        user = get_user_by_uuid(user_uuid)
        if not user:
            return
        user["posts_generated"] = max(0, user.get("posts_generated", 0) - count)
        save_user(user)


# ── 重設密碼（my-first-business#641）─────────────────────────────────────────
# 重設碼原文只出現在寄出的信裡，這裡只存 SHA-256；一次性、有到期時間。

def set_reset_token(user_uuid: str, token_hash: str, expires_at: float) -> None:
    """記下新的重設碼；舊的連結隨之失效。"""
    with _locked(user_uuid):
        user = get_user_by_uuid(user_uuid)
        if not user:
            return
        user["reset_token_hash"] = token_hash
        user["reset_token_expires_at"] = float(expires_at)
        save_user(user)


def _find_uuid_by_reset_hash(token_hash: str) -> Optional[str]:
    _ensure_dir()
    for p in STORAGE_DIR.glob("*.json"):
        with open(p, encoding="utf-8") as f:
            user = json.load(f)
        if user.get("reset_token_hash") and user["reset_token_hash"] == token_hash:
            return user["uuid"]
    return None


def reset_password(token_hash: str, new_hashed_password: str, now: float) -> Optional[dict]:
    """在鎖內核對重設碼並換密碼；碼無效或過期回 None，什麼都不改。

    成功時：清掉重設碼（一次性）、Email 視為已驗證（能收到信就擁有信箱）、
    session_epoch +1 讓這個帳號所有既有的登入憑證失效。
    """
    user_uuid = _find_uuid_by_reset_hash(token_hash)
    if not user_uuid:
        return None
    with _locked(user_uuid):
        user = get_user_by_uuid(user_uuid)   # 鎖內重讀，同一個碼同時用兩次只有一次成功
        if not user or user.get("reset_token_hash") != token_hash:
            return None
        if (user.get("reset_token_expires_at") or 0) <= now:
            return None
        user["hashed_password"] = new_hashed_password
        user["reset_token_hash"] = None
        user["reset_token_expires_at"] = None
        user["email_verified"] = True
        user["verification_token"] = None
        user["session_epoch"] = int(user.get("session_epoch", 0)) + 1
        save_user(user)
        return user


def change_password(user_uuid: str, expected_old_hash: str, new_hashed_password: str) -> Optional[dict]:
    """登入後改密碼（#646）。在鎖內重讀：密碼 hash 已經不是 expected_old_hash
    （同時有另一個請求先改了）就回 None、什麼都不改。

    成功時 session_epoch +1，這個帳號所有既有的登入憑證失效。
    """
    with _locked(user_uuid):
        user = get_user_by_uuid(user_uuid)
        if not user or user.get("hashed_password") != expected_old_hash:
            return None
        user["hashed_password"] = new_hashed_password
        user["session_epoch"] = int(user.get("session_epoch", 0)) + 1
        save_user(user)
        return user


def delete_user(user_uuid: str) -> bool:
    """刪除帳號檔（#642）。之後這個帳號的所有登入憑證都會因找不到使用者而 401。"""
    with _locked(user_uuid):
        try:
            _path(user_uuid).unlink()
            return True
        except FileNotFoundError:
            return False
