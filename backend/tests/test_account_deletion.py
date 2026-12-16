"""
使用者自行刪除帳號與資料（my-first-business#642）

之前只能請 admin 手動處理。刪除要再輸入一次密碼（被偷走的 cookie 不能直接刪
帳號）；帳號、Persona、排程、聊天 session、Cloudinary 圖片一併刪除，
其他帳號完全不受影響。
"""
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import bcrypt
import pytest
from fastapi.testclient import TestClient

from app.api import auth
from app.main import app
from app.services import (account_deletion, chat_session_storage, cloudinary_service,
                          persona_storage, schedule_storage, users_storage)
from app.services.rate_limiter import _rate_store

CLOUD = "test_cloud"   # conftest 設的 CLOUDINARY_CLOUD_NAME
PW = "Delete-me-passw0rd"


def img(path):
    return f"https://res.cloudinary.com/{CLOUD}/image/upload/v1700000000/{path}.jpg"


@pytest.fixture(autouse=True)
def stores(tmp_path, monkeypatch):
    for name in ("users", "personas", "schedules", "chat_sessions"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(users_storage, "STORAGE_DIR", tmp_path / "users")
    monkeypatch.setattr(persona_storage, "STORAGE_DIR", tmp_path / "personas")
    monkeypatch.setattr(schedule_storage, "STORAGE_DIR", tmp_path / "schedules")
    monkeypatch.setattr(chat_session_storage, "DATA_DIR", tmp_path / "chat_sessions")
    monkeypatch.setattr(cloudinary_service, "CLOUDINARY_CLOUD_NAME", CLOUD)
    monkeypatch.setenv("API_SECRET_KEY", "")
    _rate_store.clear()
    yield tmp_path
    _rate_store.clear()


@pytest.fixture
def destroy():
    with patch.object(cloudinary_service, "destroy_image", new=AsyncMock(return_value=True)) as d:
        yield d


def make_account(email, tag):
    """建一個有完整資料的帳號；tag 讓每個帳號的圖片網址不同。"""
    user = users_storage.create_user(email, bcrypt.hashpw(PW.encode(), bcrypt.gensalt()).decode())
    user["email_verified"] = True
    users_storage.save_user(user)
    uid = user["uuid"]
    persona_storage.STORAGE_DIR.joinpath(f"{uid}.json").write_text(json.dumps({
        "id": uid, "name": "P", "reference_face_url": img(f"virtual_prism/faces/{tag}"),
        "chat_style_image": "https://example.com/not-ours.jpg",
        "example_post": {"image_url": img(f"virtual_prism/{uid}/example")},
    }))
    schedule_storage.save_schedule(uid, [
        {"post_id": f"{tag}-1", "day": 1, "image_url": img(f"virtual_prism/{uid}/post1")},
        {"post_id": f"{tag}-2", "day": 2, "image_url": f"https://res.cloudinary.com/{CLOUD}/image/upload/c_fill,w_400/v1/virtual_prism/{uid}/post2.png",
         "reference_image_url": img(f"virtual_prism/refs/{tag}")},
    ])
    for sid, data in [("11111111-1111-4111-8111-%012d" % abs(hash(tag) % 10**12), {"user_id": uid, "persona_id": uid}),
                      ("22222222-2222-4222-8222-%012d" % abs(hash(tag) % 10**12), {"user_id": None, "persona_id": uid})]:
        chat_session_storage.DATA_DIR.joinpath(f"{sid}.json").write_text(json.dumps({
            "id": sid, "topic": "t", "image_url": img(f"virtual_prism/chat/{tag}-{sid[:4]}"), **data}))
    return user


def client_for(user):
    c = TestClient(app, raise_server_exceptions=False)
    c.cookies.set("token", auth._create_token(user["uuid"]))
    return c


def delete(c, password=PW):
    return c.post("/api/auth/delete-account", json={"password": password})


def files_of(uid, root):
    found = []
    for p in root.rglob("*.json"):
        if uid in p.name or uid in p.read_text():
            found.append(p)
    return found


# ── 刪除 ───────────────────────────────────────────────────────────────────

def test_deletes_everything_the_account_owns(stores, destroy):
    me = make_account("me@example.com", "me")
    r = delete(client_for(me))
    assert r.status_code == 200
    assert files_of(me["uuid"], stores) == []


def test_other_accounts_are_untouched(stores, destroy):
    me, other = make_account("me@example.com", "me"), make_account("other@example.com", "other")
    before = {p: p.read_text() for p in files_of(other["uuid"], stores)}
    assert len(before) == 5   # 帳號、Persona、排程、2 個聊天
    delete(client_for(me))
    assert {p: p.read_text() for p in files_of(other["uuid"], stores)} == before
    assert client_for(other).get("/api/auth/me").status_code == 200


def test_deletes_exactly_this_accounts_cloudinary_images(destroy):
    me = make_account("me@example.com", "me")
    other = make_account("other@example.com", "other")
    r = delete(client_for(me))
    ids = {c.args[0] for c in destroy.await_args_list}
    uid = me["uuid"]
    assert ids == {
        "virtual_prism/faces/me", f"virtual_prism/{uid}/example", f"virtual_prism/{uid}/post1",
        f"virtual_prism/{uid}/post2", "virtual_prism/refs/me",
    } | {i for i in ids if i.startswith("virtual_prism/chat/me-")}
    assert len([i for i in ids if i.startswith("virtual_prism/chat/me-")]) == 2
    assert not any(other["uuid"] in i or i.endswith("/other") or "/other-" in i for i in ids)
    assert r.json()["images_deleted"] == len(ids) == 7
    assert r.json()["images_failed"] == 0


def test_old_sessions_stop_working_and_cookie_is_cleared(destroy):
    me = make_account("me@example.com", "me")
    c = client_for(me)
    stolen = auth._create_token(me["uuid"])
    r = delete(c)
    assert "token=" in r.headers["set-cookie"]
    t = TestClient(app, raise_server_exceptions=False)
    t.cookies.set("token", stolen)
    assert t.get("/api/auth/me").status_code == 401


def test_same_email_can_register_again(destroy):
    me = make_account("me@example.com", "me")
    delete(client_for(me))
    r = TestClient(app).post("/api/auth/register", json={"email": "me@example.com", "password": "Brand-new-passw0rd"})
    assert r.status_code == 201
    assert users_storage.get_user_by_email("me@example.com")["uuid"] != me["uuid"]


# ── 不刪 ───────────────────────────────────────────────────────────────────

def test_wrong_password_deletes_nothing(stores, destroy):
    me = make_account("me@example.com", "me")
    before = {p: p.read_text() for p in files_of(me["uuid"], stores)}
    r = delete(client_for(me), "wrong-password")
    assert r.status_code == 403
    assert "密碼錯誤" in r.json()["detail"]
    assert {p: p.read_text() for p in files_of(me["uuid"], stores)} == before
    destroy.assert_not_awaited()


def test_requires_login(destroy):
    make_account("me@example.com", "me")
    r = TestClient(app, raise_server_exceptions=False).post("/api/auth/delete-account", json={"password": PW})
    assert r.status_code == 401
    destroy.assert_not_awaited()


def test_cannot_delete_someone_else_with_your_own_password(stores, destroy):
    """刪的永遠是登入者自己；body 沒有可以指定對象的欄位。"""
    me, other = make_account("me@example.com", "me"), make_account("other@example.com", "other")
    r = client_for(me).post("/api/auth/delete-account", json={"password": PW, "uuid": other["uuid"], "email": "other@example.com"})
    assert r.status_code == 200
    assert users_storage.get_user_by_uuid(other["uuid"]) is not None
    assert users_storage.get_user_by_uuid(me["uuid"]) is None


def test_password_guessing_is_rate_limited(destroy):
    me = make_account("me@example.com", "me")
    c = client_for(me)
    codes = [delete(c, f"guess-{i}").status_code for i in range(6)]
    assert codes == [403] * 5 + [429]
    assert delete(c).status_code == 429, "被限流時連正確密碼也先擋下"
    assert users_storage.get_user_by_uuid(me["uuid"]) is not None


# ── 失敗與重試 ─────────────────────────────────────────────────────────────

def test_cloudinary_failure_does_not_block_deletion(stores):
    me = make_account("me@example.com", "me")
    with patch.object(cloudinary_service, "destroy_image", new=AsyncMock(side_effect=RuntimeError("cloudinary down"))):
        r = delete(client_for(me))
    assert r.status_code == 200
    assert r.json()["images_deleted"] == 0 and r.json()["images_failed"] == 7
    assert files_of(me["uuid"], stores) == []


def test_partial_failure_keeps_the_account_so_it_can_be_retried(stores, destroy):
    """帳號檔最後才刪：中途失敗時還能用同一組帳密重試。"""
    me = make_account("me@example.com", "me")
    c = client_for(me)
    with patch.object(persona_storage, "delete_persona", side_effect=OSError("disk error")):
        assert delete(c).status_code == 500
    assert users_storage.get_user_by_uuid(me["uuid"]) is not None
    assert delete(c).status_code == 200
    assert files_of(me["uuid"], stores) == []


def test_deleting_an_account_with_no_data_works(destroy):
    user = users_storage.create_user("bare@example.com", bcrypt.hashpw(PW.encode(), bcrypt.gensalt()).decode())
    r = delete(client_for(user))
    assert r.status_code == 200
    assert r.json()["images_deleted"] == 0
    destroy.assert_not_awaited()


def test_unreadable_chat_session_files_are_left_alone(stores, destroy):
    me = make_account("me@example.com", "me")
    junk = chat_session_storage.DATA_DIR / "33333333-3333-4333-8333-333333333333.json"
    junk.write_text("{not json")
    assert delete(client_for(me)).status_code == 200
    assert junk.read_text() == "{not json"


# ── 圖片網址解析 ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url, expected", [
    (f"https://res.cloudinary.com/{CLOUD}/image/upload/v1712345678/virtual_prism/abc/x.jpg", "virtual_prism/abc/x"),
    (f"https://res.cloudinary.com/{CLOUD}/image/upload/virtual_prism/refs/y.png", "virtual_prism/refs/y"),
    (f"https://res.cloudinary.com/{CLOUD}/image/upload/c_fill,w_400,h_400/v1/a/b.webp", "a/b"),
    (f"https://res.cloudinary.com/{CLOUD}/image/upload/f_auto/q_auto/v9/a/b.jpg?_a=xyz", "a/b"),
    (f"http://res.cloudinary.com/{CLOUD}/image/upload/v1/solo.jpg", "solo"),
    ("https://res.cloudinary.com/someone-else/image/upload/v1/virtual_prism/x.jpg", None),
    ("https://replicate.delivery/pbxt/abc/out.png", None),
    ("https://example.com/res.cloudinary.com/test_cloud/image/upload/v1/x.jpg", None),
    ("not a url", None),
])
def test_public_id_from_url(url, expected):
    assert account_deletion.public_id_from_url(url, CLOUD) == expected


def test_no_cloud_configured_means_no_image_deletion():
    assert account_deletion.public_id_from_url(img("x"), "") is None


@pytest.mark.asyncio
async def test_destroy_image_signs_the_request(monkeypatch):
    monkeypatch.setattr(cloudinary_service, "CLOUDINARY_API_KEY", "k")
    monkeypatch.setattr(cloudinary_service, "CLOUDINARY_API_SECRET", "s")
    sent = {}

    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, data):
            sent.update(url=url, data=data)
            import httpx
            return httpx.Response(200, json={"result": "not found"})

    monkeypatch.setattr(cloudinary_service.httpx, "AsyncClient", FakeClient)
    assert await cloudinary_service.destroy_image("virtual_prism/a") is True
    assert sent["url"] == f"https://api.cloudinary.com/v1_1/{CLOUD}/image/destroy"
    d = sent["data"]
    assert d["public_id"] == "virtual_prism/a"
    assert d["signature"] == cloudinary_service._make_signature({"public_id": "virtual_prism/a", "timestamp": d["timestamp"]}, "s")
