"""Checks shared by the three publishing flows.

An uncertain submission is never treated as a successful comment. The caller
must review it instead of retrying automatically, since a retry can duplicate it.
"""

import re
import time
import json
import os
from difflib import SequenceMatcher
from datetime import datetime, timedelta
from urllib.parse import urlparse


def valid_post_url(url, platform):
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = parsed.path.lower()
        if parsed.scheme != "https" or not host or parsed.username or parsed.password:
            return False
        if platform == "facebook":
            return host in {"facebook.com", "www.facebook.com", "m.facebook.com"} and (
                any(part in path for part in ("/posts/", "/videos/", "/permalink/", "/photo", "/reel/", "/watch"))
                or (path == "/story.php" and "story_fbid=" in parsed.query)
            )
        if platform == "threads":
            return host in {"threads.com", "www.threads.com", "threads.net", "www.threads.net"} and bool(
                re.fullmatch(r"/@[^/]+/post/[^/]+/?", parsed.path)
            )
        if platform == "x":
            return host in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"} and bool(
                re.fullmatch(r"/[^/]+/status/\d+/?", parsed.path)
            )
    except (TypeError, ValueError):
        pass
    return False


def post_quality_error(post, platform, max_age_hours=0):
    if not valid_post_url(post.get("url", ""), platform):
        return "URL bài viết không hợp lệ"
    content = " ".join(str(post.get("content", "")).split())
    if len(content) < 20:
        return "Nội dung bài quá ngắn để xác định ngữ cảnh"
    posted_at = post.get("posted_at")
    if max_age_hours > 0 and posted_at:
        try:
            posted = datetime.fromisoformat(str(posted_at).replace("Z", "+00:00"))
            if posted.tzinfo is None:
                posted = posted.astimezone()
            age = datetime.now().astimezone() - posted
            if age > timedelta(hours=max_age_hours):
                return "Bài viết đã quá cũ theo thời gian đăng"
            if age < -timedelta(hours=1):
                return "Thời gian đăng bài không hợp lệ"
        except ValueError:
            pass
    return ""


def comment_quality_error(comment, recent_comments=()):
    normalized = " ".join((comment or "").split())
    if len(normalized) < 12 or len(normalized) > 280:
        return "Bình luận trống hoặc dài/ngắn bất thường"
    if re.search(r"https?://|www\.|\b\w+\.(?:com|top|net|vn)\b", normalized, re.I):
        return "Bình luận chứa liên kết cần duyệt thủ công"
    if any(phrase in normalized.casefold() for phrase in ("có full", "full hd", "không lag", "đã có bản", "có bản nét")):
        return "Bình luận khẳng định thông tin chưa được kiểm chứng"
    if normalized.casefold() in {" ".join(old.split()).casefold() for old in recent_comments}:
        return "Bình luận trùng nội dung vừa gửi"
    compact = re.sub(r"[^\w\s]", "", normalized.casefold())
    for old in recent_comments:
        old_compact = re.sub(r"[^\w\s]", "", " ".join(old.split()).casefold())
        if len(compact) >= 20 and SequenceMatcher(None, compact, old_compact).ratio() >= 0.92:
            return "Bình luận quá giống nội dung vừa gửi"
    return ""


def checked_ai_comment(response_text, post_text):
    """Accept an AI draft only when its cited detail occurs in the source post."""
    raw = (response_text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.I)
    try:
        answer = json.loads(raw)
    except (TypeError, ValueError):
        return ""
    if not isinstance(answer, dict) or answer.get("should_comment") is not True:
        return ""
    evidence = " ".join(str(answer.get("evidence", "")).split())
    comment = " ".join(str(answer.get("comment", "")).split())
    source = " ".join(str(post_text or "").split())
    if len(evidence) < 8 or len(evidence) > 100 or evidence.casefold() not in source.casefold():
        return ""
    evidence_tokens = set(re.findall(r"\w{4,}", evidence.casefold()))
    comment_tokens = set(re.findall(r"\w{4,}", comment.casefold()))
    generic = {"trong", "những", "người", "được", "mình", "thấy", "thật", "đang", "rằng", "không", "bạn", "this", "that", "with", "from"}
    if evidence.casefold() not in comment.casefold() and not (evidence_tokens - generic) & comment_tokens:
        return ""
    if comment_quality_error(comment):
        return ""
    return comment


