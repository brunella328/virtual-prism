"""
requirements.txt 與程式實際 import 的套件要一致（my-first-business#638）

之前裝了 openai、sqlalchemy、asyncpg、pinecone-client、slowapi 五個從沒被
import 的套件（早期技術選型與舊限流方案留下的），每次部署都要裝、映像檔變大、
也多了漏洞來源。反過來，程式 import 了卻沒列在 requirements.txt 的套件，
只會在乾淨的部署環境才爆。
"""
import ast
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

# 套件名 → import 名（不一樣的才需要列）
IMPORT_NAME = {
    "pillow": "PIL",
    "pyjwt": "jwt",
    "python-dotenv": "dotenv",
}

# 沒有被 import、但執行時需要的套件，每一個都要寫原因
NOT_IMPORTED_BUT_NEEDED = {
    "uvicorn": "start.sh 用 uvicorn 啟動 app",
    "python-multipart": "FastAPI 解析 Form／File 上傳時需要",
}

# 程式 import 了、但由別的套件帶進來的模組
PROVIDED_BY_ANOTHER_PACKAGE = {
    "starlette": "fastapi",
}


def _requirements() -> dict:
    """套件名（小寫）→ extras 集合。"""
    reqs = {}
    for line in (BACKEND / "requirements.txt").read_text().splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        m = re.match(r"^([A-Za-z0-9_.-]+)(\[([^\]]+)\])?", line)
        assert m, f"看不懂這行 requirements：{line}"
        name = m.group(1).lower()
        extras = {e.strip() for e in (m.group(3) or "").split(",") if e.strip()}
        reqs.setdefault(name, set()).update(extras)
    return reqs


def _third_party_imports(*dirs: str) -> set:
    mods = set()
    for d in dirs:
        for path in (BACKEND / d).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    mods |= {a.name.split(".")[0] for a in node.names}
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    mods.add(node.module.split(".")[0])
    return {m for m in mods if m not in sys.stdlib_module_names and m not in ("app", "tests")}


def test_every_required_package_is_used():
    used = _third_party_imports("app", "scripts")
    unused = [
        name for name in _requirements()
        if IMPORT_NAME.get(name, name.replace("-", "_")) not in used
        and name not in NOT_IMPORTED_BUT_NEEDED
    ]
    assert not unused, f"requirements.txt 裡沒被程式 import 的套件：{unused}（真的要用就寫進 NOT_IMPORTED_BUT_NEEDED 並附原因）"


def test_every_imported_package_is_required():
    reqs = _requirements()
    provided = {IMPORT_NAME.get(name, name.replace("-", "_")) for name in reqs}
    missing = [
        m for m in _third_party_imports("app", "scripts")
        if m not in provided and PROVIDED_BY_ANOTHER_PACKAGE.get(m) not in reqs
    ]
    assert not missing, f"程式 import 了、卻沒列在 requirements.txt：{missing}"


def test_exceptions_are_still_real():
    """例外清單不能變成藏東西的地方：列進去的套件都要真的在 requirements.txt。"""
    reqs = _requirements()
    assert set(NOT_IMPORTED_BUT_NEEDED) <= set(reqs)
    assert "uvicorn" in (BACKEND / "start.sh").read_text()
    assert set(PROVIDED_BY_ANOTHER_PACKAGE.values()) <= set(reqs)


def test_email_validation_extra_is_installed():
    """EmailStr 需要 pydantic 的 email extra。"""
    assert "email" in _requirements().get("pydantic", set())


def test_removed_packages_stay_removed():
    reqs = _requirements()
    for name in ("openai", "sqlalchemy", "asyncpg", "pinecone-client", "slowapi"):
        assert name not in reqs, name


# ── 映像內的打包工具（my-first-business#639）────────────────────────────────

def _dockerfile_runs():
    return [line.strip() for line in (BACKEND / "Dockerfile").read_text().splitlines() if line.strip().startswith("RUN ")]


def test_image_upgrades_pip_and_setuptools_before_installing_requirements():
    """python:3.11-slim 自帶的 pip 24.0／setuptools 79.0.1 有已知漏洞。"""
    runs = _dockerfile_runs()
    install = next(i for i, r in enumerate(runs) if "-r requirements.txt" in r)
    upgrade = next((i for i, r in enumerate(runs) if "--upgrade" in r and "pip==" in r), None)
    assert upgrade is not None and upgrade < install, "要在安裝 requirements 之前升級 pip"
    line = runs[upgrade]
    for tool in ("pip", "setuptools"):
        m = re.search(rf"\b{tool}==(\d+)\.", line)
        assert m, f"{tool} 要釘版本"
        assert int(m.group(1)) >= {"pip": 26, "setuptools": 84}[tool], f"{tool} 版本退回有漏洞的舊版"
