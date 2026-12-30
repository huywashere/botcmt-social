import time
import random
import threading
from datetime import datetime, timedelta
from core.db import (
    get_setting, set_setting, log_threads_comment,
    is_threads_post_already_commented, get_recent_threads_logs,
    count_sent_comments, recent_sent_comments, log_skipped_post,
    get_checkpoint_hold, set_checkpoint_hold, threads_account_key, claim_threads_send
)
from core.guardrails import post_quality_error, comment_quality_error, is_checkpoint_message, conservative_scan_minutes
from core.comment_image import selected_comment_image
from core.approval_queue import queue_comment
from core.ai_engine import AIEngine, is_movie_related
from core.threads_engine import ThreadsEngine
from core.telegram_notifier import TelegramNotifier

class ThreadsWorker:
    def __init__(self, ui_callback=None, account_id="default"):
        self.account_id = account_id
        self.account_key = threads_account_key(account_id)
        self.is_running = False
        self.worker_thread = None
        self.ui_callback = ui_callback
        self.engine = None
        self.last_scanned_posts = []
        self.last_stop_reason = ""
        self.scan_running = False
        self._scan_lock = threading.Lock()

    def review_required(self):
        return get_setting(f"threads_review_required:{self.account_id}",
                           get_setting("review_required", "1")) != "0"

    def notify_ui(self, event_type, data):
        """Gửi thông báo cập nhật về giao diện"""
        if self.ui_callback:
            try:
                self.ui_callback(event_type, data)
            except Exception as e:
                print("Lỗi callback UI Threads:", str(e))

    def check_active_time(self):
        """Kiểm tra xem thời điểm hiện tại có nằm trong khung giờ cho phép không"""
        start_str = get_setting("active_start", "08:00")
        end_str = get_setting("active_end", "23:00")
        try:
            now_time = datetime.now().time()
            start_time = datetime.strptime(start_str, "%H:%M").time()
            end_time = datetime.strptime(end_str, "%H:%M").time()
            return start_time <= now_time <= end_time
        except Exception:
            return True

    def count_today_comments(self):
        """Đếm số bình luận Threads đã gửi thành công trong ngày hôm nay"""
        today = datetime.now().date()
        return count_sent_comments("threads_comment_logs", str(today), str(today + timedelta(days=1)), self.account_id)

    def scan_only(self):
        """Chức năng 'Quét thử Threads - chưa gửi' để xem trước danh sách bài cào được và cmt dự kiến"""
        if get_checkpoint_hold(self.account_key):
            self.notify_ui("threads_status", "Threads đang tạm dừng để xác minh. Đăng nhập rồi bấm Kiểm tra đăng nhập.")
            return False
        with self._scan_lock:
            if self.is_running or self.scan_running:
                self.notify_ui("threads_status", "Threads đang quét hoặc tự chạy; hãy đợi lượt hiện tại hoàn tất.")
                return False
            self.scan_running = True
        def _job():
            self.notify_ui("threads_status", "Đang quét thảo luận phim trên Threads...")
            engine = None
            try:
                engine = ThreadsEngine(headless=True, account_id=self.account_id)
                posts = engine.scan_movie_threads(max_posts=5)
                self.last_scanned_posts = []
                for p in posts:
                    if post_quality_error(p, "threads"):
                        continue
                    predicted_comment = AIEngine.generate_comment(
                        p["content"],
                        fanpage_name="Flex Phim",
                        platform="Threads",
                        is_general_post=p.get("is_general_post", False),
                        require_ai=True
                    )
                    item = {
                        "post_url": p["url"],
                        "post_snippet": p["content"],
                        "author": p.get("author", ""),
                        "posted_at": p.get("posted_at", ""),
                        "comment_content": predicted_comment,
                        "status": "Chưa gửi (Quét thử)",
                        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    }
                    self.last_scanned_posts.append(item)
                    self.notify_ui("threads_new_post_scanned", item)
                self.notify_ui("threads_status", f"Quét Threads hoàn tất. Tìm thấy {len(self.last_scanned_posts)} bài thảo luận phim.")
            except Exception as e:
                if is_checkpoint_message(str(e)):
                    set_checkpoint_hold(self.account_key, str(e))
                self.notify_ui("threads_status", f"Lỗi quét Threads: {str(e)}")
            finally:
                try:
                    if engine:
                        engine.close()
                finally:
                    with self._scan_lock:
                        self.scan_running = False

        threading.Thread(target=_job, daemon=True).start()
        return True

    def start_auto(self):
        """Bắt đầu chu trình tự động cào bài và bình luận thông minh trên Threads"""
        if get_checkpoint_hold(self.account_key):
            self.notify_ui("threads_status", "Threads đang tạm dừng để xác minh. Đăng nhập rồi bấm Kiểm tra đăng nhập.")
            return False
        if not get_setting("gemini_api_key", "").strip():
            self.notify_ui("threads_status", "Cần cấu hình Gemini API key trước khi bật tự động.")
            return False
        with self._scan_lock:
            if self.is_running or self.scan_running:
                self.notify_ui("threads_status", "Threads đang quét hoặc tự chạy; hãy đợi lượt hiện tại hoàn tất.")
                return False
            self.is_running = True

        self.last_stop_reason = ""
        set_setting(f"threads_auto_comment_enabled:{self.account_id}", "1")
        self.notify_ui("threads_auto_state_changed", True)

        def _loop():
            try:
                self.notify_ui("threads_status", "Bot Threads đang kiểm tra phiên đăng nhập...")
                self.engine = ThreadsEngine(headless=True, account_id=self.account_id)
                if not self.engine.check_is_logged_in():
                    self.last_stop_reason = "Phiên Threads không hợp lệ hoặc cần xác minh thủ công."
                    set_checkpoint_hold(self.account_key, self.last_stop_reason)
                    self.notify_ui("threads_status", self.last_stop_reason)
                    self.is_running = False
                    return

                self.notify_ui("threads_status", "Tài khoản Threads đã sẵn sàng! Bắt đầu cào chủ đề phim...")
                session_start_time = time.time()
                consecutive_errors = 0
                empty_scan_streak = 0

                while self.is_running:
                    # 1. Hẹn giờ phiên chạy
                    duration_mins = int(get_setting("session_duration_minutes", "0"))
                    if duration_mins > 0:
                        elapsed_mins = (time.time() - session_start_time) / 60
                        if elapsed_mins >= duration_mins:
                            msg = f"Đã hết thời hạn phiên ({duration_mins} phút). Bot Threads tạm dừng an toàn!"
                            self.notify_ui("threads_status", msg)
                            break

                    # 2. Giới hạn bình luận trong ngày
                    daily_limit = int(get_setting("threads_daily_limit", "30"))
                    today_count = self.count_today_comments()
                    if today_count >= daily_limit:
                        msg = f"Đã đạt giới hạn {today_count}/{daily_limit} cmt Threads hôm nay. Tự ngắt an toàn!"
                        self.notify_ui("threads_status", msg)
                        if get_setting("telegram_alerts_enabled", "1") == "1" or get_setting("threads_telegram_alerts_enabled", "1") == "1":
                            TelegramNotifier.send_message(f"🧵 <b>[Threads Bot Cảnh Báo]</b> {msg}")
                        break

                    # 3. Khung giờ an toàn
                    if not self.check_active_time():
                        self.notify_ui("threads_status", "Ngoài khung giờ hoạt động. Tạm nghỉ bảo vệ tài khoản...")
                        for _ in range(300):
                            if not self.is_running:
                                break
                            time.sleep(1)
                        continue

                    # 4. Cào bài thảo luận phim ảnh
                    self.notify_ui("threads_status", "Đang cào các chủ đề thảo luận phim mới trên Threads...")
                    posts = self.engine.scan_movie_threads(max_posts=6)
                    commented_this_round = 0

                    for p in posts:
                        if not self.is_running:
                            break
                        if self.count_today_comments() >= daily_limit:
                            self.notify_ui("threads_status", "Đã đạt giới hạn bình luận trong ngày; dừng gửi.")
                            self.is_running = False
                            break
                        reason = post_quality_error(p, "threads", int(get_setting("max_post_age_hours", "24")))
                        if reason:
                            self.notify_ui("threads_status", f"Bỏ qua bài: {reason}")
                            log_skipped_post("threads_comment_logs", p.get("url", ""), p.get("content", "")[:100], "", reason, account_id=self.account_id)
                            continue

                        post_url = p["url"]
                        post_content = p["content"]

                        if is_threads_post_already_commented(post_url):
                            continue

                        is_general = p.get("is_general_post", False)
                        # Bài ngoài chủ đề chỉ được nhận khi trình quét đánh dấu fallback.
                        if not is_general and not is_movie_related(post_content):
                            continue

                        # Sinh bình luận thông minh bằng Gemini (nhắc tự nhiên: ghé flexphim, trên flexphim...)
                        if is_general:
                            self.notify_ui("threads_status", f"AI đang tạo bình luận cho bài Threads thường: {post_url[:35]}...")
                        else:
                            self.notify_ui("threads_status", f"AI đang phân tích bài phim Threads: {post_url[:35]}...")

                        comment_text = AIEngine.generate_comment(
                            post_content, 
                            fanpage_name="Flexphim",
                            platform="Threads",
                            is_general_post=is_general,
                            require_ai=True
                        )
                        reason = comment_quality_error(comment_text, recent_sent_comments("threads_comment_logs", account_id=self.account_id))
                        if reason:
                            self.notify_ui("threads_status", f"Bỏ qua bình luận: {reason}")
                            log_skipped_post("threads_comment_logs", post_url, post_content[:100], comment_text, reason, account_id=self.account_id)
                            continue

                        if self.review_required():
                            try:
                                queued = queue_comment("threads", post_url, post_content[:400], comment_text,
                                                       selected_comment_image(), account_id=self.account_id)
                            except (ValueError, OSError) as exc:
                                self.notify_ui("threads_status", f"Không thể đưa vào hàng chờ: {exc}")
                                continue
                            self.notify_ui("threads_status", "Đã đưa bình luận vào hàng chờ duyệt." if queued
                                           else "Bài đã có trong hàng chờ hoặc hàng chờ đã đầy.")
                            continue

                        # Thực hiện bình luận trên Threads
                        self.notify_ui("threads_status", f"Đang gửi bình luận vào Threads: {post_url[:35]}...")
                        try:
                            image_path = selected_comment_image()
                        except ValueError as exc:
                            self.notify_ui("threads_status", str(exc))
                            log_skipped_post("threads_comment_logs", post_url, post_content[:100], comment_text, str(exc), account_id=self.account_id)
                            continue
                        if not claim_threads_send(post_url, self.account_id):
                            self.notify_ui("threads_status", "Bài đã được tài khoản Threads khác giữ để gửi; bỏ qua.")
                            continue
                        success, msg = self.engine.comment_on_thread(post_url, comment_text, image_path=image_path)
                        if is_checkpoint_message(msg):
                            log_threads_comment(post_url, post_content, comment_text, status="Checkpoint", error=msg, account_id=self.account_id)
                            self.last_stop_reason = "Threads yêu cầu xác minh. Hãy xử lý thủ công trong trình duyệt."
                            set_checkpoint_hold(self.account_key, self.last_stop_reason)
                            self.notify_ui("threads_status", self.last_stop_reason)
                            self.is_running = False
                            break
                        if "chưa xác nhận" in msg.lower() or "không xác nhận" in msg.lower():
                            log_threads_comment(post_url, post_content, comment_text, status="Cần kiểm tra", error=msg, account_id=self.account_id)
                            self.last_stop_reason = "Chưa xác nhận được kết quả gửi. Kiểm tra bài viết thủ công trước khi chạy tiếp."
                            self.notify_ui("threads_status", self.last_stop_reason)
                            self.is_running = False
                            break

                        if success:
                            consecutive_errors = 0
                            commented_this_round += 1
                            log_threads_comment(post_url, post_content, comment_text, status="Đã gửi", account_id=self.account_id)
                            self.notify_ui("threads_status", f"Đã gửi cmt thành công lên bài Threads: {post_url[:35]}...")

                            # Bắn thông báo Telegram
                            if get_setting("telegram_alerts_enabled", "1") == "1" or get_setting("threads_telegram_alerts_enabled", "1") == "1":
                                today_count = self.count_today_comments()
                                daily_limit = int(get_setting("threads_daily_limit", "30"))
                                TelegramNotifier.notify_threads_comment(
                                    post_url=post_url,
                                    post_content=post_content,
                                    comment_text=comment_text,
                                    author=p.get("author", ""),
                                    is_general=is_general,
                                    is_manual=False,
                                    today_count=today_count,
                                    daily_limit=daily_limit
                                )

                            # Giãn cách an toàn (~2 phút / bài)
                            min_delay = int(get_setting("threads_min_delay", "110"))
                            max_delay = int(get_setting("threads_max_delay", "130"))
                            chosen_delay = random.randint(min_delay, max_delay)

                            for remaining in range(chosen_delay, 0, -1):
                                if not self.is_running:
                                    break
                                mins = remaining // 60
                                secs = remaining % 60
                                self.notify_ui("threads_countdown", f"chờ bài Threads tiếp theo: {mins}:{secs:02d}")
                                time.sleep(1)
                            self.notify_ui("threads_countdown", "")

                        else:
                            consecutive_errors += 1
                            log_threads_comment(post_url, post_content, comment_text, status="Lỗi", error=msg, account_id=self.account_id)
                            self.notify_ui("threads_status", f"Lỗi cmt Threads: {msg}")

                            if consecutive_errors >= 4:
                                self.notify_ui("threads_status", "Phát hiện 4 lỗi liên tiếp. Dừng bot Threads để bảo vệ tài khoản.")
                                if get_setting("telegram_alerts_enabled", "1") == "1" or get_setting("threads_telegram_alerts_enabled", "1") == "1":
                                    TelegramNotifier.send_message(f"⚠️ <b>[Threads Bot Cảnh Báo]</b> 4 lỗi liên tiếp ({msg}). Đã tự dừng!")
                                self.stop()
                                return

                            time.sleep(15)

                    if self.is_running:
                        scan_interval = conservative_scan_minutes(get_setting("threads_scan_interval", "10"))
                        empty_scan_streak = min(3, empty_scan_streak + 1) if commented_this_round == 0 else 0
                        wait_seconds = scan_interval * 60 * (2 ** max(0, empty_scan_streak - 1))
                        self.notify_ui("threads_status", f"Lượt quét đã xong. Nghỉ {wait_seconds // 60} phút trước lượt tiếp theo.")
                        for remaining in range(wait_seconds, 0, -1):
                            if not self.is_running:
                                break
                            mins = remaining // 60
                            secs = remaining % 60
                            self.notify_ui("threads_countdown", f"cào đợt tiếp: {mins}:{secs:02d}")
                            time.sleep(1)
                        self.notify_ui("threads_countdown", "")

            except Exception as e:
                err_text = str(e)
                print("Lỗi tiến trình Threads Worker:", err_text)
                self.last_stop_reason = ("Threads yêu cầu xác minh. Hãy xử lý thủ công trong trình duyệt."
                                         if is_checkpoint_message(err_text) else f"Lỗi Threads: {err_text}")
                if is_checkpoint_message(err_text):
                    set_checkpoint_hold(self.account_key, self.last_stop_reason)
                self.notify_ui("threads_status", self.last_stop_reason)
            finally:
                if self.engine:
                    try:
                        self.engine.close()
                    except Exception:
                        pass
                    self.engine = None
                self.is_running = False
                set_setting(f"threads_auto_comment_enabled:{self.account_id}", "0")
                self.notify_ui("threads_auto_state_changed", False)
                self.notify_ui("threads_countdown", "")
                self.notify_ui("threads_status", self.last_stop_reason or "Hệ thống Threads Auto Bot đã dừng.")

        self.worker_thread = threading.Thread(target=_loop, daemon=True)
        self.worker_thread.start()
        return True

    def stop(self):
        """Dừng tiến trình Threads"""
        self.is_running = False
        self.notify_ui("threads_auto_state_changed", False)
        self.notify_ui("threads_countdown", "")
        self.notify_ui("threads_status", "Đang dừng Threads Auto Bot...")
        # The worker closes its own Playwright instance in its finally block.
