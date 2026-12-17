"""
Tests — Chat Sessions API (chat_post / 聊天發文)

Epic:     brunella328/virtual-prism#4
Sub-task: brunella328/my-first-business#592

Target: app/api/chat_sessions.py — the module main.py actually registers.
No network: the Anthropic client is patched in every test that would call it.
"""
import asyncio
import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_current_user
from app.main import app

client = TestClient(app)

CURRENT_USER = {"uuid": "user-uuid-1", "email": "owner@example.com"}
OTHER_USER_UUID = "user-uuid-2"


# ── fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def as_logged_in_user():
    """Override the cookie-JWT dependency with a fixed user."""
    app.dependency_overrides[get_current_user] = lambda: CURRENT_USER
    yield CURRENT_USER
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
def tmp_sessions(tmp_path, monkeypatch):
    """Redirect chat-session storage to a temp dir and disable the API-key gate."""
    import app.services.chat_session_storage as css
    monkeypatch.setattr(css, "DATA_DIR", tmp_path / "chat_sessions")
    monkeypatch.delenv("API_SECRET_KEY", raising=False)
    return tmp_path / "chat_sessions"


@pytest.fixture
def tmp_schedules(tmp_path, monkeypatch):
    import app.services.schedule_storage as ss
    target = tmp_path / "schedules"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ss, "STORAGE_DIR", target)
    return target


# ── helpers ───────────────────────────────────────────────────────────────────

def _claude_reply(text: str):
    """Minimal stand-in for an Anthropic Message."""
    block = MagicMock()
    block.text = text
    response = MagicMock()
    response.content = [block]
    return response


def _patch_claude(**kwargs):
    """Patch the module-level async Anthropic client's create() call."""
    return patch(
        "app.api.chat_sessions.client_anthropic.messages.create",
        new=AsyncMock(**kwargs),
    )


def _rate_limit_error():
    return anthropic.RateLimitError(
        "rate limited",
        response=httpx.Response(
            429, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages")
        ),
        body=None,
    )


def _no_background_synthesize():
    """Keep the endpoint from kicking off a real background synthesis."""
    async def _noop(session_id, attempt=None):
        return None
    return patch("app.api.chat_sessions._do_synthesize", new=_noop)


def _store(**overrides):
    """Persist a ChatSession owned by CURRENT_USER and return it."""
    from app.models.chat_session import ChatSession
    from app.services.chat_session_storage import save_session

    data = {
        "persona_id": "persona-1",
        "user_id": CURRENT_USER["uuid"],
        "topic": "第一次創業失敗學到什麼",
        "questions": ["當時為什麼決定創業？", "最大的誤判是什麼？"],
        "answers": ["想證明自己做得到", "低估了現金流"],
    }
    data.update(overrides)
    session = ChatSession(**data)
    save_session(session)
    return session


def _reload(session_id: str):
    from app.services.chat_session_storage import load_session
    return load_session(session_id)


# ── T1: create session + question generation ──────────────────────────────────

