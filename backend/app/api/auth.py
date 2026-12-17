"""
Auth API
--------
POST /api/auth/register          — 註冊（email + password），寄驗證信
POST /api/auth/login             — 登入，回傳 JWT（需已驗證 email）
GET  /api/auth/verify-email      — 驗證 email（?token=xxx），回傳 JWT
GET  /api/auth/me                — 當前用戶資訊（需 JWT）
POST /api/auth/logout            — 登出：刪 cookie，並在伺服器端撤銷這張憑證（#640）
POST /api/auth/forgot-password   — 寄重設密碼信（不洩漏帳號是否存在）（#641）
POST /api/auth/reset-password    — 用信裡的重設碼換新密碼，並讓既有登入全部失效（#641）
"""
import hashlib
import os
import logging
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
import resend
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
import jwt  # PyJWT（#633：python-jose 已無人維護，且有無修正版的漏洞）
from pydantic import BaseModel, EmailStr

from app.services import token_revocation, users_storage
from app.services.rate_limiter import clear as clear_rate_limit, is_rate_limited, retry_after

router = APIRouter()
logger = logging.getLogger(__name__)

resend.api_key = os.getenv("RESEND_API_KEY", "")
# Resend 免費版需先驗證 domain 才能用自訂寄件人
# 未驗證時 fallback 到 onboarding@resend.dev（只能寄到 Resend 帳號的 email）
RESEND_FROM = os.getenv("RESEND_FROM_EMAIL", "onboarding@resend.dev")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000")

# ── 設定 ────────────────────────────────────────────────────
_IS_PRODUCTION = os.getenv("ENV", "development") == "production"

_raw_secret = os.getenv("JWT_SECRET_KEY", "")
if not _raw_secret:
    if _IS_PRODUCTION:
        raise RuntimeError("JWT_SECRET_KEY must be set in production")
    import logging as _logging
    _logging.getLogger(__name__).critical(
        "⚠️  JWT_SECRET_KEY not set — using insecure default. DO NOT use in production!"
    )
    _raw_secret = "dev-insecure-secret-do-not-use-in-production"
SECRET_KEY = _raw_secret

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_DAYS = 14


# ── 工具函式 ─────────────────────────────────────────────────
def _hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def _verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode(), hashed.encode())


# 不存在的 Email 也比對一次，回應時間才不會洩漏帳號是否存在（#643）。
# 與真的密碼 hash 用同樣的 cost。
_DUMMY_PASSWORD_HASH = bcrypt.hashpw(secrets.token_bytes(16), bcrypt.gensalt()).decode()

# 依 Email 限制登入失敗（#643）：IP 限流擋不住換很多 IP 猜同一個帳號。
# 每次嘗試先記一筆、密碼正確就清掉，所以留下的都是失敗；同時進來的請求也不會一起溜過。
# 不存在的 Email 一樣計數，被鎖的反應與真的帳號相同。
LOGIN_FAILURES_PER_EMAIL = 10
LOGIN_FAILURE_WINDOW_SECONDS = 900
LOGIN_LOCKED_MESSAGE = "這個帳號登入失敗次數過多，已暫時鎖住。請 15 分鐘後再試，或用「忘記密碼」重設密碼後立刻登入。"


def _login_failure_key(email: str) -> str:
    return f"rl:login-fail:{email.strip().lower()}"


def _create_token(user_uuid: str) -> str:
    now = datetime.now(timezone.utc)
    user = users_storage.get_user_by_uuid(user_uuid) or {}
    claims = {
        "sub": user_uuid,
        "iat": now,
        "exp": now + timedelta(days=ACCESS_TOKEN_EXPIRE_DAYS),
        "jti": uuid.uuid4().hex,  # 登出時用它撤銷這一張（#640）
        "ep": int(user.get("session_epoch", 0)),  # 重設密碼時 +1，舊憑證全部失效（#641）
    }
    return jwt.encode(claims, SECRET_KEY, algorithm=ALGORITHM)


def _decode_token(token: str) -> dict:
    """驗簽、驗效期；沒有 jti 的舊憑證無法撤銷，一律視為無效（#640）。"""
    return jwt.decode(
        token, SECRET_KEY, algorithms=[ALGORITHM], options={"require": ["exp", "sub", "jti"]}
    )


