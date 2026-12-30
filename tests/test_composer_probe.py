import unittest
from pathlib import Path
from unittest.mock import patch

from core.composer_probe import check_composers, check_comment_composer


class ComposerProbeTests(unittest.TestCase):
    def test_selected_threads_profile_is_used_for_dry_run(self):
        account_id = "a" * 32

        class FakeThreads:
            selected = None
            dry_run = None
            def __init__(self, headless=True, account_id="default"):
                self.__class__.selected = account_id
            def check_is_logged_in(self):
                return True
            def publish_post(self, caption, paths, dry_run=False):
                self.__class__.dry_run = dry_run
                return True, "Chưa đăng", ""
            def close(self):
                pass

        with patch("core.composer_probe.valid_hot_platform", return_value=True), patch(
            "core.composer_probe.ThreadsEngine", FakeThreads
        ):
            result = check_composers(("threads:" + account_id,))
        self.assertTrue(result["success"])
        self.assertEqual(FakeThreads.selected, account_id)
        self.assertTrue(FakeThreads.dry_run)

    def test_post_and_comment_probes_use_dry_run(self):
        class FakeThreads:
            calls = []
            def __init__(self, headless=True):
                pass
            def check_is_logged_in(self):
                return True
            def publish_post(self, caption, paths, dry_run=False):
                self.__class__.calls.append(("post", dry_run, len(paths), all(Path(path).is_file() for path in paths)))
                return True, "Chưa đăng", ""
            def comment_on_thread(self, url, text, image_path="", dry_run=False):
                self.__class__.calls.append(("comment", dry_run, bool(text), Path(image_path).is_file()))
                return True, "Chưa gửi"
            def close(self):
                pass

        with patch("core.composer_probe.ThreadsEngine", FakeThreads), patch(
            "core.composer_probe.selected_comment_image", return_value=""
        ):
            self.assertTrue(check_composers(("threads",))["success"])
            self.assertTrue(check_comment_composer(
                "threads", "https://www.threads.com/@flexphim/post/Example123"
            )["success"])
        self.assertEqual(FakeThreads.calls, [("post", True, 2, True), ("comment", True, True, True)])


if __name__ == "__main__":
    unittest.main()
