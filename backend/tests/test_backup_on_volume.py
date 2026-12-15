"""
備份寫在 Volume 上的 data/backups/（my-first-business#632）

- 打包 data/ 時排除備份資料夾本身、暫存檔、鎖檔
- 寫到一半被停掉不會留下看似正常的壞備份
- 重啟後 /health 依磁碟上的備份回報
- 啟動時依最新備份決定何時跑，頻繁部署也備份得到
"""
import asyncio
import os
import tarfile
import threading
import time
from pathlib import Path

import pytest

import app.services.backup_service as svc


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "data"
    (d / "users").mkdir(parents=True)
    (d / "schedules").mkdir()
    (d / "users" / "u1.json").write_text('{"uuid": "u1"}', encoding="utf-8")
    (d / "schedules" / "p1.json").write_text('{"posts": []}', encoding="utf-8")
    monkeypatch.setattr(svc, "DATA_DIR", d)
    monkeypatch.setattr(svc, "BACKUP_DIR", d / "backups")
    monkeypatch.setattr(svc, "S3_BUCKET", "")
    monkeypatch.setattr(svc, "KEEP_LOCAL", 7)
    monkeypatch.setattr(svc, "_last_backup_status", "never")
    monkeypatch.setattr(svc, "_last_backup_at", None)
    return d


def _names(archive: Path) -> set:
    with tarfile.open(archive) as tar:
        return set(tar.getnames())


def test_default_backup_dir_is_inside_the_data_volume():
    """Railway Volume 只掛 /app/data；備份必須在它底下才不會隨部署消失。"""
    import importlib
    fresh = importlib.reload(svc)
    try:
        assert fresh.BACKUP_DIR.parent == fresh.DATA_DIR
    finally:
        importlib.reload(svc)


def test_archive_contains_data_but_not_old_backups(data):
    first = svc._create_archive()
    second = svc._create_archive()
    names = _names(second)
    assert {"data/users/u1.json", "data/schedules/p1.json"} <= names
    assert not any(n.startswith("data/backups") for n in names), "把舊備份包進新備份，會越滾越大"
    assert abs(second.stat().st_size - first.stat().st_size) < 512


def test_temp_and_lock_files_are_not_backed_up(data):
    (data / "schedules" / ".p1.lock").write_text("", encoding="utf-8")
    (data / "users" / ".u1.json.abc.tmp").write_text("{", encoding="utf-8")
    names = _names(svc._create_archive())
    assert "data/schedules/.p1.lock" not in names
    assert "data/users/.u1.json.abc.tmp" not in names
    assert "data/users/u1.json" in names


def test_backup_can_be_restored(data, tmp_path):
    archive = svc._create_archive()
    out = tmp_path / "restore"
    with tarfile.open(archive) as tar:
        tar.extractall(out)  # 自己產生的備份，內容可信
    assert (out / "data" / "users" / "u1.json").read_text(encoding="utf-8") == '{"uuid": "u1"}'


@pytest.mark.parametrize("fail_at", ["fsync", "replace"])
def test_interrupted_backup_leaves_no_archive(data, monkeypatch, fail_at):
    monkeypatch.setattr(svc.os, fail_at, lambda *a, **k: (_ for _ in ()).throw(OSError("killed")))
    assert svc.run_backup().startswith("error")
    monkeypatch.setattr(svc.os, fail_at, getattr(os, fail_at))
    assert list((data / "backups").iterdir()) == []
    assert svc.get_status()["local_backups"] == 0


def test_leftover_temp_archive_is_ignored_and_cleaned(data):
    (data / "backups").mkdir()
    leftover = data / "backups" / ".backup_2026-01-01_00-00-00.tar.gz.tmp"
    leftover.write_bytes(b"half")
    assert svc.get_status()["local_backups"] == 0
    assert svc.run_backup() == "ok"
    assert not leftover.exists()
    assert svc.get_status()["local_backups"] == 1


def test_status_survives_a_restart(data):
    assert svc.run_backup() == "ok"
    svc._last_backup_status = "never"   # 模擬重新部署：記憶體歸零，Volume 上的檔案還在
    svc._last_backup_at = None
    status = svc.get_status()
    assert status["status"] == "ok"
    assert status["local_backups"] == 1
    assert status["last_backup_at"] is not None


