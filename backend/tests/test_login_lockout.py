"""
依帳號限制登入失敗次數（my-first-business#643）

IP 限流（每 IP 15 分鐘 10 次）擋不住換很多 IP 猜同一個帳號的密碼。這裡依 Email
計數：15 分鐘內失敗 10 次就暫時鎖住這個 Email 的登入。不存在的 Email 反應相同，
也跑一次 bcrypt，回應內容與時間都不洩漏帳號是否存在。
"""
import threading
import time
from unittest.mock import patch

import bcrypt
import pytest
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient

from app.api import auth
from app.main import app
from app.services import rate_limiter, users_storage
from app.services.rate_limiter import _rate_store

PW = "Right-passw0rd-643"
EMAIL = "victim@example.com"
LIMIT = auth.LOGIN_FAILURES_PER_EMAIL


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(users_storage, "STORAGE_DIR", tmp_path)
    # 代理會帶 X-Real-IP：每次換一個 IP，IP 限流就擋不到，模擬分散式攻擊
    import app.main as main
    monkeypatch.setenv("CLIENT_IP_HEADER", "X-Real-IP")
    monkeypatch.delenv("RAILWAY_PROJECT_ID", raising=False)
    monkeypatch.setattr(main, "_warned_missing_client_ip_header", False)
    monkeypatch.setenv("API_SECRET_KEY", "")
    _rate_store.clear()
    yield
    _rate_store.clear()


def make_user(email=EMAIL, verified=True):
    u = users_storage.create_user(email, bcrypt.hashpw(PW.encode(), bcrypt.gensalt(4)).decode())
    u["email_verified"] = verified
    users_storage.save_user(u)
    return u


_ip = iter(range(1, 10**6))


def login(email=EMAIL, password="wrong-guess"):
    """每次都從新的 IP 送出。"""
    n = next(_ip)
    c = TestClient(app, raise_server_exceptions=False)
    return c.post("/api/auth/login", json={"email": email, "password": password},
                  headers={"X-Real-IP": f"198.51.{n // 250}.{n % 250 + 1}"})


def fail(times, email=EMAIL):
    return [login(email).status_code for _ in range(times)]


# ── 鎖住 ───────────────────────────────────────────────────────────────────

def test_many_ips_guessing_one_account_get_locked():
    make_user()
    assert fail(LIMIT) == [401] * LIMIT
    r = login()
    assert r.status_code == 429
    assert r.json()["detail"] == auth.LOGIN_LOCKED_MESSAGE
    assert 0 < int(r.headers["Retry-After"]) <= auth.LOGIN_FAILURE_WINDOW_SECONDS


def test_locked_account_refuses_even_the_right_password_without_checking_it():
    make_user()
    fail(LIMIT)
    with patch.object(auth, "_verify_password", wraps=auth._verify_password) as v:
        r = login(password=PW)
    assert r.status_code == 429
    v.assert_not_called()


def test_other_accounts_are_not_affected():
    make_user()
    make_user("bystander@example.com")
    fail(LIMIT)
    assert login("bystander@example.com", PW).status_code == 200


def test_email_case_and_spaces_count_as_the_same_account():
    make_user()
    for e in ["VICTIM@example.com", "Victim@Example.com", "victim@EXAMPLE.COM"]:
        login(e)
    fail(LIMIT - 3)
    assert login(EMAIL, PW).status_code == 429
    assert auth._login_failure_key(" Victim@Example.COM ") == auth._login_failure_key(EMAIL)


