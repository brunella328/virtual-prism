"""
守門測試 — scripts/ 的探測腳本不得自行組 Replicate 請求

Sub-task: brunella328/my-first-business#612

為什麼需要這個：
探測腳本的價值完全建立在「它測的就是 production 實際跑的東西」。一旦腳本
自帶一份 endpoint 與 payload，service 層換模型或改參數時，它會悄悄繼續探測
舊的東西，給出誤導的結論——跑它比不跑更糟。

probe_kontext_face.py 原本就是這樣：它的 endpoint、headers、payload
（含 safety_tolerance=5）、429 retry、polling 全部是
comfyui_service.generate_image_kontext 的近乎逐行副本。已改為呼叫 service。

這個測試防止重複再長回來。
"""
import re
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BACKEND_ROOT / "scripts"

REPLICATE_HOST = re.compile(r"api\.replicate\.com")

# 唯一記錄在案的例外。
#
# probe_instantid_quick.py 探測的 InstantID 模型需要寫死的 version hash，
# 而 service 層沒有任何 InstantID 函式——generate_image_instantid 已於
# f7789a0 隨 IG 整合一起刪除（comfyui_service.py:8「InstantID 淘汰」）。
# 沒有東西可以呼叫，所以它的重複無法消除，除非讓已淘汰的模型復活。
#
# 這支已標註為淘汰。若日後它被刪除，下面的 test_exception_list_is_not_stale
# 會提醒把這個例外一併移除。
KNOWN_EXCEPTIONS = {"probe_instantid_quick.py"}


def _scripts_building_replicate_requests() -> set[str]:
    offenders = set()
    for path in SCRIPTS_DIR.glob("*.py"):
        if REPLICATE_HOST.search(path.read_text(encoding="utf-8")):
            offenders.add(path.name)
    return offenders


def test_no_new_script_builds_its_own_replicate_request():
    """
    探測腳本要透過 comfyui_service 生圖，不要自己組 Replicate 請求。

    否則 service 層一改，腳本會繼續測舊的東西而沒人發現。
    """
    offenders = sorted(_scripts_building_replicate_requests() - KNOWN_EXCEPTIONS)
    assert not offenders, (
        "以下 scripts/ 檔案自行組 Replicate 請求：\n"
        + "\n".join(f"  - {name}" for name in offenders)
        + "\n\n請改用 app.services.comfyui_service 的函式"
        "（generate_image / generate_image_kontext / generate_image_realism）。\n"
        "腳本自帶一份 endpoint 與 payload 時，service 層換模型或改參數後，\n"
        "它會悄悄繼續探測舊的東西，給出誤導的結論。\n"
        "真的無法走 service 層的話，請加進本測試的 KNOWN_EXCEPTIONS 並寫明原因。"
    )


def test_exception_list_is_not_stale():
    """例外清單裡的檔案若已不存在或已不再自組請求，就該把例外移除。"""
    for name in sorted(KNOWN_EXCEPTIONS):
        path = SCRIPTS_DIR / name
        assert path.is_file(), (
            f"{name} 已不存在，請從 KNOWN_EXCEPTIONS 移除這個例外"
        )
        assert REPLICATE_HOST.search(path.read_text(encoding="utf-8")), (
            f"{name} 已不再自組 Replicate 請求，請從 KNOWN_EXCEPTIONS 移除這個例外"
        )


def test_kontext_probe_goes_through_the_service():
    """
    針對 #612 實際修掉的那一支：它必須呼叫 service，而不是自組請求。
    """
    source = (SCRIPTS_DIR / "probe_kontext_face.py").read_text(encoding="utf-8")
    assert "from app.services.comfyui_service import generate_image_kontext" in source
    assert "generate_image_kontext(" in source
    assert not REPLICATE_HOST.search(source), "probe_kontext_face.py 又自組 Replicate 請求了"
    # 這些是先前重複的痕跡，不該回來
    for leftover in ("safety_tolerance", "KONTEXT_MAX_URL", "REPLICATE_BASE"):
        assert leftover not in source, f"probe_kontext_face.py 又出現重複的 {leftover}"
