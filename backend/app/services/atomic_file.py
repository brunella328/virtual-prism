"""
原子寫入（my-first-business#628、#630）

程序在任何時間點被停掉（Railway 每次 push 都會重新部署），目標檔不是舊的完整
內容就是新的完整內容，不會只剩半個檔案。所有 JSON 儲存（排程、使用者、Persona、
聊天 session）都用這裡寫檔，不要再用 open(path, "w") 直接覆寫。

暫存檔名是 .{原檔名}.XXXX.tmp：點開頭、.tmp 結尾，不會被各模組的
glob("*.json") 掃到（登入掃描、Persona 列表、session 清理）。
"""
import json
import os
import tempfile
from pathlib import Path
from typing import Any


def atomic_write_text(path: Path, text: str) -> None:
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


def atomic_write_json(path: Path, data: Any) -> None:
    """序列化成 JSON 再原子寫入；序列化失敗時原檔完全沒被碰到。"""
    atomic_write_text(Path(path), json.dumps(data, ensure_ascii=False, indent=2))
