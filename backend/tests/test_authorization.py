"""
Tests — 授權（誰可以呼叫哪個端點）

背景（brunella328/my-first-business#615）：全域的 X-Api-Key 會打包進前端 bundle，
等於公開，但多數端點只靠它。任何人都能讀寫別人的排程與 persona、匿名花生圖的錢，
admin 端點還會對任意 email 簽發登入 cookie。

這份測試的核心是 ROUTE_POLICY：每一條 /api 路由都必須在表裡宣告自己的授權等級。
新增路由沒宣告，或宣告了卻沒真的加上檢查，測試就會失敗——預設就是鎖的。
"""
import re
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_current_user
from app.main import app

client = TestClient(app)

ME = {"uuid": "11111111-1111-4111-8111-111111111111", "email": "me@example.com"}
SOMEONE_ELSE = "22222222-2222-4222-8222-222222222222"

PUBLIC_KEY = "public-key-that-ships-in-the-frontend-bundle"
ADMIN_KEY = "admin-key-that-never-leaves-the-server"

# ── 每條路由的授權等級 ────────────────────────────────────────────────────────
PUBLIC = "public"    # 不需登入（註冊、登入、信箱驗證；dev/* 另由 production 開關擋）
LOGIN = "login"      # 需要登入；資源歸屬在 handler 內另行檢查
OWNER = "owner"      # 需要登入，且 path 上的 {persona_id} 必須是自己的
ADMIN = "admin"      # 需要 X-Admin-Key
DEV = "dev"          # 開發工具：需要登入，production 回 404

ROUTE_POLICY = {
    ("POST", "/api/auth/register"): PUBLIC,
    ("POST", "/api/auth/login"): PUBLIC,
    ("POST", "/api/auth/logout"): PUBLIC,
    ("POST", "/api/auth/forgot-password"): PUBLIC,
    ("POST", "/api/auth/reset-password"): PUBLIC,
    ("POST", "/api/auth/delete-account"): LOGIN,
    ("POST", "/api/auth/change-password"): LOGIN,
    ("GET", "/api/auth/verify-email"): PUBLIC,
    ("POST", "/api/auth/resend-verification"): PUBLIC,
    ("POST", "/api/auth/dev/reset-verification"): PUBLIC,
    ("POST", "/api/auth/dev/force-verify"): PUBLIC,
    ("POST", "/api/auth/dev/reset-quota"): PUBLIC,
    ("GET", "/api/auth/me"): LOGIN,

    ("POST", "/api/genesis/analyze-appearance"): LOGIN,
    ("POST", "/api/genesis/create-persona"): LOGIN,
    ("POST", "/api/genesis/confirm-persona"): LOGIN,
    ("GET", "/api/genesis/persona/{persona_id}"): OWNER,
    ("PATCH", "/api/genesis/persona/{persona_id}"): OWNER,
    ("PATCH", "/api/genesis/persona/{persona_id}/chat-style"): OWNER,

    ("POST", "/api/life-stream/generate-schedule/{persona_id}"): OWNER,
    ("POST", "/api/life-stream/generate-post/{persona_id}"): OWNER,
    ("GET", "/api/life-stream/schedule/{persona_id}"): OWNER,
    ("PATCH", "/api/life-stream/schedule/{persona_id}/{post_id}/status"): OWNER,
    ("PATCH", "/api/life-stream/schedule/{persona_id}/{post_id}/content"): OWNER,
    ("PATCH", "/api/life-stream/schedule/{persona_id}/{post_id}/scheduled-at"): OWNER,
    ("PATCH", "/api/life-stream/schedule/{persona_id}/{post_id}/image"): OWNER,
    ("POST", "/api/life-stream/regenerate/{content_id}"): LOGIN,

    ("POST", "/api/chat-sessions"): LOGIN,
    ("GET", "/api/chat-sessions/{session_id}"): LOGIN,
    ("POST", "/api/chat-sessions/{session_id}/answer"): LOGIN,
    ("POST", "/api/chat-sessions/{session_id}/synthesize"): LOGIN,
    ("GET", "/api/chat-sessions/{session_id}/draft"): LOGIN,
    ("PATCH", "/api/chat-sessions/{session_id}/draft"): LOGIN,
    ("POST", "/api/chat-sessions/{session_id}/image"): LOGIN,
    ("DELETE", "/api/chat-sessions/{session_id}/image"): LOGIN,
    ("POST", "/api/chat-sessions/{session_id}/publish"): LOGIN,

    ("POST", "/api/image/generate"): DEV,
    ("POST", "/api/image/retest"): DEV,
    ("POST", "/api/poc/model-comparison"): DEV,

    ("POST", "/api/admin/backup"): ADMIN,
    ("POST", "/api/admin/force-verify"): ADMIN,
    ("POST", "/api/admin/quota/adjust"): ADMIN,
}


