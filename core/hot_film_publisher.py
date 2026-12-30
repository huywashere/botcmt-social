"""Publish a genuinely top-viewed FlexPhim film only after an explicit button press."""

import base64
import os
from io import BytesIO
import re
import uuid
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from PIL import Image

from playwright.sync_api import sync_playwright

from core.browser_engine import BrowserEngine
from core.db import (
    get_checkpoint_hold, get_fanpages, get_selected_fanpage, hot_posted_urls,
    recent_threads_posts, reserve_hot_batch, hot_batch_rows, mark_hot_post_sending,
    finish_hot_post, review_hot_post, clear_hot_batch_images, set_checkpoint_hold,
    valid_hot_platform, threads_account_key, set_setting,
)
from core.guardrails import is_checkpoint_message
from core.publish_images import remove_generated_images
from core.threads_engine import ThreadsEngine
from core.threads_publisher import _caption, _film_url
from core.x_engine import XEngine

SITE = "https://flexphim.top"
PLATFORMS = ("facebook", "threads", "x")


def _save_webp(screenshot, path):
    if len(screenshot) < 30000 or screenshot[:8] != b"\x89PNG\r\n\x1a\n":
        return False
    with Image.open(BytesIO(screenshot)) as image:
        image.convert("RGB").save(path, format="WEBP", quality=83, method=6)
    data = path.read_bytes()
    return 5000 < len(data) <= 10 * 1024 * 1024 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"


def select_hot_film(platforms):
    """Use the same seven-day top-viewed ranking as FlexPhim's homepage."""
    posted = hot_posted_urls(platforms)
    if any(platform == "threads" or platform.startswith("threads:") for platform in platforms):
        posted.update(item["film_url"] for item in recent_threads_posts(1000))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page(locale="vi-VN", viewport={"width": 1280, "height": 900}, device_scale_factor=1)
            home = page.goto(SITE, wait_until="domcontentloaded", timeout=25000)
            if not home or home.status >= 400:
                raise RuntimeError("FlexPhim chưa tải được trang chủ; chưa thể chọn phim đang hot")
            response = page.request.get(SITE + "/api/v1/movies/top-viewed?limit=20", timeout=15000)
            if response.status != 200 or "json" not in response.headers.get("content-type", ""):
                raise RuntimeError("FlexPhim chưa trả về bảng phim xem nhiều; chưa đăng bài")
            ranked = response.json()
            if not isinstance(ranked, list) or not ranked:
                raise RuntimeError("Bảng phim xem nhiều đang trống; chưa đăng bài")
            for item in ranked:
                if not isinstance(item, dict):
                    continue
                slug = str(item.get("slug") or "")
                if not re.fullmatch(r"[a-z0-9-]+", slug):
                    continue
                url = _film_url("/film/" + slug)
                if not url or url in posted:
                    continue
                try:
                    detail = page.goto(url, wait_until="domcontentloaded", timeout=25000)
                except Exception:
                    continue
                if not detail or detail.status >= 400:
                    continue
                try:
                    heading = page.locator("h1").first
                    heading.wait_for(timeout=10000)
                    title = " ".join(heading.inner_text().split())
                    if not title or len(title) > 100:
                        continue
                    description_heading = page.get_by_role("heading", name="Nội Dung Phim").first
                    description = description_heading.evaluate(
                        "el => [...el.parentElement.querySelectorAll('p')].map(p => p.innerText).filter(s => s.length > 50).join(' ')"
                    )
                    description = " ".join(description.split())[:1600]
                    if len(description) < 60:
                        continue
                    page.wait_for_function(
                        "() => [...document.querySelectorAll('main img')].some(img => {"
                        "const r = img.getBoundingClientRect(); return r.width >= 180 && r.height >= 270 && img.naturalWidth > 0})",
                        timeout=8000,
                    )
                    # Some page images remain at opacity zero after loading in headless Chromium.
                    # Reveal only images whose pixels have loaded before taking the screenshot.
                    page.evaluate(
                        "() => document.querySelectorAll('main img').forEach(img => {"
                        "if (img.naturalWidth > 0) img.style.setProperty('opacity', '1', 'important')})"
                    )
                    image_dir = Path(os.path.dirname(os.path.dirname(__file__))) / "social_post_images"
                    image_dir.mkdir(exist_ok=True)
                    capture_id = uuid.uuid4().hex[:12]
                    image_path = image_dir / f"hot-{slug}-{capture_id}-pc.webp"
                    mobile_image_path = image_dir / f"hot-{slug}-{capture_id}-mobile.webp"
                    captured = False
                    try:
                        screenshot = page.screenshot(full_page=False)
                        if len(screenshot) < 40000 or not _save_webp(screenshot, image_path):
                            continue
                        mobile_context = browser.new_context(
                            viewport={"width": 390, "height": 844}, device_scale_factor=1,
                            is_mobile=True, has_touch=True, locale="vi-VN",
                        )
                        try:
                            mobile_page = mobile_context.new_page()
                            mobile_response = mobile_page.goto(url, wait_until="domcontentloaded", timeout=25000)
                            if not mobile_response or mobile_response.status >= 400:
                                continue
                            mobile_page.locator("h1").first.wait_for(timeout=10000)
                            if " ".join(mobile_page.locator("h1").first.inner_text().split()) != title:
                                continue
                            mobile_page.wait_for_function(
                                "() => [...document.querySelectorAll('main img')].some(img => {"
                                "const r = img.getBoundingClientRect(); return r.width >= 180 && r.height >= 270 "
                                "&& r.top >= 0 && r.top < 700 && img.naturalWidth > 0})",
                                timeout=15000,
                            )
                            mobile_page.evaluate(
                                "() => document.querySelectorAll('main img').forEach(img => {"
                                "if (img.naturalWidth > 0) img.style.setProperty('opacity', '1', 'important')})"
                            )
                            mobile_screenshot = mobile_page.screenshot(full_page=False)
                            if not _save_webp(mobile_screenshot, mobile_image_path):
                                continue
                        finally:
                            mobile_context.close()
                        captured = True
                        return {"url": url, "title": title, "description": description,
                                "image_path": str(image_path), "mobile_image_path": str(mobile_image_path),
                                "views": item.get("views")}
                    finally:
                        if not captured:
                            image_path.unlink(missing_ok=True)
                            mobile_image_path.unlink(missing_ok=True)
                except Exception:
                    continue
        finally:
            browser.close()
    raise RuntimeError("Chưa có phim hot mới với trang chi tiết và mô tả đủ rõ")


