"""
Shared fixtures for Virtual Prism backend tests.
"""
import os
import pytest

# ── Set test env vars BEFORE any app import ──────────────────────────────────
os.environ.setdefault("ANTHROPIC_API_KEY",   "test-anthropic-key")
os.environ.setdefault("REPLICATE_API_TOKEN", "test-replicate-token")
os.environ.setdefault("DATABASE_URL",        "sqlite:///./test.db")

# cloudinary_service.py 在 import 時就把這三個讀成模組常數，所以必須在這裡設——
# 設在個別測試檔的頂端會太晚：整套跑時其他測試早已先 import 過該模組。
os.environ.setdefault("CLOUDINARY_CLOUD_NAME",  "test_cloud")
os.environ.setdefault("CLOUDINARY_API_KEY",     "test_api_key")
os.environ.setdefault("CLOUDINARY_API_SECRET",  "test_api_secret")


@pytest.fixture(scope="session")
def app():
    """Create FastAPI test app once per session."""
    from app.main import app as fastapi_app
    return fastapi_app


@pytest.fixture(scope="session")
def client(app):
    """Sync Starlette TestClient (wraps httpx with ASGI)."""
    from starlette.testclient import TestClient
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


@pytest.fixture(autouse=True)
def clear_rate_store():
    """Reset in-memory rate-limit store before each test to avoid cross-test pollution."""
    from app.services.rate_limiter import _rate_store
    _rate_store.clear()
    yield
    _rate_store.clear()


@pytest.fixture(autouse=True)
def isolated_revocation_store(tmp_path, monkeypatch):
    """登出會寫撤銷清單（#640）；測試不可寫進真的 backend/data。"""
    from app.services import token_revocation
    monkeypatch.setattr(token_revocation, "STORE_PATH", tmp_path / "revoked_tokens.json")
