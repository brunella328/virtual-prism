"""
排程檔的檔案鎖與原子寫入（my-first-business#628）

- 所有「讀 → 改 → 寫」都在 fcntl.flock 鎖內，多執行緒、多程序同時寫也不掉資料
- 寫入是原子的：寫到一半失敗，原檔完整、不留暫存檔
- 讀不懂的檔案不當成空排程，任何寫入都不會覆蓋它
"""
import json
import multiprocessing
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.services import atomic_file, schedule_storage as ss

PID = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "STORAGE_DIR", tmp_path)
    return tmp_path


def _slow_down_between_read_and_write(monkeypatch, seconds=0.003):
    """把「讀」與「寫」之間的空檔拉長，沒有鎖就一定會互相覆蓋。"""
    original = ss._assign_missing_post_ids

    def slow(posts):
        time.sleep(seconds)
        return original(posts)

    monkeypatch.setattr(ss, "_assign_missing_post_ids", slow)


def _run_threads(target, n):
    threads = [threading.Thread(target=target, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "執行緒卡住（鎖死）"


# ── 多執行緒 ──────────────────────────────────────────────────────────────

def test_concurrent_appends_from_threads_lose_nothing(monkeypatch):
    _slow_down_between_read_and_write(monkeypatch)
    _run_threads(lambda i: ss.append_posts(PID, [{"post_id": f"t{i}", "caption": str(i)}]), 20)
    ids = {p["post_id"] for p in ss.load_schedule(PID)}
    assert ids == {f"t{i}" for i in range(20)}


def test_concurrent_edits_to_different_posts_all_stick(monkeypatch):
    ss.save_schedule(PID, [{"post_id": f"p{i}", "caption": "old"} for i in range(12)])
    _slow_down_between_read_and_write(monkeypatch)
    _run_threads(lambda i: ss.update_post_fields(PID, f"p{i}", caption=f"new{i}"), 12)
    captions = {p["post_id"]: p["caption"] for p in ss.load_schedule(PID)}
    assert captions == {f"p{i}": f"new{i}" for i in range(12)}


def test_append_and_schedule_at_the_same_time(monkeypatch):
    """實際情境：批次生成存檔的同時，使用者在設定另一篇的排程時間。"""
    ss.save_schedule(PID, [{"post_id": "old", "status": "draft", "date": "2026-12-18"}])
    _slow_down_between_read_and_write(monkeypatch)

    def work(i):
        if i % 2:
            ss.append_posts(PID, [{"post_id": f"new{i}", "status": "draft"}])
        else:
            ss.set_post_schedule(PID, "old", f"2026-12-{20 + i:02d}T09:00:00+08:00")

    _run_threads(work, 10)
    posts = {p["post_id"]: p for p in ss.load_schedule(PID)}
    assert {f"new{i}" for i in range(1, 10, 2)} <= set(posts)
    assert posts["old"]["status"] == "scheduled"


# ── 多程序（--workers > 1 時的情境）────────────────────────────────────────

def _append_from_another_process(storage_dir: str, worker: int, count: int) -> None:
    from app.services import schedule_storage as child_ss
    child_ss.STORAGE_DIR = Path(storage_dir)
    original = child_ss._assign_missing_post_ids

    def slow(posts):
        time.sleep(0.002)
        return original(posts)

    child_ss._assign_missing_post_ids = slow
    for n in range(count):
        child_ss.append_posts(PID, [{"post_id": f"w{worker}-{n}"}])


def test_concurrent_appends_from_processes_lose_nothing(storage):
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_append_from_another_process, args=(str(storage), w, 8)) for w in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=60)
    assert all(p.exitcode == 0 for p in procs)
    ids = {p["post_id"] for p in ss.load_schedule(PID)}
    assert ids == {f"w{w}-{n}" for w in range(4) for n in range(8)}


# ── 可重入 ────────────────────────────────────────────────────────────────

