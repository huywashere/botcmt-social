"""One post per explicit button press, using public FlexPhim film pages."""

import json
import os
import re
import uuid
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from playwright.sync_api import sync_playwright

from core.db import get_setting, recent_threads_posts, reserve_threads_post, finish_threads_post, clear_threads_post_image, get_checkpoint_hold, set_checkpoint_hold
from core.guardrails import is_checkpoint_message
from core.publish_images import remove_generated_images
from core.threads_engine import ThreadsEngine

SITE = "https://flexphim.top"


def _film_url(value):
    parsed = urlparse(urljoin(SITE, value or ""))
    if parsed.scheme != "https" or parsed.hostname != "flexphim.top" or not re.fullmatch(r"/film/[a-z0-9-]+/?", parsed.path):
        return ""
    return SITE + parsed.path.rstrip("/")


def _film_data(page, url):
    response = page.goto(url, wait_until="domcontentloaded", timeout=25000)
    if not response or response.status >= 400:
        return None
    try:
        page.locator("h1").first.wait_for(timeout=12000)
        title = " ".join(page.locator("h1").first.inner_text().split())
        if not title or len(title) > 100:
            return None
        heading = page.get_by_role("heading", name="Nội Dung Phim").first
        description = heading.evaluate("el => { const box = el.parentElement; return [...box.querySelectorAll('p')].map(p => p.innerText).filter(s => s.length > 50).join(' ') }")
        description = " ".join(description.split())[:1600]
        images = page.locator('img[alt*="Cảnh phim"]')
        if len(description) < 60 or images.count() == 0:
            return None
        return {"url": url, "title": title, "description": description, "image_urls": [images.nth(i).get_attribute("src") for i in range(min(images.count(), 4))]}
    except Exception:
        return None


def _caption(title, description, max_length=500):
    key = get_setting("gemini_api_key", "").strip()
    if not key:
        return ""
    prompt = (
        "Viết một caption tiếng Việt tự nhiên cho bài đăng mạng xã hội về phim bên dưới. "
        "Chỉ dùng sự kiện có trong phần mô tả, không khẳng định đã xem, không bịa diễn biến hoặc đánh giá. "
        f"Gợi một câu hỏi thảo luận; không thêm hashtag, link hoặc lời mời quảng cáo. Tối đa {max_length} ký tự. "
        "Trả về JSON đúng mẫu: {\"evidence\":\"đoạn nguyên văn 8-100 ký tự từ mô tả\",\"caption\":\"caption 1-3 câu\"}. "
        f"Tên phim: {title}\nMô tả: {description}"
    )
    payload = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.5, "maxOutputTokens": 400}}
    try:
        response = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={key}",
            json=payload, timeout=20,
        )
        response.raise_for_status()
        raw = response.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.I)
        answer = json.loads(raw)
        evidence = " ".join(str(answer.get("evidence", "")).split())
        caption = " ".join(str(answer.get("caption", "")).split())
        if not 8 <= len(evidence) <= 100 or evidence.casefold() not in description.casefold():
            return ""
        evidence_words = set(re.findall(r"\w{4,}", evidence.casefold()))
        caption_words = set(re.findall(r"\w{4,}", caption.casefold()))
        if not evidence_words & caption_words or title.casefold() not in caption.casefold():
            return ""
        if not 35 <= len(caption) <= max_length or re.search(r"https?://|www\.|#[\w]+", caption):
            return ""
        return caption
    except Exception:
        return ""


