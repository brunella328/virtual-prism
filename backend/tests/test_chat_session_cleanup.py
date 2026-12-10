"""
Tests — chat_session_cleanup（被放棄 session 的過期清掃）

Epic:     brunella328/virtual-prism#4 — AC7
Sub-task: brunella328/my-first-business#599
"""
import asyncio
from unittest.mock import patch

import pytest

import app.services.chat_session_cleanup as cleanup


class TestRunCleanup:

    def test_returns_the_number_purged(self):
        with patch.object(cleanup, "purge_expired_sessions", return_value=3):
            assert cleanup.run_cleanup() == 3

    def test_passes_the_configured_ttl(self):
        with patch.object(cleanup, "TTL_HOURS", 7), \
             patch.object(cleanup, "purge_expired_sessions", return_value=0) as purge:
            cleanup.run_cleanup()
        purge.assert_called_once_with(7)

    def test_returns_zero_when_nothing_expired(self):
        with patch.object(cleanup, "purge_expired_sessions", return_value=0):
            assert cleanup.run_cleanup() == 0

    def test_defaults_are_sane(self):
        """預設值要讓功能開箱可用，不依賴 env 設定。"""
        assert cleanup.TTL_HOURS > 0
        assert cleanup.INTERVAL_HOURS > 0


class TestCleanupScheduler:
    """排程是 while True 迴圈，用假的 sleep 在第 N 輪丟 CancelledError 來收尾。"""

    @staticmethod
    def _sleep_stub(record, stop_after):
        async def fake_sleep(seconds):
            record.append(seconds)
            if len(record) >= stop_after:
                raise asyncio.CancelledError
        return fake_sleep

    def test_sleeps_the_configured_interval_before_the_first_sweep(self):
        slept = []
        with patch.object(cleanup, "INTERVAL_HOURS", 2), \
             patch("asyncio.sleep", new=self._sleep_stub(slept, 1)), \
             patch.object(cleanup, "run_cleanup") as run:
            with pytest.raises(asyncio.CancelledError):
                asyncio.run(cleanup.cleanup_scheduler())

        assert slept == [2 * 3600]
        run.assert_not_called()      # 取消發生在第一次 sweep 之前

    def test_sweeps_once_per_interval(self):
        slept = []
        with patch("asyncio.sleep", new=self._sleep_stub(slept, 3)), \
             patch.object(cleanup, "run_cleanup") as run:
            with pytest.raises(asyncio.CancelledError):
                asyncio.run(cleanup.cleanup_scheduler())

        assert run.call_count == 2

    def test_a_failed_sweep_does_not_kill_the_scheduler(self):
        """
        否則一次暫時性的檔案系統錯誤就會讓清掃永久停擺，
        session 又開始無限堆積——AC7 等於失效。
        """
        slept = []
        with patch("asyncio.sleep", new=self._sleep_stub(slept, 3)), \
             patch.object(cleanup, "run_cleanup", side_effect=OSError("disk on fire")) as run:
            with pytest.raises(asyncio.CancelledError):
                asyncio.run(cleanup.cleanup_scheduler())

        assert run.call_count == 2    # 第一輪炸掉後迴圈仍繼續
        assert len(slept) == 3


class TestWiredIntoTheApp:
    """光有排程函式不夠，必須真的掛上 app lifespan 才會跑。"""

    def test_lifespan_starts_the_cleanup_scheduler(self):
        from unittest.mock import AsyncMock
        from starlette.testclient import TestClient
        from app.main import app

        # AsyncMock() 被呼叫會回傳 coroutine，asyncio.create_task 收得下
        with patch.object(cleanup, "cleanup_scheduler", new=AsyncMock()) as sched:
            with TestClient(app):
                pass

        sched.assert_called_once()

    def test_lifespan_still_starts_the_backup_scheduler(self):
        """清掃排程是加上去的，不能把原本的備份排程擠掉。"""
        from unittest.mock import AsyncMock
        from starlette.testclient import TestClient
        from app.main import app
        from app.services import backup_service

        with patch.object(backup_service, "backup_scheduler", new=AsyncMock()) as backup, \
             patch.object(cleanup, "cleanup_scheduler", new=AsyncMock()):
            with TestClient(app):
                pass

        backup.assert_called_once()
