"""
所有 JSON 儲存都是原子寫入（my-first-business#628、#630）

寫到一半失敗（程序被停掉、磁碟出錯），原檔必須完整、不留暫存檔，
暫存檔也不能被各模組的 glob("*.json") 掃到。
"""
import json
import os

import pytest

from app.models.chat_session import ChatSession
from app.models.persona import AppearanceFeatures, PersonaCard
from app.services import atomic_file
from app.services import chat_session_storage as cs
from app.services import persona_storage as ps
from app.services import schedule_storage as ss
from app.services import users_storage as us

PID = "ffffffff-ffff-4fff-8fff-ffffffffffff"


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    d = {name: tmp_path / name for name in ("users", "personas", "chat", "schedules")}
    for p in d.values():
        p.mkdir()
    monkeypatch.setattr(us, "STORAGE_DIR", d["users"])
    monkeypatch.setattr(ps, "STORAGE_DIR", d["personas"])
    monkeypatch.setattr(cs, "DATA_DIR", d["chat"])
    monkeypatch.setattr(ss, "STORAGE_DIR", d["schedules"])
    return d


def _persona(name="P"):
    return PersonaCard(
        id=PID, name=name, occupation="x", personality_tags=["a"], speech_pattern="s", values=["v"],
        weekly_lifestyle="w",
        appearance=AppearanceFeatures(facial_features="f", skin_tone="s", hair="h", body="b", style="s", image_prompt="p"),
    )


def _session(topic="t"):
    return ChatSession(id="11111111-1111-4111-8111-111111111111", persona_id=PID, topic=topic)


# 每種儲存：(寫第一版, 寫第二版, 檔案路徑, 讀回來比對用的值)
STORES = {
    "users": (
        lambda: us.save_user({"uuid": PID, "email": "a@example.com", "posts_generated": 1}),
        lambda: us.save_user({"uuid": PID, "email": "a@example.com", "posts_generated": 2}),
        lambda d: d["users"] / f"{PID}.json",
        lambda: us.get_user_by_uuid(PID)["posts_generated"],
    ),
    "personas": (
        lambda: ps.save_persona(PID, _persona("舊")),
        lambda: ps.save_persona(PID, _persona("新")),
        lambda d: d["personas"] / f"{PID}.json",
        lambda: ps.load_persona(PID).name,
    ),
    "chat_sessions": (
        lambda: cs.save_session(_session("舊")),
        lambda: cs.save_session(_session("新")),
        lambda d: d["chat"] / "11111111-1111-4111-8111-111111111111.json",
        lambda: cs.load_session("11111111-1111-4111-8111-111111111111").topic,
    ),
    "schedules": (
        lambda: ss.save_schedule(PID, [{"post_id": "a"}]),
        lambda: ss.save_schedule(PID, [{"post_id": "a"}, {"post_id": "b"}]),
        lambda d: d["schedules"] / f"{PID}.json",
        lambda: len(ss.load_schedule(PID)),
    ),
}


def _tmp_leftovers(d):
    return [p for folder in d.values() for p in folder.iterdir() if p.name.endswith(".tmp")]


@pytest.mark.parametrize("store", STORES)
def test_second_write_replaces_the_first(dirs, store):
    first, second, path, read = STORES[store]
    first()
    before = read()
    second()
    assert read() != before
    json.loads(path(dirs).read_text(encoding="utf-8"))
    assert _tmp_leftovers(dirs) == []


