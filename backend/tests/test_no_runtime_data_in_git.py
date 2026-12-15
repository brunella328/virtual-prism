"""
守門測試 — 執行期資料不能進版控

backend/data/（使用者、persona、排程）與 backend/backups/（data/ 的 tar.gz）
都是執行期產生的資料。backups/ 曾經沒被 .gitignore 擋住，備份排程一跑，
`git add -A` 就把整包 data/ 連同使用者資料一起提交了。

.gitignore 只擋得住「還沒被追蹤」的檔案；這裡直接問 git 目前追蹤了什麼。
"""
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_DIRS = ("backend/data", "backend/backups")


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True)


@pytest.fixture(scope="module", autouse=True)
def inside_a_git_checkout():
    if _git("rev-parse", "--is-inside-work-tree").stdout.strip() != "true":
        pytest.skip("不在 git checkout 裡（例如從原始碼壓縮檔執行）")


@pytest.mark.parametrize("directory", RUNTIME_DIRS)
def test_no_tracked_files_under_runtime_dirs(directory):
    tracked = _git("ls-files", "--", directory).stdout.split()
    assert not tracked, (
        f"{directory}/ 底下有檔案被 git 追蹤：{tracked[:5]}。"
        "這些是執行期資料，可能含使用者資料；用 `git rm --cached` 移出版控。"
    )


@pytest.mark.parametrize("directory", RUNTIME_DIRS)
def test_runtime_dirs_are_gitignored(directory):
    probe = f"{directory}/probe-file.json"
    result = _git("check-ignore", "-q", probe)
    assert result.returncode == 0, f"{directory}/ 沒有被 .gitignore 擋住"
