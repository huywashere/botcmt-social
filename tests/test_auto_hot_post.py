import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from core import db
from core.auto_hot_post import AutoHotPostScheduler


class AutoHotPostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_path = db.DB_PATH
        db.DB_PATH = str(Path(self.temp.name) / "test.db")
        db.init_db()
        db.set_setting("gemini_api_key", "test-only-key")
        self.thread_patch = patch.object(AutoHotPostScheduler, "_ensure_thread")
        self.thread_patch.start()
        self.current = datetime(2026, 12, 29, 18, 0)
        self.calls = []
        self.scheduler = AutoHotPostScheduler(self._publish, lambda platforms: True, lambda: self.current)

    def tearDown(self):
        self.scheduler.stop()
        self.thread_patch.stop()
        db.DB_PATH = self.old_path
        self.temp.cleanup()

    def _publish(self, platforms):
        self.calls.append(platforms)
        return {"success": True, "message": "Đã đăng", "batch_id": "batch-1"}

    def test_opt_in_and_one_batch_per_day(self):
        self.assertFalse(self.scheduler.run_due_once())
        self.assertEqual(self.calls, [])
        self.assertTrue(self.scheduler.start(["facebook", "threads", "x"], "19:00")["success"])
        self.assertFalse(self.scheduler.run_due_once())
        self.current = datetime(2026, 12, 29, 19, 1)
        self.assertTrue(self.scheduler.run_due_once())
        self.assertFalse(self.scheduler.run_due_once())
        self.assertEqual(self.calls, [("facebook", "threads", "x")])
        self.assertEqual(db.recent_auto_hot_post_runs(1)[0]["status"], "Đã đăng")
        self.scheduler.stop()
        self.assertFalse(self.scheduler.run_due_once())

    def test_uncertain_result_stops_without_retry(self):
        self.scheduler.publish = lambda platforms: {"success": False, "message": "Cần kiểm tra", "batch_id": "batch-2"}
        self.assertTrue(self.scheduler.start(["threads"], "19:00")["success"])
        self.current = datetime(2026, 12, 29, 19, 1)
        self.assertTrue(self.scheduler.run_due_once())
        self.assertFalse(self.scheduler.state()["enabled"])
        self.assertEqual(db.recent_auto_hot_post_runs(1)[0]["batch_id"], "batch-2")
        self.assertFalse(self.scheduler.run_due_once())

    def test_interrupted_run_disables_schedule(self):
        self.scheduler.stop()
        self.assertTrue(db.claim_auto_hot_post_run("2026-12-29", ("x",)))
        db.set_setting("auto_hot_post_enabled", "1")
        restarted = AutoHotPostScheduler(self._publish, lambda platforms: True, lambda: self.current)
        self.assertFalse(restarted.state()["enabled"])
        self.assertIn("gián đoạn", restarted.state()["message"])

    def test_unresolved_batch_blocks_schedule(self):
        db.reserve_hot_batch(("threads",), {"url": "https://flexphim.top/film/pending", "title": "Pending",
                             "image_path": "pc.webp", "mobile_image_path": "mobile.webp"}, "Caption")
        result = self.scheduler.start(["threads"], "19:00")
        self.assertFalse(result["success"])
        self.assertFalse(self.scheduler.state()["enabled"])

    def test_checkpoint_blocks_enabling(self):
        db.set_checkpoint_hold("facebook", "Cần xác minh")
        result = self.scheduler.start(["facebook", "threads"], "19:00")
        self.assertFalse(result["success"])
        self.assertIn("facebook", result["message"])
        self.assertFalse(self.scheduler.state()["enabled"])

    def test_schedule_does_not_require_gemini_for_site_caption(self):
        db.set_setting("gemini_api_key", "")
        result = self.scheduler.start(["facebook"], "19:00")
        self.assertTrue(result["success"])
        self.assertEqual(self.scheduler.state()["platforms"], ["facebook"])


if __name__ == "__main__":
    unittest.main()