class TestCreateChatSession:

    def test_returns_session_id_and_questions(self, as_logged_in_user, tmp_sessions):
        questions = ["為什麼決定創業？", "最難的時刻是什麼？", "你會給當年的自己什麼建議？"]
        with _patch_claude(return_value=_claude_reply(json.dumps(questions, ensure_ascii=False))):
            res = client.post(
                "/api/chat-sessions",
                json={"persona_id": CURRENT_USER["uuid"], "topic": "創業那年"},
            )

        assert res.status_code == 200
        body = res.json()
        assert body["questions"] == questions
        assert uuid.UUID(body["session_id"])

    def test_persists_the_session(self, as_logged_in_user, tmp_sessions):
        with _patch_claude(return_value=_claude_reply('["Q1", "Q2"]')):
            res = client.post(
                "/api/chat-sessions",
                json={"persona_id": CURRENT_USER["uuid"], "topic": "  創業那年  "},
            )

        session = _reload(res.json()["session_id"])
        assert session.persona_id == CURRENT_USER["uuid"]
        assert session.topic == "創業那年"            # trimmed
        assert session.user_id == CURRENT_USER["uuid"]
        assert session.questions == ["Q1", "Q2"]
        assert session.status == "questioning"

    def test_prompt_contains_the_topic(self, as_logged_in_user, tmp_sessions):
        mock = AsyncMock(return_value=_claude_reply('["Q1"]'))
        with patch("app.api.chat_sessions.client_anthropic.messages.create", new=mock):
            client.post(
                "/api/chat-sessions",
                json={"persona_id": CURRENT_USER["uuid"], "topic": "深夜的台北街頭"},
            )
        prompt = mock.await_args.kwargs["messages"][0]["content"]
        assert "深夜的台北街頭" in prompt

    @pytest.mark.parametrize("payload", [
        {"persona_id": CURRENT_USER["uuid"], "topic": ""},
        {"persona_id": CURRENT_USER["uuid"], "topic": "   "},
    ])
    def test_blank_topic_is_rejected(self, as_logged_in_user, tmp_sessions, payload):
        with _patch_claude(return_value=_claude_reply('["Q1"]')) as mock:
            res = client.post("/api/chat-sessions", json=payload)
        assert res.status_code == 400
        mock.assert_not_awaited()      # no tokens burned on invalid input

    @pytest.mark.parametrize("payload", [
        {"persona_id": "", "topic": "創業那年"},
        {"persona_id": "   ", "topic": "創業那年"},
    ])
    def test_blank_persona_id_is_rejected(self, as_logged_in_user, tmp_sessions, payload):
        with _patch_claude(return_value=_claude_reply('["Q1"]')) as mock:
            res = client.post("/api/chat-sessions", json=payload)
        assert res.status_code == 400
        mock.assert_not_awaited()

    def test_json_wrapped_in_prose_is_still_parsed(self, as_logged_in_user, tmp_sessions):
        """Claude sometimes adds a preamble — the regex fallback must recover the array."""
        raw = '好的，以下是問題：\n["為什麼創業？", "學到什麼？"]\n希望有幫助！'
        with _patch_claude(return_value=_claude_reply(raw)):
            res = client.post(
                "/api/chat-sessions",
                json={"persona_id": CURRENT_USER["uuid"], "topic": "創業那年"},
            )
        assert res.status_code == 200
        assert res.json()["questions"] == ["為什麼創業？", "學到什麼？"]

    def test_blank_and_non_string_questions_are_filtered_out(self, as_logged_in_user, tmp_sessions):
        raw = json.dumps(["好問題", "", "   ", 42, None, "另一個好問題"], ensure_ascii=False)
        with _patch_claude(return_value=_claude_reply(raw)):
            res = client.post(
                "/api/chat-sessions",
                json={"persona_id": CURRENT_USER["uuid"], "topic": "創業那年"},
            )
        assert res.status_code == 200
        assert res.json()["questions"] == ["好問題", "另一個好問題"]

    def test_array_wrapped_in_an_object_is_recovered(self, as_logged_in_user, tmp_sessions):
        """json.loads gives a dict, the isinstance guard rejects it, and the regex
        fallback still pulls the array out."""
        with _patch_claude(return_value=_claude_reply('{"questions": ["Q1", "Q2"]}')):
            res = client.post(
                "/api/chat-sessions",
                json={"persona_id": CURRENT_USER["uuid"], "topic": "創業那年"},
            )
        assert res.status_code == 200
        assert res.json()["questions"] == ["Q1", "Q2"]

    @pytest.mark.parametrize("raw", [
        "抱歉，我無法回答這個問題。",
        "[]",
        '["", "   "]',                # array of blanks
        '{"questions": []}',          # object wrapping an empty array
    ])
    def test_unparseable_reply_returns_parse_error(self, as_logged_in_user, tmp_sessions, raw):
        with _patch_claude(return_value=_claude_reply(raw)):
            res = client.post(
                "/api/chat-sessions",
                json={"persona_id": CURRENT_USER["uuid"], "topic": "創業那年"},
            )
        assert res.status_code == 500
        assert res.json()["detail"]["error"] == "PARSE_ERROR"

    def test_rate_limit_is_surfaced_as_429(self, as_logged_in_user, tmp_sessions):
        with _patch_claude(side_effect=_rate_limit_error()):
            res = client.post(
                "/api/chat-sessions",
                json={"persona_id": CURRENT_USER["uuid"], "topic": "創業那年"},
            )
        assert res.status_code == 429
        assert res.json()["detail"]["error"] == "API_RATE_LIMIT"

    def test_unexpected_claude_failure_returns_claude_error(self, as_logged_in_user, tmp_sessions):
        with _patch_claude(side_effect=RuntimeError("boom")):
            res = client.post(
                "/api/chat-sessions",
                json={"persona_id": CURRENT_USER["uuid"], "topic": "創業那年"},
            )
        assert res.status_code == 500
        assert res.json()["detail"]["error"] == "CLAUDE_ERROR"

    def test_claude_error_message_is_not_leaked_to_the_client(self, as_logged_in_user, tmp_sessions):
        with _patch_claude(side_effect=RuntimeError("sk-ant-secret-key-in-trace")):
            res = client.post(
                "/api/chat-sessions",
                json={"persona_id": CURRENT_USER["uuid"], "topic": "創業那年"},
            )
        assert "sk-ant-secret" not in res.text


class TestAuthenticationRequired:
    """No dependency override here — the real cookie-JWT check must reject."""

    def test_create_requires_login(self, tmp_sessions):
        res = client.post("/api/chat-sessions", json={"persona_id": CURRENT_USER["uuid"], "topic": "創業那年"})
        assert res.status_code == 401

    def test_get_requires_login(self, tmp_sessions):
        res = client.get(f"/api/chat-sessions/{uuid.uuid4()}")
        assert res.status_code == 401

    def test_answer_requires_login(self, tmp_sessions):
        res = client.post(
            f"/api/chat-sessions/{uuid.uuid4()}/answer",
            json={"question_index": 0, "answer": "a"},
        )
        assert res.status_code == 401

    def test_synthesize_requires_login(self, tmp_sessions):
        res = client.post(f"/api/chat-sessions/{uuid.uuid4()}/synthesize")
        assert res.status_code == 401

    def test_publish_requires_login(self, tmp_sessions):
        res = client.post(
            f"/api/chat-sessions/{uuid.uuid4()}/publish",
            json={"final_text": "x", "scheduled_at": "2026-12-20T10:00:00"},
        )
        assert res.status_code == 401


# ── GET session ───────────────────────────────────────────────────────────────

