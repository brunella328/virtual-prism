"""
已登出憑證的撤銷清單（my-first-business#640）

JWT 本身沒有伺服器狀態，登出只刪 cookie 的話，被偷走的憑證到過期前都還能用。
登出時把這張憑證的 jti 記下來，到期時間等於憑證的 exp；驗證時在清單裡就拒絕。

檔案放在 data/ 底下（Railway Volume），部署、重啟都不會遺失。寫入時在檔案鎖內
讀最新內容、清掉過期項目、原子寫回；讀取不加鎖（原子寫入保證讀到完整的檔）。
檔案壞掉時不可當成空清單，否則已登出的憑證又能用了。
"""
import json
import time
from pathlib import Path

from app.services.atomic_file import atomic_write_json
from app.services.file_lock import locked

STORE_PATH = Path(__file__).parent.parent.parent / "data" / "revoked_tokens.json"


class RevocationStoreError(Exception):
    """撤銷清單讀不到；資料保留未變動。"""


def _read() -> dict:
    try:
        raw = STORE_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise RevocationStoreError(f"{STORE_PATH} is not valid JSON") from e
    if not isinstance(data, dict) or not all(isinstance(v, (int, float)) for v in data.values()):
        raise RevocationStoreError(f"{STORE_PATH} has an unexpected shape")
    return data


def _lock_path() -> Path:
    return STORE_PATH.parent / f".{STORE_PATH.stem}.lock"


def revoke(jti: str, expires_at: float) -> None:
    """撤銷一張憑證，直到它原本的到期時間。"""
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with locked(_lock_path()):
        now = time.time()
        data = {k: v for k, v in _read().items() if v > now}
        if expires_at > now:
            data[jti] = float(expires_at)
        atomic_write_json(STORE_PATH, data)


def is_revoked(jti: str) -> bool:
    expires_at = _read().get(jti)
    return expires_at is not None and expires_at > time.time()
