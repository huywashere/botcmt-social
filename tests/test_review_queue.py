import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from core import db
from core.approval_queue import claim_approval, get_approval, pending_approvals, queue_comment, reject_approval, resolve_approval
from core.secret_store import PREFIX


class ReviewQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db_patch = patch.object(db, "DB_PATH", os.path.join(self.temp.name, "review.db"))
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        db.init_db()

    def test_defaults_and_secret_redaction(self):
        self.assertEqual(db.get_setting("review_required"), "1")
        self.assertEqual([db.get_setting(key) for key in ("daily_limit", "threads_daily_limit", "x_daily_limit")],
                         ["5", "5", "5"])
        db.set_setting("gemini_api_key", "private-test-key")
        conn = sqlite3.connect(db.DB_PATH)
        try:
            raw = conn.execute("SELECT value FROM settings WHERE key = 'gemini_api_key'").fetchone()[0]
        finally:
            conn.close()
        self.assertTrue(raw.startswith(PREFIX))
        self.assertNotIn("private-test-key", raw)
        self.assertEqual(db.get_setting("gemini_api_key"), "private-test-key")
        public = db.get_all_settings()
        self.assertNotIn("gemini_api_key", public)
        self.assertTrue(public["secret_configured"]["gemini_api_key"])

    def test_queue_is_persistent_unique_and_claimed_once(self):
        url = "https://www.threads.com/@critic/post/ABC123"
        self.assertTrue(queue_comment("threads", url, "Bài gốc", "Một bình luận phù hợp"))
        self.assertFalse(queue_comment("threads", url, "Bài gốc", "Một bình luận khác"))
        row = pending_approvals()[0]
        self.assertTrue(db.is_threads_post_already_commented(url))
        self.assertIsNotNone(claim_approval(row["id"]))
        self.assertIsNone(claim_approval(row["id"]))
        self.assertEqual(get_approval(row["id"])["status"], "Cần kiểm tra")
        self.assertFalse(reject_approval(row["id"]))

    def test_existing_plaintext_secret_is_migrated(self):
        conn = sqlite3.connect(db.DB_PATH)
        try:
            conn.execute("UPDATE settings SET value = 'legacy-secret' WHERE key = 'gemini_api_key'")
            conn.commit()
        finally:
            conn.close()
        db.init_db()
        self.assertEqual(db.get_setting("gemini_api_key"), "legacy-secret")
        conn = sqlite3.connect(db.DB_PATH)
        try:
            raw = conn.execute("SELECT value FROM settings WHERE key = 'gemini_api_key'").fetchone()[0]
        finally:
            conn.close()
        self.assertTrue(raw.startswith(PREFIX))

    def test_old_high_limit_is_saved_then_lowered_once(self):
        db.set_setting("threads_daily_limit", "30")
        conn = db.get_db()
        try:
            conn.execute("DELETE FROM settings WHERE key = 'review_limits_v2'")
            conn.commit()
        finally:
            conn.close()
        db.init_db()
        self.assertEqual(db.get_setting("threads_daily_limit"), "5")
        self.assertEqual(db.get_setting("review_previous_threads_daily_limit"), "30")

    def test_changed_image_is_not_sent(self):
        from main import DesktopAPI

        path = os.path.join(self.temp.name, "image.png")
        with open(path, "wb") as image:
            image.write(b"original-image")
        url = "https://www.threads.com/@critic/post/DEF456"
        queue_comment("threads", url, "Bài viết về phim", "Phim này có bối cảnh thú vị.", path)
        queue_id = pending_approvals()[0]["id"]
        with open(path, "wb") as image:
            image.write(b"changed-image")
        with patch("main.selected_comment_image", return_value=path), patch("main.ThreadsEngine") as engine_type:
            result = DesktopAPI().approve_queued_comment(queue_id)
            self.assertFalse(result["success"])
            engine_type.assert_not_called()
            self.assertEqual(get_approval(queue_id)["status"], "Chờ duyệt")

    def test_crash_after_claim_can_be_resolved_without_duplicate(self):
        url = "https://www.threads.com/@critic/post/GHI789"
        queue_comment("threads", url, "Bài viết về phim", "Phim này có bối cảnh thú vị.")
        queue_id = pending_approvals()[0]["id"]
        claim_approval(queue_id)
        self.assertTrue(resolve_approval(queue_id, True))
        self.assertFalse(resolve_approval(queue_id, True))
        self.assertEqual(db.count_sent_comments("threads_comment_logs", "2000-01-01", "2100-01-01"), 1)

    def test_approval_sends_only_after_explicit_call(self):
        from main import DesktopAPI

        url = "https://www.threads.com/@critic/post/ABC123"
        self.assertTrue(queue_comment("threads", url, "Bài viết về phim mới", "Phim này có bối cảnh thú vị."))
        queue_id = pending_approvals()[0]["id"]
        api = DesktopAPI()
        with patch("main.ThreadsEngine") as engine_type:
            engine_type.return_value.comment_on_thread.return_value = (True, "Đã xác nhận bình luận")
            self.assertEqual(engine_type.call_count, 0)
            result = api.approve_queued_comment(queue_id)
            self.assertTrue(result["success"])
            engine_type.return_value.comment_on_thread.assert_called_once()
            self.assertEqual(get_approval(queue_id)["status"], "Đã gửi")
            self.assertEqual(db.count_sent_comments("threads_comment_logs", "2000-01-01", "2100-01-01"), 1)
            self.assertFalse(api.approve_queued_comment(queue_id)["success"])
            engine_type.return_value.comment_on_thread.assert_called_once()


if __name__ == "__main__":
    unittest.main()
