import sqlite3
import os
import json
import csv
import uuid
import time
import re
import uuid
from datetime import datetime
from core.secret_store import SECRET_KEYS, protect, reveal

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bot_database.db")

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

# Auto-initialize database tables on first load
def init_db():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("PRAGMA secure_delete = ON")

    # Accounts table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        fb_uid TEXT,
        status TEXT DEFAULT 'active',
        cookie_file TEXT,
        proxy TEXT DEFAULT '',
        last_login TIMESTAMP
    )
    """)

    # Fanpages table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS fanpages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id INTEGER,
        page_id TEXT,
        page_name TEXT NOT NULL,
        page_url TEXT,
        is_selected INTEGER DEFAULT 0,
        FOREIGN KEY (account_id) REFERENCES accounts (id)
    )
    """)

    # Scanned posts history (Newsfeed, Groups, etc.)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS posts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        post_url TEXT UNIQUE NOT NULL,
        author TEXT,
        content TEXT,
        source_type TEXT DEFAULT 'newsfeed',
        source_name TEXT,
        scanned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        status TEXT DEFAULT 'pending'  -- 'pending', 'sent', 'skipped', 'failed'
    )
    """)

    # Comments history
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS comment_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        post_url TEXT NOT NULL,
        post_snippet TEXT,
        comment_content TEXT NOT NULL,
        page_name TEXT,
        status TEXT DEFAULT 'Đã gửi',  -- 'Đã gửi', 'Lỗi', 'Bỏ qua'
        error_message TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # Threads Comments history
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS threads_comment_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        post_url TEXT NOT NULL,
        post_snippet TEXT,
        comment_content TEXT NOT NULL,
        status TEXT DEFAULT 'Đã gửi',  -- 'Đã gửi', 'Lỗi', 'Bỏ qua', 'Chưa gửi (Quét thử)'
        error_message TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    columns = {row["name"] for row in cursor.execute("PRAGMA table_info(threads_comment_logs)")}
    if "account_id" not in columns:
        cursor.execute("ALTER TABLE threads_comment_logs ADD COLUMN account_id TEXT NOT NULL DEFAULT 'default'")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS threads_accounts (
        id TEXT PRIMARY KEY,
        label TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """)
    cursor.execute("INSERT OR IGNORE INTO threads_accounts (id, label) VALUES ('default', 'Threads mặc định')")
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS threads_send_claims (
        post_url TEXT PRIMARY KEY,
        account_id TEXT NOT NULL,
        claimed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # X (Twitter) Comments history
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS x_comment_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        post_url TEXT NOT NULL,
        post_snippet TEXT,
        comment_content TEXT NOT NULL,
        status TEXT DEFAULT 'Đã gửi',  -- 'Đã gửi', 'Lỗi', 'Bỏ qua', 'Chưa gửi (Quét thử)'
        error_message TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # Settings table (Key - Value)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS checkpoint_holds (
        platform TEXT PRIMARY KEY,
        reason TEXT NOT NULL,
        detected_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS scan_activity (
        platform TEXT PRIMARY KEY,
        started_at_epoch REAL NOT NULL
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS comment_approval_queue (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        platform TEXT NOT NULL,
        post_url TEXT NOT NULL,
        post_snippet TEXT NOT NULL,
        comment_content TEXT NOT NULL,
        page_name TEXT NOT NULL DEFAULT '',
        image_sha256 TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'Chờ duyệt',
        error_message TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(platform, post_url)
    )
    """)
    approval_columns = {row["name"] for row in cursor.execute("PRAGMA table_info(comment_approval_queue)")}
    if "account_id" not in approval_columns:
        cursor.execute("ALTER TABLE comment_approval_queue ADD COLUMN account_id TEXT NOT NULL DEFAULT 'default'")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS threads_published_posts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        film_url TEXT NOT NULL UNIQUE,
        film_title TEXT NOT NULL,
        caption TEXT NOT NULL,
        image_path TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Đang gửi',
        post_url TEXT DEFAULT '',
        error_message TEXT DEFAULT '',
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS hot_film_posts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        platform TEXT NOT NULL,
        film_url TEXT NOT NULL,
        film_title TEXT NOT NULL,
        caption TEXT NOT NULL,
        image_path TEXT NOT NULL,
        mobile_image_path TEXT NOT NULL DEFAULT '',
        batch_id TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'Đang gửi',
        post_url TEXT DEFAULT '',
        error_message TEXT DEFAULT '',
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(platform, film_url)
    )
    """)
    hot_columns = {row["name"] for row in cursor.execute("PRAGMA table_info(hot_film_posts)")}
    if "mobile_image_path" not in hot_columns:
        cursor.execute("ALTER TABLE hot_film_posts ADD COLUMN mobile_image_path TEXT NOT NULL DEFAULT ''")
    if "batch_id" not in hot_columns:
        cursor.execute("ALTER TABLE hot_film_posts ADD COLUMN batch_id TEXT NOT NULL DEFAULT ''")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS auto_hot_post_runs (
        run_date TEXT PRIMARY KEY,
        platforms TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Đang chạy',
        batch_id TEXT NOT NULL DEFAULT '',
        message TEXT NOT NULL DEFAULT '',
        started_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        finished_at TIMESTAMP
    )
    """)

    # Pre-populate default settings (Tối ưu chuyên sâu cho chủ đề Phim ảnh & Anti-ban)
    default_settings = {
        "auto_hot_post_enabled": "0",
        "auto_hot_post_time": "19:00",
        "auto_hot_post_platforms": "facebook,threads,x",
        "auto_hot_post_next_date": "",
        "gemini_api_key": "",
        "scan_interval": "10",      # Thời gian nghỉ tối thiểu giữa các lượt quét
        "feed_source": "for_you",    # for_you, groups, custom_urls
        "min_delay": "110",          # Độ trễ tối thiểu an toàn (~2 phút)
        "max_delay": "130",          # Độ trễ tối đa an toàn (~2 phút)
        "fb_delay_preset": "2",      # Preset giãn cách cmt FB (1, 2, 3, 5 phút)
        "topic": "Phim ảnh, review phim, phim bộ Hàn/Trung/Âu Mỹ, chia sẻ cảm nhận điện ảnh, gợi ý phim hay",
        "persona": "Bạn trẻ Gen Z mê phim, cmt siêu ngắn gọn (8-15 từ), xưng tui bạn bè thân mật, dùng từ lóng giới trẻ (cuốn xỉu, nét căng, mượt đét, bao dính), rủ ghé web tui flexphim xem phim",
        "brand_mention": "web tui flexphim",
        "keywords": "phim, phim 18+, review phim, web phim, netflix, phim rạp, cày phim, mọt phim, phim bộ, phim người lớn, cảnh nóng, spoil phim, chiếu rạp, kdrama, anime, tập mới, diễn viên",
        "spintax_samples": "{phim cuốn xỉu|mê bộ này ghê|cảnh này bao dính}, {ghé|qua} web tui flexphim xem phim {với tui nè|nha bạn ơi}!\n{tối rảnh|hôm nào rảnh} {ghé|qua|vô} web tui flexphim xem phim {xả stress|thư giãn} nha bạn ơi!\nbộ này {bên|trên} web tui flexphim có bản {nét căng|full hd} luôn á, {qua|ghé} cày thử nè!\ncoi trên web tui flexphim {mượt đét|bao mượt} luôn á bạn ơi, {ghé|qua} xem thử nè!\n{cuốn thực sự|đỉnh chóp luôn}, tối {qua|ghé} web tui flexphim cày trọn bộ {với tui nè|nha}!\nlên web tui flexphim xem phim {mượt mà không lo lag|bao phê} nè bạn ơi!",
        "auto_comment_enabled": "0",
        "daily_limit": "5",
        "review_required": "1",
        "active_start": "08:00",     # Chỉ chạy từ 8h sáng
        "active_end": "23:00",       # Dừng lúc 23h đêm (tránh FB quét bot đêm)
        "session_duration_minutes": "0",  # Hẹn giờ tắt: 0 = chạy theo khung giờ, 60 = chạy 1 tiếng tự tắt
        # Cấu hình tính năng mới mở rộng:
        "telegram_bot_token": "",
        "telegram_chat_id": "",
        "telegram_alerts_enabled": "0",
        "auto_like_enabled": "0",
        "blacklist_keywords": "tuyển dụng, tuyển nv, bán hàng, giá rẻ, vay tiền, vay nhanh, scam, lừa đảo, cờ bạc, bóng đá, chính trị, chợ phim, tô phim, sofaflix, mâm phim, vườn phim, mamphim, vuonphim",
        "blocked_authors": "chợ phim, to phim, tô phim, sofaflix, chophim, tophim, sofa flix, mâm phim, mamphim, mam phim, vườn phim, vuonphim, vuon phim",
        "max_post_age_hours": "24",  # Chỉ cmt bài đăng trong vòng 24h
        "comment_mode": "post",
        "fanpage_rotation_list": "Flex Phim",  # Danh sách tên các Fanpage cần xoay vòng (cách nhau bởi dấu phẩy)
        "rotate_every_n_comments": "0",       # Tắt chuyển Page tự động
        "target_group_url": "",
        # 4 Vũ khí tối ưu đỉnh cao:
        "link_cloaking_enabled": "0",
        "gemini_vision_enabled": "1",    # Gemini Multimodal Vision đọc ảnh poster bài viết
        "warmup_enabled": "0",           # Không tự tạo lượt xem phụ
        "proxy_string": "",              # Cấu hình Proxy riêng (IP:Port:User:Pass)
        # Cấu hình riêng cho Threads Auto Bot:
        "threads_keywords": "phim, phim 18+, review phim, web phim, netflix, phim rạp, cày phim, mọt phim, phim bộ, phim người lớn, cảnh nóng, spoil phim, kdrama",
        "threads_scan_interval": "10",
        "threads_min_delay": "110",
        "threads_max_delay": "130",
        "threads_daily_limit": "5",
        "threads_auto_comment_enabled": "0",
        "threads_delay_preset": "2",     # Preset giãn cách cmt Threads (1, 2, 3, 5 phút)
        # Tự động chuyển bài viết thường văn bản khi không có bài phim:
        "fallback_to_general_posts": "0",
        # Thông báo Telegram riêng cho Threads:
        "threads_telegram_alerts_enabled": "1",
        # Cấu hình riêng cho X (Twitter) Auto Bot:
        "x_keywords": "trend, drama, hot, showbiz, hóng, hài hước, meme, netflix, phim, phim rạp, anime, idol, bóng đá, việt nam",
        "x_target_mode": "viral",        # "viral" (Đón trend nhiều view mọi chủ đề) hoặc "movie_only" (Chỉ phim)
        "x_search_type": "top",          # "top" (Top thịnh hành nhiều view nhất) hoặc "live" (Mới nhất)
        "x_scan_interval": "2",
        "x_min_delay": "110",
        "x_max_delay": "130",
        "x_daily_limit": "5",
        "x_auto_comment_enabled": "0",
        "x_delay_preset": "2",           # Preset giãn cách cmt X (1, 2, 3, 5 phút)
        "x_telegram_alerts_enabled": "1",
        # Vũ khí Chống Ban & Chống Checkpoint chuyên sâu cho 𝕏 (Twitter):
        "x_warmup_enabled": "1",               # Làm ấm session 30s trước khi cào
        "x_checkpoint_protection": "1",        # Tự ngắt khẩn cấp cứu tài khoản khi có checkpoint
        "x_hourly_limit": "3",
        "x_human_dwell_enabled": "1",          # Dừng đọc bài 3-6s như người thật trước khi cmt
        "x_anti_duplicate_enabled": "1"        # Chống trùng lặp nội dung tuyệt đối trên X
    }

    for k, v in default_settings.items():
        cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))

    # One-time conservative migration for installs with the older rapid-scan defaults.
    if not cursor.execute("SELECT 1 FROM settings WHERE key = 'scan_safety_v1'").fetchone():
        adjusted = {
            "scan_interval": "10",
            "threads_scan_interval": "10",
            "auto_like_enabled": "0",
            "warmup_enabled": "0",
            "fallback_to_general_posts": "0",
            "rotate_every_n_comments": "0",
        }
        for key, new_value in adjusted.items():
            old = cursor.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            if old:
                cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                               (f"scan_safety_previous_{key}", old["value"]))
                if key in {"scan_interval", "threads_scan_interval"}:
                    try:
                        new_value = str(max(10, int(old["value"])))
                    except (TypeError, ValueError):
                        new_value = "10"
            cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, new_value))
        cursor.execute("INSERT INTO settings (key, value) VALUES ('scan_safety_v1', '1')")

    if not cursor.execute("SELECT 1 FROM settings WHERE key = 'review_defaults_v1'").fetchone():
        for key, old_default, new_default in (
            ("daily_limit", "25", "5"),
            ("threads_daily_limit", "50", "5"),
            ("x_daily_limit", "100", "5"),
            ("x_hourly_limit", "15", "3"),
        ):
            row = cursor.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            if row and row["value"] == old_default:
                cursor.execute("UPDATE settings SET value = ? WHERE key = ?", (new_default, key))
        cursor.execute("INSERT INTO settings (key, value) VALUES ('review_defaults_v1', '1')")

    if not cursor.execute("SELECT 1 FROM settings WHERE key = 'review_limits_v2'").fetchone():
        for key, maximum in (("daily_limit", 5), ("threads_daily_limit", 5),
                             ("x_daily_limit", 5), ("x_hourly_limit", 3)):
            row = cursor.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            try:
                old_limit = int(row["value"]) if row else maximum
            except (TypeError, ValueError):
                old_limit = maximum
            if old_limit > maximum or old_limit < 1:
                cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                               (f"review_previous_{key}", row["value"] if row else ""))
                cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                               (key, str(maximum)))
        cursor.execute("INSERT INTO settings (key, value) VALUES ('review_limits_v2', '1')")

    secret_migrated = False
    for key in SECRET_KEYS:
        row = cursor.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row and row["value"] and not row["value"].startswith("dpapi:v1:"):
            cursor.execute("UPDATE settings SET value = ? WHERE key = ?", (protect(row["value"]), key))
            secret_migrated = True

    # Đảm bảo có ít nhất Fanpage Flex Phim mặc định
    cursor.execute("SELECT COUNT(*) as cnt FROM fanpages")
    if cursor.fetchone()["cnt"] == 0:
        cursor.execute("INSERT INTO fanpages (page_name, page_url, is_selected) VALUES ('Flex Phim', 'https://www.facebook.com', 1)")
        cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('selected_fanpage', 'Flex Phim')")

    conn.commit()
    if secret_migrated:
        conn.execute("VACUUM")
    conn.close()

def get_setting(key, default=""):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM settings WHERE key = ?", (key,))
    row = cursor.fetchone()
    conn.close()
    value = row["value"] if row else default
    return reveal(value) if key in SECRET_KEYS else value

def set_setting(key, value):
    if key in SECRET_KEYS:
        value = protect(value)
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))
    conn.commit()
    conn.close()


def claim_scan_slot(platform, min_seconds=600):
    """Atomically reserve a scan; return seconds left when it is too soon."""
    if platform not in {"facebook", "threads"} and not re.fullmatch(r"threads:[0-9a-f]{32}", platform):
        raise ValueError("Unknown scan platform")
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT started_at_epoch FROM scan_activity WHERE platform = ?", (platform,)).fetchone()
        now = time.time()
        remaining = max(0, int(min_seconds - (now - row["started_at_epoch"]) + 0.999)) if row else 0
        if remaining:
            conn.commit()
            return remaining
        conn.execute(
            "INSERT OR REPLACE INTO scan_activity (platform, started_at_epoch) VALUES (?, ?)", (platform, now),
        )
        conn.commit()
        return 0
    finally:
        conn.close()

def get_all_settings():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT key, value FROM settings")
    rows = cursor.fetchall()
    conn.close()
    settings = {row["key"]: row["value"] for row in rows if row["key"] not in SECRET_KEYS}
    settings["secret_configured"] = {key: bool(next((row["value"] for row in rows if row["key"] == key), ""))
                                     for key in SECRET_KEYS}
    return settings


def list_threads_accounts():
    conn = get_db()
    try:
        return [dict(row) for row in conn.execute(
            "SELECT id, label, enabled, created_at FROM threads_accounts ORDER BY created_at, id"
        ).fetchall()]
    finally:
        conn.close()


def add_threads_account(label):
    label = str(label or "").strip()
    if not 1 <= len(label) <= 50:
        raise ValueError("Tên tài khoản cần từ 1 đến 50 ký tự")
    account_id = uuid.uuid4().hex
    conn = get_db()
    try:
        conn.execute("INSERT INTO threads_accounts (id, label) VALUES (?, ?)", (account_id, label))
        conn.commit()
    finally:
        conn.close()
    return account_id


def threads_account(account_id):
    conn = get_db()
    try:
        row = conn.execute("SELECT id, label, enabled FROM threads_accounts WHERE id = ?", (account_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def threads_account_key(account_id):
    if account_id == "default":
        return "threads"
    if not re.fullmatch(r"[0-9a-f]{32}", str(account_id)) or not threads_account(account_id):
        raise ValueError("Tài khoản Threads không hợp lệ")
    return f"threads:{account_id}"


def claim_threads_send(post_url, account_id):
    """Reserve one target across all Threads workers before a direct send."""
    threads_account_key(account_id)
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        logged = conn.execute(
            "SELECT 1 FROM threads_comment_logs WHERE post_url = ? AND status IN ('Đã gửi', 'Cần kiểm tra') LIMIT 1",
            (post_url,),
        ).fetchone()
        queued = conn.execute(
            "SELECT 1 FROM comment_approval_queue WHERE platform = 'threads' AND post_url = ? "
            "AND status IN ('Chờ duyệt', 'Cần kiểm tra', 'Đã gửi') LIMIT 1",
            (post_url,),
        ).fetchone()
        if logged or queued:
            conn.commit()
            return False
        cursor = conn.execute(
            "INSERT OR IGNORE INTO threads_send_claims (post_url, account_id) VALUES (?, ?)",
            (post_url, account_id),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def set_checkpoint_hold(platform, reason):
    if platform not in {"facebook", "threads", "x"} and not re.fullmatch(r"threads:[0-9a-f]{32}", platform):
        raise ValueError("Unknown platform")
    conn = get_db()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO checkpoint_holds (platform, reason, detected_at) "
            "VALUES (?, ?, datetime('now', 'localtime'))",
            (platform, str(reason)[:500]),
        )
        conn.commit()
    finally:
        conn.close()


def get_checkpoint_hold(platform):
    if platform not in {"facebook", "threads", "x"} and not re.fullmatch(r"threads:[0-9a-f]{32}", platform):
        raise ValueError("Unknown platform")
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT platform, reason, detected_at FROM checkpoint_holds WHERE platform = ?", (platform,)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def clear_checkpoint_hold(platform):
    if platform not in {"facebook", "threads", "x"} and not re.fullmatch(r"threads:[0-9a-f]{32}", platform):
        raise ValueError("Unknown platform")
    conn = get_db()
    try:
        conn.execute("DELETE FROM checkpoint_holds WHERE platform = ?", (platform,))
        conn.commit()
    finally:
        conn.close()


def reserve_threads_post(film_url, film_title, caption, image_path):
    conn = get_db()
    try:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO threads_published_posts "
            "(film_url, film_title, caption, image_path, status) VALUES (?, ?, ?, ?, 'Đang gửi')",
            (film_url, film_title, caption, image_path),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def finish_threads_post(film_url, status, post_url="", error=""):
    if status not in {"Đã đăng", "Cần kiểm tra", "Lỗi"}:
        raise ValueError("Invalid publish status")
    conn = get_db()
    try:
        conn.execute(
            "UPDATE threads_published_posts SET status = ?, post_url = ?, error_message = ? WHERE film_url = ?",
            (status, post_url, str(error)[:500], film_url),
        )
        conn.commit()
    finally:
        conn.close()


def clear_threads_post_image(film_url):
    conn = get_db()
    try:
        conn.execute("UPDATE threads_published_posts SET image_path = '' WHERE film_url = ? AND status = 'Đã đăng'", (film_url,))
        conn.commit()
    finally:
        conn.close()


def recent_threads_posts(limit=20):
    conn = get_db()
    try:
        return [dict(row) for row in conn.execute(
            "SELECT id, film_url, film_title, caption, image_path, status, post_url, error_message, created_at "
            "FROM threads_published_posts ORDER BY id DESC LIMIT ?", (limit,),
        ).fetchall()]
    finally:
        conn.close()


def hot_posted_urls(platforms):
    platforms = tuple(platform for platform in platforms if valid_hot_platform(platform))
    if not platforms:
        return set()
    conn = get_db()
    try:
        placeholders = ",".join("?" for _ in platforms)
        rows = conn.execute(
            f"SELECT DISTINCT film_url FROM hot_film_posts WHERE platform IN ({placeholders})", platforms,
        ).fetchall()
        return {row["film_url"] for row in rows}
    finally:
        conn.close()


def claim_auto_hot_post_run(run_date, platforms):
    """Reserve a local calendar day before any publishing attempt."""
    conn = get_db()
    try:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO auto_hot_post_runs (run_date, platforms) VALUES (?, ?)",
            (run_date, ",".join(platforms)),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def finish_auto_hot_post_run(run_date, status, message, batch_id=""):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE auto_hot_post_runs SET status = ?, message = ?, batch_id = ?, "
            "finished_at = CURRENT_TIMESTAMP WHERE run_date = ?",
            (status, message, batch_id, run_date),
        )
        conn.commit()
    finally:
        conn.close()


def recent_auto_hot_post_runs(limit=7):
    conn = get_db()
    try:
        return [dict(row) for row in conn.execute(
            "SELECT run_date, platforms, status, message, batch_id, started_at, finished_at "
            "FROM auto_hot_post_runs ORDER BY run_date DESC LIMIT ?", (limit,),
        ).fetchall()]
    finally:
        conn.close()


def has_unresolved_hot_batch():
    conn = get_db()
    try:
        return conn.execute(
            "SELECT 1 FROM hot_film_posts WHERE batch_id != '' AND status != 'Đã đăng' LIMIT 1"
        ).fetchone() is not None
    finally:
        conn.close()


def reserve_hot_post(platform, film_url, film_title, caption, image_path, mobile_image_path):
    if platform not in {"facebook", "threads", "x"}:
        raise ValueError("Unknown platform")
    conn = get_db()
    try:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO hot_film_posts (platform, film_url, film_title, caption, image_path, mobile_image_path) "
            "VALUES (?, ?, ?, ?, ?, ?)", (platform, film_url, film_title, caption, image_path, mobile_image_path),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def valid_hot_platform(platform):
    if platform in {"facebook", "threads", "x"}:
        return True
    if isinstance(platform, str) and platform.startswith("threads:"):
        account_id = platform.split(":", 1)[1]
        return account_id != "default" and threads_account(account_id) is not None
    return False


def reserve_hot_batch(platforms, film, caption):
    """Create every planned platform row together before any publish click."""
    platforms = tuple(dict.fromkeys(platforms))
    if not platforms or any(not valid_hot_platform(p) for p in platforms):
        raise ValueError("Invalid platforms")
    batch_id = uuid.uuid4().hex
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        for platform in platforms:
            conn.execute(
                "INSERT INTO hot_film_posts (platform, film_url, film_title, caption, image_path, mobile_image_path, batch_id, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'Chưa gửi')",
                (platform, film["url"], film["title"], caption, film["image_path"], film["mobile_image_path"], batch_id),
            )
        conn.commit()
        return batch_id
    except sqlite3.IntegrityError:
        conn.rollback()
        return ""
    finally:
        conn.close()


def hot_batch_rows(batch_id):
    if not batch_id:
        return []
    conn = get_db()
    try:
        return [dict(row) for row in conn.execute(
            "SELECT id, batch_id, platform, film_url, film_title, caption, image_path, mobile_image_path, "
            "status, post_url, error_message, created_at FROM hot_film_posts WHERE batch_id = ? ORDER BY id",
            (batch_id,),
        ).fetchall()]
    finally:
        conn.close()


def mark_hot_post_sending(batch_id, platform):
    conn = get_db()
    try:
        cursor = conn.execute(
            "UPDATE hot_film_posts SET status = 'Đang gửi' WHERE batch_id = ? AND platform = ? AND status = 'Chưa gửi'",
            (batch_id, platform),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def review_hot_post(batch_id, platform, was_sent):
    if not valid_hot_platform(platform):
        return False
    conn = get_db()
    try:
        cursor = conn.execute(
            "UPDATE hot_film_posts SET status = ?, error_message = '' WHERE batch_id = ? AND platform = ? "
            "AND status IN ('Cần kiểm tra', 'Lỗi', 'Đang gửi')",
            ("Đã đăng" if was_sent else "Chưa gửi", batch_id, platform),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def clear_hot_batch_images(batch_id):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE hot_film_posts SET image_path = '', mobile_image_path = '' "
            "WHERE batch_id = ? AND status = 'Đã đăng'", (batch_id,),
        )
        conn.commit()
    finally:
        conn.close()


def finish_hot_post(platform, film_url, status, post_url="", error=""):
    if not valid_hot_platform(platform) or status not in {"Đã đăng", "Cần kiểm tra", "Lỗi"}:
        raise ValueError("Invalid publish state")
    conn = get_db()
    try:
        conn.execute(
            "UPDATE hot_film_posts SET status = ?, post_url = ?, error_message = ? WHERE platform = ? AND film_url = ?",
            (status, post_url, str(error)[:500], platform, film_url),
        )
        conn.commit()
    finally:
        conn.close()


def recent_hot_posts(limit=20):
    conn = get_db()
    try:
        return [dict(row) for row in conn.execute(
            "SELECT id, batch_id, platform, film_url, film_title, caption, image_path, mobile_image_path, status, post_url, error_message, created_at "
            "FROM hot_film_posts ORDER BY id DESC LIMIT ?", (limit,),
        ).fetchall()]
    finally:
        conn.close()

def log_comment(post_url, post_snippet, comment_content, page_name, status="Đã gửi", error=""):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO comment_logs (post_url, post_snippet, comment_content, page_name, status, error_message, created_at)
        VALUES (?, ?, ?, ?, ?, ?, datetime('now', 'localtime'))
    """, (post_url, post_snippet, comment_content, page_name, status, error))
    conn.commit()
    conn.close()

