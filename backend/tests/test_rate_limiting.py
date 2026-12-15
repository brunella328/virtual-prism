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

    def test_login_allows_ten_then_429(self, client):
        for i in range(10):
            resp = client.post("/api/auth/login", json={})
            assert resp.status_code != 429, f"第 {i + 1} 次登入不該被限流"
        resp = client.post("/api/auth/login", json={})
        assert resp.status_code == 429
        assert resp.headers["Retry-After"] == "900"


# --------------------------------------------------------------------------- #
# 限流用哪個位址當「同一個人」（my-first-business#618）
#
# 之前取 X-Forwarded-For 的第一個值，那是客戶端自己填的：每次換一個值
# 就拿到新的額度，上面的 5 次／10 次形同沒有限制。
# 現在只信任 CLIENT_IP_HEADER 明確指定的 header，其餘一律看連線來源位址。
# --------------------------------------------------------------------------- #

SPOOFABLE_HEADERS = ["X-Forwarded-For", "X-Real-IP", "Forwarded", "X-Client-IP", "CF-Connecting-IP", "True-Client-IP"]


def _spoof(header: str, i: int) -> dict:
    ip = f"203.0.113.{i + 1}"
    return {header: f"for={ip}" if header == "Forwarded" else ip}


@pytest.fixture
def no_trusted_proxy(monkeypatch):
    """本機／沒有代理的環境：不信任任何 header。"""
    import app.main as main
    monkeypatch.delenv("CLIENT_IP_HEADER", raising=False)
    monkeypatch.delenv("RAILWAY_PROJECT_ID", raising=False)
    monkeypatch.setattr(main, "_warned_missing_client_ip_header", False)


@pytest.fixture
def behind_proxy(monkeypatch):
    """代理會設定 X-Real-IP 的環境。"""
    import app.main as main
    monkeypatch.setenv("CLIENT_IP_HEADER", "X-Real-IP")
    monkeypatch.delenv("RAILWAY_PROJECT_ID", raising=False)
    monkeypatch.setattr(main, "_warned_missing_client_ip_header", False)


class TestSpoofedHeadersDoNotBuyQuota:
    @pytest.mark.parametrize("header", SPOOFABLE_HEADERS)
    def test_register_limit_survives_a_rotating_header(self, client, no_trusted_proxy, header):
        for i in range(5):
            client.post("/api/auth/register", json={}, headers=_spoof(header, i))
        resp = client.post("/api/auth/register", json={}, headers=_spoof(header, 99))
        assert resp.status_code == 429, f"換一個 {header} 就拿到新的註冊額度"

    @pytest.mark.parametrize("header", SPOOFABLE_HEADERS)
    def test_login_limit_survives_a_rotating_header(self, client, no_trusted_proxy, header):
        for i in range(10):
            client.post("/api/auth/login", json={}, headers=_spoof(header, i))
        resp = client.post("/api/auth/login", json={}, headers=_spoof(header, 99))
        assert resp.status_code == 429, f"換一個 {header} 就拿到新的登入額度"

    def test_forwarded_for_is_ignored_even_behind_a_proxy(self, client, behind_proxy):
        """信任的是代理設定的那一個 header，不是 X-Forwarded-For。"""
        real = {"X-Real-IP": "198.51.100.7"}
        for i in range(5):
            client.post("/api/auth/register", json={}, headers={**real, **_spoof("X-Forwarded-For", i)})
        resp = client.post("/api/auth/register", json={}, headers={**real, **_spoof("X-Forwarded-For", 99)})
        assert resp.status_code == 429