def _routes_with(*levels):
    return sorted(route for route, level in ROUTE_POLICY.items() if level in levels)


def _route_id(route):
    return f"{route[0]} {route[1]}"


def _url(path: str, persona_id: str = ME["uuid"]) -> str:
    path = path.replace("{persona_id}", persona_id)
    return re.sub(r"\{[a-z_]+\}", "x", path)


def _registered_api_routes():
    from tests._routes import registered_routes
    return {
        (method, path) for method, path in registered_routes(app)
        if path.startswith("/api") and method not in ("HEAD", "OPTIONS")
    }


# ── fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def keys(monkeypatch):
    """跟線上一樣：兩把 key 都有設，而且每個請求都帶著公開的那把。"""
    monkeypatch.setenv("API_SECRET_KEY", PUBLIC_KEY)
    monkeypatch.setenv("ADMIN_API_KEY", ADMIN_KEY)
    monkeypatch.setenv("ENV", "development")
    client.headers["X-Api-Key"] = PUBLIC_KEY
    client.cookies.clear()
    yield
    client.headers.pop("X-Api-Key", None)


@pytest.fixture(autouse=True)
def tmp_storage(tmp_path, monkeypatch):
    """所有儲存都導到暫存目錄：授權擋不住時，也不會動到真的 backend/data/。"""
    import app.services.chat_session_storage as css
    import app.services.persona_storage as ps
    import app.services.schedule_storage as ss

    schedules = tmp_path / "schedules"
    schedules.mkdir()
    monkeypatch.setattr(ss, "STORAGE_DIR", schedules)
    monkeypatch.setattr(ps, "STORAGE_DIR", tmp_path / "personas")
    monkeypatch.setattr(css, "DATA_DIR", tmp_path / "chat_sessions")


@pytest.fixture
def logged_in():
    app.dependency_overrides[get_current_user] = lambda: ME
    yield ME
    app.dependency_overrides.pop(get_current_user, None)


# ── 1. 每條路由都有宣告，而且沒有多餘的宣告 ───────────────────────────────────

class TestEveryRouteDeclaresItsPolicy:
    def test_no_route_is_missing_from_the_policy_table(self):
        undeclared = _registered_api_routes() - set(ROUTE_POLICY)
        assert not undeclared, (
            f"新路由沒有宣告授權等級：{sorted(undeclared)}。"
            "加進 ROUTE_POLICY，並在端點上加對應的 dependency（app/api/deps.py）。"
        )

    def test_policy_table_has_no_stale_entries(self):
        stale = set(ROUTE_POLICY) - _registered_api_routes()
        assert not stale, f"ROUTE_POLICY 列了不存在的路由：{sorted(stale)}"


# ── 2. 沒登入：只帶公開的 X-Api-Key 一律 401 ──────────────────────────────────

class TestPublicApiKeyAloneIsNotEnough:
    @pytest.mark.parametrize("route", _routes_with(LOGIN, OWNER, DEV), ids=_route_id)
    def test_request_without_login_cookie_is_401(self, route):
        method, path = route
        res = client.request(method, _url(path))
        assert res.status_code == 401, f"{method} {path} 沒登入卻回 {res.status_code}"

    @pytest.mark.parametrize("route", _routes_with(LOGIN, OWNER, DEV), ids=_route_id)
    def test_forged_cookie_is_401(self, route):
        method, path = route
        client.cookies.set("token", "not-a-real-jwt")
        res = client.request(method, _url(path))
        assert res.status_code == 401


# ── 3. 登入了，但 path 上是別人的 persona_id：403 ─────────────────────────────

class TestCannotTouchSomeoneElsesPersona:
    @pytest.mark.parametrize("route", _routes_with(OWNER), ids=_route_id)
    def test_other_users_persona_id_in_path_is_403(self, logged_in, route):
        method, path = route
        res = client.request(method, _url(path, persona_id=SOMEONE_ELSE))
        assert res.status_code == 403, f"{method} {path} 拿別人的 id 卻回 {res.status_code}"

    def test_own_schedule_is_readable(self, logged_in):
        res = client.get(f"/api/life-stream/schedule/{ME['uuid']}")
        assert res.status_code == 200
        assert res.json() == {"persona_id": ME["uuid"], "posts": []}

    def test_own_persona_passes_authorization(self, logged_in):
        """還沒建立 persona 時是 404（找不到），不是 403（不准）。"""
        res = client.get(f"/api/genesis/persona/{ME['uuid']}")
        assert res.status_code == 404

    def test_own_post_passes_authorization(self, logged_in):
        res = client.patch(
            f"/api/life-stream/schedule/{ME['uuid']}/no-such-post/status",
            json={"status": "draft"},
        )
        assert res.status_code == 404

    def test_reading_someone_elses_schedule_leaks_nothing(self, logged_in):
        from app.services.schedule_storage import save_schedule
        save_schedule(SOMEONE_ELSE, [{"post_id": "p1", "caption": "別人的貼文", "status": "draft"}])

        res = client.get(f"/api/life-stream/schedule/{SOMEONE_ELSE}")

        assert res.status_code == 403
        assert "別人的貼文" not in res.text

    def test_writing_someone_elses_post_changes_nothing(self, logged_in):
        from app.services.schedule_storage import load_schedule, save_schedule
        save_schedule(SOMEONE_ELSE, [{"post_id": "p1", "caption": "原文", "status": "draft"}])

        res = client.patch(
            f"/api/life-stream/schedule/{SOMEONE_ELSE}/p1/content",
            json={"caption": "被竄改", "scene_prompt": "x"},
        )

        assert res.status_code == 403
        assert load_schedule(SOMEONE_ELSE)[0]["caption"] == "原文"


