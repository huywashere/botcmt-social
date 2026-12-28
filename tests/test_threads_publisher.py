import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import db
from core.threads_publisher import _caption, _film_url, publish_one_threads_post


class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_path = db.DB_PATH
        db.DB_PATH = str(Path(self.temp.name) / "test.db")
        db.init_db()

    def tearDown(self):
        db.DB_PATH = self.old_path
        self.temp.cleanup()

    def test_film_url_only_accepts_flexphim_detail(self):
        self.assertEqual(_film_url("/film/ten-phim"), "https://flexphim.top/film/ten-phim")
        self.assertEqual(_film_url("https://evil.example/film/ten-phim"), "")
        self.assertEqual(_film_url("/watch/ten-phim"), "")

    def test_one_click_reserves_film_and_does_not_retry_uncertain_post(self):
        film = {"url": "https://flexphim.top/film/test-film", "title": "Test Film", "description": "A long description", "image_path": str(Path(self.temp.name) / "image.jpg")}

        class FakeEngine:
            calls = 0
            def __init__(self, **kwargs):
                pass
            def check_is_logged_in(self):
                return True
            def publish_post(self, caption, image_path):
                self.__class__.calls += 1
                return False, "Chưa xác nhận được bài đăng; cần kiểm tra thủ công", ""
            def close(self):
                pass

        with patch("core.threads_publisher._select_film_and_image", return_value=film), patch(
            "core.threads_publisher._caption", return_value="Test Film có chi tiết đáng chú ý. Bạn nghĩ sao?"
        ), patch("core.threads_publisher.ThreadsEngine", FakeEngine), patch(
            "core.threads_publisher.remove_generated_images"
        ) as cleanup:
            result = publish_one_threads_post()
            self.assertFalse(result["success"])
            self.assertEqual(db.recent_threads_posts()[0]["status"], "Cần kiểm tra")
            cleanup.assert_not_called()
            publish_one_threads_post()
            self.assertEqual(FakeEngine.calls, 1)
            cleanup.assert_called_once()

    def test_checkpoint_blocks_one_click_before_browser(self):
        db.set_checkpoint_hold("threads", "Cần xác minh")
        with patch("core.threads_publisher._select_film_and_image", side_effect=AssertionError("must not read site")):
            self.assertFalse(publish_one_threads_post()["success"])


if __name__ == "__main__":
    unittest.main()