def test_nested_calls_inside_an_edit_do_not_deadlock():
    done = threading.Event()

    def nested():
        with ss.editing_schedule(PID) as posts:
            ss.load_schedule(PID)
            ss.get_post(PID, "x")
            posts.append({"post_id": "x"})
        done.set()

    t = threading.Thread(target=nested, daemon=True)
    t.start()
    assert done.wait(timeout=5), "editing_schedule 內再讀排程就鎖死"
    assert [p["post_id"] for p in ss.load_schedule(PID)] == ["x"]


def test_error_inside_an_edit_writes_nothing():
    ss.save_schedule(PID, [{"post_id": "keep"}])
    with pytest.raises(RuntimeError):
        with ss.editing_schedule(PID) as posts:
            posts.clear()
            raise RuntimeError("boom")
    assert [p["post_id"] for p in ss.load_schedule(PID)] == ["keep"]


# ── 原子寫入 ──────────────────────────────────────────────────────────────

def _leftovers(storage):
    return [p.name for p in storage.iterdir() if p.name.endswith(".tmp")]


@pytest.mark.parametrize("fail_at", ["fsync", "replace"])
def test_interrupted_write_leaves_the_old_file_intact(storage, monkeypatch, fail_at):
    ss.save_schedule(PID, [{"post_id": "a"}, {"post_id": "b"}])
    before = (storage / f"{PID}.json").read_text(encoding="utf-8")

    def crash(*args, **kwargs):
        raise OSError("disk went away")

    monkeypatch.setattr(atomic_file.os, fail_at, crash)   # 寫檔在 atomic_file 裡
    with pytest.raises(OSError):
        ss.append_posts(PID, [{"post_id": "c"}])
    monkeypatch.undo()

    assert (storage / f"{PID}.json").read_text(encoding="utf-8") == before
    assert _leftovers(storage) == []


def test_file_is_never_observed_half_written(storage):
    """另一個讀者（例如備份）隨時去讀，都只會看到完整的 JSON。"""
    big = [{"post_id": f"p{i}", "caption": "字" * 400} for i in range(300)]
    ss.save_schedule(PID, big)
    path = storage / f"{PID}.json"
    stop = threading.Event()
    bad = []

    def reader():
        while not stop.is_set():
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                bad.append(1)

    t = threading.Thread(target=reader)
    t.start()
    try:
        for n in range(30):
            ss.save_schedule(PID, big + [{"post_id": f"extra{n}"}])
    finally:
        stop.set()
        t.join()
    assert bad == []


# ── 壞掉的檔案 ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("content", ["", "{", "not json", '{"posts": "oops"}', "[1, 2]"])
def test_corrupt_file_is_not_treated_as_empty_and_not_overwritten(storage, content):
    path = storage / f"{PID}.json"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(ss.ScheduleCorruptError):
        ss.load_schedule(PID)
    with pytest.raises(ss.ScheduleCorruptError):
        ss.append_posts(PID, [{"post_id": "new"}])
    with pytest.raises(ss.ScheduleCorruptError):
        ss.set_post_schedule(PID, "x", None)

    assert path.read_text(encoding="utf-8") == content, "壞掉的檔案被覆蓋了，原本的貼文救不回來"


def test_api_reports_corrupt_schedule_as_500_and_keeps_the_file(storage, monkeypatch):
    from app.api.auth import get_current_user
    from app.main import app

    monkeypatch.setenv("API_SECRET_KEY", "")
    app.dependency_overrides[get_current_user] = lambda: {"uuid": PID, "email": "e@example.com"}
    path = storage / f"{PID}.json"
    path.write_text('{"posts": [{"post_id": "a", "cap', encoding="utf-8")
    try:
        client = TestClient(app, raise_server_exceptions=False)
        get = client.get(f"/api/life-stream/schedule/{PID}")
        patch = client.patch(f"/api/life-stream/schedule/{PID}/a/scheduled-at", json={"scheduled_at": None})
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert get.status_code == 500
    assert "資料已保留" in get.json()["detail"]
    assert patch.status_code == 500
    assert path.read_text(encoding="utf-8") == '{"posts": [{"post_id": "a", "cap'


def test_lock_files_do_not_look_like_schedules(storage):
    ss.append_posts(PID, [{"post_id": "a"}])
    assert sorted(p.name for p in storage.glob("*.json")) == [f"{PID}.json"]
