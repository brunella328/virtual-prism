"""
批次生成的額度（my-first-business#625）

之前扣額度時讀 result["posts"]，但 service 回傳的鍵是 "schedule"，
所以每次都扣 0 篇，可以無限次批次生成，繞過每帳號 3 篇的上限。
"""
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_current_user
from app.api.life_stream import POST_QUOTA
from app.main import app
from app.services.life_stream_service import SCHEDULE_DAYS
from app.services.rate_limiter import _rate_store

UUID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
client = TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("API_SECRET_KEY", "")
    _rate_store.clear()
    yield
    _rate_store.clear()
    app.dependency_overrides.pop(get_current_user, None)


def login(posts_generated):
    app.dependency_overrides[get_current_user] = lambda: {
        "uuid": UUID, "email": "c@example.com", "posts_generated": posts_generated,
    }


def _posts(n):
    return [{"post_id": f"p{i}", "day": i + 1} for i in range(n)]


@pytest.fixture
def batch():
    """模擬 service 成功產出一整批，記錄扣了多少額度。"""
    with patch(
        "app.services.life_stream_service.generate_weekly_schedule",
        new=AsyncMock(return_value={"persona_id": UUID, "schedule": _posts(SCHEDULE_DAYS)}),
    ) as gen, patch("app.services.users_storage.increment_posts_generated") as charge:
        yield gen, charge


def generate():
    return client.post(f"/api/life-stream/generate-schedule/{UUID}", json={})


def test_batch_size_fits_the_quota():
    """前提：一整批不超過每帳號上限，否則新帳號永遠無法批次生成。"""
    assert SCHEDULE_DAYS <= POST_QUOTA


class TestCharge:
    def test_charges_the_number_of_posts_produced(self, batch):
        gen, charge = batch
        login(0)
        assert generate().status_code == 200
        charge.assert_called_once_with(UUID, SCHEDULE_DAYS)

    def test_charges_what_was_actually_produced(self, batch):
        gen, charge = batch
        gen.return_value = {"persona_id": UUID, "schedule": _posts(2)}
        login(0)
        generate()
        charge.assert_called_once_with(UUID, 2)

    def test_failed_generation_charges_nothing(self, batch):
        gen, charge = batch
        gen.side_effect = RuntimeError("Replicate exploded")
        login(0)
        assert generate().status_code >= 500
        charge.assert_not_called()


class TestNotEnoughQuota:
    @pytest.mark.parametrize("used", range(POST_QUOTA - SCHEDULE_DAYS + 1, POST_QUOTA))
    def test_partial_quota_is_403_and_nothing_is_generated(self, batch, used):
        """已用 1 篇時，再批次生成 3 篇會變 4 篇，超過上限。"""
        gen, charge = batch
        login(used)
        resp = generate()
        assert resp.status_code == 403
        remaining = POST_QUOTA - used
        assert f"剩餘額度 {remaining} 篇" in resp.json()["detail"]
        gen.assert_not_awaited()
        charge.assert_not_called()

    @pytest.mark.parametrize("used", [POST_QUOTA, POST_QUOTA + 5])
    def test_used_up_quota_is_403(self, batch, used):
        gen, charge = batch
        login(used)
        resp = generate()
        assert resp.status_code == 403
        assert "已達生成上限" in resp.json()["detail"]
        gen.assert_not_awaited()


class TestRealChargeAgainstStorage:
    def test_second_batch_is_refused_after_the_first(self, tmp_path, monkeypatch):
        """端到端：用真的 users_storage，第一批扣 3 篇後第二批就被擋。"""
        from app.services import users_storage
        monkeypatch.setattr(users_storage, "STORAGE_DIR", tmp_path)
        users_storage.save_user({"uuid": UUID, "email": "c@example.com", "posts_generated": 0})
        app.dependency_overrides[get_current_user] = lambda: users_storage.get_user_by_uuid(UUID)

        with patch(
            "app.services.life_stream_service.generate_weekly_schedule",
            new=AsyncMock(return_value={"persona_id": UUID, "schedule": _posts(SCHEDULE_DAYS)}),
        ):
            assert generate().status_code == 200
            assert users_storage.get_user_by_uuid(UUID)["posts_generated"] == SCHEDULE_DAYS
            assert generate().status_code == 403


@pytest.mark.asyncio
async def test_model_returning_extra_days_is_capped():
    """篇數不由模型決定：模型多回的天數不生圖、不扣額度。"""
    from app.models.persona import AppearanceFeatures, PersonaCard
    from app.services.life_stream_service import generate_weekly_schedule

    persona = PersonaCard(
        id=UUID, name="C", occupation="x", personality_tags=["a"], speech_pattern="s", values=["v"],
        weekly_lifestyle="w",
        appearance=AppearanceFeatures(facial_features="f", skin_tone="s", hair="h", body="b", style="s", image_prompt="p"),
    )
    seven_days = [{"day": d, "scene": "s", "caption": "c", "scene_prompt": "x", "hashtags": []} for d in range(1, 8)]
    message = MagicMock()
    message.content = [MagicMock(text=json.dumps(seven_days))]
    image = AsyncMock(return_value="https://cdn/x.jpg")

    with (
        patch("app.services.life_stream_service.load_persona", return_value=persona),
        patch("app.services.life_stream_service.client.messages.create", new=AsyncMock(return_value=message)),
        patch("app.services.life_stream_service._generate_and_upload_image", new=image),
        patch("app.services.comfyui_service.build_realism_prompt", return_value="full"),
        patch("app.services.life_stream_service.save_schedule"),
        patch("asyncio.sleep", new=AsyncMock()),
    ):
        result = await generate_weekly_schedule(persona_id=UUID)

    assert len(result["schedule"]) == SCHEDULE_DAYS
    assert image.await_count == SCHEDULE_DAYS
