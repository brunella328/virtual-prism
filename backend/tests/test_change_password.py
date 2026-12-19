"""
登入後修改密碼（my-first-business#646）

之前登入後不能改密碼，只能登出走忘記密碼。要再輸入目前的密碼（被偷走的 cookie
不能直接換掉密碼）；改完其他裝置全部登出，這個裝置拿到新憑證維持登入。
"""
import threading

import bcrypt
import pytest
from fastapi.testclient import TestClient

from app.api import auth
from app.main import app
from app.services import users_storage
from app.services.rate_limiter import _rate_store

OLD = "Old-passw0rd-646"
NEW = "New-passw0rd-646"
EMAIL = "pw@example.com"


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(users_storage, "STORAGE_DIR", tmp_path)
    monkeypatch.setenv("API_SECRET_KEY", "")
    _rate_store.clear()
    yield
    _rate_store.clear()


@pytest.fixture
def user():
    u = users_storage.create_user(EMAIL, bcrypt.hashpw(OLD.encode(), bcrypt.gensalt(4)).decode())
    u["email_verified"] = True
    users_storage.save_user(u)
    return u


def device(u):
    c = TestClient(app, raise_server_exceptions=False)
    c.cookies.set("token", auth._create_token(u["uuid"]))
    return c


def change(c, current=OLD, new=NEW):
    return c.post("/api/auth/change-password", json={"current_password": current, "new_password": new})


def can_login(password):
    return TestClient(app, raise_server_exceptions=False).post(
        "/api/auth/login", json={"email": EMAIL, "password": password}).status_code == 200


# ── 成功 ───────────────────────────────────────────────────────────────────

def test_changes_the_password(user):
    r = change(device(user))
    assert r.status_code == 200
    assert "其他裝置已登出" in r.json()["message"]
    assert can_login(NEW)
    assert not can_login(OLD)


def test_other_devices_are_logged_out_but_this_one_stays(user):
    this, other = device(user), device(user)
    r = change(this)
    assert "token=" in r.headers["set-cookie"]
    assert other.get("/api/auth/me").status_code == 401
    assert this.get("/api/auth/me").status_code == 200, "新 cookie 讓這個裝置維持登入"


def test_clears_the_login_lock(user, monkeypatch):
    # 從不同 IP 猜，鎖的是帳號、不是 IP
    import app.main as main
    monkeypatch.setenv("CLIENT_IP_HEADER", "X-Real-IP")
    monkeypatch.delenv("RAILWAY_PROJECT_ID", raising=False)
    monkeypatch.setattr(main, "_warned_missing_client_ip_header", False)
    for i in range(auth.LOGIN_FAILURES_PER_EMAIL):
        TestClient(app).post("/api/auth/login", json={"email": EMAIL, "password": "nope"},
                             headers={"X-Real-IP": f"203.0.113.{i + 1}"})
    assert change(device(user)).status_code == 200
    assert can_login(NEW)


# ── 不改 ───────────────────────────────────────────────────────────────────

def unchanged(user):
    return users_storage.get_user_by_uuid(user["uuid"])["hashed_password"] == user["hashed_password"]


def test_wrong_current_password(user):
    r = change(device(user), current="Wrong-passw0rd-1")
    assert r.status_code == 403
    assert "目前的密碼錯誤" in r.json()["detail"]
    assert unchanged(user)


def test_requires_login(user):
    r = TestClient(app, raise_server_exceptions=False).post(
        "/api/auth/change-password", json={"current_password": OLD, "new_password": NEW})
    assert r.status_code == 401
    assert unchanged(user)


@pytest.mark.parametrize("new, why", [("Short1", "8 個字元"), ("alllowercase1", "大寫"), ("NoDigitsHere", "數字"), (OLD, "不能與目前")])
def test_new_password_rules(user, new, why):
    r = change(device(user), new=new)
    assert r.status_code == 400
    assert why in r.json()["detail"]
    assert unchanged(user)


def test_weak_new_password_is_refused_without_running_bcrypt(user, monkeypatch):
    calls = []
    monkeypatch.setattr(auth, "_verify_password", lambda *a: calls.append(1) or True)
    assert change(device(user), new="short").status_code == 400
    assert calls == []


def test_guessing_the_current_password_is_rate_limited(user):
    c = device(user)
    codes = [change(c, current=f"Guess-{i}-Passw0rd").status_code for i in range(6)]
    assert codes == [403] * 5 + [429]
    assert change(c).status_code == 429
    assert unchanged(user)


def test_two_changes_at_once_only_one_wins(user, monkeypatch):
    """兩個裝置同時用正確的舊密碼改：只有一個成功，另一個不能把它蓋掉。"""
    barrier = threading.Barrier(2)
    real_hash = auth._hash_password

    def slow_hash(pw):
        h = real_hash(pw)
        barrier.wait(timeout=5)   # 兩個請求都通過驗證、都算好新 hash 才寫入
        return h

    monkeypatch.setattr(auth, "_hash_password", slow_hash)
    a, b = device(user), device(user)
    results = {}
    ts = [threading.Thread(target=lambda k, c, pw: results.__setitem__(k, change(c, new=pw).status_code), args=(k, c, pw))
          for k, c, pw in [("a", a, "First-passw0rd-1"), ("b", b, "Second-passw0rd-2")]]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=10)
    assert sorted(results.values()) == [200, 409]
    winner = "First-passw0rd-1" if results["a"] == 200 else "Second-passw0rd-2"
    loser = "Second-passw0rd-2" if winner.startswith("First") else "First-passw0rd-1"
    assert can_login(winner) and not can_login(loser)


def test_storage_refuses_a_stale_hash(user):
    assert users_storage.change_password(user["uuid"], "not-the-current-hash", "x") is None
    assert unchanged(user)
    assert users_storage.change_password("00000000-0000-4000-8000-000000000000", "a", "b") is None
