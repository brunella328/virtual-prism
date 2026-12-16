"""
登入 token 改用 PyJWT（my-first-business#633）

python-jose 已無人維護，最新版仍有沒有修正版的漏洞（CVE-2024-33663），
連帶依賴的 ecdsa 也有（CVE-2024-23342）。換成 PyJWT 後：
- 升級前用 python-jose 發出、還沒過期的 token 照樣有效，使用者不會被登出
- 過期、竄改、alg=none、缺 sub 的 token 一律 401
"""
import base64
import json
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import HTTPException
from starlette.requests import Request

import app.api.auth as auth

UUID = "9e9c4ed5-809f-4246-ad93-eefa6cde162e"
SECRET = "test-secret-for-jose-compat-check-0123456789"

# 用升級前的 python-jose 3.3.0 以 SECRET 產生（HS256）
JOSE_TOKEN_VALID = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiI5ZTljNGVkNS04MDlmLTQyNDYtYWQ5My1lZWZhNmNkZTE2MmUi"
    "LCJleHAiOjQwNzA5MDg4MDB9.PtzOTfd5V1sCAyrhJA8E5aF2Wxxs64g0v9kotY9SDPg"
)  # exp 2099-01-01
JOSE_TOKEN_EXPIRED = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiI5ZTljNGVkNS04MDlmLTQyNDYtYWQ5My1lZWZhNmNkZTE2MmUi"
    "LCJleHAiOjE1Nzc4MzY4MDB9.Bd7ePYIEwMo9XnF97SaNlXplqRHOuJLCFalkjw9UvWQ"
)  # exp 2020-01-01


@pytest.fixture(autouse=True)
def secret_and_user(monkeypatch):
    monkeypatch.setattr(auth, "SECRET_KEY", SECRET)
    monkeypatch.setattr(auth.users_storage, "get_user_by_uuid",
                        lambda u: {"uuid": u, "email": "a@example.com"} if u == UUID else None)


def _request(token):
    headers = [(b"cookie", f"token={token}".encode())] if token else []
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers})


def _user(token):
    return auth.get_current_user(_request(token))


def _status(token):
    with pytest.raises(HTTPException) as exc:
        _user(token)
    return exc.value.status_code


def test_token_issued_before_revocation_support_is_rejected():
    """#633 時舊憑證仍可用；#640 起憑證要有 jti 才能在登出時撤銷，
    沒有 jti 的舊憑證無法撤銷，一律視為無效（部署後重新登入一次）。"""
    assert _status(JOSE_TOKEN_VALID) == 401


def test_expired_old_token_is_rejected():
    assert _status(JOSE_TOKEN_EXPIRED) == 401


def test_new_token_round_trips():
    token = auth._create_token(UUID)
    assert isinstance(token, str)
    assert _user(token)["uuid"] == UUID
    claims = jwt.decode(token, SECRET, algorithms=["HS256"])
    assert len(claims["jti"]) >= 32 and claims["jti"] != jwt.decode(auth._create_token(UUID), SECRET, algorithms=["HS256"])["jti"]
    assert claims["iat"] <= claims["exp"]
    exp = datetime.fromtimestamp(claims["exp"], timezone.utc)
    assert timedelta(days=auth.ACCESS_TOKEN_EXPIRE_DAYS - 1) < exp - datetime.now(timezone.utc) <= timedelta(days=auth.ACCESS_TOKEN_EXPIRE_DAYS)


def _b64(obj):
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


@pytest.mark.parametrize("token", [
    jwt.encode({"sub": UUID, "exp": 4070908800}, "some-other-secret-0123456789abcdef", algorithm="HS256"),
    f"{_b64({'alg': 'none', 'typ': 'JWT'})}.{_b64({'sub': UUID, 'exp': 4070908800})}.",
    jwt.encode({"sub": UUID, "exp": 4070908800}, SECRET, algorithm="HS512"),
    jwt.encode({"exp": 4070908800}, SECRET, algorithm="HS256"),
    jwt.encode({"sub": UUID}, SECRET, algorithm="HS256"),
    JOSE_TOKEN_VALID[:-4] + "AAAA",
    "not-a-jwt",
], ids=["wrong-secret", "alg-none", "other-alg", "no-sub", "no-exp", "tampered", "garbage"])
def test_bad_tokens_are_401(token):
    assert _status(token) == 401


def test_python_jose_is_gone():
    import pathlib
    req = (pathlib.Path(auth.__file__).parents[2] / "requirements.txt").read_text()
    assert "python-jose" not in req and "PyJWT==" in req
