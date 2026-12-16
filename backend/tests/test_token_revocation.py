"""
登出後憑證要真的失效（my-first-business#640）

之前登出只叫瀏覽器刪 cookie，伺服器端什麼都不記：憑證被偷走後，即使使用者
已經登出，持有者到過期前（最多 14 天）都還能用。
"""
import json
import multiprocessing
import time
from pathlib import Path

import jwt
import pytest
from fastapi.testclient import TestClient

from app.api import auth
from app.main import app
from app.services import token_revocation, users_storage

UUID = "abababab-abab-4bab-8bab-abababababab"


def _client(token=None):
    c = TestClient(app, raise_server_exceptions=False)
    if token:
        c.cookies.set("token", token)
    return c


@pytest.fixture(autouse=True)
def user(tmp_path, monkeypatch):
    monkeypatch.setattr(users_storage, "STORAGE_DIR", tmp_path / "users")
    (tmp_path / "users").mkdir()
    monkeypatch.setenv("API_SECRET_KEY", "")
    users_storage.save_user({"uuid": UUID, "email": "r@example.com", "posts_generated": 0, "email_verified": True})


def me(token):
    return _client(token).get("/api/auth/me")


def logout(token=None):
    return _client(token).post("/api/auth/logout")


# ── 登出後 ─────────────────────────────────────────────────────────────────

def test_token_works_before_logout():
    assert me(auth._create_token(UUID)).status_code == 200


def test_logged_out_token_is_rejected():
    token = auth._create_token(UUID)
    assert logout(token).status_code == 200
    r = me(token)
    assert r.status_code == 401
    assert r.json()["detail"] == "Invalid token"


def test_logged_out_token_is_rejected_on_every_protected_api():
    """撤銷在 get_current_user 裡，所有需要登入的端點都走它。"""
    token = auth._create_token(UUID)
    logout(token)
    for method, path in [("GET", f"/api/genesis/persona/{UUID}"), ("GET", f"/api/life-stream/schedule/{UUID}"),
                         ("POST", "/api/chat-sessions"), ("POST", "/api/genesis/create-persona")]:
        r = _client(token).request(method, path, json={"topic": "x"})
        assert r.status_code == 401, (method, path, r.status_code)


def test_logout_only_revokes_that_token():
    """另一台裝置的憑證不受影響。"""
    phone, laptop = auth._create_token(UUID), auth._create_token(UUID)
    logout(phone)
    assert me(phone).status_code == 401
    assert me(laptop).status_code == 200


def test_logging_in_again_after_logout_works():
    logout(auth._create_token(UUID))
    assert me(auth._create_token(UUID)).status_code == 200


def test_logout_still_clears_the_cookie():
    r = logout(auth._create_token(UUID))
    assert 'token=""' in r.headers["set-cookie"] or "Max-Age=0" in r.headers["set-cookie"]


@pytest.mark.parametrize("token", [None, "garbage", jwt.encode({"sub": UUID, "exp": 4070908800, "jti": "x"}, "wrong-secret-0123456789abcdef0123", algorithm="HS256")])
def test_logout_without_a_valid_token_is_still_ok(token):
    r = logout(token)
    assert r.status_code == 200
    assert "set-cookie" in r.headers
    assert not token_revocation.STORE_PATH.exists() or json.loads(token_revocation.STORE_PATH.read_text()) == {}


def test_forged_logout_cannot_revoke_someone_elses_token():
    """偽造簽章的憑證不可拿來撤銷別人的 jti。"""
    victim = auth._create_token(UUID)
    jti = jwt.decode(victim, auth.SECRET_KEY, algorithms=["HS256"])["jti"]
    forged = jwt.encode({"sub": UUID, "exp": 4070908800, "jti": jti}, "wrong-secret-0123456789abcdef0123", algorithm="HS256")
    logout(forged)
    assert me(victim).status_code == 200


def test_token_without_jti_is_rejected():
    legacy = jwt.encode({"sub": UUID, "exp": int(time.time()) + 3600}, auth.SECRET_KEY, algorithm="HS256")
    assert me(legacy).status_code == 401


# ── 撤銷清單本身 ───────────────────────────────────────────────────────────

def test_revocation_survives_a_restart():
    """撤銷存在檔案裡，不是記憶體：重新讀檔仍然有效。"""
    token = auth._create_token(UUID)
    logout(token)
    jti = jwt.decode(token, auth.SECRET_KEY, algorithms=["HS256"])["jti"]
    assert jti in json.loads(token_revocation.STORE_PATH.read_text())


def test_expired_entries_are_pruned():
    token_revocation.revoke("old", time.time() - 1)
    token_revocation.revoke("live", time.time() + 3600)
    token_revocation.STORE_PATH.write_text(json.dumps({"stale": time.time() - 10, "live": time.time() + 3600}))
    token_revocation.revoke("new", time.time() + 3600)
    data = json.loads(token_revocation.STORE_PATH.read_text())
    assert set(data) == {"live", "new"}


def test_already_expired_token_is_not_stored():
    token_revocation.revoke("gone", time.time() - 1)
    assert "gone" not in json.loads(token_revocation.STORE_PATH.read_text())
    assert not token_revocation.is_revoked("gone")


def _revoke_many(store: str, prefix: str, n: int) -> None:
    from app.services import token_revocation as child
    child.STORE_PATH = Path(store)
    for i in range(n):
        child.revoke(f"{prefix}-{i}", time.time() + 3600)


def test_concurrent_revocations_from_many_processes_are_all_kept():
    """多個 worker 同時登出：讀改寫在鎖內，不會互相蓋掉。"""
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_revoke_many, args=(str(token_revocation.STORE_PATH), f"p{k}", 15)) for k in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=60)
    assert all(p.exitcode == 0 for p in procs)
    assert len(json.loads(token_revocation.STORE_PATH.read_text())) == 60


@pytest.mark.parametrize("content", ["{not json", "[]", '{"a": "x"}'])
def test_corrupt_store_fails_closed_and_is_kept(content):
    token = auth._create_token(UUID)
    token_revocation.STORE_PATH.write_text(content)
    r = me(token)
    assert r.status_code == 503, "撤銷清單讀不到時不可當作空清單放行"
    assert logout(token).status_code == 503
    assert token_revocation.STORE_PATH.read_text() == content, "壞掉的檔案要保留給人看"


def test_store_lives_on_the_data_volume():
    """data/ 是 Railway Volume，部署後撤銷仍有效；也在備份範圍內。"""
    source = Path(token_revocation.__file__).read_text()
    assert 'STORE_PATH = Path(__file__).parent.parent.parent / "data" / "revoked_tokens.json"' in source