class TestGetChatSession:

    def test_returns_the_stored_session(self, as_logged_in_user, tmp_sessions):
        session = _store()
        res = client.get(f"/api/chat-sessions/{session.id}")
        assert res.status_code == 200
        body = res.json()
        assert body["id"] == session.id
        assert body["topic"] == session.topic
        assert body["questions"] == session.questions

    def test_missing_session_returns_404(self, as_logged_in_user, tmp_sessions):
        res = client.get(f"/api/chat-sessions/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_malformed_session_id_returns_404(self, as_logged_in_user, tmp_sessions):
        res = client.get("/api/chat-sessions/not-a-uuid")
        assert res.status_code == 404

    def test_another_users_session_returns_403(self, as_logged_in_user, tmp_sessions):
        session = _store(user_id=OTHER_USER_UUID)
        res = client.get(f"/api/chat-sessions/{session.id}")
        assert res.status_code == 403

    def test_session_without_owner_is_not_readable(self, as_logged_in_user, tmp_sessions):
        """A session with no owner belongs to nobody — any logged-in user could otherwise read it."""
        session = _store(user_id=None)
        res = client.get(f"/api/chat-sessions/{session.id}")
        assert res.status_code == 403


# ── T2: answers ───────────────────────────────────────────────────────────────

class TestSubmitAnswer:

    def test_stores_the_answer_at_the_given_index(self, as_logged_in_user, tmp_sessions):
        session = _store(answers=[])
        res = client.post(
            f"/api/chat-sessions/{session.id}/answer",
            json={"question_index": 0, "answer": "因為不想再替別人圓夢"},
        )
        assert res.status_code == 200
        assert _reload(session.id).answers[0] == "因為不想再替別人圓夢"

    def test_overwrites_a_previous_answer(self, as_logged_in_user, tmp_sessions):
        session = _store()
        client.post(
            f"/api/chat-sessions/{session.id}/answer",
            json={"question_index": 0, "answer": "改過的答案"},
        )
        assert _reload(session.id).answers[0] == "改過的答案"

    def test_skipping_ahead_pads_earlier_slots_with_blanks(self, as_logged_in_user, tmp_sessions):
        session = _store(answers=[])
        res = client.post(
            f"/api/chat-sessions/{session.id}/answer",
            json={"question_index": 2, "answer": "第三題的答案"},
        )
        answers = _reload(session.id).answers
        assert answers == ["", "", "第三題的答案"]
        assert res.json()["total_answered"] == 1

    def test_reports_progress_counts(self, as_logged_in_user, tmp_sessions):
        session = _store(answers=[])
        client.post(
            f"/api/chat-sessions/{session.id}/answer",
            json={"question_index": 0, "answer": "A1"},
        )
        res = client.post(
            f"/api/chat-sessions/{session.id}/answer",
            json={"question_index": 1, "answer": "A2"},
        )
        body = res.json()
        assert body["total_answered"] == 2
        assert body["total_questions"] == 2
        assert body["question_index"] == 1

    def test_blank_answers_do_not_count_as_answered(self, as_logged_in_user, tmp_sessions):
        session = _store(answers=[])
        res = client.post(
            f"/api/chat-sessions/{session.id}/answer",
            json={"question_index": 0, "answer": ""},
        )
        assert res.json()["total_answered"] == 0

    def test_missing_session_returns_404(self, as_logged_in_user, tmp_sessions):
        res = client.post(
            f"/api/chat-sessions/{uuid.uuid4()}/answer",
            json={"question_index": 0, "answer": "a"},
        )
        assert res.status_code == 404

    def test_another_users_session_returns_403(self, as_logged_in_user, tmp_sessions):
        session = _store(user_id=OTHER_USER_UUID)
        res = client.post(
            f"/api/chat-sessions/{session.id}/answer",
            json={"question_index": 0, "answer": "a"},
        )
        assert res.status_code == 403
        assert _reload(session.id).answers[0] != "a"


# ── T3: synthesize ────────────────────────────────────────────────────────────

class TestSynthesizeEndpoint:

    def test_accepts_and_marks_session_synthesizing(self, as_logged_in_user, tmp_sessions):
        session = _store()
        with _no_background_synthesize():
            res = client.post(f"/api/chat-sessions/{session.id}/synthesize")
        assert res.status_code == 202
        assert res.json()["status"] == "synthesizing"
        assert _reload(session.id).status == "synthesizing"

    def test_can_be_retried_after_a_finished_draft(self, as_logged_in_user, tmp_sessions):
        session = _store(status="done", draft_text="舊草稿")
        with _no_background_synthesize():
            res = client.post(f"/api/chat-sessions/{session.id}/synthesize")
        assert res.status_code == 202

    @pytest.mark.parametrize("status", ["published"])
    def test_rejects_sessions_in_other_states(self, as_logged_in_user, tmp_sessions, status):
        session = _store(status=status)
        with _no_background_synthesize():
            res = client.post(f"/api/chat-sessions/{session.id}/synthesize")
        assert res.status_code == 409

    def test_missing_session_returns_404(self, as_logged_in_user, tmp_sessions):
        with _no_background_synthesize():
            res = client.post(f"/api/chat-sessions/{uuid.uuid4()}/synthesize")
        assert res.status_code == 404

    def test_another_users_session_returns_403(self, as_logged_in_user, tmp_sessions):
        session = _store(user_id=OTHER_USER_UUID)
        with _no_background_synthesize():
            res = client.post(f"/api/chat-sessions/{session.id}/synthesize")
        assert res.status_code == 403
        assert _reload(session.id).status == "questioning"


class TestBackgroundSynthesis:
    """_do_synthesize runs detached from the request — tested directly."""

    def test_success_stores_the_draft_and_marks_done(self, tmp_sessions):
        from app.api.chat_sessions import _do_synthesize
        session = _store(status="synthesizing", error_message="上次失敗了")

        with _patch_claude(return_value=_claude_reply("  整理好的長文草稿  ")):
            asyncio.run(_do_synthesize(session.id))

        reloaded = _reload(session.id)
        assert reloaded.draft_text == "整理好的長文草稿"      # stripped
        assert reloaded.status == "done"
        assert reloaded.error_message is None                # stale error cleared

    def test_prompt_includes_topic_and_every_qa_pair(self, tmp_sessions):
        from app.api.chat_sessions import _do_synthesize
        session = _store(status="synthesizing")

        mock = AsyncMock(return_value=_claude_reply("草稿"))
        with patch("app.api.chat_sessions.client_anthropic.messages.create", new=mock):
            asyncio.run(_do_synthesize(session.id))

        prompt = mock.await_args.kwargs["messages"][0]["content"]
        assert session.topic in prompt
        for question, answer in zip(session.questions, session.answers):
            assert question in prompt
            assert answer in prompt

    def test_unanswered_questions_are_marked_as_skipped(self, tmp_sessions):
        from app.api.chat_sessions import _do_synthesize
        session = _store(
            status="synthesizing",
            questions=["Q1", "Q2", "Q3"],
            answers=["只答了第一題"],
        )

        mock = AsyncMock(return_value=_claude_reply("草稿"))
        with patch("app.api.chat_sessions.client_anthropic.messages.create", new=mock):
            asyncio.run(_do_synthesize(session.id))

        prompt = mock.await_args.kwargs["messages"][0]["content"]
        assert "（略過）" in prompt

    def test_failure_marks_error_with_a_user_facing_message(self, tmp_sessions):
        from app.api.chat_sessions import _do_synthesize
        session = _store(status="synthesizing")

        with _patch_claude(side_effect=RuntimeError("boom")):
            asyncio.run(_do_synthesize(session.id))

        reloaded = _reload(session.id)
        assert reloaded.status == "error"
        assert reloaded.error_message == "AI 生成失敗，請重試"
        assert reloaded.draft_text is None

    def test_failure_does_not_leak_the_exception_text(self, tmp_sessions):
        from app.api.chat_sessions import _do_synthesize
        session = _store(status="synthesizing")

        with _patch_claude(side_effect=RuntimeError("sk-ant-secret-key-in-trace")):
            asyncio.run(_do_synthesize(session.id))

        assert "sk-ant-secret" not in (_reload(session.id).error_message or "")

    def test_a_missing_session_does_not_raise(self, tmp_sessions):
        from app.api.chat_sessions import _do_synthesize
        with _patch_claude(return_value=_claude_reply("草稿")):
            asyncio.run(_do_synthesize(str(uuid.uuid4())))      # must swallow, not crash


# ── draft read / edit ─────────────────────────────────────────────────────────

class TestGetDraft:

    def test_returns_polling_payload(self, as_logged_in_user, tmp_sessions):
        session = _store(
            status="done",
            draft_text="整理好的長文",
            image_url="https://res.cloudinary.com/test/a.jpg",
        )
        res = client.get(f"/api/chat-sessions/{session.id}/draft")
        assert res.status_code == 200
        assert res.json() == {
            "session_id": session.id,
            "status": "done",
            "draft_text": "整理好的長文",
            "error_message": None,
            "image_url": "https://res.cloudinary.com/test/a.jpg",
        }

    def test_reports_synthesizing_while_in_progress(self, as_logged_in_user, tmp_sessions):
        session = _store(status="synthesizing")
        body = client.get(f"/api/chat-sessions/{session.id}/draft").json()
        assert body["status"] == "synthesizing"
        assert body["draft_text"] is None

    def test_reports_the_error_message_on_failure(self, as_logged_in_user, tmp_sessions):
        session = _store(status="error", error_message="AI 生成失敗，請重試")
        body = client.get(f"/api/chat-sessions/{session.id}/draft").json()
        assert body["status"] == "error"
        assert body["error_message"] == "AI 生成失敗，請重試"

    def test_missing_session_returns_404(self, as_logged_in_user, tmp_sessions):
        res = client.get(f"/api/chat-sessions/{uuid.uuid4()}/draft")
        assert res.status_code == 404

    def test_another_users_session_returns_403(self, as_logged_in_user, tmp_sessions):
        session = _store(user_id=OTHER_USER_UUID, draft_text="別人的草稿")
        res = client.get(f"/api/chat-sessions/{session.id}/draft")
        assert res.status_code == 403
        assert "別人的草稿" not in res.text


class TestSaveDraft:
    """Epic AC: 使用者可編輯 AI 生成的草稿。"""

    def test_user_edit_is_persisted(self, as_logged_in_user, tmp_sessions):
        session = _store(status="done", draft_text="AI 寫的原稿")
        res = client.patch(
            f"/api/chat-sessions/{session.id}/draft",
            json={"draft_text": "我自己改過的版本"},
        )
        assert res.status_code == 200
        assert _reload(session.id).draft_text == "我自己改過的版本"

    def test_editing_keeps_the_session_status(self, as_logged_in_user, tmp_sessions):
        session = _store(status="done", draft_text="原稿")
        client.patch(
            f"/api/chat-sessions/{session.id}/draft",
            json={"draft_text": "改過的"},
        )
        assert _reload(session.id).status == "done"

    def test_missing_session_returns_404(self, as_logged_in_user, tmp_sessions):
        res = client.patch(
            f"/api/chat-sessions/{uuid.uuid4()}/draft",
            json={"draft_text": "x"},
        )
        assert res.status_code == 404

    def test_another_users_session_returns_403(self, as_logged_in_user, tmp_sessions):
        session = _store(user_id=OTHER_USER_UUID, draft_text="別人的草稿")
        res = client.patch(
            f"/api/chat-sessions/{session.id}/draft",
            json={"draft_text": "竄改"},
        )
        assert res.status_code == 403
        assert _reload(session.id).draft_text == "別人的草稿"


# ── T4: publish into the existing schedule ────────────────────────────────────

class TestPublishDraft:

    PAYLOAD = {"final_text": "最終確認的長文", "scheduled_at": "2026-12-20T10:30:00"}

    def test_appends_a_scheduled_post_for_the_persona(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        from app.services.schedule_storage import load_schedule
        session = _store(status="done", draft_text="草稿")

        res = client.post(f"/api/chat-sessions/{session.id}/publish", json=self.PAYLOAD)

        assert res.status_code == 200
        posts = load_schedule(session.persona_id)
        assert len(posts) == 1
        post = posts[0]
        assert post["caption"] == "最終確認的長文"
        assert post["content_type"] == "chat_post"
        assert post["scene"] == "chat_post"
        assert post["status"] == "scheduled"
        assert post["scheduled_at"] == "2026-12-20T10:30:00"
        assert post["date"] == "2026-12-20"
        assert post["session_id"] == session.id

    def test_calendar_day_follows_the_clients_timezone(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        """#617：台灣早上的排程不可因為換算成 UTC 而落在前一天。"""
        from app.services.schedule_storage import load_schedule
        session = _store(status="done", draft_text="草稿")

        res = client.post(
            f"/api/chat-sessions/{session.id}/publish",
            json={"final_text": "早安文", "scheduled_at": "2026-12-20T07:30:00+08:00"},
        )

        assert res.status_code == 200
        assert load_schedule(session.persona_id)[0]["date"] == "2026-12-20"

    @pytest.mark.parametrize("value", ["", "明天早上", "2026-13-40T99:00:00"])
    def test_invalid_scheduled_at_is_422_and_nothing_is_written(
        self, value, as_logged_in_user, tmp_sessions, tmp_schedules
    ):
        """#617：之前任何字串都會被寫進排程，date 變成字串的前 10 個字。"""
        from app.services.schedule_storage import load_schedule
        session = _store(status="done", draft_text="草稿")

        res = client.post(
            f"/api/chat-sessions/{session.id}/publish",
            json={"final_text": "x", "scheduled_at": value},
        )

        assert res.status_code == 422
        assert load_schedule(session.persona_id) == []

    def test_new_post_has_no_vestigial_ig_fields(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        """#611：IG 整合移除後，新貼文不該再帶那四個永遠為 None 的欄位。"""
        from app.services.schedule_storage import load_schedule, VESTIGIAL_FIELDS
        session = _store(status="done", draft_text="草稿")

        client.post(f"/api/chat-sessions/{session.id}/publish", json=self.PAYLOAD)

        post = load_schedule(session.persona_id)[0]
        present = [f for f in VESTIGIAL_FIELDS if f in post]
        assert present == [], f"新貼文仍帶著殘留欄位：{present}"

    def test_response_describes_the_new_post(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        session = _store(status="done")
        body = client.post(f"/api/chat-sessions/{session.id}/publish", json=self.PAYLOAD).json()
        assert uuid.UUID(body["post_id"])
        assert body["persona_id"] == session.persona_id
        assert body["status"] == "scheduled"
        assert body["scheduled_at"] == "2026-12-20T10:30:00"

    def test_deletes_the_session(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        """AC7：session 結束即清除，不保留對話記錄。"""
        session = _store(status="done")
        client.post(f"/api/chat-sessions/{session.id}/publish", json=self.PAYLOAD)
        assert not (tmp_sessions / f"{session.id}.json").exists()

    def test_draft_is_unreachable_after_publish(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        session = _store(status="done")
        client.post(f"/api/chat-sessions/{session.id}/publish", json=self.PAYLOAD)
        assert client.get(f"/api/chat-sessions/{session.id}/draft").status_code == 404

    def test_publish_still_succeeds_when_deletion_fails(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        """貼文已寫進排程，刪不掉不該讓 publish 失敗。"""
        from app.services.schedule_storage import load_schedule
        session = _store(status="done")

        with patch("app.api.chat_sessions.delete_session", side_effect=OSError("disk on fire")):
            res = client.post(f"/api/chat-sessions/{session.id}/publish", json=self.PAYLOAD)

        assert res.status_code == 200
        assert len(load_schedule(session.persona_id)) == 1

    def test_keeps_existing_scheduled_posts(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        from app.services.schedule_storage import load_schedule, save_schedule
        session = _store(status="done")
        save_schedule(session.persona_id, [
            {"post_id": "existing-1", "day": 1, "date": "2026-12-01", "status": "draft"},
        ])

        client.post(f"/api/chat-sessions/{session.id}/publish", json=self.PAYLOAD)

        posts = load_schedule(session.persona_id)
        assert len(posts) == 2
        assert posts[0]["post_id"] == "existing-1"
        assert posts[1]["content_type"] == "chat_post"

    def test_carries_the_optional_reference_image(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        from app.services.schedule_storage import load_schedule
        session = _store(status="done", image_url="https://res.cloudinary.com/test/ref.jpg")
        client.post(f"/api/chat-sessions/{session.id}/publish", json=self.PAYLOAD)
        assert load_schedule(session.persona_id)[0]["image_url"] == "https://res.cloudinary.com/test/ref.jpg"

    def test_text_only_post_has_no_image(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        from app.services.schedule_storage import load_schedule
        session = _store(status="done", image_url=None)
        client.post(f"/api/chat-sessions/{session.id}/publish", json=self.PAYLOAD)
        assert load_schedule(session.persona_id)[0]["image_url"] is None

    def test_publishes_the_submitted_text_not_the_stored_draft(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        """The user may edit in the publish screen — the request body wins."""
        from app.services.schedule_storage import load_schedule
        session = _store(status="done", draft_text="AI 原稿")
        client.post(
            f"/api/chat-sessions/{session.id}/publish",
            json={"final_text": "送出前又改了一次", "scheduled_at": "2026-12-20T10:30:00"},
        )
        assert load_schedule(session.persona_id)[0]["caption"] == "送出前又改了一次"

    def test_missing_session_returns_404(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        res = client.post(f"/api/chat-sessions/{uuid.uuid4()}/publish", json=self.PAYLOAD)
        assert res.status_code == 404

    def test_another_users_session_returns_403(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        from app.services.schedule_storage import load_schedule
        session = _store(user_id=OTHER_USER_UUID, status="done")
        res = client.post(f"/api/chat-sessions/{session.id}/publish", json=self.PAYLOAD)
        assert res.status_code == 403
        assert load_schedule(session.persona_id) == []


# ── AC5: 參考圖上傳 ───────────────────────────────────────────────────────────

def _patch_upload(**kwargs):
    """endpoint 在函式內 import，所以 patch 原始出處。"""
    return patch("app.services.cloudinary_service.upload_file_bytes", new=AsyncMock(**kwargs))


CLOUDINARY_URL = "https://res.cloudinary.com/test_cloud/image/upload/v1/refs/ref.jpg"
JPEG = ("ref.jpg", b"\xff\xd8\xff\xe0 fake jpeg bytes", "image/jpeg")


class TestUploadReferenceImage:

    def test_stores_the_returned_url_on_the_session(self, as_logged_in_user, tmp_sessions):
        session = _store()
        with _patch_upload(return_value=CLOUDINARY_URL):
            res = client.post(f"/api/chat-sessions/{session.id}/image", files={"image": JPEG})

        assert res.status_code == 200
        assert res.json() == {"session_id": session.id, "image_url": CLOUDINARY_URL}
        assert _reload(session.id).image_url == CLOUDINARY_URL

    def test_uploads_into_the_shared_refs_folder(self, as_logged_in_user, tmp_sessions):
        """與 life_stream 走同一條上傳路徑、同一個資料夾。"""
        session = _store()
        mock = AsyncMock(return_value=CLOUDINARY_URL)
        with patch("app.services.cloudinary_service.upload_file_bytes", new=mock):
            client.post(f"/api/chat-sessions/{session.id}/image", files={"image": JPEG})

        assert mock.await_args.kwargs["folder"] == "virtual_prism/refs"
        assert mock.await_args.args[0] == JPEG[1]

    @pytest.mark.parametrize("upload", [
        ("note.txt", b"just text", "text/plain"),
        ("evil.pdf", b"%PDF-1.4", "application/pdf"),
        ("script.svg", b"<svg onload=alert(1)>", "text/html"),
    ])
    def test_rejects_non_image_content_types(self, as_logged_in_user, tmp_sessions, upload):
        session = _store()
        with _patch_upload(return_value=CLOUDINARY_URL) as mock:
            res = client.post(f"/api/chat-sessions/{session.id}/image", files={"image": upload})
        assert res.status_code == 422
        mock.assert_not_awaited()
        assert _reload(session.id).image_url is None

    def test_rejects_oversized_files(self, as_logged_in_user, tmp_sessions, monkeypatch):
        import app.api.uploads as mod   # 上限在共用的上傳模組（#644）
        monkeypatch.setattr(mod, "MAX_IMAGE_BYTES", 16)
        session = _store()

        with _patch_upload(return_value=CLOUDINARY_URL) as mock:
            res = client.post(
                f"/api/chat-sessions/{session.id}/image",
                files={"image": ("big.jpg", b"x" * 64, "image/jpeg")},
            )

        assert res.status_code == 413
        mock.assert_not_awaited()

    def test_accepts_a_file_exactly_at_the_limit(self, as_logged_in_user, tmp_sessions, monkeypatch):
        import app.api.uploads as mod   # 上限在共用的上傳模組（#644）
        monkeypatch.setattr(mod, "MAX_IMAGE_BYTES", 16)
        session = _store()

        with _patch_upload(return_value=CLOUDINARY_URL):
            res = client.post(
                f"/api/chat-sessions/{session.id}/image",
                files={"image": ("exact.jpg", b"x" * 16, "image/jpeg")},
            )

        assert res.status_code == 200

    def test_rejects_an_empty_file(self, as_logged_in_user, tmp_sessions):
        session = _store()
        with _patch_upload(return_value=CLOUDINARY_URL) as mock:
            res = client.post(
                f"/api/chat-sessions/{session.id}/image",
                files={"image": ("empty.jpg", b"", "image/jpeg")},
            )
        assert res.status_code == 422
        mock.assert_not_awaited()

    def test_upload_failure_returns_502_and_leaves_session_untouched(self, as_logged_in_user, tmp_sessions):
        session = _store()
        with _patch_upload(side_effect=RuntimeError("Cloudinary 上傳失敗：HTTP 500")):
            res = client.post(f"/api/chat-sessions/{session.id}/image", files={"image": JPEG})

        assert res.status_code == 502
        assert _reload(session.id).image_url is None

    def test_upload_failure_does_not_leak_internals(self, as_logged_in_user, tmp_sessions):
        session = _store()
        with _patch_upload(side_effect=RuntimeError("api_key=secret-cloudinary-key")):
            res = client.post(f"/api/chat-sessions/{session.id}/image", files={"image": JPEG})
        assert "secret-cloudinary-key" not in res.text

    def test_missing_session_returns_404(self, as_logged_in_user, tmp_sessions):
        with _patch_upload(return_value=CLOUDINARY_URL) as mock:
            res = client.post(f"/api/chat-sessions/{uuid.uuid4()}/image", files={"image": JPEG})
        assert res.status_code == 404
        mock.assert_not_awaited()

    def test_malformed_session_id_returns_404(self, as_logged_in_user, tmp_sessions):
        with _patch_upload(return_value=CLOUDINARY_URL):
            res = client.post("/api/chat-sessions/not-a-uuid/image", files={"image": JPEG})
        assert res.status_code == 404

    def test_another_users_session_returns_403_without_uploading(self, as_logged_in_user, tmp_sessions):
        session = _store(user_id=OTHER_USER_UUID)
        with _patch_upload(return_value=CLOUDINARY_URL) as mock:
            res = client.post(f"/api/chat-sessions/{session.id}/image", files={"image": JPEG})

        assert res.status_code == 403
        mock.assert_not_awaited()
        assert _reload(session.id).image_url is None

    def test_requires_login(self, tmp_sessions):
        res = client.post(f"/api/chat-sessions/{uuid.uuid4()}/image", files={"image": JPEG})
        assert res.status_code == 401

    def test_uploaded_image_reaches_the_scheduled_post(self, as_logged_in_user, tmp_sessions, tmp_schedules):
        """AC5 的終點：參考圖要真的跟著貼文進排程。"""
        from app.services.schedule_storage import load_schedule
        session = _store(status="done")

        with _patch_upload(return_value=CLOUDINARY_URL):
            client.post(f"/api/chat-sessions/{session.id}/image", files={"image": JPEG})
        client.post(
            f"/api/chat-sessions/{session.id}/publish",
            json={"final_text": "最終文字", "scheduled_at": "2026-12-20T10:30:00"},
        )

        assert load_schedule(session.persona_id)[0]["image_url"] == CLOUDINARY_URL

    def test_image_is_visible_through_the_draft_endpoint(self, as_logged_in_user, tmp_sessions):
        session = _store()
        with _patch_upload(return_value=CLOUDINARY_URL):
            client.post(f"/api/chat-sessions/{session.id}/image", files={"image": JPEG})

        body = client.get(f"/api/chat-sessions/{session.id}/draft").json()
        assert body["image_url"] == CLOUDINARY_URL


class TestDeleteReferenceImage:

    def test_clears_the_image_url(self, as_logged_in_user, tmp_sessions):
        session = _store(image_url=CLOUDINARY_URL)
        res = client.delete(f"/api/chat-sessions/{session.id}/image")

        assert res.status_code == 200
        assert res.json()["image_url"] is None
        assert _reload(session.id).image_url is None

    def test_is_idempotent(self, as_logged_in_user, tmp_sessions):
        session = _store(image_url=None)
        assert client.delete(f"/api/chat-sessions/{session.id}/image").status_code == 200

    def test_keeps_the_rest_of_the_session(self, as_logged_in_user, tmp_sessions):
        session = _store(image_url=CLOUDINARY_URL, draft_text="草稿", status="done")
        client.delete(f"/api/chat-sessions/{session.id}/image")

        reloaded = _reload(session.id)
        assert reloaded.draft_text == "草稿"
        assert reloaded.status == "done"
        assert reloaded.answers == session.answers

    def test_missing_session_returns_404(self, as_logged_in_user, tmp_sessions):
        assert client.delete(f"/api/chat-sessions/{uuid.uuid4()}/image").status_code == 404

    def test_another_users_session_returns_403(self, as_logged_in_user, tmp_sessions):
        session = _store(user_id=OTHER_USER_UUID, image_url=CLOUDINARY_URL)
        res = client.delete(f"/api/chat-sessions/{session.id}/image")
        assert res.status_code == 403
        assert _reload(session.id).image_url == CLOUDINARY_URL

    def test_requires_login(self, tmp_sessions):
        assert client.delete(f"/api/chat-sessions/{uuid.uuid4()}/image").status_code == 401


# ── #636：失敗或中斷的合成可以重試 ─────────────────────────────────────────────

def _ago(seconds: int) -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()


class TestSynthesizeRetry:

    def test_failed_synthesis_can_be_retried(self, as_logged_in_user, tmp_sessions):
        session = _store(status="error", error_message="AI 生成失敗，請重試")
        with _no_background_synthesize():
            res = client.post(f"/api/chat-sessions/{session.id}/synthesize")
        assert res.status_code == 202
        reloaded = _reload(session.id)
        assert reloaded.status == "synthesizing"
        assert reloaded.error_message is None
        assert reloaded.synthesis_started_at

    def test_running_synthesis_is_not_triggered_twice(self, as_logged_in_user, tmp_sessions):
        session = _store(status="synthesizing", synthesis_started_at=_ago(10))
        with _no_background_synthesize():
            res = client.post(f"/api/chat-sessions/{session.id}/synthesize")
        assert res.status_code == 409
        assert "還在生成中" in res.json()["detail"]

    def test_stalled_synthesis_can_be_retried(self, as_logged_in_user, tmp_sessions):
        """部署中斷背景任務後，狀態永遠停在 synthesizing。"""
        from app.api.chat_sessions import SYNTHESIS_STALE_SECONDS
        session = _store(status="synthesizing", synthesis_started_at=_ago(SYNTHESIS_STALE_SECONDS + 1))
        with _no_background_synthesize():
            res = client.post(f"/api/chat-sessions/{session.id}/synthesize")
        assert res.status_code == 202

    def test_old_data_without_a_start_time_can_be_retried(self, as_logged_in_user, tmp_sessions):
        session = _store(status="synthesizing")
        with _no_background_synthesize():
            assert client.post(f"/api/chat-sessions/{session.id}/synthesize").status_code == 202

    def test_claude_times_out_before_a_synthesis_counts_as_stalled(self, tmp_sessions):
        from app.api.chat_sessions import SYNTHESIS_STALE_SECONDS, _do_synthesize
        session = _store(status="synthesizing", synthesis_started_at=_ago(0))
        with _patch_claude(return_value=_claude_reply("草稿")) as create:
            asyncio.run(_do_synthesize(session.id, session.synthesis_started_at))
        timeout = create.await_args.kwargs["timeout"]
        assert 0 < timeout < SYNTHESIS_STALE_SECONDS

    def test_superseded_attempt_does_not_overwrite_the_new_result(self, tmp_sessions):
        """重試之後，舊的那次才回來：結果要丟掉。"""
        from app.api.chat_sessions import _do_synthesize
        from app.services.chat_session_storage import update_session
        old_attempt = _ago(200)
        session = _store(status="synthesizing", synthesis_started_at=old_attempt)
        session.synthesis_started_at = _ago(1)          # 使用者已經重試
        update_session(session)
        with _patch_claude(return_value=_claude_reply("舊任務的草稿")):
            asyncio.run(_do_synthesize(session.id, old_attempt))
        reloaded = _reload(session.id)
        assert reloaded.status == "synthesizing"
        assert reloaded.draft_text != "舊任務的草稿"

    def test_superseded_attempt_failing_does_not_mark_the_new_one_as_error(self, tmp_sessions):
        from app.api.chat_sessions import _do_synthesize
        from app.services.chat_session_storage import update_session
        old_attempt = _ago(200)
        session = _store(status="synthesizing", synthesis_started_at=old_attempt)
        session.synthesis_started_at = _ago(1)
        update_session(session)
        with _patch_claude(side_effect=RuntimeError("timeout")):
            asyncio.run(_do_synthesize(session.id, old_attempt))
        assert _reload(session.id).status == "synthesizing"

    def test_current_attempt_writes_its_result(self, tmp_sessions):
        from app.api.chat_sessions import _do_synthesize
        attempt = _ago(1)
        session = _store(status="synthesizing", synthesis_started_at=attempt)
        with _patch_claude(return_value=_claude_reply("新草稿")):
            asyncio.run(_do_synthesize(session.id, attempt))
        reloaded = _reload(session.id)
        assert (reloaded.status, reloaded.draft_text) == ("done", "新草稿")

    def test_end_to_end_failure_then_retry_succeeds(self, as_logged_in_user, tmp_sessions):
        """之前：失敗 → 重試 409 → 卡住。"""
        from app.api.chat_sessions import _do_synthesize
        session = _store()
        started = []

        def capture(coro):
            started.append(coro)
            return MagicMock()

        with patch("app.api.chat_sessions.asyncio.create_task", side_effect=capture):
            assert client.post(f"/api/chat-sessions/{session.id}/synthesize").status_code == 202
            with _patch_claude(side_effect=RuntimeError("Claude down")):
                asyncio.run(started.pop())
            assert _reload(session.id).status == "error"

            assert client.post(f"/api/chat-sessions/{session.id}/synthesize").status_code == 202
            with _patch_claude(return_value=_claude_reply("終於好了")):
                asyncio.run(started.pop())
        reloaded = _reload(session.id)
        assert (reloaded.status, reloaded.draft_text, reloaded.error_message) == ("done", "終於好了", None)

    @pytest.mark.parametrize("status", ["done", "error"])
    def test_changing_an_answer_marks_the_draft_outdated(self, as_logged_in_user, tmp_sessions, status):
        session = _store(status=status, draft_text="舊草稿")
        res = client.post(f"/api/chat-sessions/{session.id}/answer", json={"question_index": 0, "answer": "新答案"})
        assert res.status_code == 200
        assert _reload(session.id).status == "questioning"

    def test_answering_does_not_touch_a_running_synthesis(self, as_logged_in_user, tmp_sessions):
        session = _store(status="synthesizing", synthesis_started_at=_ago(5))
        client.post(f"/api/chat-sessions/{session.id}/answer", json={"question_index": 0, "answer": "x"})
        assert _reload(session.id).status == "synthesizing"
