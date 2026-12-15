"""
文件守門測試 — 文件不能描述不存在的東西

2026-12 盤點時，README 與 docs/ 還在描述 9 個月前就移除的 Instagram 發布
與自動回覆，admin 流程圖裡的端點幾乎全是虛構的，而已完成的聊天發文被標成
「即將推出」。原因很單純：沒有任何東西檢查文件。

這裡只檢查能機械驗證的事實，不檢查文筆：

1. 文件提到的每個 API 端點都必須是 FastAPI 實際註冊的路由
2. 文件裡的相對連結都必須指向存在的檔案
3. ARCHITECTURE.md 的流程目錄與 docs/flows/ 的檔案雙向一致，編號連續
"""
import re
from pathlib import Path

import pytest

from app.main import app

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = REPO_ROOT / "docs"
FLOWS_DIR = DOCS_DIR / "flows"

DOC_FILES = sorted(
    [REPO_ROOT / "README.md", *DOCS_DIR.glob("*.md"), *FLOWS_DIR.glob("*.mmd")]
)

_METHODS = "GET|POST|PATCH|PUT|DELETE"
_PATH_CHARS = r"[A-Za-z0-9_\-/:{}]"
# 「POST /api/foo/:id」——流程圖節點與內文都用這個寫法
_ENDPOINT_RE = re.compile(rf"\b({_METHODS})\s+(/{_PATH_CHARS}+)")
# 沒寫 method 的「/api/foo」。結尾帶 * 的（/api/admin/*）是泛指一組端點，
# 第二個 group 會抓到那顆 *，改成比對「至少有一條路由以它開頭」
_BARE_API_PATH_RE = re.compile(rf"(?<![\w.])(/api/{_PATH_CHARS}+)(\*)?")


def _normalize(path: str) -> str:
    """把 `:persona_id`（文件寫法）與 `{persona_id}`（FastAPI 寫法）都收斂成 `{}`。"""
    path = re.sub(r":[A-Za-z_]+", "{}", path)
    path = re.sub(r"\{[A-Za-z_]+\}", "{}", path)
    return path.rstrip("/") or "/"


def _registered_routes() -> set[tuple[str, str]]:
    routes = set()
    for route in app.routes:
        for method in getattr(route, "methods", None) or ():
            routes.add((method, _normalize(route.path)))
    return routes


def _rel(path: Path) -> str:
    return str(path.relative_to(REPO_ROOT))


REGISTERED = _registered_routes()
REGISTERED_PATHS = {path for _, path in REGISTERED}


class TestDocumentedEndpointsExist:
    def test_doc_files_were_found(self):
        """找不到文件時下面的檢查會空轉通過，先擋掉這種假綠。"""
        names = {_rel(p) for p in DOC_FILES}
        assert "README.md" in names
        assert "docs/ARCHITECTURE.md" in names
        assert any(n.endswith(".mmd") for n in names)

    def test_route_table_was_loaded(self):
        assert ("POST", "/api/chat-sessions") in REGISTERED
        assert ("GET", "/health") in REGISTERED

    @pytest.mark.parametrize("doc", DOC_FILES, ids=_rel)
    def test_every_method_and_path_is_a_real_route(self, doc):
        text = doc.read_text(encoding="utf-8")
        missing = sorted(
            {
                f"{method} {path}"
                for method, path in _ENDPOINT_RE.findall(text)
                if (method, _normalize(path)) not in REGISTERED
            }
        )
        assert not missing, (
            f"{_rel(doc)} 提到不存在的端點：{missing}。"
            "端點改名或移除時要同步改文件；文件寫錯就改文件。"
        )

    @pytest.mark.parametrize("doc", DOC_FILES, ids=_rel)
    def test_every_bare_api_path_is_a_real_route(self, doc):
        text = doc.read_text(encoding="utf-8")
        missing = set()
        for path, wildcard in _BARE_API_PATH_RE.findall(text):
            if wildcard:
                prefix = _normalize(path) + "/"
                if not any(route.startswith(prefix) for route in REGISTERED_PATHS):
                    missing.add(path + "*")
            elif _normalize(path) not in REGISTERED_PATHS:
                missing.add(path)
        assert not missing, f"{_rel(doc)} 提到不存在的 API 路徑：{sorted(missing)}"

    def test_docs_mention_at_least_the_core_endpoints(self):
        """確認 regex 真的有抓到東西，不是因為什麼都沒比對到才通過。"""
        found = set()
        for doc in DOC_FILES:
            for method, path in _ENDPOINT_RE.findall(doc.read_text(encoding="utf-8")):
                found.add((method, _normalize(path)))
        assert len(found) >= 20
        assert ("POST", "/api/chat-sessions/{}/publish") in found


class TestDocLinksResolve:
    _LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")

    @pytest.mark.parametrize(
        "doc", [p for p in DOC_FILES if p.suffix == ".md"], ids=_rel
    )
    def test_relative_links_point_at_existing_files(self, doc):
        broken = []
        for target in self._LINK_RE.findall(doc.read_text(encoding="utf-8")):
            if re.match(r"[a-z]+://|mailto:|#", target):
                continue
            file_part = target.split("#", 1)[0]
            if not (doc.parent / file_part).exists():
                broken.append(target)
        assert not broken, f"{_rel(doc)} 有失效的連結：{broken}"


class TestFlowCatalogue:
    def _flow_files(self) -> list[str]:
        return sorted(p.name for p in FLOWS_DIR.glob("*.mmd"))

    def _catalogued(self) -> list[str]:
        text = (DOCS_DIR / "ARCHITECTURE.md").read_text(encoding="utf-8")
        return sorted(set(re.findall(r"\(flows/([^)]+\.mmd)\)", text)))

    def test_every_flow_file_is_listed_in_architecture_md(self):
        unlisted = set(self._flow_files()) - set(self._catalogued())
        assert not unlisted, f"docs/flows/ 有檔案沒列進 ARCHITECTURE.md 的流程目錄：{sorted(unlisted)}"

    def test_every_catalogue_entry_has_a_flow_file(self):
        ghosts = set(self._catalogued()) - set(self._flow_files())
        assert not ghosts, f"ARCHITECTURE.md 流程目錄列了不存在的檔案：{sorted(ghosts)}"

    def test_flow_numbers_are_contiguous_from_01(self):
        numbers = [int(name.split("-", 1)[0]) for name in self._flow_files()]
        assert numbers == list(range(1, len(numbers) + 1)), (
            f"流程圖編號要從 01 連續編到 {len(numbers):02d}，目前是 {numbers}"
        )
