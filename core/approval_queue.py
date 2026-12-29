"""Persistent human review queue for generated social comments."""

import hashlib

from core.db import get_db


PLATFORMS = frozenset({"facebook", "threads", "x"})


def image_sha256(path):
    if not path:
        return ""
    digest = hashlib.sha256()
    with open(path, "rb") as image:
        for chunk in iter(lambda: image.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def queue_comment(platform, post_url, post_snippet, comment_content, image_path="", page_name="", max_pending=10, account_id="default"):
    if platform not in PLATFORMS:
        raise ValueError("Nền tảng không hợp lệ")
    digest = image_sha256(image_path)
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if platform == "threads" and conn.execute(
            "SELECT 1 FROM threads_send_claims WHERE post_url = ?", (post_url,)
        ).fetchone():
            conn.commit()
            return False
        pending = conn.execute(
            "SELECT COUNT(*) FROM comment_approval_queue WHERE platform = ? AND account_id = ? AND status = 'Chờ duyệt'",
            (platform, account_id),
        ).fetchone()[0]
        if pending >= max_pending:
            conn.commit()
            return False
        cursor = conn.execute(
            "INSERT OR IGNORE INTO comment_approval_queue "
            "(platform, post_url, post_snippet, comment_content, page_name, image_sha256, account_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (platform, post_url, post_snippet, comment_content, page_name, digest, account_id),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def pending_approvals(limit=50):
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT q.id, q.platform, q.post_url, q.post_snippet, q.comment_content, q.page_name, "
            "q.image_sha256, q.account_id, a.label AS account_label, q.status, q.error_message, q.created_at "
            "FROM comment_approval_queue AS q LEFT JOIN threads_accounts AS a "
            "ON q.platform = 'threads' AND q.account_id = a.id "
            "WHERE q.status IN ('Chờ duyệt', 'Cần kiểm tra') ORDER BY q.id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def get_approval(queue_id):
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM comment_approval_queue WHERE id = ?", (int(queue_id),)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def claim_approval(queue_id):
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM comment_approval_queue WHERE id = ? AND status = 'Chờ duyệt'",
            (int(queue_id),),
        ).fetchone()
        if not row:
            conn.commit()
            return None
        conn.execute(
            "UPDATE comment_approval_queue SET status = 'Cần kiểm tra', "
            "error_message = 'Đã bắt đầu gửi; cần kiểm tra nếu ứng dụng dừng đột ngột' WHERE id = ?",
            (int(queue_id),),
        )
        conn.commit()
        return dict(row)
    finally:
        conn.close()


def finish_approval(queue_id, status, message=""):
    if status not in {"Đã gửi", "Cần kiểm tra", "Lỗi", "Bỏ qua"}:
        raise ValueError("Trạng thái không hợp lệ")
    conn = get_db()
    try:
        cursor = conn.execute(
            "UPDATE comment_approval_queue SET status = ?, error_message = ? "
            "WHERE id = ? AND status = 'Cần kiểm tra'",
            (status, message, int(queue_id)),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def reject_approval(queue_id):
    conn = get_db()
    try:
        cursor = conn.execute(
            "UPDATE comment_approval_queue SET status = 'Bỏ qua', error_message = 'Người dùng từ chối' "
            "WHERE id = ? AND status = 'Chờ duyệt'",
            (int(queue_id),),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def resolve_approval(queue_id, was_sent):
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM comment_approval_queue WHERE id = ? AND status = 'Cần kiểm tra'",
            (int(queue_id),),
        ).fetchone()
        if not row:
            conn.commit()
            return False
        status = "Đã gửi" if was_sent else "Lỗi"
        table = {"facebook": "comment_logs", "threads": "threads_comment_logs", "x": "x_comment_logs"}[row["platform"]]
        scope = " AND account_id = ?" if table == "threads_comment_logs" else ""
        params = (row["post_url"], row["account_id"]) if scope else (row["post_url"],)
        existing = conn.execute(
            f"SELECT id FROM {table} WHERE post_url = ? AND status IN ('Đã gửi', 'Cần kiểm tra'){scope} ORDER BY id DESC LIMIT 1",
            params,
        ).fetchone()
        if existing:
            conn.execute(
                f"UPDATE {table} SET status = ?, error_message = 'Đã kiểm tra thủ công' WHERE id = ?",
                (status, existing["id"]),
            )
        elif was_sent:
            if table == "comment_logs":
                conn.execute(
                    "INSERT INTO comment_logs (post_url, post_snippet, comment_content, page_name, status, error_message, created_at) "
                    "VALUES (?, ?, ?, ?, 'Đã gửi', 'Đã kiểm tra thủ công', datetime('now', 'localtime'))",
                    (row["post_url"], row["post_snippet"], row["comment_content"], row["page_name"]),
                )
            elif table == "threads_comment_logs":
                conn.execute(
                    "INSERT INTO threads_comment_logs (post_url, post_snippet, comment_content, status, error_message, account_id, created_at) "
                    "VALUES (?, ?, ?, 'Đã gửi', 'Đã kiểm tra thủ công', ?, datetime('now', 'localtime'))",
                    (row["post_url"], row["post_snippet"], row["comment_content"], row["account_id"]),
                )
            else:
                conn.execute(
                    f"INSERT INTO {table} (post_url, post_snippet, comment_content, status, error_message, created_at) "
                    "VALUES (?, ?, ?, 'Đã gửi', 'Đã kiểm tra thủ công', datetime('now', 'localtime'))",
                    (row["post_url"], row["post_snippet"], row["comment_content"]),
                )
        conn.execute(
            "UPDATE comment_approval_queue SET status = ?, error_message = 'Đã kiểm tra thủ công' "
            "WHERE id = ? AND status = 'Cần kiểm tra'",
            (status, int(queue_id)),
        )
        conn.commit()
        return True
    finally:
        conn.close()
