"""Check signed-in post composers with WebP attachments without submitting."""

import tempfile
from pathlib import Path

from PIL import Image

from core.browser_engine import BrowserEngine
from core.db import get_fanpages, get_selected_fanpage, valid_hot_platform
from core.comment_image import selected_comment_image
from core.guardrails import valid_post_url
from core.threads_engine import ThreadsEngine
from core.x_engine import XEngine

PLATFORMS = {"facebook", "threads", "x"}


def check_composers(platforms):
    selected = tuple(dict.fromkeys(platforms))
    if not selected or any(not valid_hot_platform(platform) for platform in selected):
        return {"success": False, "message": "Nền tảng không hợp lệ", "results": {}}
    results = {}
    with tempfile.TemporaryDirectory(prefix="flexphim-composer-check-") as directory:
        images = []
        for name, size in (("pc", (1280, 900)), ("mobile", (390, 844))):
            path = Path(directory) / f"{name}.webp"
            Image.new("RGB", size, "#345678").save(path, format="WEBP", quality=85)
            images.append(str(path))
        for platform in selected:
            engine = (ThreadsEngine(headless=True, account_id=platform.split(":", 1)[1])
                      if platform.startswith("threads:") else
                      {"facebook": BrowserEngine, "threads": ThreadsEngine, "x": XEngine}[platform](headless=True))
            try:
                if not engine.check_is_logged_in():
                    results[platform] = {"success": False, "message": "Chưa đăng nhập hoặc đang cần xác minh"}
                    continue
                caption = "Kiểm tra khung soạn FlexPhim, không đăng bài."
                if platform == "facebook":
                    page_name = get_selected_fanpage()
                    page = next((item for item in get_fanpages() if item["page_name"] == page_name and item.get("page_url")), None)
                    if not page:
                        results[platform] = {"success": False, "message": "Chưa chọn Fanpage có URL hợp lệ"}
                        continue
                    success, message, _ = engine.publish_post(caption, images, page_name, page["page_url"], dry_run=True)
                else:
                    success, message, _ = engine.publish_post(caption, images, dry_run=True)
                results[platform] = {"success": success, "message": message}
            except Exception as exc:
                results[platform] = {"success": False, "message": f"Không kiểm tra được khung soạn: {exc}"}
            finally:
                try:
                    engine.close()
                except Exception:
                    pass
    return {"success": all(item["success"] for item in results.values()), "results": results,
            "message": "Đã kiểm tra khung soạn; không có bài nào được đăng"}


def check_comment_composer(platform, post_url):
    if platform not in PLATFORMS or not valid_post_url(post_url, platform):
        return {"success": False, "message": "URL bài viết không hợp lệ"}
    with tempfile.TemporaryDirectory(prefix="flexphim-comment-check-") as directory:
        image_path = selected_comment_image()
        if not image_path:
            path = Path(directory) / "comment-check.webp"
            Image.new("RGB", (500, 500), "#345678").save(path, format="WEBP", quality=85)
            image_path = str(path)
        engine = {"facebook": BrowserEngine, "threads": ThreadsEngine, "x": XEngine}[platform](headless=True)
        try:
            if not engine.check_is_logged_in():
                return {"success": False, "message": "Chưa đăng nhập hoặc đang cần xác minh"}
            comment = "Kiểm tra khung bình luận FlexPhim, không gửi."
            if platform == "facebook":
                success, message = engine.comment_on_post(post_url, comment, image_path=image_path, dry_run=True)
            elif platform == "threads":
                success, message = engine.comment_on_thread(post_url, comment, image_path=image_path, dry_run=True)
            else:
                success, message = engine.comment_on_tweet(post_url, comment, image_path=image_path, dry_run=True)
            return {"success": success, "message": message}
        except Exception as exc:
            return {"success": False, "message": f"Không kiểm tra được khung bình luận: {exc}"}
        finally:
            try:
                engine.close()
            except Exception:
                pass
