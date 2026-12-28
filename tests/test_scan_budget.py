import threading
import time
import unittest
from unittest.mock import patch

from core.browser_engine import BrowserEngine
from core.guardrails import conservative_scan_minutes
from core.threads_engine import ThreadsEngine
from core.bot_worker import BotWorker
from core.threads_worker import ThreadsWorker


class ScanBudgetTests(unittest.TestCase):
    def test_interval_clamps_old_or_invalid_settings(self):
        self.assertEqual(conservative_scan_minutes("2"), 10)
        self.assertEqual(conservative_scan_minutes("20"), 20)
        self.assertEqual(conservative_scan_minutes("bad"), 10)
        self.assertEqual(conservative_scan_minutes("500"), 120)

    def test_facebook_feed_reads_three_viewports_at_most(self):
        class Page:
            url = "https://www.facebook.com/"
            def __init__(self):
                self.scrolls = 0
                self.extracts = 0
                self.reloads = 0
            def reload(self, **kwargs):
                self.reloads += 1
                return None
            def evaluate(self, script):
                if script.startswith("window.scrollBy"):
                    self.scrolls += 1
                elif script.startswith("() =>"):
                    self.extracts += 1
                    return []
                return None

        engine = BrowserEngine()
        engine.page = Page()
        with patch("core.browser_engine.checkpoint_reason", return_value=""), patch("core.browser_engine.claim_scan_slot", return_value=0), patch("core.browser_engine.time.sleep"):
            self.assertEqual(engine.scan_newsfeed_posts(max_posts=50), [])
        self.assertEqual(engine.page.scrolls, 2)
        self.assertEqual(engine.page.extracts, 3)
        self.assertEqual(engine.page.reloads, 1)

    def test_facebook_scan_error_stops_instead_of_returning_empty(self):
        class Page:
            url = "https://www.facebook.com/"
            def reload(self, **kwargs):
                return None
            def evaluate(self, script):
                if script.startswith("() =>"):
                    raise RuntimeError("Feed failed to load")
        engine = BrowserEngine()
        engine.page = Page()
        with patch("core.browser_engine.checkpoint_reason", return_value=""), patch("core.browser_engine.claim_scan_slot", return_value=0):
            with self.assertRaisesRegex(RuntimeError, "Feed failed"):
                engine.scan_newsfeed_posts()

    def test_threads_uses_one_search_page_and_no_automatic_fallback(self):
        class Response:
            status = 200
        class Mouse:
            def __init__(self):
                self.wheels = 0
            def wheel(self, *args):
                self.wheels += 1
        class Page:
            def __init__(self):
                self.urls = []
                self.mouse = Mouse()
            def goto(self, url, **kwargs):
                self.urls.append(url)
                return Response()
            def query_selector_all(self, selector):
                return []

        engine = ThreadsEngine()
        engine.page = Page()
        with patch.object(engine, "start"), patch("core.threads_engine.checkpoint_reason", return_value=""), patch("core.threads_engine.claim_scan_slot", return_value=0), patch(
            "core.threads_engine.get_setting", side_effect=lambda key, default="": default
        ), patch("core.threads_engine.time.sleep"):
            self.assertEqual(engine.scan_movie_threads(max_posts=50), [])
        self.assertEqual(len(engine.page.urls), 1)
        self.assertEqual(engine.page.mouse.wheels, 1)

    def test_threads_rate_limit_stops_before_scrolling(self):
        class Response:
            status = 429
        class Page:
            def goto(self, *args, **kwargs):
                return Response()
        engine = ThreadsEngine()
        engine.page = Page()
        with patch.object(engine, "start"), patch("core.threads_engine.claim_scan_slot", return_value=0):
            with self.assertRaisesRegex(RuntimeError, "CHECKPOINT_DETECTED"):
                engine.scan_movie_threads(keywords=["phim"])

    def test_duplicate_preview_does_not_start_second_browser(self):
        for module, worker_class, engine_name in (
            ("core.bot_worker", BotWorker, "BrowserEngine"),
            ("core.threads_worker", ThreadsWorker, "ThreadsEngine"),
        ):
            with self.subTest(module=module):
                started = threading.Event()
                release = threading.Event()
                class FakeEngine:
                    calls = 0
                    def __init__(self, **kwargs):
                        self.__class__.calls += 1
                    def scan_newsfeed_posts(self, **kwargs):
                        started.set()
                        release.wait(3)
                        return []
                    def scan_movie_threads(self, **kwargs):
                        started.set()
                        release.wait(3)
                        return []
                    def close(self):
                        pass

                worker = worker_class()
                with patch(f"{module}.{engine_name}", FakeEngine), patch(
                    f"{module}.get_checkpoint_hold", return_value=None
                ), patch(f"{module}.get_setting", side_effect=lambda key, default="": "key" if key == "gemini_api_key" else default):
                    worker.scan_only()
                    self.assertTrue(started.wait(2))
                    worker.scan_only()
                    worker.start_auto()
                    self.assertEqual(FakeEngine.calls, 1)
                    self.assertFalse(worker.is_running)
                    release.set()
                    for _ in range(30):
                        if not worker.scan_running:
                            break
                        time.sleep(0.05)
                    self.assertFalse(worker.scan_running)


if __name__ == "__main__":
    unittest.main()