def get_recent_logs(limit=50):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM comment_logs ORDER BY id DESC LIMIT ?", (limit,))
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def count_sent_comments(table, since, until, account_id=None):
    if table not in {"comment_logs", "threads_comment_logs", "x_comment_logs"}:
        raise ValueError("Unknown comment log table")
    conn = get_db()
    try:
        scope = " AND account_id = ?" if table == "threads_comment_logs" and account_id is not None else ""
        params = ("Đã gửi", since, until) + ((account_id,) if scope else ())
        row = conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE status = ? AND created_at >= ? AND created_at < ?{scope}",
            params,
        ).fetchone()
        return row[0]
    finally:
        conn.close()


def recent_sent_comments(table, limit=30, account_id=None):
    if table not in {"comment_logs", "threads_comment_logs", "x_comment_logs"}:
        raise ValueError("Unknown comment log table")
    conn = get_db()
    try:
        scope = " AND account_id = ?" if table == "threads_comment_logs" and account_id is not None else ""
        params = ("Đã gửi",) + ((account_id,) if scope else ()) + (limit,)
        rows = conn.execute(
            f"SELECT comment_content FROM {table} WHERE status = ?{scope} ORDER BY id DESC LIMIT ?",
            params,
        ).fetchall()
        return [row[0] for row in rows]
    finally:
        conn.close()


