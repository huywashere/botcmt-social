import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from PIL import Image

from core import db
from core.hot_film_publisher import publish_hot_film, preview_hot_film, resume_hot_film, resolve_hot_film_platform, _save_webp, _engine, _caption_for_film, valid_facebook_page_url


class HotFilmPublisherTests(unittest.TestCase):
    def test_facebook_page_requires_real_path_or_id(self):
        self.assertFalse(valid_facebook_page_url("https://www.facebook.com"))
        self.assertFalse(valid_facebook_page_url("https://www.facebook.com/profile.php"))
        self.assertTrue(valid_facebook_page_url("https://www.facebook.com/profile.php?id=12345"))
        self.assertTrue(valid_facebook_page_url("https://www.facebook.com/flexphim"))

    def test_facebook_page_scan_preserves_profile_id(self):
        from core.browser_engine import BrowserEngine

        self.assertEqual(BrowserEngine.clean_managed_page_url("/profile.php?id=123&ref=pages"),
                         "https://www.facebook.com/profile.php?id=123")
        self.assertEqual(BrowserEngine.clean_managed_page_url("/profile.php"), "")
        self.assertEqual(BrowserEngine.clean_managed_page_url("https://outside.example/page"), "")

    def test_manual_page_selection_requires_valid_url(self):
        from main import DesktopAPI

        api = DesktopAPI.__new__(DesktopAPI)
        self.assertFalse(api.add_fanpage("Broken", "https://www.facebook.com/profile.php")["success"])
        self.assertFalse(api.select_fanpage("Broken"))
        self.assertTrue(api.add_fanpage("Valid", "https://www.facebook.com/profile.php?id=123")["success"])
        self.assertTrue(api.select_fanpage("Valid"))

    def test_facebook_auto_comment_mode_and_page_preflight(self):
        from core.bot_worker import BotWorker

        db.set_setting("review_required", "1")
        self.assertTrue(BotWorker.review_required())
        db.set_setting("facebook_review_required", "0")
        self.assertFalse(BotWorker.review_required())
        db.set_setting("gemini_api_key", "test-only-key")
        worker = BotWorker()
        self.assertFalse(worker.start_auto())
        self.assertFalse(worker.is_running)

    def test_screenshot_is_saved_as_webp(self):
        image = Image.effect_noise((1280, 900), 30).convert("RGB")
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        png = buffer.getvalue()
        with tempfile.TemporaryDirectory() as root:
            destination = Path(root) / "film-pc.webp"
            self.assertTrue(_save_webp(png, destination))
            self.assertEqual(destination.read_bytes()[8:12], b"WEBP")
            self.assertFalse(_save_webp(b"not a screenshot", destination))

    def test_preview_returns_images_and_never_publishes(self):
        pc = Path(self.temp.name) / "pc.webp"
        mobile = Path(self.temp.name) / "mobile.webp"
        pc.write_bytes(b"pc-image")
        mobile.write_bytes(b"mobile-image")
        film = {"url": "https://flexphim.top/film/preview", "title": "Preview",
                "description": "A description of the film", "image_path": str(pc), "mobile_image_path": str(mobile)}
        with patch("core.hot_film_publisher.select_hot_film", return_value=film), patch(
            "core.hot_film_publisher.remove_generated_images", return_value=[]
        ) as cleanup, patch(
            "core.hot_film_publisher._publish_batch", side_effect=AssertionError("must not publish")
        ):
            result = preview_hot_film(["threads"])
        self.assertTrue(result["success"])
        self.assertTrue(result["pc_image"].startswith("data:image/webp;base64,"))
        self.assertTrue(result["mobile_image"].startswith("data:image/webp;base64,"))
        cleanup.assert_called_once()

    def test_caption_introduces_site_without_relying_on_plot(self):
        description = "Hạ Phi Tuyết mang lời nguyền chết yểu và cùng Hỷ Duyệt đi qua những vụ án bí ẩn. " \
                      "Câu chuyện đưa hai người tới một ngôi làng xa xôi."
        caption, mode = _caption_for_film("Tân Liêu Trai", description)
        self.assertEqual(mode, "site")
        self.assertIn("web phim", caption)
        self.assertNotIn("FlexPhim", caption)
        self.assertNotIn("flexphim.top", caption)
        self.assertNotIn("http", caption)
        self.assertIn("Tân Liêu Trai", caption)
        self.assertNotIn("Hạ Phi Tuyết", caption)
        self.assertLessEqual(len(caption), 260)
        self.assertEqual(_caption_for_film("Tân Liêu Trai", "")[0], caption)
        self.assertEqual(_caption_for_film("FlexPhim bản mới", ""), ("", ""))

    def test_threads_profile_display_link_confirms_caption(self):
        from core.threads_engine import _caption_visible_on_threads

        caption = "Ghé FlexPhim xem Tân Liêu Trai: https://flexphim.top"
        profile_text = "flexphim.top 1 phút Ghé FlexPhim xem Tân Liêu Trai: flexphim.top"
        self.assertTrue(_caption_visible_on_threads(caption, profile_text))
        self.assertFalse(_caption_visible_on_threads(caption, "flexphim.top 1 phút Bài khác: flexphim.top"))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_path = db.DB_PATH
        db.DB_PATH = str(Path(self.temp.name) / "test.db")
        db.init_db()

    def tearDown(self):
        db.DB_PATH = self.old_path
        self.temp.cleanup()

    def test_preflight_failure_never_publishes(self):
        with patch("core.hot_film_publisher._preflight", return_value="X: cần đăng nhập"), patch(
            "core.hot_film_publisher.select_hot_film", side_effect=AssertionError("must not select a film")
        ):
            result = publish_hot_film(["x"])
        self.assertFalse(result["success"])
        self.assertEqual(db.recent_hot_posts(), [])

    def test_one_click_records_each_platform_and_does_not_repeat_film(self):
        film = {"url": "https://flexphim.top/film/hot-film", "title": "Hot Film", "description": "A long movie description", "image_path": "pc.png", "mobile_image_path": "mobile.png", "views": 50}

        class FakeEngine:
            calls = []
            def __init__(self, platform):
                self.platform = platform
            def publish_post(self, caption, image_path):
                self.__class__.calls.append(self.platform)
                assert image_path == ["pc.png", "mobile.png"]
                return True, "Đã xác nhận bài đăng", f"https://example.test/{self.platform}"
            def close(self):
                pass

        with patch("core.hot_film_publisher._preflight", return_value=""), patch(
            "core.hot_film_publisher.select_hot_film", return_value=film
        ), patch(
            "core.hot_film_publisher._engine", side_effect=lambda platform: FakeEngine(platform)
        ), patch("core.hot_film_publisher.remove_generated_images", return_value=[]) as cleanup:
            result = publish_hot_film(["threads", "x"])
            self.assertTrue(result["success"])
            self.assertEqual(FakeEngine.calls, ["threads", "x"])
            self.assertEqual({row["status"] for row in db.recent_hot_posts()}, {"Đã đăng"})
            self.assertEqual({row["mobile_image_path"] for row in db.recent_hot_posts()}, {""})
            publish_hot_film(["threads", "x"])
            self.assertEqual(FakeEngine.calls, ["threads", "x"])
            self.assertEqual(cleanup.call_count, 2)

    def test_selected_threads_accounts_get_separate_confirmed_rows(self):
        other_id = db.add_threads_account("Tài khoản thứ hai")
        second = "threads:" + other_id
        with patch("core.hot_film_publisher.ThreadsEngine") as engine_class:
            _engine(second)
            engine_class.assert_called_once_with(headless=True, account_id=other_id)
        film = {"url": "https://flexphim.top/film/multi-account", "title": "Multi Account",
                "description": "A long movie description", "image_path": "pc.webp", "mobile_image_path": "mobile.webp"}

        class FakeEngine:
            calls = []
            def __init__(self, platform):
                self.platform = platform
            def publish_post(self, caption, paths):
                self.__class__.calls.append(self.platform)
                return True, "Đã xác nhận", "https://example.test/" + self.platform
            def close(self):
                pass

        with patch("core.hot_film_publisher._preflight", return_value=""), patch(
            "core.hot_film_publisher.select_hot_film", return_value=film
        ), patch(
            "core.hot_film_publisher._engine", side_effect=lambda platform: FakeEngine(platform)
        ), patch("core.hot_film_publisher.remove_generated_images", return_value=[]):
            result = publish_hot_film(["threads", second])
        self.assertTrue(result["success"])
        self.assertEqual(FakeEngine.calls, ["threads", second])
        self.assertEqual({row["platform"] for row in db.hot_batch_rows(result["batch_id"])}, {"threads", second})

    def test_threads_one_shot_uses_capture_pipeline_for_selected_account(self):
        from main import DesktopAPI
        account_id = db.add_threads_account("Tài khoản phim")
        api = DesktopAPI.__new__(DesktopAPI)
        api.selected_threads_account = account_id
        with patch.object(DesktopAPI, "start_hot_film_post", return_value={"success": True}) as start:
            self.assertTrue(api.publish_threads_from_flexphim()["success"])
        start.assert_called_once_with(["threads:" + account_id])

    def test_checkpoint_stops_remaining_platforms(self):
        db.set_setting("auto_hot_post_enabled", "1")
        film = {"url": "https://flexphim.top/film/hot-film", "title": "Hot Film", "description": "A long movie description", "image_path": "pc.png", "mobile_image_path": "mobile.png", "views": 50}

        class FakeEngine:
            calls = []
            def __init__(self, platform):
                self.platform = platform
            def publish_post(self, caption, image_path):
                self.__class__.calls.append(self.platform)
                return False, "CHECKPOINT_DETECTED: cần xác minh", ""
            def close(self):
                pass

        with patch("core.hot_film_publisher._preflight", return_value=""), patch(
            "core.hot_film_publisher.select_hot_film", return_value=film
        ), patch(
            "core.hot_film_publisher._engine", side_effect=lambda platform: FakeEngine(platform)
        ), patch("core.hot_film_publisher.remove_generated_images") as cleanup:
            result = publish_hot_film(["threads", "x"])
            cleanup.assert_not_called()
        self.assertFalse(result["success"])
        self.assertEqual(db.get_setting("auto_hot_post_enabled"), "0")
        self.assertEqual(FakeEngine.calls, ["threads"])
        self.assertIsNotNone(db.get_checkpoint_hold("threads"))
        self.assertEqual(len(db.recent_hot_posts()), 2)
        self.assertEqual({row["status"] for row in db.recent_hot_posts()}, {"Lỗi", "Chưa gửi"})

    def test_unconfirmed_threads_post_stops_batch_without_retry(self):
        db.set_setting("auto_hot_post_enabled", "1")
        film = {"url": "https://flexphim.top/film/unconfirmed", "title": "Unconfirmed",
                "description": "A film description", "image_path": "pc.webp", "mobile_image_path": "mobile.webp"}

        class FakeEngine:
            calls = []

            def __init__(self, platform):
                self.platform = platform

            def publish_post(self, caption, paths):
                self.__class__.calls.append(self.platform)
                return False, "Chưa xác nhận được bài đăng: chưa thấy trên trang cá nhân Threads", ""

            def close(self):
                pass

        with patch("core.hot_film_publisher._preflight", return_value=""), patch(
            "core.hot_film_publisher.select_hot_film", return_value=film
        ), patch(
            "core.hot_film_publisher._engine", side_effect=lambda platform: FakeEngine(platform)
        ), patch("core.hot_film_publisher.remove_generated_images") as cleanup:
            result = publish_hot_film(["threads", "x"])
            cleanup.assert_not_called()
        self.assertFalse(result["success"])
        self.assertEqual(result["results"]["threads"]["status"], "Cần kiểm tra")
        self.assertEqual(FakeEngine.calls, ["threads"])
        self.assertEqual(db.get_setting("auto_hot_post_enabled"), "0")
        self.assertFalse(resume_hot_film(result["batch_id"])["success"])

    def test_review_then_resume_sends_only_missing_platform(self):
        pc = Path(self.temp.name) / "pc.webp"
        mobile = Path(self.temp.name) / "mobile.webp"
        pc.write_bytes(b"photo")
        mobile.write_bytes(b"photo")
        film = {"url": "https://flexphim.top/film/resume-film", "title": "Resume Film",
                "image_path": str(pc), "mobile_image_path": str(mobile)}
        batch_id = db.reserve_hot_batch(("threads", "x"), film, "Caption for resume film")
        db.mark_hot_post_sending(batch_id, "threads")
        db.finish_hot_post("threads", film["url"], "Cần kiểm tra", error="Chưa xác nhận")
        self.assertFalse(resume_hot_film(batch_id)["success"])
        self.assertTrue(resolve_hot_film_platform(batch_id, "threads", True)["success"])

        class FakeEngine:
            calls = 0
            def publish_post(self, caption, paths):
                self.__class__.calls += 1
                return True, "Đã xác nhận", "https://x.com/flex/status/123"
            def close(self):
                pass

        with patch("core.hot_film_publisher._preflight", return_value=""), patch(
            "core.hot_film_publisher._engine", return_value=FakeEngine()
        ), patch("core.hot_film_publisher.remove_generated_images", return_value=[]):
            result = resume_hot_film(batch_id)
        self.assertTrue(result["success"])
        self.assertEqual(FakeEngine.calls, 1)
        self.assertEqual({row["status"] for row in db.hot_batch_rows(batch_id)}, {"Đã đăng"})

    def test_publish_engines_reject_invalid_input_before_browser(self):
        from core.browser_engine import BrowserEngine
        from core.x_engine import XEngine

        picture = Path(self.temp.name) / "image.png"
        picture.write_bytes(b"fake image")
        with patch.object(BrowserEngine, "start", side_effect=AssertionError("browser opened")):
            result = BrowserEngine().publish_post("Caption", str(picture), "Page", "https://www.facebook.com")
            self.assertFalse(result[0])
        with patch.object(XEngine, "start", side_effect=AssertionError("browser opened")):
            result = XEngine().publish_post("x" * 281, str(picture))
            self.assertFalse(result[0])


if __name__ == "__main__":
    unittest.main()
