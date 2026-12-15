"""
一般貼文的排程入口（my-first-business#617）

之前只有聊天發文能設排程時間。這裡驗證
PATCH /api/life-stream/schedule/{persona_id}/{post_id}/scheduled-at
是設定／取消排程的單一操作：

  給時間 → status=scheduled、date 移到排程當天
  給 null → 移除 scheduled_at、scheduled 退回 draft

排程只是月曆標記，系統不會在時間到時自動發布。
"""
import pytest
from starlette.testclient import TestClient

from app.api.auth import get_current_user
from app.main import app
from app.services import schedule_storage as ss

ME = {"uuid": "33333333-3333-4333-8333-333333333333", "email": "me@example.com"}
POST_ID = "post-1"

client = TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("API_SECRET_KEY", "")
    monkeypatch.setattr(ss, "STORAGE_DIR", tmp_path)
    app.dependency_overrides[get_current_user] = lambda: ME
    yield
    app.dependency_overrides.pop(get_current_user, None)


def _seed(**overrides):
    post = {
        "post_id": POST_ID, "day": 1, "date": "2026-12-18", "scene": "咖啡廳",
        "caption": "早安", "image_url": "https://img/x.jpg", "image_prompt": "p",
        "scene_prompt": "cafe", "status": "draft", "scheduled_at": None,
        "hashtags": [], "seed": 1,
    }
    post.update(overrides)
    ss.save_schedule(ME["uuid"], [post])


def _patch(scheduled_at, post_id=POST_ID, **kwargs):
    body = kwargs.pop("json", {"scheduled_at": scheduled_at})
    return client.patch(
        f"/api/life-stream/schedule/{ME['uuid']}/{post_id}/scheduled-at", json=body, **kwargs
    )


def _stored():
    return ss.load_schedule(ME["uuid"])[0]


class TestSetSchedule:
    def test_draft_post_becomes_scheduled(self):
        _seed()
        res = _patch("2026-12-20T07:30:00+08:00")
        assert res.status_code == 200
        post = _stored()
        assert post["status"] == "scheduled"
        assert post["scheduled_at"] == "2026-12-20T07:30:00+08:00"

    def test_post_moves_to_the_scheduled_day_on_the_calendar(self):
        _seed(date="2026-12-18")
        _patch("2026-12-25T21:00:00+08:00")
        assert _stored()["date"] == "2026-12-25"

    def test_calendar_day_is_the_users_local_day_not_utc(self):
        """台灣早上 07:30 是 UTC 前一天 23:30；月曆要放在使用者看到的那一天。"""
        _seed()
        _patch("2026-12-20T07:30:00+08:00")
        assert _stored()["date"] == "2026-12-20"

    def test_response_reports_the_new_state(self):
        _seed()
        body = _patch("2026-12-20T07:30:00+08:00").json()
        assert body == {
            "ok": True, "post_id": POST_ID, "status": "scheduled",
            "scheduled_at": "2026-12-20T07:30:00+08:00", "date": "2026-12-20",
        }

    def test_rescheduling_replaces_the_time(self):
        _seed()
        _patch("2026-12-20T07:30:00+08:00")
        _patch("2026-12-22T19:00:00+08:00")
        post = _stored()
        assert post["scheduled_at"] == "2026-12-22T19:00:00+08:00"
        assert post["date"] == "2026-12-22"
        assert post["status"] == "scheduled"

    def test_other_fields_are_untouched(self):
        _seed()
        _patch("2026-12-20T07:30:00+08:00")
        post = _stored()
        assert post["caption"] == "早安"
        assert post["image_url"] == "https://img/x.jpg"
        assert post["scene_prompt"] == "cafe"

    @pytest.mark.parametrize("value", [
        "2026-12-20T07:30:00Z",          # JS toISOString 的結尾
        "2026-12-20T07:30:00.000Z",
        "2026-12-20T07:30:00",           # 不帶時區（既有聊天發文資料的格式）
        "2026-12-20T07:30",
    ])
    def test_accepts_common_iso_forms(self, value):
        _seed()
        assert _patch(value).status_code == 200
        assert _stored()["date"] == "2026-12-20"


class TestRejectsBadInput:
    @pytest.mark.parametrize("value", ["", "   ", "明天早上", "2026-13-40T99:00:00", "not-a-date"])
    def test_invalid_time_is_422_and_nothing_is_written(self, value):
        _seed()
        res = _patch(value)
        assert res.status_code == 422
        post = _stored()
        assert post["status"] == "draft"
        assert post.get("scheduled_at") is None
        assert post["date"] == "2026-12-18"

    def test_missing_field_is_422_not_a_silent_cancel(self):
        """少送欄位不可被當成「取消排程」。"""
        _seed(status="scheduled", scheduled_at="2026-12-20T07:30:00+08:00", date="2026-12-20")
        res = _patch(None, json={})
        assert res.status_code == 422
        assert _stored()["status"] == "scheduled"

    def test_unknown_post_is_404(self):
        _seed()
        assert _patch("2026-12-20T07:30:00+08:00", post_id="no-such-post").status_code == 404


class TestCancelSchedule:
    def test_scheduled_post_returns_to_draft_without_a_time(self):
        _seed(status="scheduled", scheduled_at="2026-12-20T07:30:00+08:00", date="2026-12-20")
        res = _patch(None)
        assert res.status_code == 200
        post = _stored()
        assert post["status"] == "draft"
        assert "scheduled_at" not in post
        assert res.json()["status"] == "draft"
        assert res.json()["scheduled_at"] is None

    def test_post_stays_on_its_calendar_day(self):
        _seed(status="scheduled", scheduled_at="2026-12-20T07:30:00+08:00", date="2026-12-20")
        _patch(None)
        assert _stored()["date"] == "2026-12-20"

    def test_cancelling_an_unscheduled_post_is_harmless(self):
        _seed()
        assert _patch(None).status_code == 200
        assert _stored()["status"] == "draft"

    def test_does_not_demote_a_shared_post(self):
        _seed(status="shared", scheduled_at="2026-12-20T07:30:00+08:00")
        _patch(None)
        post = _stored()
        assert post["status"] == "shared"
        assert "scheduled_at" not in post

    def test_unknown_post_is_404(self):
        _seed()
        assert _patch(None, post_id="no-such-post").status_code == 404


class TestScheduledLocalDate:
    def test_keeps_the_offset_the_client_sent(self):
        assert ss.scheduled_local_date("2026-12-20T00:15:00+08:00") == "2026-12-20"
        assert ss.scheduled_local_date("2026-12-19T23:45:00-05:00") == "2026-12-19"

    @pytest.mark.parametrize("value", ["", None, 123, "tomorrow"])
    def test_rejects_garbage(self, value):
        with pytest.raises(ValueError):
            ss.scheduled_local_date(value)