def log_skipped_post(table, post_url, snippet, comment, reason, page_name="", account_id="default"):
    """Keep one skip reason per post and day so repeated scans do not flood logs."""
    if table not in {"comment_logs", "threads_comment_logs", "x_comment_logs"} or not post_url:
        return
    conn = get_db()
    try:
        scope = " AND account_id = ?" if table == "threads_comment_logs" else ""
        params = (post_url, reason) + ((account_id,) if scope else ())
        existing = conn.execute(
            f"SELECT 1 FROM {table} WHERE post_url = ? AND status = 'Bỏ qua' "
            f"AND error_message = ? AND created_at >= date('now', 'localtime'){scope} LIMIT 1",
            params,
        ).fetchone()
        if existing:
            return
        if table == "comment_logs":
            conn.execute(
                "INSERT INTO comment_logs (post_url, post_snippet, comment_content, page_name, status, error_message, created_at) "
                "VALUES (?, ?, ?, ?, 'Bỏ qua', ?, datetime('now', 'localtime'))",
                (post_url, snippet, comment, page_name, reason),
            )
        elif table == "threads_comment_logs":
            conn.execute(
                "INSERT INTO threads_comment_logs (post_url, post_snippet, comment_content, status, error_message, account_id, created_at) "
                "VALUES (?, ?, ?, 'Bỏ qua', ?, ?, datetime('now', 'localtime'))",
                (post_url, snippet, comment, reason, account_id),
            )
        else:
            conn.execute(
                f"INSERT INTO {table} (post_url, post_snippet, comment_content, status, error_message, created_at) "
                "VALUES (?, ?, ?, 'Bỏ qua', ?, datetime('now', 'localtime'))",
                (post_url, snippet, comment, reason),
            )
        conn.commit()
    finally:
        conn.close()