def test_simultaneous_guesses_cannot_slip_past_the_limit():
    """每次嘗試先記一筆：30 個同時進來的猜測，最多只有 10 個真的比對到密碼。"""
    make_user()
    checked = []
    barrier = threading.Barrier(30)

    def slow_verify(plain, hashed):
        checked.append(1)
        time.sleep(0.05)
        return False

    def attempt():
        barrier.wait(timeout=5)
        try:
            auth.login(auth.LoginRequest(email=EMAIL, password="guess"), Response())
        except HTTPException:
            pass

    with patch.object(auth, "_verify_password", side_effect=slow_verify):
        threads = [threading.Thread(target=attempt) for _ in range(30)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
    assert len(checked) == LIMIT


# ── 不洩漏帳號是否存在 ─────────────────────────────────────────────────────

def test_unknown_email_behaves_exactly_like_a_real_one():
    make_user()
    real = [(r.status_code, r.json()) for r in (login() for _ in range(LIMIT + 1))]
    ghost = [(r.status_code, r.json()) for r in (login("nobody@example.com") for _ in range(LIMIT + 1))]
    assert real == ghost
    assert ghost[-1] == (429, {"detail": auth.LOGIN_LOCKED_MESSAGE})


def test_unknown_email_still_runs_bcrypt():
    with patch.object(auth, "_verify_password", return_value=True) as v:
        r = login("nobody@example.com", PW)
    assert r.status_code == 401, "假 hash 就算比對成功也不能登入"
    v.assert_called_once_with(PW, auth._DUMMY_PASSWORD_HASH)


def test_dummy_hash_costs_as_much_as_a_real_one():
    real = bcrypt.hashpw(b"x", bcrypt.gensalt()).decode()
    assert auth._DUMMY_PASSWORD_HASH.split("$")[2] == real.split("$")[2]


# ── 解鎖 ───────────────────────────────────────────────────────────────────

def test_successful_login_clears_earlier_failures():
    make_user()
    fail(LIMIT - 1)
    assert login(password=PW).status_code == 200
    assert fail(LIMIT - 1) == [401] * (LIMIT - 1)
    assert login(password=PW).status_code == 200


def test_unverified_but_right_password_is_not_a_failure():
    make_user(verified=False)
    fail(LIMIT - 1)
    assert login(password=PW).status_code == 403
    assert fail(LIMIT - 1) == [401] * (LIMIT - 1)


def test_password_reset_unlocks_the_account():
    """被惡意鎖住的人，用忘記密碼重設之後立刻能登入。"""
    u = make_user()
    fail(LIMIT)
    assert login(password=PW).status_code == 429
    users_storage.set_reset_token(u["uuid"], auth._hash_reset_token("tok-643"), time.time() + 600)
    r = TestClient(app).post("/api/auth/reset-password", json={"token": "tok-643", "password": "New-passw0rd-643"})
    assert r.status_code == 200
    assert login(password="New-passw0rd-643").status_code == 200


def test_failed_reset_does_not_unlock():
    make_user()
    fail(LIMIT)
    TestClient(app, raise_server_exceptions=False).post("/api/auth/reset-password", json={"token": "bogus", "password": "New-passw0rd-643"})
    assert login(password=PW).status_code == 429


def test_lock_expires_with_the_window(monkeypatch):
    make_user()
    fail(LIMIT)
    assert login(password=PW).status_code == 429
    later = time.monotonic() + auth.LOGIN_FAILURE_WINDOW_SECONDS + 1
    monkeypatch.setattr(rate_limiter.time, "monotonic", lambda: later)
    assert login(password=PW).status_code == 200


def test_locked_attempts_do_not_extend_the_lock(monkeypatch):
    """鎖住期間的嘗試不記錄：最舊一筆滑出去就能再試，不會被一直續鎖。"""
    make_user()
    start = time.monotonic()
    monkeypatch.setattr(rate_limiter.time, "monotonic", lambda: start)
    fail(LIMIT)
    monkeypatch.setattr(rate_limiter.time, "monotonic", lambda: start + 600)
    assert fail(5) == [429] * 5
    monkeypatch.setattr(rate_limiter.time, "monotonic", lambda: start + auth.LOGIN_FAILURE_WINDOW_SECONDS + 1)
    assert login(password=PW).status_code == 200


def test_limits_match_the_acceptance_criteria():
    assert (auth.LOGIN_FAILURES_PER_EMAIL, auth.LOGIN_FAILURE_WINDOW_SECONDS) == (10, 900)


# ── rate_limiter.clear ─────────────────────────────────────────────────────

def test_clear_removes_only_that_key():
    assert not rate_limiter.is_rate_limited("k1", 1, 60)
    assert not rate_limiter.is_rate_limited("k2", 1, 60)
    rate_limiter.clear("k1")
    assert not rate_limiter.is_rate_limited("k1", 1, 60)
    assert rate_limiter.is_rate_limited("k2", 1, 60)
    rate_limiter.clear("never-used")
