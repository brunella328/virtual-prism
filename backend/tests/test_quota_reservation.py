"""
額度在生成前預扣（my-first-business#635）

之前「讀請求開始時的已用量 → 生成（30 秒以上）→ 生成完才扣」：生成期間同一個人
再送的請求看到的還是舊的已用量，全部通過。剩 1 篇時同時送 3 個單篇生成，
3 篇都會生成。現在生成前在使用者檔的鎖內讀最新已用量、檢查並預扣，
失敗全退，少產出退差額。
"""
import asyncio
import multiprocessing
import threading
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.api.auth import get_current_user
from app.api.life_stream import POST_QUOTA
from app.main import app
from app.services import schedule_storage, users_storage
from app.services.life_stream_service import SCHEDULE_DAYS
from app.services.rate_limiter import _rate_store

UUID = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
    (tmp_path / "users").mkdir()
    (tmp_path / "schedules").mkdir()
    monkeypatch.setattr(users_storage, "STORAGE_DIR", tmp_path / "users")
    monkeypatch.setattr(schedule_storage, "STORAGE_DIR", tmp_path / "schedules")
    monkeypatch.setenv("API_SECRET_KEY", "")
    _rate_store.clear()
    yield tmp_path
    _rate_store.clear()
    app.dependency_overrides.pop(get_current_user, None)


def login(used_already):
    user = {"uuid": UUID, "email": "d@example.com", "posts_generated": used_already}
    users_storage.save_user(user)
    app.dependency_overrides[get_current_user] = lambda: dict(user)   # 請求開始時的舊快照


def used():
    return users_storage.get_user_by_uuid(UUID)["posts_generated"]


def _slow(result, seconds=0.05):
    async def run(*args, **kwargs):
        await asyncio.sleep(seconds)          # 讓同時送出的請求在生成期間交錯
        return result
    return AsyncMock(side_effect=run)


async def _concurrently(n, send):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await asyncio.gather(*(send(client, i) for i in range(n)))


def _post_once(client, i):
    return client.post(f"/api/life-stream/generate-post/{UUID}", data={"date": f"2026-12-{10 + i:02d}"})


# ── 同時送出 ──────────────────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("used_already", [0, 1, 2])
async def test_concurrent_single_posts_never_exceed_the_quota(used_already):
    login(used_already)
    gen = _slow({"post_id": "x"})
    with patch("app.services.life_stream_service.generate_single_post", new=gen):
        responses = await _concurrently(6, _post_once)
    codes = sorted(r.status_code for r in responses)
    allowed = POST_QUOTA - used_already
    assert codes.count(200) == allowed, codes
    assert codes.count(403) == 6 - allowed, codes
    assert gen.await_count == allowed, "超出額度的請求不可呼叫生成"
    assert used() == POST_QUOTA


@pytest.mark.asyncio
async def test_concurrent_batches_only_one_gets_through():
    login(0)
    gen = _slow({"persona_id": UUID, "schedule": [{"post_id": f"p{i}"} for i in range(SCHEDULE_DAYS)]})
    with patch("app.services.life_stream_service.generate_weekly_schedule", new=gen):
        responses = await _concurrently(2, lambda c, i: c.post(f"/api/life-stream/generate-schedule/{UUID}", json={}))
    codes = sorted(r.status_code for r in responses)
    assert codes == [200, 403], codes
    assert gen.await_count == 1
    assert used() == SCHEDULE_DAYS


@pytest.mark.asyncio
async def test_batch_and_single_post_at_the_same_time():
    login(0)
    batch = _slow({"persona_id": UUID, "schedule": [{"post_id": f"p{i}"} for i in range(SCHEDULE_DAYS)]})
    single = _slow({"post_id": "x"})

    async def send(client, i):
        if i == 0:
            return await client.post(f"/api/life-stream/generate-schedule/{UUID}", json={})
        return await _post_once(client, i)

    with patch("app.services.life_stream_service.generate_weekly_schedule", new=batch), \
         patch("app.services.life_stream_service.generate_single_post", new=single):
        await _concurrently(3, send)
    assert used() <= POST_QUOTA
    assert batch.await_count * SCHEDULE_DAYS + single.await_count == used()


# ── 退回 ──────────────────────────────────────────────────────────────────

def _client():
    from fastapi.testclient import TestClient
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("error", [RuntimeError("Replicate down"), ValueError("bad"), Exception("boom")])
def test_failed_single_post_is_refunded(error):
    login(1)
    with patch("app.services.life_stream_service.generate_single_post", new=AsyncMock(side_effect=error)):
        assert _client().post(f"/api/life-stream/generate-post/{UUID}", data={"date": "2026-12-20"}).status_code >= 400
    assert used() == 1


def test_failed_reference_upload_is_refunded():
    login(1)
    with patch("app.services.cloudinary_service.upload_file_bytes", new=AsyncMock(side_effect=RuntimeError("cloudinary down"))):
        r = _client().post(f"/api/life-stream/generate-post/{UUID}", data={"date": "2026-12-20"},
                           files={"reference_image": ("a.jpg", b"x", "image/jpeg")})
    assert r.status_code >= 500
    assert used() == 1


