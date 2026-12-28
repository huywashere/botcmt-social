"""User-selected image shared by manual and automatic comment flows."""

import base64
import binascii
import os
import re
import time
import uuid
from io import BytesIO
from pathlib import Path
from PIL import Image, UnidentifiedImageError

from core.db import get_setting, set_setting
from core.guardrails import normalize_image_paths

IMAGE_DIR = Path(os.path.dirname(os.path.dirname(__file__))) / "comment_images"
MAX_BYTES = 8 * 1024 * 1024
MIME_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}


def _valid_bytes(data, mime):
    if not data or len(data) > MAX_BYTES:
        return False
    signature_ok = ((mime == "image/png" and data.startswith(b"\x89PNG\r\n\x1a\n"))
                    or (mime == "image/jpeg" and data.startswith(b"\xff\xd8\xff"))
                    or (mime == "image/webp" and data.startswith(b"RIFF") and data[8:12] == b"WEBP"))
    if not signature_ok:
        return False
    try:
        with Image.open(BytesIO(data)) as image:
            expected = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}[mime]
            if image.format != expected or image.width < 1 or image.height < 1 or image.width * image.height > 40_000_000:
                return False
            image.verify()
        return True
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        return False


def _managed_path(value):
    path = Path(value) if value else None
    return (path if path and path.parent.resolve() == IMAGE_DIR.resolve()
            and re.fullmatch(r"comment-[a-f0-9]{32}\.(?:png|jpg|webp)", path.name) else None)


def _delete_managed(value):
    path = _managed_path(value)
    if path:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def prune_comment_images(active_path="", min_age_seconds=3600):
    if not IMAGE_DIR.is_dir():
        return
    cutoff = time.time() - min_age_seconds
    for path in IMAGE_DIR.iterdir():
        if str(path) != active_path and _managed_path(str(path)) and path.is_file() and path.stat().st_mtime < cutoff:
            _delete_managed(str(path))


def save_comment_image(data_url):
    if not isinstance(data_url, str) or len(data_url) > MAX_BYTES * 2:
        raise ValueError("Ảnh quá lớn; tối đa 8 MB")
    match = re.fullmatch(r"data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=]+)", data_url)
    if not match:
        raise ValueError("Chỉ nhận ảnh PNG, JPG hoặc WebP")
    mime, encoded = match.groups()
    try:
        data = base64.b64decode(encoded, validate=True)
    except binascii.Error as exc:
        raise ValueError("Dữ liệu ảnh không hợp lệ") from exc
    if not _valid_bytes(data, mime):
        raise ValueError("Ảnh không hợp lệ hoặc vượt quá 8 MB")
    previous = get_setting("comment_image_path", "").strip()
    IMAGE_DIR.mkdir(exist_ok=True)
    path = IMAGE_DIR / f"comment-{uuid.uuid4().hex}{MIME_EXT[mime]}"
    path.write_bytes(data)
    set_setting("comment_image_path", str(path))
    _delete_managed(previous)
    prune_comment_images(str(path))
    return {"enabled": True, "name": path.name, "size": len(data)}


def selected_comment_image():
    configured = get_setting("comment_image_path", "").strip()
    if not configured:
        return ""
    path = Path(configured)
    if not _managed_path(configured) or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("Ảnh bình luận đã chọn không còn hợp lệ; hãy tải ảnh mới")
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}[path.suffix.lower()]
    if not _valid_bytes(path.read_bytes(), mime):
        raise ValueError("Ảnh bình luận đã chọn bị hỏng; hãy tải ảnh mới")
    return str(path)


def comment_image_info():
    try:
        path = selected_comment_image()
    except ValueError as exc:
        return {"enabled": False, "error": str(exc)}
    if not path:
        return {"enabled": False, "name": ""}
    suffix = Path(path).suffix.lower()
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}[suffix]
    preview = f"data:{mime};base64,{base64.b64encode(Path(path).read_bytes()).decode('ascii')}"
    return {"enabled": True, "name": Path(path).name, "preview": preview}


def clear_comment_image():
    previous = get_setting("comment_image_path", "").strip()
    set_setting("comment_image_path", "")
    _delete_managed(previous)
    prune_comment_images()
    return {"enabled": False}


def attach_comment_image(container, page, image_path, platform):
    """Attach one selected image to the active comment composer or fail closed."""
    if not image_path:
        return ""
    paths = normalize_image_paths(image_path, max_count=1)
    if not paths:
        return "Ảnh bình luận không hợp lệ hoặc vượt quá giới hạn dung lượng"
    selectors = {
        "facebook": 'input[type="file"][accept*="image"]',
        "threads": 'input[type="file"][accept*="image"]',
        "x": 'input[type="file"][accept*="image"]',
    }
    if platform == "facebook":
        file_input = None
        parent = container
        preview_scope = None
        for _ in range(5):
            parent = parent.locator('xpath=..')
            candidates = parent.locator(selectors[platform])
            if candidates.count() == 1:
                file_input = candidates.first
                preview_scope = parent
                break
        if file_input is None:
            candidates = page.locator(selectors[platform])
            if candidates.count() == 1:
                file_input = candidates.first
                preview_scope = page
    else:
        preview_scope = page.locator('div[role="dialog"]').last if container is not page else page
        file_input = preview_scope.locator(selectors[platform]).first
    if file_input is None or file_input.count() == 0:
        return "Không tìm thấy nút tải ảnh trong khung bình luận"
    try:
        previews = preview_scope.locator('img[src], [style*="blob:"], [data-testid="attachments"] video')
        before = previews.count()
        file_input.set_input_files(paths[0])
        for _ in range(12):
            if previews.count() > before:
                return ""
            page.wait_for_timeout(500)
        return "Chưa xác nhận ảnh xem trước trong khung bình luận; chưa gửi"
    except Exception as exc:
        return f"Không thể đính kèm ảnh bình luận: {exc}"
