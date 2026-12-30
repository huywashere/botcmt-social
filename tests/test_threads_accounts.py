import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from core import db


class ThreadsAccountTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        db_path = os.path.join(self.temp.name, "accounts.db")
        db_patch = patch.object(db, "DB_PATH", db_path)
        db_patch.start()
        self.addCleanup(db_patch.stop)
        db.init_db()

    def test_accounts_have_separate_profiles_and_scan_cooldowns(self):
        from core.threads_engine import ThreadsEngine

        a = db.add_threads_account("Phim A")
        b = db.add_threads_account("Phim B")
        with patch("core.threads_engine.os.makedirs"):
            first = ThreadsEngine(account_id=a)
            second = ThreadsEngine(account_id=b)
        self.assertNotEqual(first.data_dir, second.data_dir)
        self.assertNotEqual(first.data_dir, ThreadsEngine(account_id="default").data_dir)
        self.assertEqual(db.claim_scan_slot(first.account_key), 0)
        self.assertGreater(db.claim_scan_slot(first.account_key), 0)
        self.assertEqual(db.claim_scan_slot(second.account_key), 0)
        db.set_checkpoint_hold(first.account_key, "Xác minh")
        self.assertIsNone(db.get_checkpoint_hold(second.account_key))

    def test_desktop_can_select_and_start_each_worker(self):
        from main import DesktopAPI

        api = DesktopAPI()
        added = api.add_threads_account("Tài khoản thứ hai")
        self.assertTrue(added["success"])
        second_id = added["account_id"]
        self.assertEqual(api.selected_threads_account, second_id)
        self.assertIsNot(api.threads_workers["default"], api.threads_workers[second_id])
        db.set_setting(f"threads_review_required:{second_id}", "0")
        self.assertFalse(api.threads_workers[second_id].review_required())
        self.assertTrue(api.threads_workers["default"].review_required())
        self.assertFalse(next(row for row in api.get_threads_accounts()["accounts"] if row["id"] == second_id)["review_required"])
        self.assertTrue(api.select_threads_account("default")["success"])
        self.assertFalse(api.select_threads_account("nonexistent")["success"])
        with patch.object(api.threads_workers["default"], "start_auto", return_value=True) as first, patch.object(
            api.threads_workers[second_id], "start_auto", return_value=True
        ) as second:
            self.assertTrue(api.start_all_threads_auto()["success"])
            first.assert_called_once()
            second.assert_called_once()

        db.set_setting("auto_comment_enabled", "1")
        db.set_setting("threads_auto_comment_enabled:default", "0")
        db.set_setting(f"threads_auto_comment_enabled:{second_id}", "1")
        with patch.object(api.worker, "start_auto", return_value=True) as facebook, patch.object(
            api.threads_workers["default"], "start_auto", return_value=True
        ) as first, patch.object(api.threads_workers[second_id], "start_auto", return_value=True) as second:
            api.resume_enabled_comments()
            facebook.assert_called_once()
            first.assert_not_called()
            second.assert_called_once()

    def test_login_browser_uses_selected_account_profile(self):
        from main import DesktopAPI

        api = DesktopAPI()
        second_id = api.add_threads_account("Threads thứ hai")["account_id"]
        with patch("main.ThreadsEngine") as engine_type:
            self.assertTrue(api.open_threads_login_browser()["success"])
            engine_type.assert_called_once_with(headless=False, account_id=second_id)
            engine_type.return_value.open_for_login.assert_called_once()
            engine_type.reset_mock()
            api.select_threads_account("default")
            self.assertTrue(api.open_threads_login_browser()["success"])
            engine_type.assert_called_once_with(headless=False, account_id="default")

    def test_failed_browser_launch_releases_account(self):
        from core.threads_engine import ThreadsEngine

        account_id = db.add_threads_account("Threads thứ hai")
        engine = ThreadsEngine(account_id=account_id)
        playwright = MagicMock()
        playwright.chromium.launch_persistent_context.side_effect = RuntimeError("profile busy")
        with patch("core.threads_engine.sync_playwright") as start_playwright, patch("core.threads_engine.time.sleep"):
            start_playwright.return_value.start.return_value = playwright
            with self.assertRaisesRegex(RuntimeError, "profile busy"):
                engine.start()
        self.assertNotIn(account_id, ThreadsEngine._active_instances)
        playwright.stop.assert_called_once()

    def test_same_post_can_only_be_claimed_by_one_account(self):
        from core.approval_queue import queue_comment

        first = db.add_threads_account("Một")
        second = db.add_threads_account("Hai")
        url = "https://www.threads.com/@critic/post/ABC123"
        self.assertTrue(db.claim_threads_send(url, first))
        self.assertFalse(db.claim_threads_send(url, second))
        self.assertFalse(queue_comment("threads", url, "Bài gốc", "Bình luận đề xuất", account_id=second))
        self.assertTrue(db.is_threads_post_already_commented(url))

    def test_daily_count_and_logs_are_per_account(self):
        first = db.add_threads_account("Một")
        second = db.add_threads_account("Hai")
        db.log_threads_comment("https://www.threads.com/@a/post/one", "Bài", "Bình luận một", account_id=first)
        db.log_threads_comment("https://www.threads.com/@b/post/two", "Bài", "Bình luận hai", account_id=second)
        self.assertEqual(len(db.get_recent_threads_logs(account_id=first)), 1)
        self.assertEqual(len(db.get_recent_threads_logs(account_id=second)), 1)
        self.assertEqual(db.count_sent_comments("threads_comment_logs", "2000-01-01", "2100-01-01", first), 1)
        db.log_skipped_post("threads_comment_logs", "https://www.threads.com/@a/post/skip", "Bài", "", "Bỏ qua", account_id=first)
        self.assertEqual(len(db.get_recent_threads_logs(account_id=first)), 2)
        self.assertEqual(len(db.get_recent_threads_logs(account_id=second)), 1)


if __name__ == "__main__":
    unittest.main()