def _set_auth_cookie(response: Response, token: str) -> None:
    """Attach HttpOnly auth cookie to a response."""
    response.set_cookie(
        key="token",
        value=token,
        httponly=True,
        secure=_IS_PRODUCTION,           # HTTPS-only in production
        samesite="none" if _IS_PRODUCTION else "lax",  # cross-origin in prod
        max_age=ACCESS_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
        path="/",
    )


def get_current_user(request: Request) -> dict:
    token = request.cookies.get("token")
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    try:
        payload = _decode_token(token)
        user_uuid: str = payload["sub"]
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    try:
        revoked = token_revocation.is_revoked(payload["jti"])
    except token_revocation.RevocationStoreError:
        logger.exception("Revocation store unreadable")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="登入狀態暫時無法確認，請稍後再試")
    if revoked:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    user = users_storage.get_user_by_uuid(user_uuid)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    if payload.get("ep", 0) != user.get("session_epoch", 0):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    return user


# ── Email helper ─────────────────────────────────────────────
def _send_verification_email(email: str, token: str) -> None:
    verify_url = f"{FRONTEND_URL}/verify-email?token={token}"
    try:
        resend.Emails.send({
            "from": RESEND_FROM,
            "to": email,
            "subject": "驗證你的 Virtual Prism 帳號",
            "html": f"""
<div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">
  <h2 style="margin-bottom:8px">歡迎加入 Virtual Prism 🌈</h2>
  <p style="color:#555">點擊下方按鈕驗證你的 Email，即可開始使用。</p>
  <a href="{verify_url}"
     style="display:inline-block;margin-top:16px;padding:12px 24px;background:#000;color:#fff;border-radius:8px;text-decoration:none;font-weight:bold">
    驗證 Email
  </a>
  <p style="margin-top:24px;color:#999;font-size:12px">或複製此連結：{verify_url}</p>
</div>""",
        })
    except Exception as e:
        logger.error(f"Failed to send verification email to {email}: {e}")


def _send_password_reset_email(email: str, reset_url: str) -> None:
    try:
        resend.Emails.send({
            "from": RESEND_FROM,
            "to": email,
            "subject": "重設你的 Virtual Prism 密碼",
            "html": f"""
<div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">
  <h2 style="margin-bottom:8px">重設密碼</h2>
  <p style="color:#555">有人（希望是你）申請重設這個帳號的密碼。點擊下方按鈕設定新密碼，連結 {RESET_TOKEN_TTL_SECONDS // 60} 分鐘內有效、只能用一次。</p>
  <a href="{reset_url}"
     style="display:inline-block;margin-top:16px;padding:12px 24px;background:#000;color:#fff;border-radius:8px;text-decoration:none;font-weight:bold">
    設定新密碼
  </a>
  <p style="margin-top:24px;color:#999;font-size:12px">或複製此連結：{reset_url}</p>
  <p style="margin-top:16px;color:#999;font-size:12px">如果不是你申請的，忽略這封信即可，密碼不會改變。</p>
</div>""",
        })
    except Exception as e:
        logger.error(f"Failed to send password reset email to {email}: {e}")


# ── Schema ───────────────────────────────────────────────────
class RegisterRequest(BaseModel):
    email: EmailStr
    password: str


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    password: str


RESET_TOKEN_TTL_SECONDS = 3600
# 同一個信箱每小時最多寄幾封（重設信、驗證信各自計算），防止拿別人的信箱灌信
EMAILS_PER_ADDRESS_PER_HOUR = 3
FORGOT_PASSWORD_MESSAGE = "如果這個 Email 有註冊，重設密碼的信已經寄出，請在 1 小時內點信裡的連結。"


def _hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _email_quota_exceeded(kind: str, email: str) -> bool:
    """依信箱計數，與帳號存不存在無關，所以不會洩漏帳號是否存在。"""
    return is_rate_limited(f"rl:email:{kind}:{email.lower()}", EMAILS_PER_ADDRESS_PER_HOUR, 3600)