class TestTrustedProxyHeader:
    def test_each_client_gets_its_own_quota(self, client, behind_proxy):
        for _ in range(5):
            client.post("/api/auth/register", json={}, headers={"X-Real-IP": "198.51.100.7"})
        blocked = client.post("/api/auth/register", json={}, headers={"X-Real-IP": "198.51.100.7"})
        other = client.post("/api/auth/register", json={}, headers={"X-Real-IP": "198.51.100.8"})
        assert blocked.status_code == 429
        assert other.status_code != 429

    def test_missing_header_falls_back_to_the_connection(self, client, behind_proxy):
        """header 沒帶：全部算在連線來源位址上，不會因此不限流。"""
        for _ in range(5):
            client.post("/api/auth/register", json={})
        assert client.post("/api/auth/register", json={}).status_code == 429

    @pytest.mark.parametrize("junk", ["", "not-an-ip", "203.0.113.1, 203.0.113.2", "999.1.1.1", "<script>"])
    def test_a_value_that_is_not_an_ip_falls_back_to_the_connection(self, client, behind_proxy, junk):
        for i in range(5):
            client.post("/api/auth/register", json={}, headers={"X-Real-IP": f"{junk}{' ' * i}"})
        resp = client.post("/api/auth/register", json={}, headers={"X-Real-IP": junk})
        assert resp.status_code == 429

    def test_ipv6_is_accepted_and_normalised(self, client, behind_proxy):
        for _ in range(5):
            client.post("/api/auth/register", json={}, headers={"X-Real-IP": "2001:DB8::1"})
        same = client.post("/api/auth/register", json={}, headers={"X-Real-IP": "2001:db8:0:0:0:0:0:1"})
        assert same.status_code == 429, "同一個 IPv6 位址的不同寫法應視為同一個客戶端"


class TestWhichHeaderIsTrusted:
    def _header(self, monkeypatch, **env):
        import app.main as main
        for name in ("CLIENT_IP_HEADER", "RAILWAY_PROJECT_ID"):
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        return main._client_ip_header()

    def test_nothing_is_trusted_by_default(self, monkeypatch):
        assert self._header(monkeypatch) == ""

    def test_railway_uses_x_real_ip_without_extra_config(self, monkeypatch):
        assert self._header(monkeypatch, RAILWAY_PROJECT_ID="proj-123") == "X-Real-IP"

    def test_explicit_setting_wins_over_railway(self, monkeypatch):
        assert self._header(monkeypatch, RAILWAY_PROJECT_ID="p", CLIENT_IP_HEADER="CF-Connecting-IP") == "CF-Connecting-IP"

    def test_explicit_empty_disables_header_trust_on_railway(self, monkeypatch):
        assert self._header(monkeypatch, RAILWAY_PROJECT_ID="p", CLIENT_IP_HEADER="") == ""

    def test_forwarded_for_is_never_the_default(self, monkeypatch):
        assert self._header(monkeypatch).lower() != "x-forwarded-for"
        assert self._header(monkeypatch, RAILWAY_PROJECT_ID="p").lower() != "x-forwarded-for"

    def test_railway_end_to_end(self, client, monkeypatch):
        import app.main as main
        monkeypatch.delenv("CLIENT_IP_HEADER", raising=False)
        monkeypatch.setenv("RAILWAY_PROJECT_ID", "proj-123")
        monkeypatch.setattr(main, "_warned_missing_client_ip_header", False)
        for _ in range(5):
            client.post("/api/auth/register", json={}, headers={"X-Real-IP": "198.51.100.7"})
        assert client.post("/api/auth/register", json={}, headers={"X-Real-IP": "198.51.100.7"}).status_code == 429
        assert client.post("/api/auth/register", json={}, headers={"X-Real-IP": "198.51.100.9"}).status_code != 429


class TestMisconfigurationIsVisible:
    def test_warns_once_when_the_trusted_header_is_missing(self, client, behind_proxy, caplog):
        import logging
        with caplog.at_level(logging.WARNING, logger="app.main"):
            client.post("/api/auth/register", json={})
            client.post("/api/auth/register", json={})
        warnings = [r for r in caplog.records if "X-Real-IP" in r.getMessage()]
        assert len(warnings) == 1

    def test_start_script_keeps_uvicorn_from_rewriting_the_peer(self):
        """uvicorn 預設會用 X-Forwarded-For 改寫來源位址；IP 判定只能有一個地方。"""
        from pathlib import Path
        script = (Path(__file__).parent.parent / "start.sh").read_text()
        commands = [line for line in script.splitlines() if "uvicorn" in line and not line.lstrip().startswith("#")]
        assert len(commands) == 1
        assert "--no-proxy-headers" in commands[0]
