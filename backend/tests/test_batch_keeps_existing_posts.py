"""
批次生成不可覆蓋既有排程（my-first-business#626）

之前最後用 save_schedule(persona_id, days) 存檔，整份覆蓋：
聊天發文、已排程、已分享的貼文全部被刪掉。
"""
import copy
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.persona import AppearanceFeatures, PersonaCard
from app.services import schedule_storage as ss
from app.services.life_stream_service import SCHEDULE_DAYS, generate_weekly_schedule

PID = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"

EXISTING = [
    {"post_id": "chat-1", "day": None, "date": "2026-12-20", "scene": "chat_post", "caption": "聊天發文",
     "image_url": None, "image_prompt": None, "scene_prompt": None, "status": "scheduled",
     "scheduled_at": "2026-12-20T07:30:00+08:00", "hashtags": [], "session_id": "s1", "content_type": "chat_post"},
    {"post_id": "shared-1", "day": 1, "date": "2026-12-01", "scene": "咖啡廳", "caption": "已分享",
     "image_url": "https://cdn/a.jpg", "image_prompt": "p", "scene_prompt": "cafe", "status": "shared",
     "scheduled_at": None, "hashtags": ["#a"], "seed": 7},
    {"post_id": "draft-1", "day": 2, "date": "2026-12-02", "scene": "公園", "caption": "草稿",
     "image_url": "https://cdn/b.jpg", "image_prompt": "p", "scene_prompt": "park", "status": "draft",
     "scheduled_at": None, "hashtags": [], "seed": 8},
]


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "STORAGE_DIR", tmp_path)
    ss.save_schedule(PID, copy.deepcopy(EXISTING))


def _persona():
    return PersonaCard(
        id=PID, name="D", occupation="x", personality_tags=["a"], speech_pattern="s", values=["v"],
        weekly_lifestyle="w",
        appearance=AppearanceFeatures(facial_features="f", skin_tone="s", hair="h", body="b", style="s", image_prompt="p"),
    )


async def _run_batch(image_side_effect=None):
    days = [{"day": d, "scene": f"場景{d}", "caption": f"新貼文{d}", "scene_prompt": "x", "hashtags": []}
            for d in range(1, SCHEDULE_DAYS + 1)]
    message = MagicMock()
    message.content = [MagicMock(text=json.dumps(days, ensure_ascii=False))]
    image = AsyncMock(return_value="https://cdn/new.jpg", side_effect=image_side_effect)
    with (
        patch("app.services.life_stream_service.load_persona", return_value=_persona()),
        patch("app.services.life_stream_service.client.messages.create", new=AsyncMock(return_value=message)),
        patch("app.services.life_stream_service._generate_and_upload_image", new=image),
        patch("app.services.comfyui_service.build_realism_prompt", return_value="full"),
        patch("asyncio.sleep", new=AsyncMock()),
    ):
        return await generate_weekly_schedule(persona_id=PID)


@pytest.mark.asyncio
async def test_existing_posts_survive_unchanged():
    await _run_batch()
    stored = ss.load_schedule(PID)
    assert stored[:len(EXISTING)] == EXISTING, "既有貼文被刪除或改動"


@pytest.mark.asyncio
async def test_new_posts_are_appended_after_the_existing_ones():
    result = await _run_batch()
    stored = ss.load_schedule(PID)
    assert len(stored) == len(EXISTING) + SCHEDULE_DAYS
    new = stored[len(EXISTING):]
    assert [p["caption"] for p in new] == [f"新貼文{d}" for d in range(1, SCHEDULE_DAYS + 1)]
    assert all(p["status"] == "draft" for p in new)
    assert [p["post_id"] for p in new] == [p["post_id"] for p in result["schedule"]]


@pytest.mark.asyncio
async def test_result_contains_only_the_new_batch():
    """扣額度依 len(result["schedule"])，所以只能是這一批的篇數。"""
    result = await _run_batch()
    assert len(result["schedule"]) == SCHEDULE_DAYS
    existing_ids = {p["post_id"] for p in EXISTING}
    assert not existing_ids & {p["post_id"] for p in result["schedule"]}


@pytest.mark.asyncio
async def test_post_added_while_generating_is_not_lost():
    """生圖要 30 秒以上；這段時間發的聊天文不能被批次存檔蓋掉。"""
    added = {"post_id": "chat-during-batch", "date": "2026-12-21", "status": "scheduled", "caption": "生成期間發的文"}

    calls = {"n": 0}

    async def image_and_meanwhile_publish(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            ss.save_schedule(PID, ss.load_schedule(PID) + [added])
        return "https://cdn/new.jpg"

    await _run_batch(image_side_effect=image_and_meanwhile_publish)
    ids = [p["post_id"] for p in ss.load_schedule(PID)]
    assert "chat-during-batch" in ids
    assert all(p["post_id"] in ids for p in EXISTING)


@pytest.mark.asyncio
async def test_works_when_there_is_no_schedule_yet(tmp_path):
    (tmp_path / f"{PID}.json").unlink()
    await _run_batch()
    assert len(ss.load_schedule(PID)) == SCHEDULE_DAYS
