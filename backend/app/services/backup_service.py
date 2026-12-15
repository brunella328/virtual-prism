"""
Backup Service
--------------
Creates tar.gz snapshots of data/ and optionally uploads to an
S3-compatible object store (AWS S3, Cloudflare R2, Backblaze B2).

Environment variables
---------------------
BACKUP_S3_BUCKET        bucket name — set this to enable S3 upload
BACKUP_S3_PREFIX        key prefix inside the bucket (default: "virtual-prism/")
AWS_ACCESS_KEY_ID       access key
AWS_SECRET_ACCESS_KEY   secret key
AWS_ENDPOINT_URL        endpoint override for non-AWS (R2: https://<id>.r2.cloudflarestorage.com)
BACKUP_INTERVAL_HOURS   how often the scheduler runs (default: 6)
BACKUP_KEEP_LOCAL       how many local archives to keep (default: 7)

本機備份放在 data/backups/（my-first-business#632）
-----------------------------------------------
正式環境的 Railway Volume 只掛在 /app/data。備份原本寫在 /app/backups，
不在 Volume 上，每次部署都被清掉。現在寫在 data/backups/，打包 data/ 時
排除這個資料夾本身，不會把舊備份包進新備份。

備份與資料在同一顆 Volume：Volume 壞掉或被刪會一起消失，要防這個得設 S3。

排程：啟動時看磁碟上最新備份的時間，超過間隔（或沒有任何備份）就在啟動後
STARTUP_DELAY_SECONDS 秒補跑，否則等到下次該跑的時間。部署再頻繁也備份得到，
又不會每次部署都多一份、把較舊的備份輪替掉。
"""

import asyncio
import logging
import os
import tarfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DATA_DIR   = Path(__file__).parent.parent.parent / "data"
BACKUP_DIR = DATA_DIR / "backups"

INTERVAL_HOURS = int(os.getenv("BACKUP_INTERVAL_HOURS", "6"))
KEEP_LOCAL     = int(os.getenv("BACKUP_KEEP_LOCAL", "7"))

S3_BUCKET = os.getenv("BACKUP_S3_BUCKET", "")
S3_PREFIX  = os.getenv("BACKUP_S3_PREFIX", "virtual-prism/")

STARTUP_DELAY_SECONDS = 60   # 讓服務先通過 healthcheck 再打包

# ── Module-level state (read by /health) ────────────────────────────────────
_last_backup_at: Optional[str] = None
_last_backup_status: str = "never"


def _archives() -> list:
    """磁碟上的完整備份，舊到新。暫存檔是點開頭，不會被算進來。"""
    if not BACKUP_DIR.exists():
        return []
    return sorted(BACKUP_DIR.glob("backup_*.tar.gz"))


def _newest_backup_time() -> Optional[float]:
    archives = _archives()
    return archives[-1].stat().st_mtime if archives else None


def get_status() -> dict:
    """以磁碟上的備份為準：重啟後記憶體狀態歸零，但 Volume 上的備份還在。"""
    newest = _newest_backup_time()
    status = _last_backup_status
    if status == "never" and newest is not None:
        status = "ok"
    return {
        "last_backup_at":  datetime.fromtimestamp(newest, timezone.utc).isoformat() if newest else None,
        "status":          status,
        "interval_hours":  INTERVAL_HOURS,
        "s3_enabled":      bool(S3_BUCKET),
        "local_backups":   len(_archives()),
    }


# ── Core logic ───────────────────────────────────────────────────────────────

_run_lock = threading.Lock()

def _exclude_filter():
    """排除備份資料夾本身、原子寫入的暫存檔與鎖檔。"""
    skip_prefix = None
    try:
        rel = BACKUP_DIR.resolve().relative_to(DATA_DIR.resolve())
        skip_prefix = f"data/{rel.as_posix()}"
    except ValueError:
        pass  # 備份資料夾不在 data/ 底下，不用排除

    def _filter(info: tarfile.TarInfo) -> Optional[tarfile.TarInfo]:
        if skip_prefix and (info.name == skip_prefix or info.name.startswith(skip_prefix + "/")):
            return None
        name = info.name.rsplit("/", 1)[-1]
        if name.endswith(".tmp") or (name.startswith(".") and name.endswith(".lock")):
            return None
        return info

    return _filter


