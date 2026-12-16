"""
檔案鎖（my-first-business#628、#635）

用 fcntl.flock 對鎖檔加互斥鎖：跨執行緒、跨程序（多個 uvicorn worker）都有效。
排程（每份排程一個鎖檔）與使用者額度（每個使用者一個鎖檔）都用它。

可重入：同一個執行緒在持有鎖時再進入同一把鎖不會鎖死（flock 對同一程序內
不同的 fd 也會互斥，所以要自己記錄）。鎖是同步的，持有期間不可 await。

鎖檔名請用點開頭（.{id}.lock），才不會被 glob("*.json") 掃到；備份也會排除它。
"""
import fcntl
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

_held = threading.local()


@contextmanager
def locked(lock_path: Path) -> Iterator[None]:
    key = str(lock_path)
    depth = getattr(_held, "depth", None)
    if depth is None:
        depth = _held.depth = {}
    if depth.get(key):
        depth[key] += 1
        try:
            yield
        finally:
            depth[key] -= 1
        return

    with open(lock_path, "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        depth[key] = 1
        try:
            yield
        finally:
            depth[key] = 0
            fcntl.flock(fh, fcntl.LOCK_UN)
