"""
忘記密碼與重設密碼（my-first-business#641）

之前沒有這個功能，忘了密碼就永遠進不了帳號。重設碼原文只出現在信裡，
使用者檔只存雜湊；一次性、1 小時過期；重設後這個帳號所有既有的登入都失效。
"""
import json
import threading
import time
from unittest.mock import patch

import bcrypt
import pytest
from fastapi.testclient import TestClient

from app.api import auth
from app.main import app
from app.services import users_storage
from app.services.rate_limiter import _rate_store

EMAIL = "reset@example.com"
OLD_PW = "Old-passw0rd"
NEW_PW = "New-passw0rd"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    (tmp_path / "users").mkdir()
    monkeypatch.setattr(users_storage, "STORAGE_DIR", tmp_path / "users")
    monkeypatch.setenv("API_SECRET_KEY", "")
    _rate_store.clear()
    yield
    _rate_store.clear()


@pytest.fixture
def sent():
    """攔下寄出的信，回傳 (收件人, 重設連結) 清單。"""
    mails = []
    with patch.object(auth, "_send_password_reset_email", side_effect=lambda to, url: mails.append((to, url))):
        yield mails


@pytest.fixture
def user():
    u = users_storage.create_user(EMAIL, bcrypt.hashpw(OLD_PW.encode(), bcrypt.gensalt()).decode())
    u["email_verified"] = True
    users_storage.save_user(u)
    return u


def _client(token=None):
    c = TestClient(app, raise_server_exceptions=False)
    if token:
        c.cookies.set("token", token)
    return c


def forgot(email=EMAIL):
    return _client().post("/api/auth/forgot-password", json={"email": email})


def reset(token, password=NEW_PW):
    return _client().post("/api/auth/reset-password", json={"token": token, "password": password})


def login(password):
    return _client().post("/api/auth/login", json={"email": EMAIL, "password": password})


def token_from(url):
    assert "/reset-password?token=" in url
    return url.split("token=", 1)[1]


def stored(u):
    return users_storage.get_user_by_uuid(u["uuid"])


# ── 申請 ───────────────────────────────────────────────────────────────────

def test_request_sends_a_link_to_the_account_email(user, sent):
    assert forgot().status_code == 200
    assert len(sent) == 1
    to, url = sent[0]
    assert to == EMAIL
    assert url.startswith(f"{auth.FRONTEND_URL}/reset-password?token=")


def test_email_is_matched_case_insensitively(user, sent):
    forgot("Reset@Example.COM")
    assert len(sent) == 1


def test_existing_and_unknown_emails_get_identical_responses(user, sent, monkeypatch):
    """不可拿來探測誰有註冊。正式環境 FRONTEND_URL 不是 localhost，不會回傳 dev 連結。"""
    monkeypatch.setattr(auth, "FRONTEND_URL", "https://virtual-prism.example.com")
    a, b = forgot(EMAIL), forgot("nobody@example.com")
    assert (a.status_code, a.json()) == (b.status_code, b.json())
    assert a.json() == {"message": auth.FORGOT_PASSWORD_MESSAGE}
    assert len(sent) == 1


def test_only_the_hash_is_stored(user, sent):
    forgot()
    token = token_from(sent[0][1])
    raw = json.dumps(stored(user))
    assert token not in raw
    assert stored(user)["reset_token_hash"] == auth._hash_reset_token(token)


def test_token_is_long_and_random(user, sent):
    forgot()
    forgot()
    a, b = token_from(sent[0][1]), token_from(sent[1][1])
    assert a != b and len(a) >= 40


def test_requesting_does_not_change_the_password(user, sent):
    forgot()
    assert login(OLD_PW).status_code == 200


# ── 重設 ───────────────────────────────────────────────────────────────────

def test_reset_changes_the_password(user, sent):
    forgot()
    r = reset(token_from(sent[0][1]))
    assert r.status_code == 200
    assert login(NEW_PW).status_code == 200
    assert login(OLD_PW).status_code == 401


def test_reset_does_not_log_you_in(user, sent):
    forgot()
    r = reset(token_from(sent[0][1]))
    assert "set-cookie" not in r.headers


def test_link_works_only_once(user, sent):
    forgot()
    token = token_from(sent[0][1])
    assert reset(token).status_code == 200
    r = reset(token, "Third-passw0rd")
    assert r.status_code == 400
    assert login(NEW_PW).status_code == 200


def test_expired_link_is_rejected(user, sent):
    forgot()
    token = token_from(sent[0][1])
    with patch("app.api.auth.time.time", return_value=time.time() + auth.RESET_TOKEN_TTL_SECONDS + 1):
        r = reset(token)
    assert r.status_code == 400
    assert "無效或已過期" in r.json()["detail"]
    assert login(OLD_PW).status_code == 200


def test_link_still_works_just_before_it_expires(user, sent):
    forgot()
    token = token_from(sent[0][1])
    with patch("app.api.auth.time.time", return_value=time.time() + auth.RESET_TOKEN_TTL_SECONDS - 5):
        assert reset(token).status_code == 200


def test_requesting_again_invalidates_the_previous_link(user, sent):
    forgot()
    forgot()
    first, second = token_from(sent[0][1]), token_from(sent[1][1])
    assert reset(first).status_code == 400
    assert reset(second).status_code == 200