def test_quota_is_reserved_before_anything_costs_money():
    login(2)
    seen = {}

    async def upload(*a, **k):
        seen["upload"] = used()
        return "https://cdn/ref.jpg"

    async def gen(*a, **k):
        seen["generate"] = used()
        return {"post_id": "x"}

    with patch("app.services.cloudinary_service.upload_file_bytes", new=AsyncMock(side_effect=upload)), \
         patch("app.services.life_stream_service.generate_single_post", new=AsyncMock(side_effect=gen)):
        r = _client().post(f"/api/life-stream/generate-post/{UUID}", data={"date": "2026-12-20"},
                           files={"reference_image": ("a.jpg", b"x", "image/jpeg")})
    assert r.status_code == 200
    assert seen == {"upload": 3, "generate": 3}
    assert used() == 3


@pytest.mark.parametrize("data", [{"date": "not-a-date"}, {"date": "2026-12-20", "content_type": "nope"}])
def test_cheap_validation_failures_charge_nothing(data):
    login(1)
    gen = AsyncMock(return_value={"post_id": "x"})
    with patch("app.services.life_stream_service.generate_single_post", new=gen):
        assert _client().post(f"/api/life-stream/generate-post/{UUID}", data=data).status_code == 422
    gen.assert_not_awaited()
    assert used() == 1


def test_daily_limit_charges_nothing():
    login(0)
    schedule_storage.save_schedule(UUID, [{"post_id": f"d{i}", "date": "2026-12-20"} for i in range(3)])
    assert _client().post(f"/api/life-stream/generate-post/{UUID}", data={"date": "2026-12-20"}).status_code == 422
    assert used() == 0


def test_partial_batch_refunds_the_difference():
    login(0)
    with patch("app.services.life_stream_service.generate_weekly_schedule",
               new=AsyncMock(return_value={"persona_id": UUID, "schedule": [{"post_id": "only-one"}]})):
        assert _client().post(f"/api/life-stream/generate-schedule/{UUID}", json={}).status_code == 200
    assert used() == 1


# ── 儲存層 ────────────────────────────────────────────────────────────────

def test_reserve_from_many_threads_never_exceeds():
    users_storage.save_user({"uuid": UUID, "email": "d@example.com", "posts_generated": 0})
    ok = []
    original = users_storage.get_user_by_uuid

    def slow_read(u):
        import time
        time.sleep(0.002)          # 拉長「讀 → 寫」的空檔，沒有鎖就一定超扣
        return original(u)

    with patch.object(users_storage, "get_user_by_uuid", side_effect=slow_read):
        def attempt():
            try:
                users_storage.reserve_posts(UUID, 1, POST_QUOTA)
                ok.append(1)
            except users_storage.QuotaExceeded:
                pass
        threads = [threading.Thread(target=attempt) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
    assert len(ok) == POST_QUOTA
    assert used() == POST_QUOTA


def _reserve_in_another_process(storage_dir: str, attempts: int, result_queue) -> None:
    from app.services import users_storage as child
    child.STORAGE_DIR = Path(storage_dir)
    original = child.get_user_by_uuid

    def slow(u):
        import time
        time.sleep(0.002)
        return original(u)

    child.get_user_by_uuid = slow
    ok = 0
    for _ in range(attempts):
        try:
            child.reserve_posts(UUID, 1, 5)
            ok += 1
        except child.QuotaExceeded:
            pass
    result_queue.put(ok)


def test_reserve_from_many_processes_never_exceeds(storage):
    """多個 uvicorn worker 的情境。"""
    users_storage.save_user({"uuid": UUID, "email": "d@example.com", "posts_generated": 0})
    ctx = multiprocessing.get_context("spawn")
    q = ctx.Queue()
    procs = [ctx.Process(target=_reserve_in_another_process, args=(str(storage / "users"), 3, q)) for _ in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=60)
    assert all(p.exitcode == 0 for p in procs)
    assert sum(q.get(timeout=5) for _ in procs) == 5
    assert used() == 5


def test_reserve_refuses_without_charging_and_reports_remaining():
    users_storage.save_user({"uuid": UUID, "email": "d@example.com", "posts_generated": 2})
    with pytest.raises(users_storage.QuotaExceeded) as exc:
        users_storage.reserve_posts(UUID, 3, POST_QUOTA)
    assert exc.value.remaining == 1
    assert used() == 2


def test_refund_never_goes_below_zero_and_zero_is_a_no_op():
    users_storage.save_user({"uuid": UUID, "email": "d@example.com", "posts_generated": 1})
    users_storage.refund_posts(UUID, 0)
    assert used() == 1
    users_storage.refund_posts(UUID, 5)
    assert used() == 0


def test_unknown_user_cannot_reserve():
    with pytest.raises(users_storage.QuotaExceeded):
        users_storage.reserve_posts("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee", 1, POST_QUOTA)


def test_user_lock_files_are_invisible_to_the_login_scan(storage):
    users_storage.save_user({"uuid": UUID, "email": "d@example.com", "posts_generated": 0})
    users_storage.reserve_posts(UUID, 1, POST_QUOTA)
    assert (storage / "users" / f".{UUID}.lock").exists()
    assert users_storage.get_user_by_email("d@example.com")["uuid"] == UUID