def _select_film_and_image():
    posted = {item["film_url"] for item in recent_threads_posts(100)}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page(locale="vi-VN", viewport={"width": 1280, "height": 900})
            response = page.goto(SITE + "/films", wait_until="domcontentloaded", timeout=25000)
            if not response or response.status >= 400:
                raise RuntimeError("FlexPhim chưa cho đọc danh sách phim lúc này")
            page.locator('a[href^="/film/"]').first.wait_for(timeout=12000)
            candidates = page.locator('a[href^="/film/"]').evaluate_all("els => [...new Set(els.map(el => el.getAttribute('href')))].slice(0, 18)")
            for path in candidates:
                url = _film_url(path)
                if not url or url in posted:
                    continue
                film = _film_data(page, url)
                if not film:
                    continue
                out_dir = Path(os.path.dirname(os.path.dirname(__file__))) / "threads_post_images"
                out_dir.mkdir(exist_ok=True)
                image_path = out_dir / (url.rsplit("/", 1)[-1] + "-" + uuid.uuid4().hex[:12] + ".jpg")
                for image_url in film["image_urls"][1:] + film["image_urls"][:1]:
                    if not image_url or not image_url.startswith("https://image.tmdb.org/"):
                        continue
                    try:
                        image_response = page.request.get(image_url, timeout=10000)
                        if image_response.status != 200 or "image/jpeg" not in image_response.headers.get("content-type", ""):
                            continue
                        data = image_response.body()
                        if len(data) < 20000 or not data.startswith(b"\xff\xd8"):
                            continue
                        image_path.write_bytes(data)
                        return {"url": url, "title": film["title"], "description": film["description"], "image_path": str(image_path)}
                    except Exception:
                        continue
        finally:
            browser.close()
    raise RuntimeError("Chưa tìm được phim mới có mô tả và ảnh cảnh phim hợp lệ")


def publish_one_threads_post():
    """Run once after an explicit click. Never retry an uncertain submission."""
    if get_checkpoint_hold("threads"):
        return {"success": False, "message": "Threads đang tạm dừng để xác minh; hãy kiểm tra đăng nhập thủ công"}
    film = _select_film_and_image()
    caption = _caption(film["title"], film["description"])
    if not caption:
        remove_generated_images((film["image_path"],), "threads_post_images", r"[a-z0-9-]+\.jpg")
        return {"success": False, "message": "AI chưa tạo được caption bám đúng mô tả phim"}
    engine = ThreadsEngine(headless=True)
    reserved = False
    try:
        if not engine.check_is_logged_in():
            set_checkpoint_hold("threads", "Phiên Threads không hợp lệ hoặc cần xác minh thủ công")
            remove_generated_images((film["image_path"],), "threads_post_images", r"[a-z0-9-]+\.jpg")
            return {"success": False, "message": "Chưa đăng nhập Threads; đã tạm dừng"}
        if not reserve_threads_post(film["url"], film["title"], caption, film["image_path"]):
            remove_generated_images((film["image_path"],), "threads_post_images", r"[a-z0-9-]+\.jpg")
            return {"success": False, "message": "Phim này đã có trong lịch sử đăng Threads"}
        reserved = True
        success, message, post_url = engine.publish_post(caption, film["image_path"])
        if is_checkpoint_message(message):
            set_checkpoint_hold("threads", message)
        status = "Đã đăng" if success else ("Cần kiểm tra" if "chưa xác nhận" in message.casefold() else "Lỗi")
        finish_threads_post(film["url"], status, post_url, message)
        if success:
            cleanup_errors = remove_generated_images((film["image_path"],), "threads_post_images", r"[a-z0-9-]+\.jpg")
            if cleanup_errors:
                message += "; chưa xóa được ảnh tạm: " + "; ".join(cleanup_errors)
            elif not Path(film["image_path"]).exists():
                clear_threads_post_image(film["url"])
        return {"success": success, "message": message, "post_url": post_url, "film": film["title"]}
    except Exception as exc:
        message = str(exc)
        if is_checkpoint_message(message):
            set_checkpoint_hold("threads", message)
        if reserved:
            finish_threads_post(film["url"], "Cần kiểm tra", error=message)
        return {"success": False, "message": "Chưa xác nhận kết quả đăng; hãy kiểm tra Threads thủ công"}
    finally:
        engine.close()