def _create_archive() -> Path:
    """Tar-gz the data directory and return the archive path.

    先寫成點開頭的暫存檔再改名：寫到一半被停掉不會留下看似正常的壞備份。
    """
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    for leftover in BACKUP_DIR.glob(".backup_*.tmp"):
        leftover.unlink(missing_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H-%M-%S")
    dest = BACKUP_DIR / f"backup_{ts}.tar.gz"
    tmp = BACKUP_DIR / f".{dest.name}.tmp"
    try:
        with tarfile.open(tmp, "w:gz") as tar:
            if DATA_DIR.exists():
                tar.add(DATA_DIR, arcname="data", filter=_exclude_filter())
        with open(tmp, "rb") as f:
            os.fsync(f.fileno())
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    kb = dest.stat().st_size / 1024
    logger.info("Backup archive created: %s (%.1f KB)", dest.name, kb)
    return dest


def _rotate_local(keep: int) -> None:
    """Delete oldest archives, keeping the `keep` most recent."""
    archives = _archives()
    for old in archives[:-keep] if len(archives) > keep else []:
        old.unlink()
        logger.info("Removed old local backup: %s", old.name)


def _upload_s3(archive_path: Path) -> None:
    """Upload archive to configured S3-compatible bucket."""
    import boto3
    endpoint = os.getenv("AWS_ENDPOINT_URL") or None
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
    )
    key = f"{S3_PREFIX.rstrip('/')}/{archive_path.name}"
    client.upload_file(str(archive_path), S3_BUCKET, key)
    logger.info("Backup uploaded → s3://%s/%s", S3_BUCKET, key)


def run_backup() -> str:
    """
    Execute one full backup cycle.
    Returns "ok" on success, "error: <msg>" on failure.
    """
    global _last_backup_at, _last_backup_status
    with _run_lock:  # 排程與手動備份同時觸發時排隊，不會寫到同一個暫存檔
        return _run_backup_locked()


def _run_backup_locked() -> str:
    global _last_backup_at, _last_backup_status
    try:
        archive = _create_archive()
        if S3_BUCKET:
            _upload_s3(archive)
        _rotate_local(KEEP_LOCAL)
        _last_backup_at = datetime.now(timezone.utc).isoformat()
        _last_backup_status = "ok"
        return "ok"
    except Exception as exc:
        logger.error("Backup failed: %s", exc)
        _last_backup_status = f"error: {exc}"
        return f"error: {exc}"


# ── Background scheduler ─────────────────────────────────────────────────────

def seconds_until_next_backup(now: Optional[float] = None) -> float:
    """依磁碟上最新備份決定還要等多久；沒有備份或已過期就只等 STARTUP_DELAY_SECONDS。"""
    now = time.time() if now is None else now
    newest = _newest_backup_time()
    if newest is None:
        return STARTUP_DELAY_SECONDS
    return max(STARTUP_DELAY_SECONDS, newest + INTERVAL_HOURS * 3600 - now)


async def backup_scheduler() -> None:
    """
    Long-running asyncio task. Attach to the FastAPI lifespan so it is
    cancelled on shutdown. 打包在背景執行緒做，不卡住 API。
    """
    logger.info(
        "Backup scheduler started — interval=%dh, s3=%s, dir=%s",
        INTERVAL_HOURS, bool(S3_BUCKET), BACKUP_DIR,
    )
    while True:
        wait = seconds_until_next_backup()
        logger.info("Next backup in %.0f s", wait)
        await asyncio.sleep(wait)
        logger.info("Running scheduled backup…")
        await asyncio.to_thread(run_backup)
