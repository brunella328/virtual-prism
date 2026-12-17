import asyncio
import ipaddress
import logging
import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
load_dotenv()

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api import genesis, life_stream, image, poc, auth, chat_sessions, account
from app.api.deps import require_admin
from app.services import backup_service, chat_session_cleanup
from app.services.schedule_storage import ScheduleCorruptError

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Periodic background tasks: backups, and purging abandoned chat sessions (AC7)
    tasks = [
        asyncio.create_task(backup_service.backup_scheduler()),
        asyncio.create_task(chat_session_cleanup.cleanup_scheduler()),
    ]
    yield
    for task in tasks:
        task.cancel()
    for task in tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="Virtual Prism API",
    description="B2B AI 虛擬網紅自動化營運平台",
    version="0.1.0",
    lifespan=lifespan,
)

_PUBLIC_PATHS = {
    "/health",
    "/api/auth/register",
    "/api/auth/login",
    "/api/auth/verify-email",
    "/api/auth/resend-verification",
    "/api/auth/dev/reset-verification",
    "/api/auth/dev/force-verify",
    "/api/auth/dev/reset-quota",
    "/api/auth/logout",
    "/api/auth/forgot-password",
    "/api/auth/reset-password",
}

# ---------------------------------------------------------------------------
# Rate limiting — Redis (preferred) with in-memory fallback
# ---------------------------------------------------------------------------
# 這裡只放「還沒登入、只能看 IP」的端點。登入後的端點依使用者計數，
# 用 app/api/deps.py 的 cost_limit（在登入檢查之後才計數）。
_RATE_LIMITS = {
    # 登入系統強化的 AC：註冊每 IP 每小時 5 次、登入每 IP 15 分鐘 10 次。
    # 改這兩個數字前先改 AC；tests/test_rate_limiting.py 把它們釘住。
    "/api/auth/register":                  {"max": 5,  "window": 3600},
    "/api/auth/login":                     {"max": 10, "window": 900},
    # 會寄信的端點（#641）：另外在端點裡依信箱限制每小時 3 封
    "/api/auth/forgot-password":           {"max": 5,  "window": 3600},
    "/api/auth/resend-verification":       {"max": 5,  "window": 3600},
    "/api/auth/reset-password":            {"max": 10, "window": 900},
}

from app.services.rate_limiter import backend_name as _rate_limiter_backend, is_rate_limited as _is_rate_limited  # noqa: E402


# ---------------------------------------------------------------------------
# Client IP — 限流用哪個位址當「同一個人」
# ---------------------------------------------------------------------------
# 請求裡的 header 是客戶端自己可以填的，不能拿來當身分。唯一的例外是
# 「我們前面那台代理一定會設定」的那一個 header，所以必須明確指定：
#
#   CLIENT_IP_HEADER=X-Real-IP   信任這個 header（由受信任的代理設定）
#   CLIENT_IP_HEADER=            不信任任何 header，只看連線來源位址
#   沒設定                        在 Railway 上用 X-Real-IP（Railway 邊緣代理會帶），
#                                 其他環境只看連線來源位址
#
# X-Forwarded-For 一律不讀：它是一串客戶端可以任意開頭的清單。
_RAILWAY_CLIENT_IP_HEADER = "X-Real-IP"
_warned_missing_client_ip_header = False


def _client_ip_header() -> str:
    explicit = os.getenv("CLIENT_IP_HEADER")
    if explicit is not None:
        return explicit.strip()
    if os.getenv("RAILWAY_PROJECT_ID"):
        return _RAILWAY_CLIENT_IP_HEADER
    return ""


def _client_ip(request: Request) -> str:
    """限流用的客戶端位址。受信任的 header 缺漏或不是合法 IP 時退回連線來源位址。"""
    global _warned_missing_client_ip_header
    peer = request.client.host if request.client else "unknown"
    header = _client_ip_header()
    if not header:
        return peer
    value = request.headers.get(header, "").strip()
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        if not _warned_missing_client_ip_header:
            _warned_missing_client_ip_header = True
            logger.warning(
                "Rate limiter: %s 缺漏或不是合法 IP，退回連線來源位址 %s。"
                "若服務在代理後面，所有使用者會共用同一個限流額度——請確認 CLIENT_IP_HEADER。",
                header, peer,
            )
        return peer



@app.exception_handler(ScheduleCorruptError)
async def schedule_corrupt_handler(request: Request, exc: ScheduleCorruptError):
    """排程檔讀不懂：回 500 並保留檔案原狀，絕不當成空排程繼續寫入（#628）。"""
    return JSONResponse(
        {"detail": "排程資料讀取失敗，資料已保留未變動，請聯絡管理員"},
        status_code=500,
    )

@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    path = request.url.path
    for prefix, limits in _RATE_LIMITS.items():
        if path.startswith(prefix):
            key = f"rl:{prefix}:{_client_ip(request)}"
            if _is_rate_limited(key, limits["max"], limits["window"]):
                return JSONResponse(
                    {"error": "rate_limit_exceeded", "detail": "請求過於頻繁，請稍後再試"},
                    status_code=429,
                    headers={"Retry-After": str(limits["window"])},
                )
            break
    return await call_next(request)


