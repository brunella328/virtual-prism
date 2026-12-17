"""
上傳圖片限制大小與類型（my-first-business#644）

之前 analyze-appearance、create-persona、generate-post、regenerate 都把上傳檔整個
讀進記憶體，沒有大小與類型限制。後端只有一個 worker：一個超大檔就可能讓服務重啟，
重啟又讓記憶體裡的限流和登入鎖歸零。現在共用 app.api.uploads：只收 image/*、
最多 10 MB、空檔拒絕，而且在花錢（預扣額度、上傳、呼叫 Claude）之前擋下。
"""
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import app.main as main
from app.api import uploads
from app.api.auth import get_current_user
from app.main import app
from app.services import schedule_storage, users_storage
from app.services.rate_limiter import _rate_store

UUID = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
LIMIT = 16                      # 測試用的小上限
OK = ("ok.jpg", b"x" * LIMIT, "image/jpeg")
BIG = ("big.jpg", b"x" * (LIMIT + 1), "image/jpeg")
TEXT = ("notes.txt", b"hello", "text/plain")
EMPTY = ("empty.jpg", b"", "image/jpeg")
client = TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    (tmp_path / "users").mkdir()
    (tmp_path / "schedules").mkdir()
    monkeypatch.setattr(users_storage, "STORAGE_DIR", tmp_path / "users")
    monkeypatch.setattr(schedule_storage, "STORAGE_DIR", tmp_path / "schedules")
    monkeypatch.setattr(uploads, "MAX_IMAGE_BYTES", LIMIT)
    monkeypatch.setenv("API_SECRET_KEY", "")
    user = {"uuid": UUID, "email": "u@example.com", "posts_generated": 0}
    users_storage.save_user(user)
    app.dependency_overrides[get_current_user] = lambda: dict(user)
    _rate_store.clear()
    yield
    _rate_store.clear()
    app.dependency_overrides.pop(get_current_user, None)


def spend_mocks(stack):
    """所有會花錢的呼叫；擋下的請求一個都不能碰到。"""
    m = {
        "analyze": stack.enter_context(patch("app.services.genesis_service.analyze_appearance", new=AsyncMock(return_value={"appearance": {}}))),
        "create": stack.enter_context(patch("app.services.genesis_service.create_persona", new=AsyncMock(return_value={"persona": {"name": "p"}}))),
        "face": stack.enter_context(patch("app.services.cloudinary_service.upload_face_image", new=AsyncMock(return_value="https://x/face.jpg"))),
        "upload": stack.enter_context(patch("app.services.cloudinary_service.upload_file_bytes", new=AsyncMock(return_value="https://x/ref.jpg"))),
        "single": stack.enter_context(patch("app.services.life_stream_service.generate_single_post", new=AsyncMock(return_value={"post_id": "p1"}))),
        "regen": stack.enter_context(patch("app.services.life_stream_service.regenerate_content", new=AsyncMock(return_value={"image_url": "u"}))),
        "confirm": stack.enter_context(patch("app.services.genesis_service.confirm_persona", new=AsyncMock(return_value=None))),
    }
    return m


def call(endpoint, file):
    if endpoint == "analyze":
        return client.post("/api/genesis/analyze-appearance", files=[("images", file)])
    if endpoint == "create":
        return client.post("/api/genesis/create-persona", data={"description": "a barista"},
                           files={"reference_image": file} if file else None)
    if endpoint == "post":
        return client.post(f"/api/life-stream/generate-post/{UUID}", data={"date": "2026-12-20"},
                           files={"reference_image": file} if file else None)
    if endpoint == "regen":
        return client.post("/api/life-stream/regenerate/c1", data={"scene_prompt": "cafe"},
                           files={"reference_image": file} if file else None)
    raise AssertionError(endpoint)


ENDPOINTS = ["analyze", "create", "post", "regen"]


def nothing_spent(m):
    for name, mock in m.items():
        assert not mock.await_count, f"{name} 不該被呼叫"
    assert users_storage.get_user_by_uuid(UUID).get("posts_generated", 0) == 0, "不該預扣額度"


