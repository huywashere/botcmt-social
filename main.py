import os
import sys
import ctypes
import traceback

# Khắc phục lỗi khi chạy ngầm qua pythonw.exe (tránh lỗi sys.stdout và sys.stderr là None)
if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w', encoding='utf-8')
elif hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w', encoding='utf-8')
elif hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

import json
import webbrowser
import webview
import threading
from datetime import datetime, timedelta
from core.paths import DATA_ROOT, RESOURCE_ROOT
from core.single_instance import run_single_instance
from core.db import (
    init_db, get_setting, set_setting, get_all_settings,
    get_recent_logs, log_comment, add_target_url, export_logs_to_csv,
    get_fanpages, save_fanpage, set_selected_fanpage, get_selected_fanpage,
    get_recent_threads_logs, log_threads_comment, export_threads_logs_to_csv,
    get_recent_x_logs, log_x_comment, export_x_logs_to_csv,
    count_sent_comments, recent_sent_comments, resolve_comment_review,
    is_post_already_commented, is_threads_post_already_commented, is_x_post_already_commented,
    get_checkpoint_hold, set_checkpoint_hold, clear_checkpoint_hold, recent_threads_posts, recent_hot_posts,
    hot_batch_rows, list_threads_accounts, add_threads_account, threads_account, valid_hot_platform,
    threads_account_key
)
from core.guardrails import valid_post_url, comment_quality_error, is_checkpoint_message
from core.ai_engine import AIEngine
from core.browser_engine import BrowserEngine
from core.bot_worker import BotWorker
from core.threads_engine import ThreadsEngine
from core.threads_worker import ThreadsWorker
from core.hot_film_publisher import publish_hot_film, preview_hot_film, resume_hot_film, resolve_hot_film_platform, valid_facebook_page_url
from core.auto_hot_post import AutoHotPostScheduler
from core.comment_image import save_comment_image, selected_comment_image, comment_image_info, clear_comment_image
from core.composer_probe import check_composers, check_comment_composer
from core.approval_queue import (pending_approvals, get_approval, claim_approval, finish_approval,
                                 reject_approval, resolve_approval, image_sha256)
from core.x_engine import XEngine
from core.x_worker import XWorker
from core.telegram_notifier import TelegramNotifier

