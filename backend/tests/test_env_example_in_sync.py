"""
守門測試 — backend/.env.example 不得與程式實際讀取的環境變數脫節

Sub-task: brunella328/my-first-business#610

為什麼需要這個：
稽核時發現 .env.example 兩個方向都錯得很遠：

  讀得到卻完全沒文件記載：13 個，其中包含 JWT_SECRET_KEY
  文件有寫但程式完全不讀：15 個，多數是 f7789a0 移除 IG 整合後的殘留

JWT_SECRET_KEY 是最嚴重的一個：auth.py 未設定時會走不安全的預設值並只印
一行 warning，ENV=production 時則直接 RuntimeError 拒絕啟動。但它在兩份
.env.example 裡都不存在——新人照著範本建 .env，本機會默默跑在不安全的
預設密鑰上，要上 production 時才會崩，而且文件裡找不到這個變數該從哪來。

這個測試讓兩個方向都不能再無聲地漂移。
"""
import re
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
APP_DIR = BACKEND_ROOT / "app"
ENV_EXAMPLE = BACKEND_ROOT / ".env.example"

# os.getenv("X") / os.environ["X"] / os.environ.get("X")
ENV_READ_PATTERN = re.compile(
    r"""(?:os\.getenv\(\s*["']([A-Z][A-Z0-9_]*)["']"""
    r"""|os\.environ\.get\(\s*["']([A-Z][A-Z0-9_]*)["']"""
    r"""|os\.environ\[\s*["']([A-Z][A-Z0-9_]*)["']\s*\])""",
)

# 由執行環境／平台提供，不該要求寫進 .env.example
PLATFORM_PROVIDED = {
    "PORT",       # PaaS 注入
    "RAILWAY_PROJECT_ID",  # Railway 注入，用來判斷是否在 Railway 上（app/main.py 的 _client_ip_header）
    "PATH",
    "HOME",
    "PYTHONPATH",
}


def _vars_read_by_code() -> set[str]:
    found = set()
    for path in APP_DIR.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for match in ENV_READ_PATTERN.finditer(text):
            name = next(g for g in match.groups() if g)
            found.add(name)
    return found - PLATFORM_PROVIDED


def _vars_documented() -> set[str]:
    documented = set()
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            documented.add(line.split("=", 1)[0].strip())
    return documented


def test_env_example_exists():
    assert ENV_EXAMPLE.is_file(), f"{ENV_EXAMPLE} 不存在"


def test_every_var_read_by_code_is_documented():
    """
    程式讀得到的變數，.env.example 都要有。

    這是 JWT_SECRET_KEY 當初漏掉的方向，也是兩個方向裡較嚴重的那個:
    漏掉一個安全關鍵變數，新人不會知道要設定它。
    """
    missing = sorted(_vars_read_by_code() - _vars_documented())
    assert not missing, (
        "以下變數程式會讀取，但 backend/.env.example 沒有記載：\n"
        + "\n".join(f"  - {v}" for v in missing)
        + "\n\n請加進 backend/.env.example，並註明用途與預設值。"
    )


def test_no_documented_var_is_unused():
    """
    .env.example 列的變數，程式都要真的讀。

    否則會累積殘留（例如 IG 整合移除後留下的 INSTAGRAM_*），
    讓人以為設定了有用。
    """
    unused = sorted(_vars_documented() - _vars_read_by_code())
    assert not unused, (
        "以下變數在 backend/.env.example 有記載，但程式完全不讀：\n"
        + "\n".join(f"  - {v}" for v in unused)
        + "\n\n請從 backend/.env.example 移除，或確認程式是否該讀它。"
    )


def test_pattern_actually_matches_known_forms():
    """守門邏輯本身要有牙。"""
    sample = (
        'a = os.getenv("FOO_ONE", "x")\n'
        "b = os.environ.get('FOO_TWO')\n"
        'c = os.environ["FOO_THREE"]\n'
        'd = os.getenv("lowercase_ignored")\n'
    )
    names = {next(g for g in m.groups() if g) for m in ENV_READ_PATTERN.finditer(sample)}
    assert names == {"FOO_ONE", "FOO_TWO", "FOO_THREE"}


def test_jwt_secret_key_is_documented():
    """
    JWT_SECRET_KEY 必須出現在 .env.example。

    單獨為它寫一條：它是這次稽核裡唯一「漏掉會導致安全問題」的變數
    （未設定 → 不安全的預設密鑰；production → 拒絕啟動）。
    """
    assert "JWT_SECRET_KEY" in _vars_documented(), (
        "JWT_SECRET_KEY 不在 backend/.env.example。"
        "未設定時 auth.py 會走不安全的預設密鑰，production 則直接拒絕啟動。"
    )