def _facebook_page():
    selected = get_selected_fanpage()
    return next((page for page in get_fanpages() if page["page_name"] == selected and valid_facebook_page_url(page.get("page_url"))), None)


def valid_facebook_page_url(url):
    if not isinstance(url, str):
        return False
    parts = urlparse(url)
    if parts.scheme != "https" or parts.hostname not in {"www.facebook.com", "facebook.com"}:
        return False
    path = parts.path.strip("/")
    if not path:
        return False
    if path == "profile.php":
        return any(value.isdigit() for value in parse_qs(parts.query).get("id", []))
    return path not in {"home.php", "login", "checkpoint"}


def _engine(platform):
    if platform.startswith("threads:"):
        return ThreadsEngine(headless=True, account_id=platform.split(":", 1)[1])
    return {"facebook": BrowserEngine, "threads": ThreadsEngine, "x": XEngine}[platform](headless=True)


def _hold_key(platform):
    return threads_account_key(platform.split(":", 1)[1]) if platform.startswith("threads:") else platform


def _preflight(platform):
    engine = _engine(platform)
    try:
        if not engine.check_is_logged_in():
            set_checkpoint_hold(_hold_key(platform), "Phiên đăng nhập không hợp lệ hoặc cần xác minh thủ công")
            return f"{platform}: cần đăng nhập hoặc xác minh thủ công"
        if platform == "facebook":
            page = _facebook_page()
            if not page:
                return "Facebook: cần quét và chọn Fanpage có URL hợp lệ"
            switched, message = engine.switch_to_fanpage(page["page_name"])
            if not switched:
                return f"Facebook: {message}"
        return ""
    finally:
        engine.close()