# ── Endpoints ────────────────────────────────────────────────
def _validate_password(password: str) -> None:
    if len(password) < 8:
        raise HTTPException(status_code=400, detail="密碼至少需要 8 個字元")
    if not any(c.isupper() for c in password):
        raise HTTPException(status_code=400, detail="密碼需包含至少 1 個大寫字母")
    if not any(c.isdigit() for c in password):
        raise HTTPException(status_code=400, detail="密碼需包含至少 1 個數字")


@router.post("/register", status_code=201)
def register(body: RegisterRequest):
    _validate_password(body.password)
    if users_storage.get_user_by_email(body.email):
        raise HTTPException(status_code=409, detail="此 Email 已被註冊")

    user = users_storage.create_user(body.email, _hash_password(body.password))
    _send_verification_email(user["email"], user["verification_token"])
    verify_url = f"{FRONTEND_URL}/verify-email?token={user['verification_token']}"
    resp = {"message": "註冊成功！請前往信箱點擊驗證連結後即可登入。", "email": user["email"]}
    # Dev mode：FRONTEND_URL 為 localhost 時順便回傳驗證連結，方便測試
    if "localhost" in FRONTEND_URL:
        resp["dev_verify_url"] = verify_url
    return resp


@router.post("/dev/reset-verification")
def dev_reset_verification(body: LoginRequest):
    """DEV：重設帳號為未驗證狀態（方便測試 email 驗證流程）"""
    if _IS_PRODUCTION:
        raise HTTPException(status_code=404, detail="Not found")
    import uuid as _uuid
    user = users_storage.get_user_by_email(body.email)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user["email_verified"] = False
    user["verification_token"] = str(_uuid.uuid4())
    users_storage.save_user(user)
    verify_url = f"{FRONTEND_URL}/verify-email?token={user['verification_token']}"
    return {"message": f"{body.email} 已重設為未驗證", "dev_verify_url": verify_url}


@router.post("/dev/force-verify")
def dev_force_verify(body: LoginRequest, response: Response):
    """DEV：直接驗證帳號，回傳 JWT（跳過 email 流程）"""
    if _IS_PRODUCTION:
        raise HTTPException(status_code=404, detail="Not found")
    user = users_storage.get_user_by_email(body.email)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user["email_verified"] = True
    user["verification_token"] = None
    users_storage.save_user(user)
    token = _create_token(user["uuid"])
    _set_auth_cookie(response, token)
    return {"message": f"{body.email} 已強制驗證", "uuid": user["uuid"]}


@router.post("/dev/reset-quota")
def dev_reset_quota(body: LoginRequest):
    """DEV：重設生成次數為 0"""
    if _IS_PRODUCTION:
        raise HTTPException(status_code=404, detail="Not found")
    user = users_storage.get_user_by_email(body.email)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user["posts_generated"] = 0
    users_storage.save_user(user)
    return {"message": f"{body.email} 生成次數已重設為 0"}


@router.post("/resend-verification")
def resend_verification(body: LoginRequest):
    """重送驗證信（只需 email，不需密碼正確）"""
    if _email_quota_exceeded("verify", body.email):
        raise HTTPException(status_code=429, detail="寄信次數過多，請 1 小時後再試")
    user = users_storage.get_user_by_email(body.email)
    if not user:
        # 不洩漏帳號是否存在，一律回成功
        return {"message": "若此 Email 已註冊且尚未驗證，驗證信將會寄出。"}
    if user.get("email_verified"):
        raise HTTPException(status_code=400, detail="此帳號已完成驗證，請直接登入。")
    # 若沒有 token（舊帳號）就重新產生一個
    if not user.get("verification_token"):
        import uuid as _uuid
        user["verification_token"] = str(_uuid.uuid4())
        users_storage.save_user(user)
    _send_verification_email(user["email"], user["verification_token"])
    resp = {"message": "驗證信已重新寄出，請前往信箱確認。"}
    if "localhost" in FRONTEND_URL:
        resp["dev_verify_url"] = f"{FRONTEND_URL}/verify-email?token={user['verification_token']}"
    return resp


