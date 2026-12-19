"""
會花錢的端點依使用者限流（my-first-business#634）

- 每個呼叫 Claude、Replicate、Cloudinary 的端點都要掛 cost_limit
- 每分鐘與每天兩個時間窗；被短窗擋下的請求不占長窗的次數
- 429 說明動作、上限與要等多久；Retry-After 是實際秒數
"""
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

import app.api.cost_limits as cl
from app.api import account, chat_sessions, genesis, life_stream
from app.api.auth import get_current_user
from app.api.deps import cost_limit
from app.main import app
from app.services import rate_limiter
from app.services.rate_limiter import _rate_store

ALICE = {"uuid": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "email": "alice@example.com"}
BOB = {"uuid": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "email": "bob@example.com"}

# 會花錢的端點 → 應掛的限流名稱
PAID_ROUTES = {
    ("POST", "/analyze-appearance", "genesis"): "analyze-appearance",
    ("POST", "/create-persona", "genesis"): "create-persona",
    ("POST", "/confirm-persona", "genesis"): "confirm-persona",
    ("POST", "/generate-schedule/{persona_id}", "life_stream"): "generate-schedule",
    ("POST", "/regenerate/{content_id}", "life_stream"): "regenerate",
    ("POST", "/chat-sessions", "chat_sessions"): "create-chat",
    ("POST", "/chat-sessions/{session_id}/synthesize", "chat_sessions"): "synthesize",
    ("POST", "/chat-sessions/{session_id}/image", "chat_sessions"): "chat-image",
    ("POST", "/delete-account", "account"): "delete-account",
    ("POST", "/change-password", "account"): "change-password",
}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setenv("API_SECRET_KEY", "")
    _rate_store.clear()
    yield
    _rate_store.clear()
    app.dependency_overrides.pop(get_current_user, None)


def _limits_on(route):
    found, stack = set(), [route.dependant]
    while stack:
        d = stack.pop()
        name = getattr(d.call, "cost_limit_name", None)
        if name:
            found.add(name)
        stack.extend(d.dependencies)
    return found


@pytest.mark.parametrize("key", PAID_ROUTES, ids=lambda k: f"{k[0]} {k[1]}")
def test_every_paid_route_has_its_cost_limit(key):
    method, path, module = key
    router = {"genesis": genesis, "life_stream": life_stream, "chat_sessions": chat_sessions, "account": account}[module].router
    route = next(r for r in router.routes if r.path == path and method in r.methods)
    assert _limits_on(route) == {PAID_ROUTES[key]}


def test_every_limit_in_the_table_is_used():
    assert set(cl.COST_LIMITS) == set(PAID_ROUTES.values())


def test_every_new_paid_action_has_a_daily_ceiling():
    for name in ("regenerate", "create-persona", "confirm-persona", "create-chat", "synthesize", "chat-image", "delete-account", "change-password"):
        windows = dict((w, n) for n, w in cl.COST_LIMITS[name][1])
        assert cl.MINUTE in windows and cl.DAY in windows, name


def test_unknown_limit_name_fails_at_import_time():
    with pytest.raises(KeyError):
        cost_limit("no-such-action")


# ── 行為：用一個小 app 掛真的 cost_limit ────────────────────────────────────

def _mini_app(name):
    mini = FastAPI()

    @mini.post("/x")
    def x(user: dict = Depends(cost_limit(name))):
        return {"ok": True}

    return mini


def _client_as(mini, user):
    mini.dependency_overrides[get_current_user] = lambda: user
    return TestClient(mini)


def _age_entries(seconds, window):
    """把某個時間窗的紀錄往前推，模擬時間經過。"""
    for key, entries in _rate_store.items():
        if f":{window}:" in key:
            _rate_store[key] = [t - seconds for t in entries]


@pytest.fixture
def two_windows(monkeypatch):
    monkeypatch.setitem(cl.COST_LIMITS, "test-action", ("測試動作", [(2, cl.MINUTE), (3, cl.DAY)]))
    return _mini_app("test-action")