@pytest.mark.parametrize("bad", ["", "not-a-real-token", "x" * 43])
def test_unknown_token_is_rejected(user, bad):
    assert reset(bad).status_code == 400
    assert login(OLD_PW).status_code == 200


def test_password_rules_match_registration(user, sent):
    forgot()
    token = token_from(sent[0][1])
    r = reset(token, "short")
    assert r.status_code == 400
    assert r.json()["detail"] == "密碼至少需要 8 個字元"
    assert reset(token).status_code == 200, "密碼不合格不可把重設碼用掉"


def test_reset_marks_the_email_verified(sent):
    u = users_storage.create_user(EMAIL, bcrypt.hashpw(OLD_PW.encode(), bcrypt.gensalt()).decode())
    forgot()
    reset(token_from(sent[0][1]))
    assert stored(u)["email_verified"] is True
    assert login(NEW_PW).status_code == 200


def test_same_link_used_twice_at_once_succeeds_once(user, sent):
    forgot()
    token = token_from(sent[0][1])
    codes = []
    original = users_storage.get_user_by_uuid
    # 兩個請求都要先做 bcrypt，抵達時間差很大；用 barrier 讓兩個都停在「讀使用者檔」
    # 這一步會合。有鎖時第二個進不來，barrier 等到逾時就各自往下走。
    meet = threading.Barrier(2)

    def slow(uid):
        try:
            meet.wait(timeout=1)
        except threading.BrokenBarrierError:
            pass
        return original(uid)

    with patch.object(users_storage, "get_user_by_uuid", side_effect=slow):
        threads = [threading.Thread(target=lambda pw=pw: codes.append(reset(token, pw).status_code))
                   for pw in ("First-passw0rd", "Secnd-passw0rd")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
    assert sorted(codes) == [200, 400]


# ── 既有登入失效 ────────────────────────────────────────────────────────────

def test_reset_logs_out_every_existing_session(user, sent):
    phone, laptop = auth._create_token(user["uuid"]), auth._create_token(user["uuid"])
    assert _client(phone).get("/api/auth/me").status_code == 200
    forgot()
    reset(token_from(sent[0][1]))
    assert _client(phone).get("/api/auth/me").status_code == 401
    assert _client(laptop).get("/api/auth/me").status_code == 401


def test_logging_in_after_reset_works(user, sent):
    forgot()
    reset(token_from(sent[0][1]))
    r = login(NEW_PW)
    token = r.cookies.get("token")
    assert _client(token).get("/api/auth/me").status_code == 200


def test_other_accounts_are_not_logged_out(user, sent):
    other = users_storage.create_user("other@example.com", "x")
    other_token = auth._create_token(other["uuid"])
    forgot()
    reset(token_from(sent[0][1]))
    assert _client(other_token).get("/api/auth/me").status_code == 200


# ── 灌信防護 ───────────────────────────────────────────────────────────────

def test_at_most_three_reset_emails_per_address_per_hour(user, sent):
    for _ in range(5):
        assert forgot().status_code == 200
    assert len(sent) == auth.EMAILS_PER_ADDRESS_PER_HOUR


def test_per_address_limit_looks_the_same_for_unknown_emails(user, sent, monkeypatch):
    monkeypatch.setattr(auth, "FRONTEND_URL", "https://virtual-prism.example.com")
    known = [forgot(EMAIL).json() for _ in range(4)]
    _rate_store.clear()   # 只重置 IP 計數（上限 5），讓第二輪也走到信箱上限那一段
    unknown = [forgot("nobody@example.com").json() for _ in range(4)]
    assert known == unknown


def test_forgot_password_is_ip_rate_limited():
    codes = [forgot(f"u{i}@example.com").status_code for i in range(6)]
    assert codes[:5] == [200] * 5
    assert codes[5] == 429


def test_reset_password_is_ip_rate_limited():
    codes = [reset(f"guess-{i}").status_code for i in range(11)]
    assert codes[:10] == [400] * 10
    assert codes[10] == 429


def test_resend_verification_is_limited_per_address():
    users_storage.create_user(EMAIL, "x")
    with patch.object(auth, "_send_verification_email") as send:
        codes = [_client().post("/api/auth/resend-verification", json={"email": EMAIL, "password": ""}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    assert send.call_count == 3


def test_resend_verification_is_ip_rate_limited():
    with patch.object(auth, "_send_verification_email"):
        codes = [_client().post("/api/auth/resend-verification", json={"email": f"v{i}@example.com", "password": ""}).status_code
                 for i in range(6)]
    assert codes[5] == 429


def test_email_contains_the_link_and_expiry():
    with patch.object(auth.resend.Emails, "send") as send:
        auth._send_password_reset_email(EMAIL, "https://x.example.com/reset-password?token=abc")
    mail = send.call_args.args[0]
    assert mail["to"] == EMAIL
    assert "https://x.example.com/reset-password?token=abc" in mail["html"]
    assert "60 分鐘" in mail["html"]


def test_mail_provider_failure_still_returns_the_generic_message(user):
    with patch.object(auth.resend.Emails, "send", side_effect=RuntimeError("resend down")):
        r = forgot()
    assert r.status_code == 200
