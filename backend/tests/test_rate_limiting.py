"""
Rate limiting tests for #94.

1. test_analyze_appearance_rate_limited — 6th request returns 429
2. test_generate_schedule_rate_limited  — 3rd request returns 429
3. test_rate_limit_response_has_retry_after — 429 includes Retry-After header
"""
import pytest
from unittest.mock import patch, AsyncMock, MagicMock
from starlette.testclient import TestClient

from app.main import _rate_store


@pytest.fixture(autouse=True)
def clear_rate_store():
    """Reset rate store before each test to avoid bleed between tests."""
    _rate_store.clear()
    yield
    _rate_store.clear()


@pytest.fixture(scope="module")
def client():
    from app.main import app
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def _fake_analyze():
    """Mock genesis_service.analyze_appearance to avoid real API calls."""
    async def _inner(images):
        return {"appearance_prompt": "test", "character_description": "test"}
    return _inner


class TestAnalyzeAppearanceRateLimit:
    def test_fifth_request_allowed(self, client):
        with patch("app.services.genesis_service.analyze_appearance", side_effect=_fake_analyze()):
            for i in range(5):
                resp = client.post(
                    "/api/genesis/analyze-appearance",
                    files=[("images", ("test.jpg", b"fake", "image/jpeg"))],
                )
                assert resp.status_code != 429, f"Request {i+1} was unexpectedly rate limited"

    def test_sixth_request_returns_429(self, client):
        with patch("app.services.genesis_service.analyze_appearance", side_effect=_fake_analyze()):
            for _ in range(5):
                client.post(
                    "/api/genesis/analyze-appearance",
                    files=[("images", ("test.jpg", b"fake", "image/jpeg"))],
                )
            resp = client.post(
                "/api/genesis/analyze-appearance",
                files=[("images", ("test.jpg", b"fake", "image/jpeg"))],
            )
        assert resp.status_code == 429
        assert resp.json()["error"] == "rate_limit_exceeded"

    def test_rate_limit_response_has_retry_after(self, client):
        with patch("app.services.genesis_service.analyze_appearance", side_effect=_fake_analyze()):
            for _ in range(5):
                client.post(
                    "/api/genesis/analyze-appearance",
                    files=[("images", ("test.jpg", b"fake", "image/jpeg"))],
                )
            resp = client.post(
                "/api/genesis/analyze-appearance",
                files=[("images", ("test.jpg", b"fake", "image/jpeg"))],
            )
        assert "retry-after" in resp.headers or "Retry-After" in resp.headers


# --------------------------------------------------------------------------- #
# 登入系統強化的 AC（my-first-business#146）：
#   AC1 /register 同一 IP 每小時超過 5 次 → 429
#   AC2 /login    同一 IP 15 分鐘內超過 10 次 → 429
# 2026-12-15 盤點時發現 /register 被設成 10（#617），這裡把兩個數字釘住。
#
# 送空 body：限流 middleware 在路由之前就計數，所以 422 也算一次，
# 而且不會真的建帳號或寄信。
# --------------------------------------------------------------------------- #

class TestAuthRateLimits:
    def test_limits_match_the_acceptance_criteria(self):
        from app.main import _RATE_LIMITS
        assert _RATE_LIMITS["/api/auth/register"] == {"max": 5, "window": 3600, "key_by": "ip"}
        assert _RATE_LIMITS["/api/auth/login"] == {"max": 10, "window": 900, "key_by": "ip"}

    def test_register_allows_five_per_hour(self, client):
        for i in range(5):
            resp = client.post("/api/auth/register", json={})
            assert resp.status_code != 429, f"第 {i + 1} 次註冊不該被限流"

    def test_register_sixth_in_an_hour_is_429(self, client):
        for _ in range(5):
            client.post("/api/auth/register", json={})
        resp = client.post("/api/auth/register", json={})
        assert resp.status_code == 429
        assert resp.json()["error"] == "rate_limit_exceeded"
        assert resp.headers["Retry-After"] == "3600"

    def test_register_limit_is_per_ip(self, client):
        for _ in range(5):
            client.post("/api/auth/register", json={}, headers={"X-Forwarded-For": "203.0.113.7"})
        blocked = client.post("/api/auth/register", json={}, headers={"X-Forwarded-For": "203.0.113.7"})
        other = client.post("/api/auth/register", json={}, headers={"X-Forwarded-For": "203.0.113.8"})
        assert blocked.status_code == 429
        assert other.status_code != 429

    def test_login_allows_ten_then_429(self, client):
        for i in range(10):
            resp = client.post("/api/auth/login", json={})
            assert resp.status_code != 429, f"第 {i + 1} 次登入不該被限流"
        resp = client.post("/api/auth/login", json={})
        assert resp.status_code == 429
        assert resp.headers["Retry-After"] == "900"
