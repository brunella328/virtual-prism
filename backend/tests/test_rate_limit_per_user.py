"""
登入後依使用者計數的限流（my-first-business#624）

之前這兩個端點在 middleware 裡計數，比登入檢查早，key 是「路徑最後一段」：
  - 分析外觀：最後一段固定是 "analyze-appearance" → 全站共用每分鐘 5 次
  - 產生排程：最後一段是路徑裡的 persona_id → 未登入的人可以把別人的額度用光

現在用 app/api/deps.py 的 cost_limit（#634 起上限集中在 app/api/cost_limits.py），在登入（與擁有者）檢查之後才計數。
"""
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_current_user
from app.main import app
from app.services.rate_limiter import _rate_store

ALICE = {"uuid": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "email": "alice@example.com", "posts_generated": 0}
BOB = {"uuid": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "email": "bob@example.com", "posts_generated": 0}

client = TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("API_SECRET_KEY", "")
    _rate_store.clear()
    yield
    _rate_store.clear()
    app.dependency_overrides.pop(get_current_user, None)


def login_as(user):
    if user is None:
        app.dependency_overrides.pop(get_current_user, None)
    else:
        app.dependency_overrides[get_current_user] = lambda: user


# ── 分析外觀：每人每分鐘 5 次 ──────────────────────────────────────────────

@pytest.fixture
def fake_analysis():
    with patch(
        "app.services.genesis_service.analyze_appearance",
        new=AsyncMock(return_value={"appearance": {"image_prompt": "p"}}),
    ) as mock:
        yield mock


def analyze():
    return client.post(
        "/api/genesis/analyze-appearance",
        files=[("images", ("face.jpg", b"fake", "image/jpeg"))],
    )


class TestAnalyzeAppearance:
    def test_five_per_minute_then_429(self, fake_analysis):
        login_as(ALICE)
        for i in range(5):
            assert analyze().status_code == 200, f"第 {i + 1} 次不該被擋"
        resp = analyze()
        assert resp.status_code == 429
        assert resp.headers["Retry-After"] == "60"
        assert resp.json()["detail"].startswith("分析參考圖次數已達上限（每分鐘最多 5 次）")
        assert fake_analysis.await_count == 5, "被擋下的那次不該呼叫 Claude"

    def test_one_user_running_out_does_not_block_another(self, fake_analysis):
        """之前全站共用：同一分鐘內第 6 位使用者就被擋。"""
        login_as(ALICE)
        for _ in range(5):
            analyze()
        assert analyze().status_code == 429

        login_as(BOB)
        assert analyze().status_code == 200

    def test_many_users_each_get_their_own_five(self, fake_analysis):
        for n in range(8):
            login_as({"uuid": f"user-{n}", "email": f"u{n}@example.com"})
            assert analyze().status_code == 200, f"第 {n + 1} 位使用者被別人的額度擋住"

    def test_anonymous_requests_are_401_and_use_up_nobody(self, fake_analysis):
        login_as(None)
        for _ in range(10):
            assert analyze().status_code == 401
        login_as(ALICE)
        for _ in range(5):
            assert analyze().status_code == 200


# ── 產生排程：每人每分鐘 2 次 ──────────────────────────────────────────────

@pytest.fixture
def fake_schedule():
    with patch(
        "app.services.life_stream_service.generate_weekly_schedule",
        new=AsyncMock(return_value={"schedule": []}),
    ) as gen, patch("app.services.users_storage.reserve_posts"), patch("app.services.users_storage.refund_posts"):
        yield gen


def generate(persona_id):
    return client.post(f"/api/life-stream/generate-schedule/{persona_id}", json={})


class TestGenerateSchedule:
    def test_two_per_minute_then_429(self, fake_schedule):
        login_as(ALICE)
        assert generate(ALICE["uuid"]).status_code == 200
        assert generate(ALICE["uuid"]).status_code == 200
        resp = generate(ALICE["uuid"])
        assert resp.status_code == 429
        assert resp.headers["Retry-After"] == "60"
        assert fake_schedule.await_count == 2

    def test_users_are_counted_separately(self, fake_schedule):
        login_as(ALICE)
        generate(ALICE["uuid"])
        generate(ALICE["uuid"])
        assert generate(ALICE["uuid"]).status_code == 429
        login_as(BOB)
        assert generate(BOB["uuid"]).status_code == 200

    def test_anonymous_requests_cannot_burn_someone_elses_quota(self, fake_schedule):
        """之前在登入檢查之前計數，任何人都能把 Alice 每分鐘 2 次的額度用光。"""
        login_as(None)
        for _ in range(5):
            assert generate(ALICE["uuid"]).status_code == 401
        login_as(ALICE)
        assert generate(ALICE["uuid"]).status_code == 200
        assert generate(ALICE["uuid"]).status_code == 200

    def test_another_logged_in_user_cannot_burn_it_either(self, fake_schedule):
        login_as(BOB)
        for _ in range(5):
            assert generate(ALICE["uuid"]).status_code == 403
        login_as(ALICE)
        assert generate(ALICE["uuid"]).status_code == 200
        assert generate(ALICE["uuid"]).status_code == 200


# ── 共用 ──────────────────────────────────────────────────────────────────

class TestLimitsAreIndependent:
    def test_analyze_and_generate_do_not_share_a_bucket(self, fake_analysis, fake_schedule):
        login_as(ALICE)
        for _ in range(5):
            analyze()
        assert analyze().status_code == 429
        assert generate(ALICE["uuid"]).status_code == 200