def test_status_reports_a_failure_even_with_old_backups(data, monkeypatch):
    assert svc.run_backup() == "ok"
    monkeypatch.setattr(svc, "_create_archive", lambda: (_ for _ in ()).throw(OSError("disk full")))
    svc.run_backup()
    assert "disk full" in svc.get_status()["status"]


def test_rotation_keeps_the_newest(data, monkeypatch):
    monkeypatch.setattr(svc, "KEEP_LOCAL", 3)
    (data / "backups").mkdir()
    for day in range(1, 6):
        (data / "backups" / f"backup_2026-01-0{day}_00-00-00.tar.gz").write_bytes(b"x")
    svc._rotate_local(3)
    assert [p.name for p in svc._archives()] == [f"backup_2026-01-0{d}_00-00-00.tar.gz" for d in (3, 4, 5)]


# ── 排程 ──────────────────────────────────────────────────────────────────

def _make_backup_aged(data, hours):
    (data / "backups").mkdir(exist_ok=True)
    p = data / "backups" / "backup_2026-01-01_00-00-00.tar.gz"
    p.write_bytes(b"x")
    t = time.time() - hours * 3600
    os.utime(p, (t, t))


def test_no_backup_yet_runs_shortly_after_startup(data):
    assert svc.seconds_until_next_backup() == svc.STARTUP_DELAY_SECONDS


def test_overdue_backup_runs_shortly_after_startup(data, monkeypatch):
    monkeypatch.setattr(svc, "INTERVAL_HOURS", 6)
    _make_backup_aged(data, 7)
    assert svc.seconds_until_next_backup() == svc.STARTUP_DELAY_SECONDS


def test_recent_backup_waits_for_the_rest_of_the_interval(data, monkeypatch):
    """頻繁部署時不會每次都多打一份，把較舊的備份輪替掉。"""
    monkeypatch.setattr(svc, "INTERVAL_HOURS", 6)
    _make_backup_aged(data, 1)
    assert svc.seconds_until_next_backup() == pytest.approx(5 * 3600, abs=5)


def test_scheduler_backs_up_off_the_event_loop(data, monkeypatch):
    waits, threads = [], []

    async def fake_sleep(seconds):
        waits.append(seconds)
        if len(waits) > 2:
            raise asyncio.CancelledError

    def fake_run():
        threads.append(threading.current_thread() is threading.main_thread())
        return svc._run_backup_locked()

    monkeypatch.setattr(svc.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(svc, "run_backup", fake_run)
    monkeypatch.setattr(svc, "INTERVAL_HOURS", 6)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(svc.backup_scheduler())

    assert waits[0] == svc.STARTUP_DELAY_SECONDS          # 沒有備份 → 啟動後就跑
    assert waits[1] == pytest.approx(6 * 3600, abs=5)     # 剛備份完 → 等一個間隔
    assert threads == [False, False], "打包在 event loop 上執行，會卡住 API"
    assert svc.get_status()["local_backups"] >= 1


def test_concurrent_backups_do_not_collide(data):
    results = []
    ts = [threading.Thread(target=lambda: results.append(svc.run_backup())) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=30)
    assert results == ["ok"] * 4
    assert not [p for p in (data / "backups").iterdir() if p.name.endswith(".tmp")]
    for archive in svc._archives():
        assert "data/users/u1.json" in _names(archive)


def test_archive_being_written_never_looks_like_a_backup(data, monkeypatch):
    """程序在打包途中被直接殺掉時來不及清理；寫到一半的檔案不能被當成最新備份。"""
    seen_during_write = []
    real_add = tarfile.TarFile.add

    def spy_add(self, *args, **kwargs):
        seen_during_write.append([p.name for p in svc._archives()])
        return real_add(self, *args, **kwargs)

    monkeypatch.setattr(tarfile.TarFile, "add", spy_add)
    assert svc.run_backup() == "ok"
    assert seen_during_write and seen_during_write[0] == []
    assert len(svc._archives()) == 1