# ---------------------------------------------------------------------------
# API key guard
# ---------------------------------------------------------------------------

_IS_PRODUCTION = os.getenv("ENV", "development") == "production"


@app.middleware("http")
async def api_key_middleware(request: Request, call_next):
    if request.method == "OPTIONS" or request.url.path in _PUBLIC_PATHS:
        return await call_next(request)
    expected = os.getenv("API_SECRET_KEY", "")
    if not expected:
        if _IS_PRODUCTION:
            return JSONResponse({"detail": "Server misconfiguration"}, status_code=500)
        return await call_next(request)
    if request.headers.get("X-Api-Key", "") != expected:
        return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    return await call_next(request)


# ---------------------------------------------------------------------------
# 請求大小上限（#644）
# ---------------------------------------------------------------------------
# 端點裡讀圖最多只讀 10 MB，但 multipart 解析會先把整包收進暫存檔；超過上限的
# 請求在這裡依 Content-Length 直接擋下。定義在其他 middleware 之後＝最先執行。

from app.api.uploads import MAX_REQUEST_BYTES  # noqa: E402


@app.middleware("http")
async def request_size_middleware(request: Request, call_next):
    length = request.headers.get("content-length")
    if length is not None:
        try:
            too_big = int(length) > MAX_REQUEST_BYTES
        except ValueError:
            return JSONResponse({"detail": "Content-Length 格式錯誤"}, status_code=400)
        if too_big:
            return JSONResponse({"detail": "請求過大，每張圖上限 10 MB、一次最多 3 張"}, status_code=413)
    return await call_next(request)


# ---------------------------------------------------------------------------
# CORS
# ---------------------------------------------------------------------------

_default_origins = [
    "http://localhost:3000",
    "http://localhost:3001",
    "http://localhost:3002",
    "http://127.0.0.1:3000",
]
_allowed_origins = [
    o.strip()
    for o in os.getenv("ALLOWED_ORIGINS", ",".join(_default_origins)).split(",")
    if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Api-Key"],
)

# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------

app.include_router(genesis.router,     prefix="/api/genesis",      tags=["Genesis Engine"])
app.include_router(image.router,       prefix="/api/image",        tags=["Image Generation"])
app.include_router(life_stream.router, prefix="/api/life-stream",  tags=["Life Stream"])
app.include_router(poc.router,         prefix="/api",              tags=["POC"])
app.include_router(auth.router,        prefix="/api/auth",         tags=["Auth"])
app.include_router(account.router,     prefix="/api/auth",         tags=["Auth"])
app.include_router(chat_sessions.router, prefix="/api",             tags=["Chat Sessions"])


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "service": "virtual-prism-api",
        "version": "0.1.0",
        "rate_limiter": _rate_limiter_backend(),
        "backup": backup_service.get_status(),
    }


@app.post("/api/admin/backup", dependencies=[Depends(require_admin)])
async def trigger_backup():
    """Manual on-demand backup (requires X-Admin-Key header)."""
    result = await asyncio.to_thread(backup_service.run_backup)
    if result == "ok":
        return {"status": "ok", **backup_service.get_status()}
    return JSONResponse({"status": "error", "detail": result}, status_code=500)


class QuotaAdjustRequest(BaseModel):
    email: str
    add: int = 0        # 加額度：posts_generated -= add（最低為 0）
    reset: bool = False # 歸零：posts_generated = 0


class ForceVerifyRequest(BaseModel):
    email: str


@app.post("/api/admin/force-verify", dependencies=[Depends(require_admin)])
def admin_force_verify(body: ForceVerifyRequest, response: Response):
    """Admin：強制驗證帳號並回傳 JWT（需要 X-Admin-Key header）"""
    from app.services import users_storage
    from app.api.auth import _create_token, _set_auth_cookie
    user = users_storage.get_user_by_email(body.email)
    if not user:
        return JSONResponse({"detail": f"User not found: {body.email}"}, status_code=404)
    user["email_verified"] = True
    user["verification_token"] = None
    users_storage.save_user(user)
    token = _create_token(user["uuid"])
    _set_auth_cookie(response, token)
    return {"message": f"{body.email} 已強制驗證", "uuid": user["uuid"]}

@app.post("/api/admin/quota/adjust", dependencies=[Depends(require_admin)])
def admin_quota_adjust(body: QuotaAdjustRequest):
    """Admin：調整用戶 quota（需要 X-Admin-Key header）"""
    from app.services import users_storage
    if not body.add and not body.reset:
        return JSONResponse({"detail": "add 或 reset 至少提供一個"}, status_code=400)
    user = users_storage.get_user_by_email(body.email)
    if not user:
        return JSONResponse({"detail": f"User not found: {body.email}"}, status_code=404)
    before = user.get("posts_generated", 0)
    if body.reset:
        user["posts_generated"] = 0
    elif body.add:
        user["posts_generated"] = max(0, before - body.add)
    users_storage.save_user(user)
    return {
        "email": body.email,
        "posts_generated_before": before,
        "posts_generated_after": user["posts_generated"],
    }