def is_checkpoint_message(message):
    value = (message or "").casefold()
    return any(marker in value for marker in (
        "checkpoint_detected", "checkpoint", "xác minh", "bị khóa",
        "tạm ngưng", "verify you are human", "security check",
    ))


def conservative_scan_minutes(value, minimum=10, maximum=120):
    """Keep repeated feed scans bounded even with older saved settings."""
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        minutes = minimum
    return max(minimum, min(minutes, maximum))


def normalize_image_paths(value, max_count=4):
    paths = [value] if isinstance(value, str) else value
    if not isinstance(paths, (list, tuple)) or not 1 <= len(paths) <= max_count:
        return ()
    clean = []
    for path in paths:
        if not isinstance(path, str) or not path or not os.path.isfile(path):
            return ()
        if os.path.splitext(path)[1].lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
            return ()
        if os.path.getsize(path) > 10 * 1024 * 1024:
            return ()
        clean.append(path)
    return tuple(clean)


def checkpoint_reason(page):
    """Return a reason for a visible login/security challenge, or an empty string."""
    url = page.url.lower()
    if any(part in url for part in (
        "/checkpoint", "/login", "/account/access", "/account/suspended",
        "/account/locked", "/i/flow/login", "/i/flow/consent_flow",
    )):
        return f"Trang yêu cầu đăng nhập hoặc xác minh: {url.split('?')[0]}"
    try:
        body = page.locator("body").inner_text(timeout=3000).casefold()[:5000]
    except Exception:
        return "Không đọc được trạng thái trang để xác nhận phiên đăng nhập"
    signals = (
        "verify you are human", "xác minh bạn là con người", "xác nhận bạn là con người",
        "security check", "kiểm tra bảo mật", "your account has been locked",
        "tài khoản của bạn đã bị khóa", "unusual activity", "hoạt động bất thường",
        "your account is suspended", "tài khoản đã bị tạm ngưng",
        "checking your browser", "just a moment",
    )
    reason = next((f"Trang yêu cầu xác minh: {signal}" for signal in signals if signal in body), "")
    if reason:
        return reason
    try:
        dialogs = " ".join(page.locator('[role="dialog"]').all_inner_texts(timeout=2000)).casefold()
        if any(signal in dialogs for signal in ("continue with instagram", "sign up to chime in", "log in to reply")):
            return "Trang yêu cầu đăng nhập trước khi bình luận"
    except Exception:
        pass
    return ""


def confirm_comment_visible(page, post_url, comment_text, platform, timeout_seconds=12, require_image=False):
    """Reload the original post and check exact comment text plus media when requested."""
    if not valid_post_url(post_url, platform):
        return False, "URL bài viết không hợp lệ"
    try:
        page.goto(post_url, wait_until="domcontentloaded", timeout=20000)
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            reason = checkpoint_reason(page)
            if reason:
                return False, f"CHECKPOINT_DETECTED: {reason}"
            found = page.evaluate("""({expected, requireImage}) => {
                const norm = s => (s || '').replace(/\\s+/g, ' ').trim();
                const candidates = document.querySelectorAll('[data-testid="tweetText"], [data-ad-preview="message"], div[dir="auto"], span, p');
                return [...candidates].some(el => {
                    if (!el.getClientRects().length || el.closest('[contenteditable="true"], [role="textbox"]') ||
                        norm(el.textContent) !== norm(expected)) return false;
                    if (!requireImage) return true;
                    let box = el;
                    for (let depth = 0; depth < 6 && box; depth++, box = box.parentElement) {
                        if (norm(box.innerText).length > norm(expected).length + 300) break;
                        const images = [...box.querySelectorAll('img')];
                        if (images.some(img => {
                            const r = img.getBoundingClientRect();
                            return r.width >= 80 && r.height >= 80 && img.complete && img.naturalWidth > 0;
                        })) return true;
                    }
                    return false;
                });
            }""", {"expected": comment_text, "requireImage": bool(require_image)})
            if found:
                return True, "Đã xác nhận bình luận hiển thị trên bài viết"
            time.sleep(1)
        return False, "Chưa xác nhận được bình luận sau khi tải lại bài; cần kiểm tra thủ công, không tự gửi lại"
    except Exception as exc:
        return False, f"Không xác nhận được bình luận: {exc}; cần kiểm tra thủ công"