# ── 4. persona_id 來自 form／body 的端點 ──────────────────────────────────────

class TestPersonaIdFromFormOrBody:
    @contextmanager
    def _patch_genesis(self):
        """把會花錢的 service 換成 mock，並把 mock 交回給測試檢查。"""
        mocks = {
            "create_persona": AsyncMock(return_value={"persona_id": ME["uuid"], "persona": {"name": "x"}}),
            "confirm_persona": AsyncMock(return_value={"status": "locked"}),
        }
        with patch.multiple("app.api.genesis.genesis_service", **mocks):
            yield mocks

    def test_create_persona_rejects_someone_elses_id(self, logged_in):
        with self._patch_genesis() as mocks:
            res = client.post(
                "/api/genesis/create-persona",
                data={"description": "愛旅行的攝影師", "persona_id": SOMEONE_ELSE},
            )
        assert res.status_code == 403
        mocks["create_persona"].assert_not_awaited()   # 沒花到 Claude 的錢

    @pytest.mark.parametrize("form", [
        {"description": "愛旅行的攝影師"},
        {"description": "愛旅行的攝影師", "persona_id": ME["uuid"]},
    ], ids=["id omitted", "own id"])
    def test_create_persona_always_uses_the_callers_uuid(self, logged_in, form):
        """沒傳 id 時不再隨機產生一個沒人讀得到的 persona。"""
        with self._patch_genesis() as mocks:
            res = client.post("/api/genesis/create-persona", data=form)
        assert res.status_code == 200
        assert mocks["create_persona"].await_args.kwargs["persona_id"] == ME["uuid"]

    PERSONA = {
        "name": "林小晴", "occupation": "攝影師", "personality_tags": ["冒險"],
        "speech_pattern": "句尾加欸", "values": ["探索"], "weekly_lifestyle": "週間外拍。",
    }

    def test_confirm_persona_rejects_someone_elses_id(self, logged_in):
        with self._patch_genesis() as mocks:
            res = client.post("/api/genesis/confirm-persona", json={**self.PERSONA, "id": SOMEONE_ELSE})
        assert res.status_code == 403
        mocks["confirm_persona"].assert_not_awaited()

    def test_confirm_persona_saves_under_the_callers_uuid(self, logged_in):
        with self._patch_genesis() as mocks:
            res = client.post("/api/genesis/confirm-persona", json=self.PERSONA)
        assert res.status_code == 200
        assert mocks["confirm_persona"].await_args.args[0].id == ME["uuid"]

    def _patch_regenerate(self):
        return patch(
            "app.api.life_stream.life_stream_service.regenerate_content",
            new=AsyncMock(return_value={"image_url": "https://example.com/new.jpg"}),
        )

    def test_regenerate_rejects_someone_elses_persona(self, logged_in):
        """persona_id 決定用誰的臉照——不能拿別人的臉來生圖。"""
        with self._patch_regenerate() as regenerate:
            res = client.post(
                "/api/life-stream/regenerate/post-1",
                data={"scene_prompt": "海邊", "persona_id": SOMEONE_ELSE},
            )
        assert res.status_code == 403
        regenerate.assert_not_awaited()   # 沒花到 Replicate 的錢

    def test_regenerate_with_own_persona_goes_through(self, logged_in):
        with self._patch_regenerate() as regenerate:
            res = client.post(
                "/api/life-stream/regenerate/post-1",
                data={"scene_prompt": "海邊", "persona_id": ME["uuid"]},
            )
        assert res.status_code == 200
        assert regenerate.await_args.kwargs["persona_id"] == ME["uuid"]

    def test_chat_session_rejects_someone_elses_persona(self, logged_in):
        """publish 會把貼文寫進 session.persona_id 的排程，所以建立時就要擋。"""
        with patch("app.api.chat_sessions.client_anthropic.messages.create", new=AsyncMock()) as claude:
            res = client.post("/api/chat-sessions", json={"persona_id": SOMEONE_ELSE, "topic": "創業那年"})
        assert res.status_code == 403
        claude.assert_not_awaited()

    def test_chat_session_without_an_owner_belongs_to_nobody(self, logged_in):
        from app.models.chat_session import ChatSession
        from app.services.chat_session_storage import save_session
        session = ChatSession(persona_id=ME["uuid"], user_id=None, topic="t", questions=["q"])
        save_session(session)

        res = client.get(f"/api/chat-sessions/{session.id}")

        assert res.status_code == 403