class DesktopAPI:
    def __init__(self):
        self.live_status = "Hệ thống sẵn sàng."
        self.countdown_text = ""
        self.worker = BotWorker(ui_callback=self._on_worker_event)
        self.login_browser = None

        # Threads State
        self.threads_live_status = "Hệ thống Threads sẵn sàng."
        self.threads_countdown_text = ""
        self.threads_workers = {}
        self.threads_status_by_account = {}
        self.threads_countdown_by_account = {}
        selected = get_setting("threads_selected_account", "default")
        self.selected_threads_account = selected if threads_account(selected) else "default"
        for account in list_threads_accounts():
            self._ensure_threads_worker(account["id"])
        self.threads_publish_running = False
        self.threads_publish_status = ""
        self.threads_publish_lock = threading.Lock()
        self.hot_publish_running = False
        self.hot_publish_status = ""
        self.hot_publish_lock = threading.Lock()
        self.composer_check_running = False
        self.composer_check_status = ""

        # X (Twitter) State
        self.x_live_status = "Hệ thống 𝕏 (Twitter) sẵn sàng."
        self.x_countdown_text = ""
        self.x_worker = XWorker(ui_callback=self._on_x_worker_event)
        self._approval_lock = threading.Lock()
        self.login_checked = {"facebook": False, "x": False}
        self.threads_login_checked = set()
        self.auto_hot_post = AutoHotPostScheduler(self._publish_auto_hot_post, self._can_auto_hot_post)

    @staticmethod
    def _ui_rows(rows):
        """Keep old Playwright traces in SQLite without flooding the UI."""
        return [{**row, "error_message": (row.get("error_message") or "").split("\n", 1)[0][:220]} for row in rows]

    def get_operational_status(self):
        page_name = get_selected_fanpage()
        page = next((row for row in get_fanpages() if row["page_name"] == page_name), None)
        page_ok = bool(page and valid_facebook_page_url(page.get("page_url")))
        threads_key = threads_account_key(self.selected_threads_account)
        threads_label = threads_account(self.selected_threads_account)["label"]
        holds = {key: get_checkpoint_hold(key) for key in ("facebook", "x")}
        holds["threads"] = get_checkpoint_hold(threads_key)
        schedule = self.auto_hot_post.state()
        return {
            "gemini": "Đã lưu khóa AI" if get_setting("gemini_api_key", "").strip() else "Cần nhập Gemini API key",
            "facebook": "Cần xác minh Facebook" if holds["facebook"] else
                        ("Cần chọn Fanpage có URL hợp lệ" if not page_ok else
                         ("Đã kiểm tra phiên" if self.login_checked["facebook"] else "Cần kiểm tra đăng nhập")),
            "threads": (threads_label + ": " + ("Cần xác minh" if holds["threads"] else
                        ("Đã kiểm tra phiên" if self.selected_threads_account in self.threads_login_checked else "Cần kiểm tra đăng nhập"))),
            "x": "Cần xác minh X" if holds["x"] else
                 ("Đã kiểm tra phiên" if self.login_checked["x"] else "Cần kiểm tra đăng nhập"),
            "schedule": schedule,
            "page_name": page_name,
        }

    def _on_worker_event(self, event_type, data):
        if event_type == "status":
            self.live_status = str(data)
        elif event_type == "countdown":
            self.countdown_text = str(data)
        elif event_type == "auto_state_changed":
            if not data:
                self.countdown_text = ""

    @property
    def threads_worker(self):
        return self._ensure_threads_worker(self.selected_threads_account)

    def _ensure_threads_worker(self, account_id):
        if account_id not in self.threads_workers:
            self.threads_workers[account_id] = ThreadsWorker(
                account_id=account_id,
                ui_callback=lambda event, data, aid=account_id: self._on_threads_worker_event(aid, event, data),
            )
        return self.threads_workers[account_id]

    def _on_threads_worker_event(self, account_id, event_type, data):
        if event_type == "threads_status":
            self.threads_status_by_account[account_id] = str(data)
        elif event_type == "threads_countdown":
            self.threads_countdown_by_account[account_id] = str(data)
        elif event_type == "threads_auto_state_changed":
            if not data:
                self.threads_countdown_by_account[account_id] = ""

    def get_threads_accounts(self):
        return {
            "selected": self.selected_threads_account,
            "accounts": [{**row,
                          "is_running": self._ensure_threads_worker(row["id"]).is_running,
                          "scan_running": self._ensure_threads_worker(row["id"]).scan_running,
                          "login_checked": row["id"] in self.threads_login_checked,
                          "review_required": self._ensure_threads_worker(row["id"]).review_required(),
                          "checkpoint_hold": get_checkpoint_hold(threads_account_key(row["id"]))}
                         for row in list_threads_accounts()],
        }

    def resume_enabled_comments(self):
        """Resume only the comment workers that were enabled when the app closed."""
        if get_setting("auto_comment_enabled", "0") == "1":
            self.worker.start_auto()
        for account in list_threads_accounts():
            account_id = account["id"]
            if get_setting(f"threads_auto_comment_enabled:{account_id}", "0") == "1":
                self._ensure_threads_worker(account_id).start_auto()

    def add_threads_account(self, label):
        try:
            account_id = add_threads_account(label)
        except ValueError as exc:
            return {"success": False, "message": str(exc)}
        self._ensure_threads_worker(account_id)
        self.selected_threads_account = account_id
        set_setting("threads_selected_account", account_id)
        return {"success": True, "account_id": account_id, "message": "Đã thêm tài khoản; hãy đăng nhập profile mới"}

    def select_threads_account(self, account_id):
        if not threads_account(account_id):
            return {"success": False, "message": "Tài khoản Threads không tồn tại"}
        self.selected_threads_account = account_id
        set_setting("threads_selected_account", account_id)
        return {"success": True, "message": "Đã chọn tài khoản Threads"}

    def _on_x_worker_event(self, event_type, data):
        if event_type == "x_status":
            self.x_live_status = str(data)
        elif event_type == "x_countdown":
            self.x_countdown_text = str(data)
        elif event_type == "x_auto_state_changed":
            if not data:
                self.x_countdown_text = ""

    def get_settings(self):
        return get_all_settings()

    def save_settings(self, settings_dict):
        for k, v in settings_dict.items():
            if k in {"gemini_api_key", "telegram_bot_token", "telegram_chat_id", "proxy_string"} and not str(v).strip():
                continue
            set_setting(k, v)
        return True

    def set_setting(self, key, value):
        set_setting(key, value)
        return True

    def test_gemini(self, api_key):
        return AIEngine.test_gemini_connection(api_key or get_setting("gemini_api_key", ""))

    def test_telegram(self, bot_token, chat_id):
        success, msg = TelegramNotifier.test_connection(
            bot_token or get_setting("telegram_bot_token", ""),
            chat_id or get_setting("telegram_chat_id", ""),
        )
        return {"success": success, "message": msg}

    def test_proxy(self, proxy_str):
        return BrowserEngine.test_proxy(proxy_str or get_setting("proxy_string", ""))

    def clear_secret(self, key):
        if key not in {"gemini_api_key", "telegram_bot_token", "telegram_chat_id", "proxy_string"}:
            return {"success": False, "message": "Trường bí mật không hợp lệ"}
        set_setting(key, "")
        return {"success": True, "message": "Đã xóa giá trị đã lưu"}

    def get_fanpages_list(self):
        pages = get_fanpages()
        selected = get_selected_fanpage()
        return {"pages": [{**page, "can_post": valid_facebook_page_url(page.get("page_url"))} for page in pages],
                "selected": selected}

    def add_fanpage(self, name, url=""):
        if name and name.strip():
            if not valid_facebook_page_url(url.strip()):
                return {"success": False, "message": "Cần URL Fanpage đầy đủ, ví dụ https://www.facebook.com/tenpage hoặc profile.php?id=..."}
            save_fanpage(name.strip(), url.strip(), is_selected=1)
            set_selected_fanpage(name.strip())
            return {"success": True, "name": name.strip()}
        return {"success": False, "message": "Tên Fanpage không được để trống"}

    def select_fanpage(self, name):
        page = next((item for item in get_fanpages() if item["page_name"] == name), None)
        if not page or not valid_facebook_page_url(page.get("page_url")):
            return False
        set_selected_fanpage(name)
        return True

    def scan_fanpages_from_facebook(self):
        self.live_status = "Đang quét danh sách Fanpage từ tài khoản..."
        b = BrowserEngine(headless=False)
        try:
            pages = [page for page in b.scan_managed_fanpages() if valid_facebook_page_url(page.get("url"))]
        finally:
            b.close()
        for p in pages:
            save_fanpage(p["name"], p["url"])
        if pages:
            set_selected_fanpage(pages[0]["name"])
        self.live_status = f"Đã quét xong {len(pages)} Fanpage."
        return {"success": True, "count": len(pages), "pages": get_fanpages(), "selected": get_selected_fanpage()}

    def open_login_browser(self):
        """Mở cửa sổ Chrome thật để người dùng tự do đăng nhập và quản lý Fanpage an toàn"""
        if self.login_browser:
            self.login_browser.close()
            self.login_browser = None
        self.login_browser = BrowserEngine(headless=False)
        self.login_browser.open_for_login()
        self.live_status = "Đang mở trình duyệt đăng nhập Facebook..."
        return True

    def check_login_status(self):
        b = BrowserEngine(headless=True)
        try:
            is_logged = b.check_is_logged_in()
        finally:
            b.close()
        if is_logged:
            clear_checkpoint_hold("facebook")
            self.live_status = "Đã xác nhận phiên Facebook. Có thể tiếp tục."
        self.login_checked["facebook"] = bool(is_logged)
        return {"is_logged_in": is_logged}

    def scan_test(self):
        if self.composer_check_running:
            return {"success": False, "message": "Đang kiểm tra khung soạn; hãy đợi hoàn tất"}
        if self.hot_publish_running:
            return {"success": False, "message": "Đang đăng phim hot; hãy đợi hoàn tất"}
        if self.login_browser:
            self.login_browser.close()
            self.login_browser = None
        started = self.worker.scan_only()
        return {"success": bool(started), "message": "Đang quét thử Facebook" if started else "Facebook đang quét hoặc tạm dừng"}

    def start_auto(self):
        if self.composer_check_running:
            return {"success": False, "message": "Đang kiểm tra khung soạn; hãy đợi hoàn tất"}
        if self.hot_publish_running:
            return {"success": False, "message": "Đang đăng phim hot; hãy đợi hoàn tất"}
        if self.login_browser:
            self.login_browser.close()
            self.login_browser = None
        started = self.worker.start_auto()
        message = "Đã bật quét và tạo đề xuất Facebook" if self.worker.review_required() else "Đã bật tự bình luận Facebook"
        return {"success": bool(started), "message": message if started else "Facebook chưa thể bắt đầu; xem trạng thái chi tiết"}

    def stop_auto(self):
        self.worker.stop()
        return True

    def get_state(self):
        """Được UI gọi định kỳ để lấy trạng thái thời gian thực"""
        logs = get_recent_logs(limit=40)
        # Nếu đang có kết quả quét thử mới nhất thì gộp vào đầu
        if self.worker.last_scanned_posts:
            logs = self.worker.last_scanned_posts + logs

        # Đếm số bình luận hôm nay
        today_count = self._today_count("comment_logs")

        hold = get_checkpoint_hold("facebook")
        return {
            "is_auto_running": self.worker.is_running,
            "scan_running": self.worker.scan_running,
            "live_status": f"Tạm dừng Facebook: {hold['reason']}. Đăng nhập rồi bấm Kiểm tra đăng nhập." if hold else self.live_status,
            "checkpoint_hold": hold,
            "countdown": self.countdown_text,
            "logs": self._ui_rows(logs),
            "operational_status": self.get_operational_status(),
            "today_count": today_count
        }

    def open_url_external(self, url):
        webbrowser.open(url)
        return True

    def send_manual_comment(self, post_url, comment_text):
        error = self._manual_comment_error("facebook", "comment_logs", "daily_limit", post_url, comment_text)
        if error:
            return {"success": False, "message": error}
        image_path = selected_comment_image()
        b = BrowserEngine(headless=False)
        try:
            switched, msg = b.switch_to_fanpage(get_selected_fanpage())
            success, msg = b.comment_on_post(post_url, comment_text, image_path=image_path) if switched else (False, msg)
        except Exception as exc:
            success, msg = False, str(exc)
        finally:
            b.close()
        if is_checkpoint_message(msg):
            set_checkpoint_hold("facebook", msg)
        if success:
            log_comment(post_url, "Bình luận thủ công", comment_text or "[Ảnh bình luận]", "Fanpage", "Đã gửi")
        elif "chưa xác nhận" in msg.lower() or "không xác nhận" in msg.lower():
            log_comment(post_url, "Bình luận thủ công", comment_text or "[Ảnh bình luận]", "Fanpage", "Cần kiểm tra", msg)
        return {"success": success, "message": msg}

    def add_target_url(self, url):
        if url and url.strip():
            add_target_url(url.strip())
            return True
        return False

    def add_bulk_target_urls(self, urls_text):
        """Thêm hàng loạt link bài viết từ danh sách cách nhau bằng xuống dòng"""
        lines = [u.strip() for u in urls_text.split("\n") if u.strip().startswith("http")]
        for u in lines:
            add_target_url(u)
        return len(lines)

    def export_csv(self):
        """Xuất lịch sử cmt ra file CSV và mở vị trí file"""
        path = export_logs_to_csv()
        return {"success": True, "path": path}

    # ==================== THREADS API ====================
    def open_threads_login_browser(self):
        """Mở cửa sổ Chrome thật với User Data riêng biệt cho Threads để đăng nhập"""
        if self.threads_worker.is_running or self.threads_worker.scan_running:
            return {"success": False, "message": "Dừng tài khoản Threads này trước khi mở đăng nhập"}
        account_id = self.selected_threads_account
        label = threads_account(account_id)["label"]
        engine = ThreadsEngine(headless=False, account_id=account_id)
        try:
            engine.open_for_login()
        except Exception as exc:
            return {"success": False, "message": f"Không mở được Chrome cho {label}: {exc}"}
        self.threads_login_checked.discard(account_id)
        self.threads_status_by_account[self.selected_threads_account] = "Đang mở trình duyệt Chrome đăng nhập Threads..."
        return {"success": True, "message": f"Đã mở Chrome cho {label}. Đăng nhập rồi đóng cửa sổ Chrome trước khi kiểm tra."}

    def check_threads_login_status(self):
        account_id = self.selected_threads_account
        label = threads_account(account_id)["label"]
        engine = ThreadsEngine(headless=True, account_id=account_id)
        message = f"{label}: chưa đăng nhập"
        try:
            is_logged = engine.check_is_logged_in()
        except Exception as exc:
            is_logged = False
            message = f"{label}: chưa kiểm tra được ({exc}). Hãy đóng Chrome đăng nhập rồi thử lại."
        finally:
            engine.close()
        if is_logged:
            message = f"{label}: đã đăng nhập"
            clear_checkpoint_hold(threads_account_key(account_id))
            self.threads_status_by_account[account_id] = "Đã xác nhận phiên Threads. Có thể tiếp tục."
            self.threads_login_checked.add(account_id)
        else:
            self.threads_login_checked.discard(account_id)
        return {"is_logged_in": is_logged, "account_id": account_id, "message": message}

    def scan_threads_test(self):
        if self.composer_check_running:
            return {"success": False, "message": "Đang kiểm tra khung soạn; hãy đợi hoàn tất"}
        if self.hot_publish_running:
            return {"success": False, "message": "Đang đăng phim hot; hãy đợi hoàn tất"}
        started = self.threads_worker.scan_only()
        return {"success": bool(started), "message": "Đang quét thử Threads" if started else "Threads đang quét hoặc tạm dừng"}

    def start_threads_auto(self):
        if self.threads_publish_running or self.hot_publish_running or self.composer_check_running:
            return {"success": False, "message": "Đang đăng một bài Threads; hãy đợi hoàn tất"}
        started = self.threads_worker.start_auto()
        message = "Đã bật quét và tạo đề xuất Threads" if self.threads_worker.review_required() else "Đã bật tự bình luận Threads"
        return {"success": bool(started), "message": message if started else "Threads chưa thể bắt đầu; xem trạng thái chi tiết"}

    def start_all_threads_auto(self):
        if self.threads_publish_running or self.hot_publish_running or self.composer_check_running:
            return {"success": False, "message": "Đang có tác vụ đăng bài hoặc kiểm tra khung soạn"}
        started = []
        for account in list_threads_accounts():
            if account["enabled"] and self._ensure_threads_worker(account["id"]).start_auto():
                started.append(account["label"])
        return {"success": bool(started), "message": f"Đã khởi động {len(started)} tài khoản Threads" if started else "Không có tài khoản nào sẵn sàng"}

    def stop_all_threads_auto(self):
        for worker in self.threads_workers.values():
            if worker.is_running:
                worker.stop()
        return {"success": True, "message": "Đang dừng các tài khoản Threads"}

    def publish_threads_from_flexphim(self):
        platform = "threads" if self.selected_threads_account == "default" else threads_account_key(self.selected_threads_account)
        return self.start_hot_film_post([platform])

    def stop_threads_auto(self):
        self.threads_worker.stop()
        return True

    def get_threads_state(self):
        account_id = self.selected_threads_account
        worker = self._ensure_threads_worker(account_id)
        logs = get_recent_threads_logs(limit=40, account_id=account_id)
        if worker.last_scanned_posts:
            logs = worker.last_scanned_posts + logs
        today = datetime.now().date()
        today_count = count_sent_comments("threads_comment_logs", str(today), str(today + timedelta(days=1)), account_id)
        hold = get_checkpoint_hold(threads_account_key(account_id))
        return {
            "is_auto_running": worker.is_running,
            "scan_running": worker.scan_running,
            "live_status": f"Tạm dừng Threads: {hold['reason']}. Đăng nhập rồi bấm Kiểm tra đăng nhập." if hold else self.threads_status_by_account.get(account_id, self.threads_live_status),
            "checkpoint_hold": hold,
            "publish_running": self.threads_publish_running,
            "publish_status": self.threads_publish_status,
            "published_posts": self._ui_rows(recent_threads_posts(5)),
            "hot_publish_running": self.hot_publish_running,
            "hot_publish_status": self.hot_publish_status,
            "hot_published_posts": self._ui_rows(recent_hot_posts(40)),
            "auto_hot_post": self.auto_hot_post.state(),
            "composer_check_running": self.composer_check_running,
            "composer_check_status": self.composer_check_status,
            "countdown": self.threads_countdown_by_account.get(account_id, ""),
            "logs": self._ui_rows(logs),
            "today_count": today_count
        }

    def _can_auto_hot_post(self, platforms):
        if self.hot_publish_running or self.threads_publish_running or self.composer_check_running:
            return False
        for platform in platforms:
            worker = (self._ensure_threads_worker(platform.split(":", 1)[1]) if platform.startswith("threads:")
                      else {"facebook": self.worker, "threads": self._ensure_threads_worker("default"), "x": self.x_worker}[platform])
            if worker.is_running or getattr(worker, "scan_running", False):
                return False
        return True

    def _publish_auto_hot_post(self, platforms):
        with self.hot_publish_lock:
            if not self._can_auto_hot_post(platforms):
                return {"success": False, "message": "Có tác vụ đăng hoặc bình luận khác; lịch đã dừng để kiểm tra"}
            self.hot_publish_running = True
            self.hot_publish_status = "Lịch tự đăng: đang chọn phim hot và tạo ảnh..."
        try:
            result = publish_hot_film(platforms)
            self.hot_publish_status = result.get("message", "Đã hoàn tất")
            return result
        finally:
            self.hot_publish_running = False

    def start_auto_hot_posts(self, platforms, time_text):
        if isinstance(platforms, list) and "facebook" in platforms:
            selected = get_selected_fanpage()
            page = next((row for row in get_fanpages() if row["page_name"] == selected), None)
            if not page or not valid_facebook_page_url(page.get("page_url")):
                return {"success": False, "message": "Facebook Page chưa có URL hợp lệ; vào Tài khoản & Page để chọn lại"}
        return self.auto_hot_post.start(platforms, time_text)

    def stop_auto_hot_posts(self):
        return self.auto_hot_post.stop()

    def start_hot_film_post(self, platforms):
        selected = tuple(dict.fromkeys(platforms)) if isinstance(platforms, list) else ()
        if not selected or any(not valid_hot_platform(platform) for platform in selected):
            return {"success": False, "message": "Hãy chọn ít nhất một nền tảng hợp lệ"}
        with self.hot_publish_lock:
            if not self._can_auto_hot_post(selected):
                return {"success": False, "message": "Đang có tác vụ khác; hãy dừng bot bình luận trên tài khoản đã chọn"}
            held = [platform for platform in selected if get_checkpoint_hold(platform)]
            if held:
                return {"success": False, "message": "Cần xác minh đăng nhập trước khi đăng: " + ", ".join(held)}
            if not get_setting("gemini_api_key", "").strip():
                return {"success": False, "message": "Cần Gemini API key để viết caption"}
            self.hot_publish_running = True
            self.hot_publish_status = "Đang kiểm tra phiên đăng nhập và chọn phim hot từ FlexPhim..."

        def job():
            try:
                result = publish_hot_film(selected)
                details = "; ".join(f"{platform}: {item['message']}" for platform, item in result.get("results", {}).items())
                self.hot_publish_status = result.get("message", "Đã hoàn tất") + (". " + details if details else "")
            except Exception as exc:
                self.hot_publish_status = f"Chưa đăng bài: {exc}"
            finally:
                self.hot_publish_running = False

        threading.Thread(target=job, daemon=True).start()
        return {"success": True, "message": "Đã bắt đầu xử lý một phim hot cho các nền tảng đã chọn"}

    def preview_hot_film_post(self, platforms):
        selected = tuple(dict.fromkeys(platforms)) if isinstance(platforms, list) else ()
        if not selected or any(not valid_hot_platform(platform) for platform in selected):
            return {"success": False, "message": "Hãy chọn ít nhất một nền tảng hợp lệ"}
        with self.hot_publish_lock:
            if self.hot_publish_running or self.composer_check_running or self.threads_publish_running:
                return {"success": False, "message": "Đang có tác vụ đăng hoặc kiểm tra khác"}
            self.composer_check_running = True
        try:
            return preview_hot_film(selected)
        except Exception as exc:
            return {"success": False, "message": "Không chụp được phim hot: " + str(exc)}
        finally:
            self.composer_check_running = False

    def resume_hot_film_post(self, batch_id):
        rows = hot_batch_rows(batch_id)
        if not rows:
            return {"success": False, "message": "Không tìm thấy lượt đăng"}
        pending = [row["platform"] for row in rows if row["status"] == "Chưa gửi"]
        if not pending:
            return {"success": False, "message": "Không có nền tảng nào chờ gửi"}
        if any(row["status"] in {"Đang gửi", "Cần kiểm tra", "Lỗi"} for row in rows):
            return {"success": False, "message": "Hãy kiểm tra và xác nhận các nền tảng chưa rõ kết quả trước"}
        with self.hot_publish_lock:
            if self.hot_publish_running or self.threads_publish_running or self.composer_check_running:
                return {"success": False, "message": "Đang có lượt đăng phim khác"}
            if not self._can_auto_hot_post(pending):
                return {"success": False, "message": "Hãy dừng bot bình luận ở nền tảng cần tiếp tục"}
            self.hot_publish_running = True
            self.hot_publish_status = "Đang tiếp tục lượt đăng còn thiếu..."

        def job():
            try:
                result = resume_hot_film(batch_id)
                self.hot_publish_status = result.get("message", "Đã hoàn tất")
            except Exception as exc:
                self.hot_publish_status = f"Chưa thể tiếp tục: {exc}"
            finally:
                self.hot_publish_running = False

        threading.Thread(target=job, daemon=True).start()
        return {"success": True, "message": "Đang kiểm tra và tiếp tục các nền tảng chưa gửi"}

    def resolve_hot_film_post(self, batch_id, platform, was_sent):
        if self.hot_publish_running:
            return {"success": False, "message": "Hãy đợi lượt đăng hiện tại hoàn tất"}
        return resolve_hot_film_platform(batch_id, platform, bool(was_sent))

    def start_composer_check(self, platforms):
        selected = tuple(dict.fromkeys(platforms)) if isinstance(platforms, list) else ()
        if not selected or any(not valid_hot_platform(platform) for platform in selected):
            return {"success": False, "message": "Hãy chọn nền tảng hợp lệ"}
        with self.hot_publish_lock:
            if not self._can_auto_hot_post(selected):
                return {"success": False, "message": "Đang có tác vụ khác; hãy dừng bot bình luận ở tài khoản cần kiểm tra"}
            self.composer_check_running = True
            self.composer_check_status = "Đang kiểm tra khung soạn và ảnh WebP; sẽ không bấm đăng..."

        def job():
            try:
                result = check_composers(selected)
                details = "; ".join(f"{platform}: {item['message']}" for platform, item in result["results"].items())
                self.composer_check_status = result["message"] + (". " + details if details else "")
            except Exception as exc:
                self.composer_check_status = f"Kiểm tra khung soạn thất bại: {exc}"
            finally:
                self.composer_check_running = False

        threading.Thread(target=job, daemon=True).start()
        return {"success": True, "message": "Đã bắt đầu kiểm tra khung soạn; không đăng bài"}

    def start_comment_composer_check(self, platform, post_url):
        if platform not in {"facebook", "threads", "x"} or not valid_post_url(post_url, platform):
            return {"success": False, "message": "Hãy chọn bài viết có URL hợp lệ"}
        with self.hot_publish_lock:
            if self.hot_publish_running or self.threads_publish_running or self.composer_check_running:
                return {"success": False, "message": "Đang có tác vụ đăng hoặc kiểm tra khác"}
            worker = {"facebook": self.worker, "threads": self.threads_worker, "x": self.x_worker}[platform]
            if worker.is_running or getattr(worker, "scan_running", False):
                return {"success": False, "message": "Hãy dừng bot tự bình luận trước khi kiểm tra"}
            self.composer_check_running = True
            self.composer_check_status = f"Đang kiểm tra khung bình luận {platform}; sẽ không gửi..."

        def job():
            try:
                result = check_comment_composer(platform, post_url)
                self.composer_check_status = result["message"]
            except Exception as exc:
                self.composer_check_status = f"Kiểm tra khung bình luận thất bại: {exc}"
            finally:
                self.composer_check_running = False

        threading.Thread(target=job, daemon=True).start()
        return {"success": True, "message": "Đã bắt đầu kiểm tra ảnh bình luận; không gửi"}

    def send_threads_manual_comment(self, post_url, comment_text):
        account_id = self.selected_threads_account
        error = self._manual_comment_error("threads", "threads_comment_logs", "threads_daily_limit", post_url, comment_text)
        if error:
            return {"success": False, "message": error}
        image_path = selected_comment_image()
        engine = ThreadsEngine(headless=False, account_id=account_id)
        try:
            success, msg = engine.comment_on_thread(post_url, comment_text, image_path=image_path)
        except Exception as exc:
            success, msg = False, str(exc)
        finally:
            engine.close()
        if is_checkpoint_message(msg):
            set_checkpoint_hold(threads_account_key(account_id), msg)
        if success:
            log_threads_comment(post_url, "Bình luận thủ công", comment_text or "[Ảnh bình luận]", status="Đã gửi", account_id=account_id)
            if get_setting("telegram_alerts_enabled", "1") == "1" or get_setting("threads_telegram_alerts_enabled", "1") == "1":
                today_count = self._ensure_threads_worker(account_id).count_today_comments()
                daily_limit = int(get_setting("threads_daily_limit", "30"))
                TelegramNotifier.notify_threads_comment(
                    post_url=post_url,
                    post_content="Bình luận gửi thủ công từ bảng điều khiển",
                    comment_text=comment_text,
                    author="Thủ công",
                    is_general=False,
                    is_manual=True,
                    today_count=today_count,
                    daily_limit=daily_limit
                )
        elif "chưa xác nhận" in msg.lower() or "không xác nhận" in msg.lower():
            log_threads_comment(post_url, "Bình luận thủ công", comment_text or "[Ảnh bình luận]", status="Cần kiểm tra", error=msg, account_id=account_id)
        return {"success": success, "message": msg}

    def test_threads_telegram(self):
        token = get_setting("telegram_bot_token", "")
        chat_id = get_setting("telegram_chat_id", "")
        if not token or not chat_id:
            return {"success": False, "message": "Chưa có Token hoặc Chat ID. Vui lòng nhập vào mục Cài đặt."}
        success, msg = TelegramNotifier.test_threads_connection(token, chat_id)
        return {"success": success, "message": msg}

    def toggle_threads_telegram_alerts(self):
        curr = get_setting("threads_telegram_alerts_enabled", "1")
        new_val = "0" if curr == "1" else "1"
        set_setting("threads_telegram_alerts_enabled", new_val)
        return {"success": True, "enabled": (new_val == "1")}

    def export_threads_csv(self):
        path = export_threads_logs_to_csv()
        return {"success": True, "path": path}

    # ==================== 𝕏 (TWITTER) API ====================
    def open_x_login_browser(self):
        """Mở cửa sổ Chrome thật với User Data riêng biệt cho 𝕏 để đăng nhập"""
        if self.x_worker.is_running:
            self.x_worker.stop()
        engine = XEngine(headless=False)
        engine.open_for_login()
        self.x_live_status = "Đang mở trình duyệt Chrome đăng nhập 𝕏..."
        return True

    def check_x_login_status(self):
        engine = XEngine(headless=True)
        try:
            is_logged = engine.check_is_logged_in()
        except Exception:
            is_logged = False
        finally:
            engine.close()
        if is_logged:
            clear_checkpoint_hold("x")
            self.x_live_status = "Đã xác nhận phiên 𝕏. Có thể tiếp tục."
        self.login_checked["x"] = bool(is_logged)
        return {"is_logged_in": is_logged}

    def scan_x_test(self):
        if self.composer_check_running:
            return {"success": False, "message": "Đang kiểm tra khung soạn; hãy đợi hoàn tất"}
        if self.hot_publish_running:
            return {"success": False, "message": "Đang đăng phim hot; hãy đợi hoàn tất"}
        started = self.x_worker.scan_only()
        return {"success": bool(started), "message": "Đang quét thử X" if started else "X đang quét hoặc tạm dừng"}

    def start_x_auto(self):
        if self.composer_check_running:
            return {"success": False, "message": "Đang kiểm tra khung soạn; hãy đợi hoàn tất"}
        if self.hot_publish_running:
            return {"success": False, "message": "Đang đăng phim hot; hãy đợi hoàn tất"}
        started = self.x_worker.start_auto()
        message = "Đã bật quét và tạo đề xuất X" if get_setting("review_required", "1") == "1" else "Đã bật tự bình luận X"
        return {"success": bool(started), "message": message if started else "X chưa thể bắt đầu; xem trạng thái chi tiết"}

    def stop_x_auto(self):
        self.x_worker.stop()
        return True

    def get_x_state(self):
        logs = get_recent_x_logs(limit=40)
        if self.x_worker.last_scanned_posts:
            logs = self.x_worker.last_scanned_posts + logs
        today_count = self._today_count("x_comment_logs")
        hold = get_checkpoint_hold("x")
        return {
            "is_auto_running": self.x_worker.is_running,
            "live_status": f"Tạm dừng 𝕏: {hold['reason']}. Đăng nhập rồi bấm Kiểm tra đăng nhập." if hold else self.x_live_status,
            "checkpoint_hold": hold,
            "countdown": self.x_countdown_text,
            "logs": self._ui_rows(logs),
            "today_count": today_count
        }

    def send_x_manual_comment(self, post_url, comment_text):
        error = self._manual_comment_error("x", "x_comment_logs", "x_daily_limit", post_url, comment_text)
        if error:
            return {"success": False, "message": error}
        image_path = selected_comment_image()
        engine = XEngine(headless=False)
        try:
            success, msg = engine.comment_on_tweet(post_url, comment_text, image_path=image_path)
        except Exception as exc:
            success, msg = False, str(exc)
        finally:
            engine.close()
        if is_checkpoint_message(msg):
            set_checkpoint_hold("x", msg)
        if success:
            log_x_comment(post_url, "Bình luận thủ công", comment_text or "[Ảnh bình luận]", status="Đã gửi")
            if get_setting("telegram_alerts_enabled", "1") == "1" or get_setting("x_telegram_alerts_enabled", "1") == "1":
                today_count = self.x_worker.count_today_comments()
                daily_limit = int(get_setting("x_daily_limit", "100"))
                TelegramNotifier.notify_x_comment(
                    post_url=post_url,
                    post_content="Bình luận gửi thủ công từ bảng điều khiển",
                    comment_text=comment_text,
                    author="Thủ công",
                    is_general=False,
                    is_manual=True,
                    today_count=today_count,
                    daily_limit=daily_limit
                )
        elif "chưa xác nhận" in msg.lower() or "không xác nhận" in msg.lower():
            log_x_comment(post_url, "Bình luận thủ công", comment_text or "[Ảnh bình luận]", status="Cần kiểm tra", error=msg)
        return {"success": success, "message": msg}

    def test_x_telegram(self):
        token = get_setting("telegram_bot_token", "")
        chat_id = get_setting("telegram_chat_id", "")
        if not token or not chat_id:
            return {"success": False, "message": "Chưa có Token hoặc Chat ID. Vui lòng nhập vào mục Cài đặt."}
        success, msg = TelegramNotifier.test_x_connection(token, chat_id)
        return {"success": success, "message": msg}

    def toggle_x_telegram_alerts(self):
        curr = get_setting("x_telegram_alerts_enabled", "1")
        new_val = "0" if curr == "1" else "1"
        set_setting("x_telegram_alerts_enabled", new_val)
        return {"success": True, "enabled": (new_val == "1")}

    def export_x_csv(self):
        path = export_x_logs_to_csv()
        return {"success": True, "path": path}

    @staticmethod
    def _today_count(table):
        today = datetime.now().date()
        return count_sent_comments(table, str(today), str(today + timedelta(days=1)))

    def _manual_comment_error(self, platform, table, limit_key, post_url, comment_text):
        if self.composer_check_running:
            return "Đang kiểm tra khung soạn; hãy đợi hoàn tất"
        if self.hot_publish_running:
            return "Đang đăng phim hot; hãy đợi tác vụ hoàn tất"
        hold_key = threads_account_key(self.selected_threads_account) if platform == "threads" else platform
        if get_checkpoint_hold(hold_key):
            return "Tài khoản đang tạm dừng để xác minh. Đăng nhập rồi bấm Kiểm tra đăng nhập."
        if platform == "threads" and self.threads_publish_running:
            return "Đang đăng một bài Threads; hãy đợi hoàn tất"
        if not valid_post_url(post_url, platform):
            return "URL bài viết không hợp lệ"
        running = {"facebook": self.worker, "threads": self.threads_worker, "x": self.x_worker}[platform]
        if running.is_running or getattr(running, "scan_running", False):
            return "Hãy dừng chế độ tự động trước khi gửi thủ công cùng tài khoản"
        already_sent = {
            "facebook": is_post_already_commented,
            "threads": is_threads_post_already_commented,
            "x": is_x_post_already_commented,
        }[platform]
        if already_sent(post_url):
            return "Bài này đã gửi hoặc đang cần kiểm tra; tránh gửi trùng"
        try:
            image_path = selected_comment_image()
        except ValueError as exc:
            return str(exc)
        if not comment_text.strip() and not image_path:
            return "Cần nhập nội dung hoặc tải ảnh bình luận"
        if comment_text.strip():
            error = comment_quality_error(comment_text, recent_sent_comments(table, account_id=self.selected_threads_account if platform == "threads" else None))
            if error:
                return error
        if (self.threads_worker.count_today_comments() if platform == "threads" else self._today_count(table)) >= int(get_setting(limit_key, "5")):
            return "Đã đạt giới hạn bình luận trong ngày"
        if platform == "x":
            hourly_limit = int(get_setting("x_hourly_limit", "15"))
            if hourly_limit > 0 and self.x_worker.count_past_hour_comments() >= hourly_limit:
                return "Đã đạt giới hạn bình luận trong 60 phút"
        return ""

    def upload_comment_image(self, data_url):
        try:
            return {"success": True, **save_comment_image(data_url)}
        except ValueError as exc:
            return {"success": False, "message": str(exc)}

    def get_comment_image_info(self):
        return comment_image_info()

    def remove_comment_image(self):
        return clear_comment_image()

    def resolve_review(self, platform, log_id, was_sent):
        table = {
            "facebook": "comment_logs",
            "threads": "threads_comment_logs",
            "x": "x_comment_logs",
        }.get(platform)
        if not table:
            return {"success": False, "message": "Nền tảng không hợp lệ"}
        success = resolve_comment_review(table, log_id, bool(was_sent))
        return {"success": success, "message": "Đã cập nhật kết quả kiểm tra" if success else "Bản ghi không còn cần kiểm tra"}

    def get_approval_queue(self):
        return pending_approvals()

    def reject_queued_comment(self, queue_id):
        success = reject_approval(queue_id)
        return {"success": success, "message": "Đã bỏ qua đề xuất" if success else "Đề xuất không còn chờ duyệt"}

    def approve_queued_comment(self, queue_id):
        if not self._approval_lock.acquire(blocking=False):
            return {"success": False, "message": "Đang gửi một bình luận khác; hãy đợi"}
        try:
            row = get_approval(queue_id)
            if not row or row["status"] != "Chờ duyệt":
                return {"success": False, "message": "Đề xuất không còn chờ duyệt"}
            platform = row["platform"]
            account_id = row.get("account_id", "default") if platform == "threads" else "default"
            if self.hot_publish_running or self.composer_check_running or (platform == "threads" and self.threads_publish_running):
                return {"success": False, "message": "Đang có tác vụ khác dùng phiên đăng nhập; hãy đợi hoàn tất"}
            if platform == "facebook" and self.login_browser:
                return {"success": False, "message": "Đóng cửa sổ đăng nhập Facebook trước khi duyệt gửi"}
            table, limit_key, worker = {
                "facebook": ("comment_logs", "daily_limit", self.worker),
                "threads": ("threads_comment_logs", "threads_daily_limit", self._ensure_threads_worker(account_id)),
                "x": ("x_comment_logs", "x_daily_limit", self.x_worker),
            }[platform]
            if worker.is_running or getattr(worker, "scan_running", False):
                return {"success": False, "message": "Dừng lượt quét cùng nền tảng trước khi duyệt gửi"}
            if get_checkpoint_hold(threads_account_key(account_id) if platform == "threads" else platform):
                return {"success": False, "message": "Tài khoản đang tạm dừng để xác minh"}
            today_count = worker.count_today_comments() if platform == "threads" else self._today_count(table)
            if today_count >= int(get_setting(limit_key, "5")):
                return {"success": False, "message": "Đã đạt giới hạn gửi trong ngày"}
            if platform == "x":
                hourly_limit = int(get_setting("x_hourly_limit", "3"))
                if hourly_limit > 0 and self.x_worker.count_past_hour_comments() >= hourly_limit:
                    return {"success": False, "message": "Đã đạt giới hạn gửi X trong 60 phút"}
            if not valid_post_url(row["post_url"], platform):
                return {"success": False, "message": "URL bài gốc không hợp lệ"}
            quality = comment_quality_error(row["comment_content"], recent_sent_comments(table, account_id=account_id if platform == "threads" else None))
            if quality:
                return {"success": False, "message": quality}
            if platform == "facebook" and row["page_name"] != get_selected_fanpage():
                return {"success": False, "message": "Fanpage đã thay đổi; hãy chọn lại Page của đề xuất"}
            try:
                image_path = selected_comment_image() if row["image_sha256"] else ""
                if row["image_sha256"] and image_sha256(image_path) != row["image_sha256"]:
                    return {"success": False, "message": "Ảnh bình luận đã thay đổi; hãy tạo đề xuất mới"}
            except (ValueError, OSError) as exc:
                return {"success": False, "message": f"Không đọc được ảnh đã chọn: {exc}"}
            if not claim_approval(queue_id):
                return {"success": False, "message": "Đề xuất đã được xử lý"}

            engine = None
            try:
                if platform == "facebook":
                    engine = BrowserEngine(headless=False)
                    switched, msg = engine.switch_to_fanpage(row["page_name"])
                    success, msg = engine.comment_on_post(row["post_url"], row["comment_content"], image_path=image_path) if switched else (False, msg)
                elif platform == "threads":
                    engine = ThreadsEngine(headless=False, account_id=account_id)
                    success, msg = engine.comment_on_thread(row["post_url"], row["comment_content"], image_path=image_path)
                else:
                    engine = XEngine(headless=False)
                    success, msg = engine.comment_on_tweet(row["post_url"], row["comment_content"], image_path=image_path)
            except Exception as exc:
                success, msg = False, str(exc)
            finally:
                if engine:
                    engine.close()

            if is_checkpoint_message(msg):
                set_checkpoint_hold(threads_account_key(account_id) if platform == "threads" else platform, msg)
            uncertain = "chưa xác nhận" in msg.lower() or "không xác nhận" in msg.lower()
            status = "Đã gửi" if success else ("Cần kiểm tra" if uncertain or is_checkpoint_message(msg) else "Lỗi")
            if platform == "facebook":
                log_comment(row["post_url"], row["post_snippet"], row["comment_content"],
                            row["page_name"], status, msg)
            elif platform == "threads":
                log_threads_comment(row["post_url"], row["post_snippet"], row["comment_content"], status=status, error=msg, account_id=account_id)
            else:
                log_x_comment(row["post_url"], row["post_snippet"], row["comment_content"], status=status, error=msg)
            finish_approval(queue_id, status, msg)
            return {"success": success, "message": msg, "status": status}
        finally:
            self._approval_lock.release()

    def resolve_queued_comment(self, queue_id, was_sent):
        success = resolve_approval(queue_id, bool(was_sent))
        return {"success": success, "message": "Đã cập nhật kết quả kiểm tra" if success else "Đề xuất không còn cần kiểm tra"}

