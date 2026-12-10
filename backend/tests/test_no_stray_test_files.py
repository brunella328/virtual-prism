"""
守門測試 — 確保 tests/ 之外不存在 pytest 會收集的檔案

Sub-task: brunella328/my-first-business#609

為什麼需要這個：
`scripts/` 底下曾有三支人工探測腳本（`test_instantid_params.py`、
`test_instantid_quick.py`、`test_kontext_face.py`）以 `test_` 開頭、
內含 `test_*` 函式，正中 pytest 的預設收集規則。但它們不是測試：
會呼叫 Replicate 真的生圖花錢、需要 REPLICATE_API_TOKEN、打外部網路，
其中一支還有 `input()` 互動提示。

更糟的是它們一直沒被發現，因為兩層遮蔽剛好疊在一起：
  1. CI 跑 `pytest tests/ -q`，不收集 scripts/
  2. 裸跑 pytest 時，收集在第一個錯誤就中斷，遮住了其他檔案

這個測試讓同一類問題無法再無聲地回來：任何人往 tests/ 之外放一個
符合收集規則的檔名，這條就會紅，並指出該怎麼辦。
"""
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = BACKEND_ROOT / "tests"

# 不掃描的目錄（第三方套件、虛擬環境、版控內部）
SKIP_DIRS = {
    ".git", ".venv", "venv", "env", "node_modules",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "site-packages", "test_results",
}


def _is_pytest_collectable(name: str) -> bool:
    """pytest 的預設 python_files 規則：test_*.py 與 *_test.py"""
    if not name.endswith(".py"):
        return False
    return name.startswith("test_") or name.endswith("_test.py")


def _stray_files() -> list[Path]:
    stray = []
    for path in BACKEND_ROOT.rglob("*.py"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if TESTS_DIR in path.parents or path.parent == TESTS_DIR:
            continue
        if _is_pytest_collectable(path.name):
            stray.append(path)
    return stray


def test_no_pytest_collectable_files_outside_tests():
    """
    tests/ 之外不得有符合 pytest 收集規則的檔名。

    這類檔案通常是人工腳本，誤被當測試收集會：
      - 在 CI 或本機意外執行，可能花錢或打外部服務
      - 收集失敗時中斷整個 collection，遮住其他檔案的問題
    """
    stray = _stray_files()
    if stray:
        listing = "\n".join(f"  - {p.relative_to(BACKEND_ROOT)}" for p in sorted(stray))
        raise AssertionError(
            "以下檔案位於 tests/ 之外，卻符合 pytest 的收集規則：\n"
            f"{listing}\n\n"
            "它們會被 pytest 當成測試收集。若是人工腳本（會花錢、需要 token、\n"
            "打外部網路、或有互動提示），請改名脫離 test_*.py / *_test.py，\n"
            "例如 sweep_*.py 或 probe_*.py；若真的是測試，請移進 tests/。"
        )


def test_guard_actually_detects_stray_files(tmp_path, monkeypatch):
    """守門邏輯本身要有牙——驗證它真的抓得到。"""
    assert _is_pytest_collectable("test_foo.py")
    assert _is_pytest_collectable("foo_test.py")
    assert not _is_pytest_collectable("sweep_foo.py")
    assert not _is_pytest_collectable("probe_foo.py")
    assert not _is_pytest_collectable("test_foo.txt")