def _remove_batch_images(batch_id):
    rows = hot_batch_rows(batch_id)
    if not rows:
        return False
    paths = (rows[0]["image_path"], rows[0]["mobile_image_path"])
    if not all(row["status"] == "Đã đăng" for row in rows):
        return False
    errors = remove_generated_images(paths, "social_post_images", r"hot-[a-z0-9-]+-(?:pc|mobile)\.webp")
    if errors or any(path and Path(path).exists() for path in paths):
        return False
    clear_hot_batch_images(batch_id)
    return True


def _caption_for_film(title, description, max_length=260):
    """Prefer Gemini; fall back to an exact excerpt of the film description."""
    caption = _caption(title, description, max_length=max_length)
    if caption:
        return caption, "ai"
    clean = " ".join(re.sub(r"https?://\S+|www\.\S+|#[\w]+", "", description).split())
    prefix, suffix = f"{title}: ", " Bạn nghĩ sao về câu chuyện này?"
    budget = min(160, max_length - len(prefix) - len(suffix) - 1)
    if budget < 35 or len(clean) < 45:
        return "", ""
    sentences = re.split(r"(?<=[.!?])\s+", clean)
    excerpt = next((sentence for sentence in sentences if 35 <= len(sentence) <= budget), "")
    if not excerpt:
        excerpt = clean[:budget]
        if len(clean) > budget:
            excerpt = excerpt.rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"
    caption = prefix + excerpt + suffix
    return (caption, "description") if 35 <= len(caption) <= max_length else ("", "")


def _publish_batch(batch_id):
    rows = hot_batch_rows(batch_id)
    if not rows:
        return {"success": False, "message": "Không tìm thấy lượt đăng"}
    film_url, title = rows[0]["film_url"], rows[0]["film_title"]
    results = {row["platform"]: {"success": True, "status": "Đã đăng", "message": "Đã đăng trước đó", "post_url": row["post_url"]}
               for row in rows if row["status"] == "Đã đăng"}
    for row in rows:
        platform = row["platform"]
        if row["status"] != "Chưa gửi":
            continue
        if get_checkpoint_hold(_hold_key(platform)):
            results[platform] = {"success": False, "status": "Chưa gửi", "message": "Đã tạm dừng để xác minh"}
            break
        if not mark_hot_post_sending(batch_id, platform):
            results[platform] = {"success": False, "status": "Cần kiểm tra", "message": "Trạng thái đã thay đổi; kiểm tra thủ công"}
            break
        engine = _engine(platform)
        try:
            caption = row["caption"]
            images = [row["image_path"], row["mobile_image_path"]]
            if platform == "facebook":
                page = _facebook_page()
                success, message, post_url = engine.publish_post(caption, images, page["page_name"], page["page_url"])
            else:
                success, message, post_url = engine.publish_post(caption, images)
            if is_checkpoint_message(message):
                set_checkpoint_hold(_hold_key(platform), message)
            status = "Đã đăng" if success else ("Cần kiểm tra" if "chưa xác nhận" in message.casefold() else "Lỗi")
            finish_hot_post(platform, film_url, status, post_url, message)
            results[platform] = {"success": success, "status": status, "message": message, "post_url": post_url}
            if is_checkpoint_message(message) or status in {"Cần kiểm tra", "Lỗi"}:
                break
        except Exception as exc:
            message = str(exc)
            if is_checkpoint_message(message):
                set_checkpoint_hold(_hold_key(platform), message)
            finish_hot_post(platform, film_url, "Cần kiểm tra", error=message)
            results[platform] = {"success": False, "status": "Cần kiểm tra", "message": "Chưa xác nhận kết quả; kiểm tra thủ công"}
            break
        finally:
            engine.close()
    current = hot_batch_rows(batch_id)
    all_posted = bool(current) and all(row["status"] == "Đã đăng" for row in current)
    if not all_posted:
        set_setting("auto_hot_post_enabled", "0")
    images_removed = _remove_batch_images(batch_id) if all_posted else False
    return {"success": all_posted, "batch_id": batch_id, "film": title, "film_url": film_url,
            "results": results, "images_removed": images_removed,
            "message": f"Đã xử lý phim hot {title} trên {sum(row['status'] == 'Đã đăng' for row in current)}/{len(current)} nền tảng"
                       + ("; ảnh tạm chưa xóa được" if all_posted and not images_removed else "")}