@pytest.mark.parametrize("endpoint", ENDPOINTS)
@pytest.mark.parametrize("file, code", [(BIG, 413), (TEXT, 422), (EMPTY, 422)])
def test_bad_uploads_are_refused_before_spending(endpoint, file, code):
    with ExitStack() as stack:
        m = spend_mocks(stack)
        r = call(endpoint, file)
        assert r.status_code == code, r.text
        nothing_spent(m)


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_an_image_at_the_limit_goes_through(endpoint):
    with ExitStack() as stack:
        m = spend_mocks(stack)
        r = call(endpoint, OK)
        assert r.status_code == 200, r.text
    if endpoint == "analyze":
        assert m["analyze"].await_args.args[0] == [OK[1]]
    elif endpoint == "create":
        assert m["face"].await_args.args[0] == OK[1]
    else:
        assert m["upload"].await_args.args[0] == OK[1]


@pytest.mark.parametrize("endpoint", ["create", "post", "regen"])
def test_optional_image_can_be_left_out(endpoint):
    with ExitStack() as stack:
        m = spend_mocks(stack)
        assert call(endpoint, None).status_code == 200
        assert call(endpoint, ("", b"", "application/octet-stream")).status_code == 200, "沒選檔案的空欄位視同沒有"
        assert not m["upload"].await_count and not m["face"].await_count


def test_all_three_appearance_images_are_checked():
    with ExitStack() as stack:
        m = spend_mocks(stack)
        r = client.post("/api/genesis/analyze-appearance", files=[("images", OK), ("images", OK), ("images", BIG)])
        assert r.status_code == 413
        nothing_spent(m)


# ── 讀取本身 ────────────────────────────────────────────────────────────────

class FakeUpload:
    def __init__(self, data, content_type="image/png", filename="f.png"):
        self.data, self.content_type, self.filename, self.asked = data, content_type, filename, []

    async def read(self, size=-1):
        self.asked.append(size)
        return self.data if size < 0 else self.data[:size]


@pytest.mark.asyncio
async def test_never_reads_more_than_the_limit_plus_one():
    f = FakeUpload(b"x" * 10_000)
    with pytest.raises(HTTPException) as e:
        await uploads.read_image(f)
    assert e.value.status_code == 413
    assert f.asked == [LIMIT + 1]


@pytest.mark.asyncio
async def test_content_type_check_ignores_case_and_missing_type():
    assert await uploads.read_image(FakeUpload(b"x", "IMAGE/JPEG")) == b"x"
    with pytest.raises(HTTPException):
        await uploads.read_image(FakeUpload(b"x", None))


def test_limits_match_the_acceptance_criteria():
    import importlib
    fresh = importlib.reload(uploads)   # 不受 fixture 的小上限影響
    try:
        assert fresh.MAX_IMAGE_BYTES == 10 * 1024 * 1024
        assert fresh.MAX_IMAGES_PER_REQUEST == 3
        assert fresh.MAX_REQUEST_BYTES > fresh.MAX_IMAGES_PER_REQUEST * fresh.MAX_IMAGE_BYTES
    finally:
        uploads.MAX_IMAGE_BYTES = LIMIT


# ── 整個請求的上限 ──────────────────────────────────────────────────────────

def test_oversized_request_is_refused_before_reaching_the_endpoint(monkeypatch):
    monkeypatch.setattr(main, "MAX_REQUEST_BYTES", 100)
    with ExitStack() as stack:
        m = spend_mocks(stack)
        r = call("post", ("x.jpg", b"x" * 500, "image/jpeg"))
        assert r.status_code == 413
        assert "上限" in r.json()["detail"]
        nothing_spent(m)


def test_request_under_the_cap_is_not_affected(monkeypatch):
    monkeypatch.setattr(main, "MAX_REQUEST_BYTES", 10_000)
    with ExitStack() as stack:
        spend_mocks(stack)
        assert call("post", OK).status_code == 200


def test_oversized_request_still_carries_cors_headers(monkeypatch):
    """413 要讓前端讀得到，否則瀏覽器只會顯示 CORS 錯誤。"""
    monkeypatch.setattr(main, "MAX_REQUEST_BYTES", 100)
    r = client.post("/api/life-stream/regenerate/c1", content=b"x" * 500,
                    headers={"Origin": "http://localhost:3000", "Content-Type": "application/octet-stream"})
    assert r.status_code == 413
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"
