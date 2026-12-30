import tempfile
import threading
import unittest
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from core import db
from core.guardrails import (
    checkpoint_reason,
    checked_ai_comment,
    comment_quality_error,
    confirm_comment_visible,
    post_quality_error,
    valid_post_url,
    is_checkpoint_message,
)


class FakeBody:
    def __init__(self, text):
        self.text = text

    def inner_text(self, timeout=None):
        return self.text


class FakePage:
    def __init__(self, body="", found=False):
        self.url = "https://x.com/user/status/123"
        self.body = body
        self.found = found
        self.visited = []

    def goto(self, url, **kwargs):
        self.url = url
        self.visited.append(url)

    def locator(self, selector):
        assert selector == "body"
        return FakeBody(self.body)

    def evaluate(self, script, expected):
        return self.found


class GuardrailTests(unittest.TestCase):
    def test_blocked_movie_pages_match_punctuation_variants(self):
        from core.ai_engine import is_blocked_post

        for handle in ("chophim", "cho_phim", "chợ_phim", "to.phim", "sofa_flix", "mam.phim", "vuon_phim"):
            with self.subTest(handle=handle):
                self.assertTrue(is_blocked_post(url=f"https://www.threads.com/@{handle}/post/ABC123"))
        self.assertTrue(is_blocked_post(author="Mâm-Phim Review"))
        self.assertFalse(is_blocked_post(author="Người mê phim", url="https://www.threads.com/@moviefan/post/ABC123"))

    def test_ai_generation_skips_uncited_response(self):
        from core.ai_engine import AIEngine

        class FakeResponse:
            status_code = 200
            def json(self):
                answer = {"should_comment": True, "evidence": "chi tiết không có trong bài", "comment": "Chi tiết không có trong bài này thật hay!"}
                return {"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}]}

        with patch("core.ai_engine.get_setting", side_effect=lambda key, default="": "dummy-key" if key == "gemini_api_key" else default), patch(
            "core.ai_engine.requests.post", return_value=FakeResponse()
        ):
            self.assertEqual(AIEngine.generate_comment("Bài viết kể về hành trình của nhân vật Lan.", require_ai=True), "")

    def test_ai_draft_requires_real_detail_in_post_and_comment(self):
        post = "Bài review kể về nhân vật Lan trở lại Đà Lạt sau nhiều năm xa nhà."
        good = json.dumps({"should_comment": True, "evidence": "Lan trở lại Đà Lạt", "comment": "Lan trở lại Đà Lạt sau nhiều năm nghe gợi nhiều cảm xúc thật!"})
        self.assertIn("Đà Lạt", checked_ai_comment(good, post))
        self.assertFalse(checked_ai_comment(json.dumps({"should_comment": True, "evidence": "phim có bản full HD", "comment": "Bản full HD cuốn quá bạn ơi!"}), post))
        self.assertFalse(checked_ai_comment(json.dumps({"should_comment": True, "evidence": "Lan trở lại Đà Lạt", "comment": "Bài viết này hay quá, tui rất thích luôn!"}), post))
        self.assertFalse(checked_ai_comment(json.dumps({"should_comment": False, "evidence": "", "comment": ""}), post))
        self.assertFalse(checked_ai_comment("Một bình luận không có JSON", post))

    def test_near_duplicate_and_checkpoint_marker(self):
        self.assertTrue(comment_quality_error("Chi tiết về nhân vật Lan rất đáng suy nghĩ!", ["Chi tiết về nhân vật Lan rất đáng suy nghĩ."]))
        self.assertTrue(is_checkpoint_message("CHECKPOINT_DETECTED: cần xác minh"))
        self.assertFalse(is_checkpoint_message("Lỗi mạng tạm thời"))

    def test_urls_reject_wrong_hosts_and_synthetic_posts(self):
        self.assertTrue(valid_post_url("https://www.facebook.com/page/posts/123", "facebook"))
        self.assertTrue(valid_post_url("https://www.threads.com/@author/post/ABC", "threads"))
        self.assertTrue(valid_post_url("https://x.com/author/status/123", "x"))
        self.assertFalse(valid_post_url("https://www.facebook.com.evil.test/page/posts/123", "facebook"))
        self.assertFalse(valid_post_url("https://www.facebook.com/post_snippet_123", "facebook"))
        self.assertFalse(valid_post_url("https://x.com/author", "x"))

    def test_quality_rejects_weak_posts_and_repeated_or_unverified_comments(self):
        self.assertTrue(post_quality_error({"url": "https://x.com/a/status/123", "content": "hi"}, "x"))
        self.assertTrue(comment_quality_error("Bộ này có full HD rồi đó bạn ơi"))
        self.assertTrue(comment_quality_error("Tui thấy đoạn nhân vật này rất hay!", ["Tui thấy đoạn nhân vật này rất hay!"]))
        self.assertFalse(comment_quality_error("Chi tiết về nhân vật chính trong bài làm tui tò mò!"))

    def test_age_uses_post_timestamp_not_words_in_content(self):
        post = {"url": "https://x.com/a/status/123", "content": "Bài này kể chuyện hai ngày trước trong một phim rất hay."}
        self.assertFalse(post_quality_error(post, "x", 24))
        post["posted_at"] = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()
        self.assertIn("quá cũ", post_quality_error(post, "x", 24))

    def test_checkpoint_and_visible_confirmation(self):
        page = FakePage("Verify you are human")
        self.assertIn("xác minh", checkpoint_reason(page))
        ok, message = confirm_comment_visible(page, page.url, "Bình luận thử", "x")
        self.assertFalse(ok)
        self.assertIn("CHECKPOINT_DETECTED", message)

        page = FakePage(found=True)
        ok, _ = confirm_comment_visible(page, page.url, "Bình luận thử", "x")
        self.assertTrue(ok)
        self.assertEqual(page.visited, ["https://x.com/user/status/123"])

    def test_comment_with_image_requires_media_in_same_comment(self):
        from playwright.sync_api import sync_playwright

        class LocalPage:
            url = "https://www.threads.com/@author/post/Example123"
            def __init__(self, page):
                self.page = page
            def goto(self, *args, **kwargs):
                pass
            def evaluate(self, *args, **kwargs):
                return self.page.evaluate(*args, **kwargs)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                wrapped = LocalPage(page)
                with patch("core.guardrails.checkpoint_reason", return_value=""):
                    page.set_content('<div dir="auto">Chi tiết nhân vật Lan thật thú vị!</div>')
                    found, _ = confirm_comment_visible(wrapped, wrapped.url, "Chi tiết nhân vật Lan thật thú vị!", "threads", timeout_seconds=0.1, require_image=True)
                    self.assertFalse(found)
                    page.set_content('<article><div dir="auto">Chi tiết nhân vật Lan thật thú vị!</div><img width="120" height="120" src="data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' width=\'1\' height=\'1\'%3E%3C/svg%3E"></article>')
                    found, _ = confirm_comment_visible(wrapped, wrapped.url, "Chi tiết nhân vật Lan thật thú vị!", "threads", timeout_seconds=1, require_image=True)
                    self.assertTrue(found)
            finally:
                browser.close()


class DatabaseCountTests(unittest.TestCase):
    def test_scan_slot_is_shared_across_restarts(self):
        self.assertEqual(db.claim_scan_slot("facebook", 600), 0)
        self.assertGreater(db.claim_scan_slot("facebook", 600), 0)
        self.assertEqual(db.claim_scan_slot("threads", 600), 0)

    def test_scan_safety_migration_preserves_prior_values_once(self):
        for key, value in {
            "scan_interval": "3", "threads_scan_interval": "2", "auto_like_enabled": "1",
            "warmup_enabled": "1", "fallback_to_general_posts": "1", "rotate_every_n_comments": "5",
        }.items():
            db.set_setting(key, value)
        conn = db.get_db()
        conn.execute("DELETE FROM settings WHERE key = 'scan_safety_v1'")
        conn.commit()
        conn.close()
        db.init_db()
        for key in ("scan_interval", "threads_scan_interval"):
            self.assertEqual(db.get_setting(key), "10")
        for key in ("auto_like_enabled", "warmup_enabled", "fallback_to_general_posts", "rotate_every_n_comments"):
            self.assertEqual(db.get_setting(key), "0")
        self.assertEqual(db.get_setting("scan_safety_previous_auto_like_enabled"), "1")
        db.set_setting("scan_interval", "20")
        db.init_db()
        self.assertEqual(db.get_setting("scan_interval"), "20")

    def test_checkpoint_hold_persists_and_blocks_manual_send_until_login_check(self):
        from main import DesktopAPI

        db.set_checkpoint_hold("facebook", "Cần xác minh")
        self.assertEqual(db.get_checkpoint_hold("facebook")["reason"], "Cần xác minh")
        api = DesktopAPI()
        self.assertIn("tạm dừng", api.get_state()["live_status"].lower())
        with patch("core.bot_worker.BrowserEngine", side_effect=AssertionError("browser must stay closed")):
            api.worker.start_auto()
        self.assertFalse(api.worker.is_running)
        self.assertIn("tạm dừng", api._manual_comment_error(
            "facebook", "comment_logs", "daily_limit",
            "https://www.facebook.com/page/posts/4", "Chi tiết nhân vật trong bài này rất đáng suy nghĩ!",
        ))
        class FakeBrowser:
            logged = False
            def __init__(self, **kwargs):
                pass
            def check_is_logged_in(self):
                return self.logged
            def close(self):
                pass
        with patch("main.BrowserEngine", FakeBrowser):
            self.assertFalse(api.check_login_status()["is_logged_in"])
            self.assertIsNotNone(db.get_checkpoint_hold("facebook"))
            FakeBrowser.logged = True
            self.assertTrue(api.check_login_status()["is_logged_in"])
        self.assertIsNone(db.get_checkpoint_hold("facebook"))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_path = db.DB_PATH
        db.DB_PATH = str(Path(self.temp.name) / "test.db")
        db.init_db()

    def tearDown(self):
        db.DB_PATH = self.old_path
        self.temp.cleanup()

    def test_daily_count_uses_all_rows_and_review_blocks_repeat(self):
        for _ in range(250):
            db.log_comment("https://www.facebook.com/page/posts/1", "", "failed", "Page", "Lỗi")
        db.log_comment("https://www.facebook.com/page/posts/2", "", "sent", "Page")
        db.log_comment("https://www.facebook.com/page/posts/3", "", "uncertain", "Page", "Cần kiểm tra")
        self.assertEqual(db.count_sent_comments("comment_logs", "2000-01-01", "2100-01-01"), 1)
        self.assertTrue(db.is_post_already_commented("https://www.facebook.com/page/posts/3"))
        self.assertEqual(db.recent_sent_comments("comment_logs"), ["sent"])

    def test_manual_send_is_blocked_at_limit(self):
        from main import DesktopAPI

        api = DesktopAPI()
        db.set_setting("daily_limit", "1")
        db.log_comment("https://www.facebook.com/page/posts/2", "", "sent", "Page")
        error = api._manual_comment_error(
            "facebook", "comment_logs", "daily_limit",
            "https://www.facebook.com/page/posts/4", "Chi tiết nhân vật trong bài này rất đáng suy nghĩ!",
        )
        self.assertIn("giới hạn", error)

    def test_manual_send_is_blocked_while_worker_runs(self):
        from main import DesktopAPI

        api = DesktopAPI()
        api.worker.is_running = True
        error = api._manual_comment_error(
            "facebook", "comment_logs", "daily_limit",
            "https://www.facebook.com/page/posts/4", "Chi tiết nhân vật trong bài này rất đáng suy nghĩ!",
        )
        self.assertIn("dừng chế độ tự động", error)

    def test_skip_reason_is_kept_once_per_day(self):
        url = "https://www.threads.com/@author/post/ABC"
        db.log_skipped_post("threads_comment_logs", url, "snippet", "", "Nội dung quá ngắn")
        db.log_skipped_post("threads_comment_logs", url, "snippet", "", "Nội dung quá ngắn")
        logs = db.get_recent_threads_logs()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["error_message"], "Nội dung quá ngắn")

    def test_review_requires_explicit_resolution_before_retry(self):
        url = "https://www.facebook.com/page/posts/5"
        db.log_comment(url, "", "comment", "Page", "Cần kiểm tra")
        log_id = db.get_recent_logs()[0]["id"]
        self.assertTrue(db.is_post_already_commented(url))
        self.assertTrue(db.resolve_comment_review("comment_logs", log_id, False))
        self.assertFalse(db.is_post_already_commented(url))
        self.assertFalse(db.resolve_comment_review("comment_logs", log_id, True))


class PreviewTests(unittest.TestCase):
    def test_facebook_preview_has_url_used_by_manual_button(self):
        from core.bot_worker import BotWorker

        finished = threading.Event()
        class FakeBrowser:
            def __init__(self, **kwargs):
                pass

            def scan_newsfeed_posts(self, max_posts):
                return [{"url": "https://www.facebook.com/page/posts/123",
                         "content": "Bài review phim có nhắc đến nhân vật chính và đoạn kết rất hay."}]

            def close(self):
                finished.set()

        worker = BotWorker()
        with patch("core.bot_worker.get_checkpoint_hold", return_value=None), patch("core.bot_worker.BrowserEngine", FakeBrowser), patch(
            "core.bot_worker.AIEngine.generate_comment", return_value="Nhân vật chính trong bài này làm tui tò mò ghê!"
        ):
            worker.scan_only()
            self.assertTrue(finished.wait(3))
        self.assertEqual(worker.last_scanned_posts[0]["post_url"], "https://www.facebook.com/page/posts/123")
        self.assertIn("comment_content", worker.last_scanned_posts[0])


if __name__ == "__main__":
    unittest.main()