def publish_hot_film(platforms):
    """Preflight every selected account, then post once per platform with no retries."""
    platforms = tuple(dict.fromkeys(platforms))
    if not platforms or any(not valid_hot_platform(platform) for platform in platforms):
        return {"success": False, "message": "Chọn ít nhất một nền tảng hợp lệ"}
    held = [platform for platform in platforms if get_checkpoint_hold(_hold_key(platform))]
    if held:
        return {"success": False, "message": "Đang tạm dừng để xác minh: " + ", ".join(held)}
    for platform in platforms:
        error = _preflight(platform)
        if error:
            return {"success": False, "message": error}
    film = select_hot_film(platforms)
    caption, caption_mode = _caption_for_film(film["title"], film["description"])
    if not caption:
        remove_generated_images((film["image_path"], film["mobile_image_path"]),
                                "social_post_images", r"hot-[a-z0-9-]+-(?:pc|mobile)\.webp")
        return {"success": False, "message": "AI chưa tạo được caption bám đúng mô tả phim hot"}
    batch_id = reserve_hot_batch(platforms, film, caption)
    if not batch_id:
        remove_generated_images((film["image_path"], film["mobile_image_path"]),
                                "social_post_images", r"hot-[a-z0-9-]+-(?:pc|mobile)\.webp")
        return {"success": False, "message": "Phim đã có trong lịch sử đăng; chưa gửi trùng"}
    result = _publish_batch(batch_id)
    result["caption_mode"] = caption_mode
    return result


def preview_hot_film(platforms):
    """Capture and compose a draft, then remove the temporary files without publishing."""
    platforms = tuple(dict.fromkeys(platforms))
    if not platforms or any(not valid_hot_platform(platform) for platform in platforms):
        return {"success": False, "message": "Chọn ít nhất một nền tảng hợp lệ"}
    film = select_hot_film(platforms)
    paths = (film["image_path"], film["mobile_image_path"])
    try:
        caption, caption_mode = _caption_for_film(film["title"], film["description"])
        images = ["data:image/webp;base64," + base64.b64encode(Path(path).read_bytes()).decode("ascii") for path in paths]
        return {"success": bool(caption), "message": "Đã chụp trang phim và tạo caption; chưa đăng bài" if caption else
                "Đã chụp trang phim nhưng mô tả chưa đủ để tạo caption; chưa đăng bài",
                "title": film["title"], "film_url": film["url"], "caption": caption,
                "caption_mode": caption_mode,
                "pc_image": images[0], "mobile_image": images[1]}
    finally:
        remove_generated_images(paths, "social_post_images", r"hot-[a-z0-9-]+-(?:pc|mobile)\.webp")


def resume_hot_film(batch_id):
    rows = hot_batch_rows(batch_id)
    if not rows:
        return {"success": False, "message": "Không tìm thấy lượt đăng phim hot"}
    if any(row["status"] in {"Đang gửi", "Cần kiểm tra", "Lỗi"} for row in rows):
        return {"success": False, "message": "Hãy xác nhận các nền tảng cần kiểm tra trước khi tiếp tục"}
    pending = [row for row in rows if row["status"] == "Chưa gửi"]
    if not pending:
        return {"success": False, "message": "Không còn nền tảng nào chưa gửi"}
    images = (rows[0]["image_path"], rows[0]["mobile_image_path"])
    if not all(path and Path(path).is_file() for path in images):
        return {"success": False, "message": "Ảnh tạm của lượt đăng không còn; chưa gửi lại"}
    for row in pending:
        error = _preflight(row["platform"])
        if error:
            return {"success": False, "message": error}
    return _publish_batch(batch_id)


def resolve_hot_film_platform(batch_id, platform, was_sent):
    if not review_hot_post(batch_id, platform, was_sent):
        return {"success": False, "message": "Lượt đăng không còn cần xác nhận"}
    removed = _remove_batch_images(batch_id)
    return {"success": True, "message": "Đã ghi nhận: " + ("đã đăng" if was_sent else "chưa đăng")
            + ("; đã dọn ảnh tạm" if removed else "")}