def _run_main():
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Flexphim.SocialCommentBot")

    # 1. Khởi tạo cơ sở dữ liệu SQLite
    init_db()

    # 2. Khởi tạo API kết nối giao diện
    api = DesktopAPI()

    # 3. Đường dẫn giao diện HTML
    web_dir = str(RESOURCE_ROOT / "web" / "index.html")

    # 4. Tạo cửa sổ Desktop ứng dụng
    window = webview.create_window(
        title="Social Comment Bot",
        url=web_dir,
        js_api=api,
        width=1240,
        height=820,
        min_size=(1050, 680),
        background_color="#0d0d11"
    )

    api.resume_enabled_comments()

    # 5. Khởi động GUI với Edge Chromium (WebView2)
    icon_path = str(RESOURCE_ROOT / "web" / "assets" / "bot-logo.ico")
    webview.start(debug=False, icon=icon_path)

def main():
    return run_single_instance("Social Comment Bot", _run_main)

if __name__ == "__main__":
    try:
        main()
    except Exception:
        log_path = DATA_ROOT / "bot_startup_error.log"
        log_path.write_text(traceback.format_exc(), encoding="utf-8")
        if sys.platform == "win32":
            ctypes.windll.user32.MessageBoxW(None, f"Không mở được bot. Xem lỗi tại:\n{log_path}", "Lỗi khởi động bot", 0x10)
        else:
            raise