# ── 5. Admin 端點：獨立金鑰 ───────────────────────────────────────────────────

ADMIN_ROUTES = _routes_with(ADMIN)


class TestAdminKey:
    @pytest.mark.parametrize("route", ADMIN_ROUTES, ids=_route_id)
    def test_public_api_key_alone_is_401(self, route):
        res = client.request(route[0], route[1], json={"email": "victim@example.com"})
        assert res.status_code == 401

    @pytest.mark.parametrize("route", ADMIN_ROUTES, ids=_route_id)
    def test_public_api_key_is_not_accepted_as_admin_key(self, route):
        res = client.request(
            route[0], route[1],
            json={"email": "victim@example.com"},
            headers={"X-Admin-Key": PUBLIC_KEY},
        )
        assert res.status_code == 401

    @pytest.mark.parametrize("route", ADMIN_ROUTES, ids=_route_id)
    def test_being_logged_in_is_not_enough(self, logged_in, route):
        res = client.request(route[0], route[1], json={"email": "victim@example.com"})
        assert res.status_code == 401

    @pytest.mark.parametrize("route", ADMIN_ROUTES, ids=_route_id)
    def test_unconfigured_admin_key_disables_the_endpoint(self, monkeypatch, route):
        """fail closed：沒設定不是「不用檢查」，是「整組停用」。"""
        monkeypatch.delenv("ADMIN_API_KEY")
        res = client.request(
            route[0], route[1], json={"email": "victim@example.com"}, headers={"X-Admin-Key": ""}
        )
        assert res.status_code == 503

    @pytest.mark.parametrize("route", ADMIN_ROUTES, ids=_route_id)
    def test_admin_key_equal_to_public_key_disables_the_endpoint(self, monkeypatch, route):
        """兩把設成一樣等於把 admin key 放進前端 bundle。"""
        monkeypatch.setenv("ADMIN_API_KEY", PUBLIC_KEY)
        res = client.request(
            route[0], route[1],
            json={"email": "victim@example.com"},
            headers={"X-Admin-Key": PUBLIC_KEY},
        )
        assert res.status_code == 503

    def test_force_verify_does_not_issue_a_cookie_without_the_admin_key(self):
        user = {"uuid": SOMEONE_ELSE, "email": "victim@example.com", "email_verified": False}
        with patch("app.services.users_storage.get_user_by_email", return_value=user), \
             patch("app.services.users_storage.save_user") as save_user:
            res = client.post("/api/admin/force-verify", json={"email": "victim@example.com"})

        assert res.status_code == 401
        assert "set-cookie" not in res.headers
        save_user.assert_not_called()

    def test_correct_admin_key_is_accepted(self):
        with patch("app.services.users_storage.get_user_by_email", return_value=None):
            res = client.post(
                "/api/admin/quota/adjust",
                json={"email": "nobody@example.com", "reset": True},
                headers={"X-Admin-Key": ADMIN_KEY},
            )
        assert res.status_code == 404   # 過了授權，進到業務邏輯：查無此人

    def test_browsers_cannot_send_the_admin_header_cross_origin(self):
        """X-Admin-Key 不在 CORS allow_headers：就算金鑰外流，也沒辦法從網頁上的 JS 送出。"""
        res = client.options(
            "/api/admin/force-verify",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "x-admin-key",
            },
        )
        assert res.status_code == 400
        assert "x-admin-key" not in res.headers.get("access-control-allow-headers", "").lower()


# ── 6. 開發工具：production 不開放 ────────────────────────────────────────────

class TestDevTools:
    @pytest.mark.parametrize("route", _routes_with(DEV), ids=_route_id)
    def test_disabled_in_production_even_when_logged_in(self, logged_in, monkeypatch, route):
        monkeypatch.setenv("ENV", "production")
        res = client.request(route[0], route[1], json={"prompt": "a cat"})
        assert res.status_code == 404

    def test_available_to_logged_in_users_outside_production(self, logged_in):
        with patch(
            "app.api.image.comfyui_service.generate_image",
            new=AsyncMock(return_value="https://example.com/cat.jpg"),
        ):
            res = client.post("/api/image/generate", json={"prompt": "a cat"})
        assert res.status_code == 200
        assert res.json() == {"image_url": "https://example.com/cat.jpg"}