def resolve_comment_review(table, log_id, was_sent):
    if table not in {"comment_logs", "threads_comment_logs", "x_comment_logs"}:
        raise ValueError("Unknown comment log table")
    conn = get_db()
    try:
        cursor = conn.execute(
            f"UPDATE {table} SET status = ?, error_message = ? WHERE id = ? AND status = 'Cần kiểm tra'",
            ("Đã gửi" if was_sent else "Lỗi", "Đã kiểm tra thủ công" if was_sent else "Không thấy bình luận khi kiểm tra thủ công", int(log_id)),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()

def export_logs_to_csv(filepath=None):
    """Xuất toàn bộ lịch sử bình luận ra file CSV tương thích tốt với Excel tiếng Việt"""
    if not filepath:
        filepath = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lich_su_comment.csv")
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM comment_logs ORDER BY id DESC")
    rows = cursor.fetchall()
    conn.close()

    with open(filepath, mode="w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["ID", "URL Bài Viết", "Trích Đoạn Bài Gốc", "Nội Dung Bình Luận", "Tên Page", "Trạng Thái", "Lỗi", "Thời Gian"])
        for r in rows:
            writer.writerow([r["id"], r["post_url"], r["post_snippet"], r["comment_content"], r["page_name"], r["status"], r["error_message"], r["created_at"]])
    return filepath

def is_post_already_commented(post_url):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM comment_logs WHERE post_url = ? AND status IN ('Đã gửi', 'Cần kiểm tra')", (post_url,))
    row = cursor.fetchone()
    if not row:
        row = cursor.execute("SELECT id FROM comment_approval_queue WHERE platform = 'facebook' AND post_url = ? "
                             "AND status IN ('Chờ duyệt', 'Cần kiểm tra', 'Đã gửi')", (post_url,)).fetchone()
    conn.close()
    return row is not None

# ==================== THREADS DATABASE HELPERS ====================
def log_threads_comment(post_url, post_snippet, comment_content, status="Đã gửi", error="", account_id="default"):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO threads_comment_logs (post_url, post_snippet, comment_content, status, error_message, account_id, created_at)
        VALUES (?, ?, ?, ?, ?, ?, datetime('now', 'localtime'))
    """, (post_url, post_snippet, comment_content, status, error, account_id))
    conn.commit()
    conn.close()

def get_recent_threads_logs(limit=50, account_id=None):
    conn = get_db()
    cursor = conn.cursor()
    if account_id is None:
        cursor.execute("SELECT * FROM threads_comment_logs ORDER BY id DESC LIMIT ?", (limit,))
    else:
        cursor.execute("SELECT * FROM threads_comment_logs WHERE account_id = ? ORDER BY id DESC LIMIT ?", (account_id, limit))
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def is_threads_post_already_commented(post_url):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM threads_comment_logs WHERE post_url = ? AND status IN ('Đã gửi', 'Cần kiểm tra')", (post_url,))
    row = cursor.fetchone()
    if not row:
        row = cursor.execute("SELECT id FROM comment_approval_queue WHERE platform = 'threads' AND post_url = ? "
                             "AND status IN ('Chờ duyệt', 'Cần kiểm tra', 'Đã gửi')", (post_url,)).fetchone()
    if not row:
        row = cursor.execute("SELECT 1 FROM threads_send_claims WHERE post_url = ?", (post_url,)).fetchone()
    conn.close()
    return row is not None

def export_threads_logs_to_csv(filepath=None):
    """Xuất toàn bộ lịch sử bình luận Threads ra file CSV"""
    if not filepath:
        filepath = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lich_su_comment_threads.csv")
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM threads_comment_logs ORDER BY id DESC")
    rows = cursor.fetchall()
    conn.close()

    with open(filepath, mode="w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["ID", "URL Bài Threads", "Nội Dung Bài Threads", "Nội Dung Bình Luận", "Trạng Thái", "Lỗi", "Thời Gian"])
        for r in rows:
            writer.writerow([r["id"], r["post_url"], r["post_snippet"], r["comment_content"], r["status"], r["error_message"], r["created_at"]])
    return filepath

# ==================== X (TWITTER) DATABASE HELPERS ====================
def log_x_comment(post_url, post_snippet, comment_content, status="Đã gửi", error=""):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO x_comment_logs (post_url, post_snippet, comment_content, status, error_message, created_at)
        VALUES (?, ?, ?, ?, ?, datetime('now', 'localtime'))
    """, (post_url, post_snippet, comment_content, status, error))
    conn.commit()
    conn.close()

def get_recent_x_logs(limit=50):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM x_comment_logs ORDER BY id DESC LIMIT ?", (limit,))
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def is_x_post_already_commented(post_url):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM x_comment_logs WHERE post_url = ? AND status IN ('Đã gửi', 'Cần kiểm tra')", (post_url,))
    row = cursor.fetchone()
    if not row:
        row = cursor.execute("SELECT id FROM comment_approval_queue WHERE platform = 'x' AND post_url = ? "
                             "AND status IN ('Chờ duyệt', 'Cần kiểm tra', 'Đã gửi')", (post_url,)).fetchone()
    conn.close()
    return row is not None

def export_x_logs_to_csv(filepath=None):
    """Xuất toàn bộ lịch sử bình luận X (Twitter) ra file CSV"""
    if not filepath:
        filepath = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lich_su_comment_x.csv")
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM x_comment_logs ORDER BY id DESC")
    rows = cursor.fetchall()
    conn.close()

    with open(filepath, mode="w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["ID", "URL Tweet X", "Nội Dung Tweet", "Nội Dung Bình Luận", "Trạng Thái", "Lỗi", "Thời Gian"])
        for r in rows:
            writer.writerow([r["id"], r["post_url"], r["post_snippet"], r["comment_content"], r["status"], r["error_message"], r["created_at"]])
    return filepath

def get_accounts():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM accounts")
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def add_target_url(url, source_name="Chỉ định"):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT OR IGNORE INTO posts (post_url, content, source_type, source_name, status)
        VALUES (?, '', 'custom_urls', ?, 'pending')
    """, (url.strip(), source_name))
    conn.commit()
    conn.close()

def get_pending_target_urls(limit=20):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM posts 
        WHERE source_type = 'custom_urls' AND status = 'pending'
        ORDER BY id ASC LIMIT ?
    """, (limit,))
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def mark_post_status(post_url, status):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE posts SET status = ? WHERE post_url = ?", (status, post_url))
    conn.commit()
    conn.close()

def get_fanpages():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM fanpages")
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def save_fanpage(page_name, page_url="", is_selected=0):
    """Lưu hoặc cập nhật Fanpage vào cơ sở dữ liệu"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM fanpages WHERE page_name = ?", (page_name.strip(),))
    row = cursor.fetchone()
    if row:
        cursor.execute("UPDATE fanpages SET page_url = ?, is_selected = ? WHERE id = ?", (page_url.strip(), is_selected, row["id"]))
    else:
        cursor.execute("""
            INSERT INTO fanpages (page_name, page_url, is_selected)
            VALUES (?, ?, ?)
        """, (page_name.strip(), page_url.strip(), is_selected))
    conn.commit()
    conn.close()

def set_selected_fanpage(page_name):
    """Đặt Fanpage được chọn làm đại diện bình luận"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE fanpages SET is_selected = 0")
    cursor.execute("UPDATE fanpages SET is_selected = 1 WHERE page_name = ?", (page_name.strip(),))
    conn.commit()
    conn.close()
    set_setting("selected_fanpage", page_name.strip())

def get_selected_fanpage():
    return get_setting("selected_fanpage", "Flex Phim")

# Luôn đảm bảo database và các bảng mặc định tồn tại khi import
init_db()

if __name__ == "__main__":
    init_db()
    print("Database initialized successfully at:", DB_PATH)