@pytest.mark.parametrize("fail_at", ["write", "fsync", "replace"])
@pytest.mark.parametrize("store", STORES)
def test_interrupted_write_keeps_the_old_file(dirs, store, fail_at, monkeypatch):
    first, second, path, read = STORES[store]
    first()
    before_text = path(dirs).read_text(encoding="utf-8")
    before = read()

    def crash(*args, **kwargs):
        raise OSError("process killed mid-write")

    if fail_at == "write":
        # 寫進暫存檔的途中就失敗
        real_fdopen = os.fdopen

        class HalfWriter:
            def __init__(self, f):
                self.f = f
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                self.f.close()
            def write(self, text):
                self.f.write(text[: len(text) // 2])
                raise OSError("process killed mid-write")
            def __getattr__(self, name):
                return getattr(self.f, name)

        monkeypatch.setattr(atomic_file.os, "fdopen", lambda *a, **k: HalfWriter(real_fdopen(*a, **k)))
    else:
        monkeypatch.setattr(atomic_file.os, fail_at, crash)

    with pytest.raises(OSError):
        second()
    assert path(dirs).read_text(encoding="utf-8") == before_text
    assert read() == before, "讀取函式也還讀得到舊值"
    assert _tmp_leftovers(dirs) == []


def test_reads_still_work_after_an_interrupted_write(dirs, monkeypatch):
    """原檔完整，讀取函式照樣讀得到舊值。"""
    for first, *_ in STORES.values():
        first()
    monkeypatch.setattr(atomic_file.os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("killed")))
    for _, second, _, _ in STORES.values():
        with pytest.raises(OSError):
            second()
    monkeypatch.setattr(atomic_file.os, "replace", os.replace)
    assert us.get_user_by_uuid(PID)["posts_generated"] == 1
    assert ps.load_persona(PID).name == "舊"
    assert cs.load_session("11111111-1111-4111-8111-111111111111").topic == "舊"
    assert len(ss.load_schedule(PID)) == 1


def test_login_scan_ignores_a_leftover_temp_file(dirs):
    """程序在 replace 之前被殺掉會留下暫存檔；登入時掃描所有使用者檔不能讀到它。"""
    us.save_user({"uuid": PID, "email": "a@example.com"})
    (dirs["users"] / f".{PID}.json.abc123.tmp").write_text('{"uuid": "x", "ema', encoding="utf-8")
    assert us.get_user_by_email("a@example.com")["uuid"] == PID
    assert us.get_user_by_email("nobody@example.com") is None


def test_persona_list_and_session_purge_ignore_leftover_temp_files(dirs):
    ps.save_persona(PID, _persona())
    (dirs["personas"] / f".{PID}.json.abc.tmp").write_text("{", encoding="utf-8")
    assert [p.id for p in ps.list_personas()] == [PID]

    (dirs["chat"] / ".x.json.abc.tmp").write_text("{", encoding="utf-8")
    assert cs.purge_expired_sessions(0) == 0
    assert (dirs["chat"] / ".x.json.abc.tmp").exists()


def test_temp_file_names_never_match_json_glob(dirs, monkeypatch):
    seen = []
    real = atomic_file.os.replace

    def spy(src, dst):
        seen.append(os.path.basename(src))
        return real(src, dst)

    monkeypatch.setattr(atomic_file.os, "replace", spy)
    for _, second, _, _ in STORES.values():
        second()
    assert len(seen) == 4
    assert all(name.startswith(".") and name.endswith(".tmp") for name in seen)


def test_unserialisable_data_leaves_the_file_untouched(dirs):
    us.save_user({"uuid": PID, "email": "a@example.com", "posts_generated": 1})
    path = dirs["users"] / f"{PID}.json"
    before = path.read_text(encoding="utf-8")
    with pytest.raises(TypeError):
        us.save_user({"uuid": PID, "email": "a@example.com", "bad": object()})
    assert path.read_text(encoding="utf-8") == before
    assert _tmp_leftovers(dirs) == []


def test_no_storage_module_writes_files_directly():
    """防止之後有人又用 open(path, "w") 直接覆寫。"""
    import pathlib
    import re
    services = pathlib.Path(atomic_file.__file__).parent
    offenders = []
    for f in services.glob("*.py"):
        if f.name == "atomic_file.py":
            continue
        text = f.read_text(encoding="utf-8")
        if re.search(r"""open\([^)]*['"]w['"]""", text) or ".write_text(" in text or "json.dump(" in text:
            offenders.append(f.name)
    assert offenders == [], f"這些模組直接覆寫檔案，請改用 atomic_file：{offenders}"
