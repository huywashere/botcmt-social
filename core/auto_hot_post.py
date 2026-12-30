"""Opt-in, one-batch-per-day scheduler for FlexPhim social posts."""

import re
import threading
from datetime import datetime, timedelta

from core.db import (
    claim_auto_hot_post_run, finish_auto_hot_post_run, get_setting,
    recent_auto_hot_post_runs, set_setting, valid_hot_platform, threads_account,
    has_unresolved_hot_batch, get_checkpoint_hold,
)

PLATFORMS = ("facebook", "threads", "x")


class AutoHotPostScheduler:
    def __init__(self, publish, can_publish, now=None):
        self.publish = publish
        self.can_publish = can_publish
        self.now = now or datetime.now
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.thread = None
        self.running = False
        self.message = ""
        # An interrupted publish has an unknown result. Never retry it on startup.
        runs = recent_auto_hot_post_runs(1)
        if runs and runs[0]["status"] == "Đang chạy":
            set_setting("auto_hot_post_enabled", "0")
            self.message = "Lượt trước bị gián đoạn; kiểm tra bài đã đăng trước khi bật lại lịch."
        if get_setting("auto_hot_post_enabled", "0") == "1":
            self._ensure_thread()

    def state(self):
        platforms = get_setting("auto_hot_post_platforms", "facebook,threads,x").split(",")
        blocked = [p for p in platforms if get_checkpoint_hold(p)]
        return {
            "enabled": get_setting("auto_hot_post_enabled", "0") == "1",
            "time": get_setting("auto_hot_post_time", "19:00"),
            "platforms": platforms,
            "blocked": blocked,
            "next_date": get_setting("auto_hot_post_next_date", ""),
            "running": self.running,
            "message": self.message,
            "runs": recent_auto_hot_post_runs(7),
        }

    def start(self, platforms, time_text):
        if not isinstance(platforms, list) or not platforms or any(not valid_hot_platform(p) for p in platforms):
            return {"success": False, "message": "Chọn ít nhất một nền tảng hợp lệ"}
        if any(p.startswith("threads:") and not threads_account(p.split(":", 1)[1])["enabled"] for p in platforms):
            return {"success": False, "message": "Tài khoản Threads đã tắt; hãy chọn tài khoản đang bật"}
        if not isinstance(time_text, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", time_text):
            return {"success": False, "message": "Giờ đăng phải có dạng HH:MM"}
        if not get_setting("gemini_api_key", "").strip():
            return {"success": False, "message": "Cần Gemini API key để viết caption"}
        blocked = [p for p in platforms if get_checkpoint_hold(p)]
        if blocked:
            return {"success": False, "message": "Cần xác minh đăng nhập trước khi bật lịch: " + ", ".join(blocked)}
        if has_unresolved_hot_batch():
            return {"success": False, "message": "Có lượt đăng phim hot chưa xác nhận; hãy kiểm tra và xử lý trước khi bật lịch"}
        with self.lock:
            if self.running:
                return {"success": False, "message": "Đang đăng một lượt; chờ hoàn tất rồi đổi lịch"}
            now = self.now()
            due_today = now.replace(hour=int(time_text[:2]), minute=int(time_text[3:]), second=0, microsecond=0)
            next_date = now.date() if now < due_today else (now + timedelta(days=1)).date()
            selected = tuple(dict.fromkeys(platforms))
            set_setting("auto_hot_post_platforms", ",".join(selected))
            set_setting("auto_hot_post_time", time_text)
            set_setting("auto_hot_post_next_date", next_date.isoformat())
            set_setting("auto_hot_post_enabled", "1")
            self.message = "Đã bật lịch; lượt kế tiếp: " + next_date.isoformat() + " " + time_text
            self.wake.set()
            self._ensure_thread()
        return {"success": True, "message": self.message}

    def stop(self):
        set_setting("auto_hot_post_enabled", "0")
        self.message = "Đã dừng lịch; lượt đang đăng sẽ xử lý đến khi có kết quả." if self.running else "Đã dừng lịch tự đăng."
        self.wake.set()
        return {"success": True, "message": self.message}

    def _ensure_thread(self):
        if not self.thread or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._loop, name="auto-hot-post", daemon=True)
            self.thread.start()

    def _loop(self):
        while get_setting("auto_hot_post_enabled", "0") == "1":
            self.run_due_once()
            self.wake.wait(15)
            self.wake.clear()

    def run_due_once(self):
        """One scheduler tick, exposed for deterministic offline tests."""
        if get_setting("auto_hot_post_enabled", "0") != "1":
            return False
        now = self.now()
        time_text = get_setting("auto_hot_post_time", "19:00")
        next_date = get_setting("auto_hot_post_next_date", "")
        if not next_date or now.date().isoformat() < next_date or now.strftime("%H:%M") < time_text:
            return False
        platforms = tuple(p for p in get_setting("auto_hot_post_platforms", "").split(",") if valid_hot_platform(p))
        if not platforms:
            self.stop()
            return False
        if any(p.startswith("threads:") and not threads_account(p.split(":", 1)[1])["enabled"] for p in platforms):
            self.message = "Tài khoản Threads trong lịch đã tắt; hãy chọn lại tài khoản."
            set_setting("auto_hot_post_enabled", "0")
            return False
        if has_unresolved_hot_batch():
            self.message = "Còn lượt đăng phim hot chưa xác nhận; lịch đã dừng."
            set_setting("auto_hot_post_enabled", "0")
            return False
        if not self.can_publish(platforms):
            self.message = "Đang có tác vụ khác; chờ lượt đăng hiện tại hoàn tất."
            return False
        with self.lock:
            if self.running:
                return False
            if not claim_auto_hot_post_run(now.date().isoformat(), platforms):
                set_setting("auto_hot_post_next_date", (now + timedelta(days=1)).date().isoformat())
                return False
            self.running = True
        self.message = "Đang chọn phim, chụp ảnh PC/mobile và đăng bài..."
        try:
            result = self.publish(platforms)
            success = bool(result.get("success"))
            self.message = result.get("message", "Đã hoàn tất" if success else "Cần kiểm tra lượt đăng")
            finish_auto_hot_post_run(now.date().isoformat(), "Đã đăng" if success else "Cần kiểm tra",
                                     self.message, result.get("batch_id", ""))
            if not success:
                set_setting("auto_hot_post_enabled", "0")
                self.wake.set()
        except Exception as exc:
            self.message = "Lượt đăng chưa rõ kết quả; kiểm tra thủ công: " + str(exc)
            finish_auto_hot_post_run(now.date().isoformat(), "Cần kiểm tra", self.message)
            set_setting("auto_hot_post_enabled", "0")
            self.wake.set()
        finally:
            set_setting("auto_hot_post_next_date", (now + timedelta(days=1)).date().isoformat())
            self.running = False
        return True