@router.get("/verify-email")
def verify_email(token: str, response: Response):
    user = users_storage.verify_email(token)
    if not user:
        raise HTTPException(status_code=400, detail="驗證連結無效或已過期")
    jwt_token = _create_token(user["uuid"])
    _set_auth_cookie(response, jwt_token)
    return {"uuid": user["uuid"], "email": user["email"]}


@router.post("/login")
def login(body: LoginRequest, response: Response):
    key = _login_failure_key(body.email)
    if is_rate_limited(key, LOGIN_FAILURES_PER_EMAIL, LOGIN_FAILURE_WINDOW_SECONDS):
        # 鎖住時不比對密碼：正確的也擋，否則鎖了等於沒鎖
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=LOGIN_LOCKED_MESSAGE,
            headers={"Retry-After": str(retry_after(key, LOGIN_FAILURE_WINDOW_SECONDS))},
        )
    user = users_storage.get_user_by_email(body.email)
    hashed = user["hashed_password"] if user else _DUMMY_PASSWORD_HASH
    if not _verify_password(body.password, hashed) or not user:
        raise HTTPException(status_code=401, detail="Email 或密碼錯誤")
    clear_rate_limit(key)
    if not user.get("email_verified", False):
        raise HTTPException(status_code=403, detail="請先驗證 Email，再回來登入。驗證信已寄至你的信箱。")

    token = _create_token(user["uuid"])
    _set_auth_cookie(response, token)
    return {"uuid": user["uuid"], "email": user["email"]}


@router.post("/logout")
def logout(request: Request, response: Response):
    # 只刪 cookie 的話，被偷走的憑證到過期前都還能用；在伺服器端撤銷這一張（#640）。
    # 沒帶或帶了無效的憑證就沒有東西要撤銷，照樣刪 cookie、回 200。
    token = request.cookies.get("token")
    if token:
        try:
            payload = _decode_token(token)
        except jwt.InvalidTokenError:
            payload = None
        if payload:
            try:
                token_revocation.revoke(payload["jti"], payload["exp"])
            except token_revocation.RevocationStoreError:
                logger.exception("Revocation store unreadable; token not revoked")
                raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="登出失敗，請稍後再試")
    response.delete_cookie(key="token", path="/", samesite="none" if _IS_PRODUCTION else "lax")
    return {"message": "Logged out"}


@router.post("/forgot-password")
def forgot_password(body: ForgotPasswordRequest):
    """寄重設密碼信。帳號存不存在都回同一句話，避免被拿來探測誰有註冊。"""
    resp = {"message": FORGOT_PASSWORD_MESSAGE}
    if _email_quota_exceeded("reset", body.email):
        return resp
    user = users_storage.get_user_by_email(body.email)
    if not user:
        return resp
    token = secrets.token_urlsafe(32)
    users_storage.set_reset_token(user["uuid"], _hash_reset_token(token), time.time() + RESET_TOKEN_TTL_SECONDS)
    reset_url = f"{FRONTEND_URL}/reset-password?token={token}"
    _send_password_reset_email(user["email"], reset_url)
    # Dev mode：與註冊相同，本機方便測試；正式環境 FRONTEND_URL 不是 localhost
    if "localhost" in FRONTEND_URL:
        resp = {**resp, "dev_reset_url": reset_url}
    return resp


@router.post("/reset-password")
def reset_password(body: ResetPasswordRequest):
    _validate_password(body.password)
    user = users_storage.reset_password(
        _hash_reset_token(body.token), _hash_password(body.password), now=time.time()
    )
    if not user:
        raise HTTPException(status_code=400, detail="重設連結無效或已過期，請重新申請")
    # 能收到重設信的就是本人：解除登入鎖，讓被惡意鎖住的人立刻能用新密碼登入（#643）
    clear_rate_limit(_login_failure_key(user["email"]))
    # 不自動登入：既有的登入（可能包含被偷走的）已全部失效，請用新密碼登入
    return {"message": "密碼已更新，請用新密碼登入。"}


@router.get("/me")
def me(current_user: dict = Depends(get_current_user)):
    return {
        "uuid": current_user["uuid"],
        "email": current_user["email"],
    }