def test_minute_limit_then_429_with_message_and_retry_after(two_windows):
    c = _client_as(two_windows, ALICE)
    assert [c.post("/x").status_code for _ in range(2)] == [200, 200]
    r = c.post("/x")
    assert r.status_code == 429
    wait = cl.wait_label(int(r.headers["Retry-After"]))
    assert r.json()["detail"] == f"測試動作次數已達上限（每分鐘最多 2 次），請 {wait}後再試"
    assert 55 <= int(r.headers["Retry-After"]) <= 60


def test_daily_limit_and_minute_rejections_do_not_count_toward_it(two_windows):
    c = _client_as(two_windows, ALICE)
    assert [c.post("/x").status_code for _ in range(3)] == [200, 200, 429]   # 第 3 次被每分鐘擋
    _age_entries(61, cl.MINUTE)
    assert c.post("/x").status_code == 200, "被每分鐘擋下的那次不該占每天的次數"
    _age_entries(61, cl.MINUTE)
    r = c.post("/x")
    assert r.status_code == 429
    assert "每天最多 3 次" in r.json()["detail"]
    assert "24 小時" in r.json()["detail"]
    assert int(r.headers["Retry-After"]) > 23 * 3600


def test_retry_after_counts_down_from_the_oldest_request(two_windows):
    c = _client_as(two_windows, ALICE)
    c.post("/x")
    c.post("/x")
    _age_entries(40, cl.MINUTE)
    r = c.post("/x")
    assert 15 <= int(r.headers["Retry-After"]) <= 20
    assert "請 " in r.json()["detail"] and "秒後再試" in r.json()["detail"]


def test_users_are_counted_separately(two_windows):
    a, b = _client_as(two_windows, ALICE), None
    for _ in range(3):
        a.post("/x")
    b = _client_as(two_windows, BOB)
    assert b.post("/x").status_code == 200


def test_unauthenticated_requests_use_no_quota(two_windows):
    c = TestClient(two_windows)
    assert c.post("/x").status_code == 401
    assert not _rate_store


@pytest.mark.parametrize("seconds,label", [(1, "1 秒"), (59, "59 秒"), (60, "1 分鐘"), (61, "2 分鐘"), (3599, "60 分鐘"), (3600, "1 小時"), (86400, "24 小時")])
def test_wait_label(seconds, label):
    assert cl.wait_label(seconds) == label


# ── 真的端點：一鍵重繪（最貴的一個）────────────────────────────────────────

def test_regenerate_stops_calling_paid_services_after_the_limit():
    app.dependency_overrides[get_current_user] = lambda: ALICE
    client = TestClient(app, raise_server_exceptions=False)
    fake = AsyncMock(return_value={"image_url": "https://cdn/x.jpg", "image_prompt": "p"})
    with patch("app.api.life_stream.life_stream_service.regenerate_content", new=fake):
        codes = [client.post("/api/life-stream/regenerate/c1", data={"scene_prompt": "cafe"}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    assert fake.await_count == 3, "被擋下的那次不該生圖"


def test_create_chat_session_is_limited_before_calling_claude():
    app.dependency_overrides[get_current_user] = lambda: ALICE
    client = TestClient(app, raise_server_exceptions=False)
    for _ in range(5):
        is_limited = rate_limiter.is_rate_limited(f"rl:user:create-chat:{cl.MINUTE}:{ALICE['uuid']}", 5, cl.MINUTE)
        assert not is_limited
    fake_claude = AsyncMock()
    with patch("app.api.chat_sessions.client_anthropic.messages.create", new=fake_claude):
        r = client.post("/api/chat-sessions", json={"persona_id": ALICE["uuid"], "topic": "t"})
    assert r.status_code == 429
    assert r.json()["detail"].startswith("建立聊天次數已達上限")
    fake_claude.assert_not_awaited()
