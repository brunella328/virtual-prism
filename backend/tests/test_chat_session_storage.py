"""
Unit tests — ChatSession model + chat_session_storage

Epic:     brunella328/virtual-prism#4（聊天發文）
Sub-task: brunella328/my-first-business#591

No external services needed — storage is redirected to tmp_path.
"""
import json
import uuid
from datetime import datetime

import pytest
from pydantic import ValidationError


@pytest.fixture
def tmp_sessions(tmp_path, monkeypatch):
    """Redirect chat-session DATA_DIR to a temp directory for each test."""
    import app.services.chat_session_storage as css
    target = tmp_path / "chat_sessions"
    monkeypatch.setattr(css, "DATA_DIR", target)
    return target


def _session(**overrides):
    from app.models.chat_session import ChatSession
    data = {
        "persona_id": "persona-1",
        "user_id": "user-uuid-1",
        "topic": "第一次創業失敗學到什麼",
        "questions": ["當時為什麼決定創業？", "最大的誤判是什麼？"],
        "answers": ["想證明自己做得到", "低估了現金流"],
    }
    data.update(overrides)
    return ChatSession(**data)


class TestChatSessionModel:

    def test_generated_id_is_a_uuid(self):
        session = _session()
        # Must not raise — storage validates ids against a UUID regex on load.
        assert uuid.UUID(session.id)

    def test_generated_id_is_lowercase(self):
        """load_session's regex only accepts lowercase hex."""
        session_id = _session().id
        assert session_id == session_id.lower()

    def test_default_status_is_questioning(self):
        assert _session().status == "questioning"

    def test_created_at_is_iso_format(self):
        # Raises ValueError if the stored string is not ISO 8601.
        assert datetime.fromisoformat(_session().created_at)

    def test_optional_fields_default_to_none(self):
        session = _session()
        assert session.draft_text is None
        assert session.error_message is None
        assert session.image_url is None

    def test_question_and_answer_lists_default_to_empty(self):
        from app.models.chat_session import ChatSession
        session = ChatSession(persona_id="p1", topic="話題")
        assert session.questions == []
        assert session.answers == []

    def test_each_session_gets_a_distinct_id(self):
        assert _session().id != _session().id

    @pytest.mark.parametrize("missing", ["persona_id", "topic"])
    def test_required_fields_are_enforced(self, missing):
        from app.models.chat_session import ChatSession
        data = {"persona_id": "p1", "topic": "話題"}
        del data[missing]
        with pytest.raises(ValidationError):
            ChatSession(**data)


class TestSaveAndLoad:

    def test_save_then_load_roundtrip(self, tmp_sessions):
        from app.services.chat_session_storage import save_session, load_session
        session = _session()
        save_session(session)
        assert load_session(session.id).model_dump() == session.model_dump()

    def test_save_creates_file_named_after_session_id(self, tmp_sessions):
        from app.services.chat_session_storage import save_session
        session = _session()
        save_session(session)
        assert (tmp_sessions / f"{session.id}.json").exists()

    def test_save_creates_directory_when_missing(self, tmp_sessions):
        from app.services.chat_session_storage import save_session
        assert not tmp_sessions.exists()
        save_session(_session())
        assert tmp_sessions.is_dir()

    def test_saved_file_is_valid_json(self, tmp_sessions):
        from app.services.chat_session_storage import save_session
        session = _session()
        save_session(session)
        data = json.loads((tmp_sessions / f"{session.id}.json").read_text(encoding="utf-8"))
        assert data["topic"] == session.topic
        assert data["questions"] == session.questions

    def test_chinese_is_stored_unescaped(self, tmp_sessions):
        """ensure_ascii=False — files stay human-readable."""
        from app.services.chat_session_storage import save_session
        session = _session(topic="深夜的台北街頭")
        save_session(session)
        raw = (tmp_sessions / f"{session.id}.json").read_text(encoding="utf-8")
        assert "深夜的台北街頭" in raw
        assert "\\u" not in raw

    def test_chinese_survives_roundtrip(self, tmp_sessions):
        from app.services.chat_session_storage import save_session, load_session
        session = _session(topic="為什麼我決定離職", draft_text="那天下午，我遞出了辭呈。")
        save_session(session)
        loaded = load_session(session.id)
        assert loaded.topic == "為什麼我決定離職"
        assert loaded.draft_text == "那天下午，我遞出了辭呈。"

    def test_load_nonexistent_session_raises_filenotfound(self, tmp_sessions):
        from app.services.chat_session_storage import load_session
        with pytest.raises(FileNotFoundError):
            load_session(str(uuid.uuid4()))


class TestSessionIdValidation:

    @pytest.mark.parametrize("bad_id", [
        "../../etc/passwd",
        "../secrets",
        "not-a-uuid",
        "",
        "abc",
        "12345678-1234-1234-1234-1234567890",          # too short
        "12345678-1234-1234-1234-1234567890abc",       # too long
        "12345678_1234_1234_1234_1234567890ab",        # wrong separators
        "ABCDEF12-1234-1234-1234-1234567890AB",        # uppercase is not accepted
        "12345678-1234-1234-1234-1234567890ab.json",   # extension appended
    ])
    def test_malformed_session_id_is_rejected(self, tmp_sessions, bad_id):
        from app.services.chat_session_storage import load_session
        with pytest.raises(ValueError):
            load_session(bad_id)

    def test_traversal_id_never_reads_a_file_outside_the_data_dir(self, tmp_sessions, tmp_path):
        """Validation must run before any filesystem access."""
        from app.services.chat_session_storage import load_session
        outside = tmp_path / "outside.json"
        outside.write_text('{"persona_id": "leaked", "topic": "leaked"}', encoding="utf-8")

        with pytest.raises(ValueError):
            load_session("../outside")

    def test_filenotfound_is_not_raised_for_malformed_ids(self, tmp_sessions):
        """A bad id is a validation error, not a missing-file error — the API maps both to 404,
        but the distinction matters: FileNotFoundError would mean the path was built and touched."""
        from app.services.chat_session_storage import load_session
        with pytest.raises(ValueError):
            load_session("../../etc/passwd")


class TestUpdateSession:

    def test_update_persists_new_draft_and_status(self, tmp_sessions):
        from app.services.chat_session_storage import save_session, load_session, update_session
        session = _session()
        save_session(session)

        session.draft_text = "整理好的長文草稿"
        session.status = "done"
        update_session(session)

        reloaded = load_session(session.id)
        assert reloaded.draft_text == "整理好的長文草稿"
        assert reloaded.status == "done"

    def test_update_overwrites_instead_of_adding_a_file(self, tmp_sessions):
        from app.services.chat_session_storage import save_session, update_session
        session = _session()
        save_session(session)
        session.status = "published"
        update_session(session)
        assert len(list(tmp_sessions.glob("*.json"))) == 1

    def test_update_keeps_the_original_id_and_created_at(self, tmp_sessions):
        from app.services.chat_session_storage import save_session, load_session, update_session
        session = _session()
        save_session(session)
        original_id, original_created_at = session.id, session.created_at

        session.answers.append("後來我重新開始")
        update_session(session)

        reloaded = load_session(original_id)
        assert reloaded.id == original_id
        assert reloaded.created_at == original_created_at
        assert reloaded.answers[-1] == "後來我重新開始"

    def test_sessions_are_isolated_from_each_other(self, tmp_sessions):
        from app.services.chat_session_storage import save_session, load_session
        first = _session(topic="話題 A")
        second = _session(topic="話題 B")
        save_session(first)
        save_session(second)
        assert load_session(first.id).topic == "話題 A"
        assert load_session(second.id).topic == "話題 B"
