import time
import random
import threading
from datetime import datetime, timedelta
from core.db import (
    get_setting, set_setting, log_x_comment,
    is_x_post_already_commented, get_recent_x_logs,
    count_sent_comments, recent_sent_comments, log_skipped_post,
    get_checkpoint_hold, set_checkpoint_hold
)
from core.guardrails import post_quality_error, comment_quality_error, is_checkpoint_message
from core.comment_image import selected_comment_image
from core.approval_queue import queue_comment
from core.ai_engine import AIEngine, is_movie_related
from core.x_engine import XEngine
from core.telegram_notifier import TelegramNotifier

class XWorker:
    def __init__(self, ui_callback=None):
        self.is_running = False
        self.worker_thread = None
        self.ui_callback = ui_callback
        self.engine = None
        self.last_scanned_posts = []
        self.last_stop_reason = ""
        self.scan_running = False
        self._scan_lock = threading.Lock()

    def notify_ui(self, event_type, data):
        """Gửi thông báo cập nhật về giao diện"""
        if self.ui_callback:
            try:
                self.ui_callback(event_type, data)
            except Exception as e:
                print("Lỗi callback UI X (Twitter):", str(e))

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
        """Đếm số bình luận X đã gửi thành công trong ngày hôm nay"""
        today = datetime.now().date()
        return count_sent_comments("x_comment_logs", str(today), str(today + timedelta(days=1)))

    def count_past_hour_comments(self):
        """Đếm số bình luận X đã gửi thành công trong 60 phút gần nhất (Chống spam theo giờ)"""
        now = datetime.now()
        return count_sent_comments("x_comment_logs", str(now - timedelta(hours=1)), str(now))

    def scan_only(self):
        """Chức năng 'Quét thử 𝕏 - chưa gửi' để xem trước danh sách tweet cào được và cmt dự kiến"""
        if get_checkpoint_hold("x"):
            self.notify_ui("x_status", "𝕏 đang tạm dừng để xác minh. Đăng nhập rồi bấm Kiểm tra đăng nhập.")
            return False
        with self._scan_lock:
            if self.is_running or self.scan_running:
                self.notify_ui("x_status", "𝕏 đang quét hoặc tự chạy; hãy đợi lượt hiện tại hoàn tất.")
                return False
            self.scan_running = True
        def _job():
            self.notify_ui("x_status", "Đang quét thảo luận phim trên 𝕏 (Twitter)...")
            engine = None
            try:
                engine = XEngine(headless=True)
                posts = engine.scan_movie_tweets(max_posts=5)
                self.last_scanned_posts = []
                for p in posts:
                    if post_quality_error(p, "x"):
                        continue
                    predicted_comment = AIEngine.generate_comment(
                        p["content"],
                        fanpage_name="Flex Phim",
                        platform="𝕏 (Twitter)",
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
                    self.notify_ui("x_new_post_scanned", item)
                self.notify_ui("x_status", f"Quét 𝕏 hoàn tất. Tìm thấy {len(self.last_scanned_posts)} tweet thảo luận phim.")
            except Exception as e:
                if is_checkpoint_message(str(e)):
                    set_checkpoint_hold("x", str(e))
                self.notify_ui("x_status", f"Lỗi quét 𝕏: {str(e)}")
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
        """Bắt đầu chu trình tự động cào tweet và bình luận thông minh trên 𝕏 (Twitter)"""
        if get_checkpoint_hold("x"):
            self.notify_ui("x_status", "𝕏 đang tạm dừng để xác minh. Đăng nhập rồi bấm Kiểm tra đăng nhập.")
            return False
        if not get_setting("gemini_api_key", "").strip():
            self.notify_ui("x_status", "Cần cấu hình Gemini API key trước khi bật tự động.")
            return False

        with self._scan_lock:
            if self.is_running or self.scan_running:
                return False
            self.is_running = True
        self.last_stop_reason = ""
        set_setting("x_auto_comment_enabled", "1")
        self.notify_ui("x_auto_state_changed", True)

        def _loop():
            try:
                self.notify_ui("x_status", "Bot 𝕏 đang kiểm tra phiên đăng nhập...")
                self.engine = XEngine(headless=True)
                if not self.engine.check_is_logged_in():
                    self.last_stop_reason = "Phiên 𝕏 không hợp lệ hoặc cần xác minh thủ công."
                    set_checkpoint_hold("x", self.last_stop_reason)
                    self.notify_ui("x_status", self.last_stop_reason)
                    self.is_running = False
                    return

                # Tùy chọn xem bảng tin trước khi quét.
                if get_setting("x_warmup_enabled", "1") == "1":
                    self.notify_ui("x_status", "Đang mở bảng tin 𝕏 trước khi quét...")
                    try:
                        self.engine.run_warmup(duration_sec=30)
                    except Exception as e:
                        if is_checkpoint_message(str(e)):
                            self.last_stop_reason = "𝕏 yêu cầu xác minh khi mở bảng tin. Hãy xử lý thủ công."
                            set_checkpoint_hold("x", self.last_stop_reason)
                            self.notify_ui("x_status", self.last_stop_reason)
                            return
                        print("Lỗi làm ấm X:", str(e))

                self.notify_ui("x_status", "Tài khoản 𝕏 đã sẵn sàng! Bắt đầu cào chủ đề phim...")
                session_start_time = time.time()
                consecutive_errors = 0

                while self.is_running:
                    # 1. Hẹn giờ phiên chạy
                    duration_mins = int(get_setting("session_duration_minutes", "0"))
                    if duration_mins > 0:
                        elapsed_mins = (time.time() - session_start_time) / 60
                        if elapsed_mins >= duration_mins:
                            msg = f"Đã hết thời hạn phiên ({duration_mins} phút). Bot 𝕏 tạm dừng an toàn!"
                            self.notify_ui("x_status", msg)
                            break

                    # 2. Giới hạn bình luận trong ngày
                    daily_limit = int(get_setting("x_daily_limit", "100"))
                    today_count = self.count_today_comments()
                    if today_count >= daily_limit:
                        msg = f"Đã đạt giới hạn {today_count}/{daily_limit} cmt 𝕏 hôm nay. Tự ngắt an toàn!"
                        self.notify_ui("x_status", msg)
                        if get_setting("telegram_alerts_enabled", "1") == "1" or get_setting("x_telegram_alerts_enabled", "1") == "1":
                            TelegramNotifier.send_message(f"𝕏 <b>[𝕏 Bot Cảnh Báo]</b> {msg}")
                        break

                    # 2b. Giới hạn bình luận theo giờ (Anti-Ban X Rate Limiter)
                    hourly_limit = int(get_setting("x_hourly_limit", "15"))
                    if hourly_limit > 0:
                        past_hour = self.count_past_hour_comments()
                        if past_hour >= hourly_limit:
                            msg = f"Đã gửi {past_hour}/{hourly_limit} bình luận X trong 60 phút. Tạm nghỉ 10 phút."
                            self.notify_ui("x_status", msg)
                            for remaining in range(600, 0, -1):
                                if not self.is_running:
                                    break
                                mins = remaining // 60
                                secs = remaining % 60
                                self.notify_ui("x_countdown", f"🛡️ Giãn cách giờ an toàn: {mins}:{secs:02d}")
                                time.sleep(1)
                            self.notify_ui("x_countdown", "")
                            continue

                    # 3. Khung giờ an toàn
                    if not self.check_active_time():
                        self.notify_ui("x_status", "Ngoài khung giờ hoạt động. Tạm nghỉ bảo vệ tài khoản...")
                        for _ in range(300):
                            if not self.is_running:
                                break
                            time.sleep(1)
                        continue

                    # 4. Cào bài thảo luận trên X
                    self.notify_ui("x_status", "Đang cào các chủ đề thảo luận hot trên 𝕏...")
                    try:
                        posts = self.engine.scan_movie_tweets(max_posts=6)
                    except Exception as e:
                        err_scan = str(e)
                        if is_checkpoint_message(err_scan):
                            emergency_msg = "🚨 [CẢNH BÁO 𝕏] Twitter đang yêu cầu xác minh bảo mật (Cloudflare / Checkpoint)! Bot đã TỰ ĐỘNG DỪNG an toàn. Vui lòng bấm nút 'Đăng nhập 𝕏' trên giao diện để mở trình duyệt tích xác minh 1 lần."
                            self.last_stop_reason = emergency_msg
                            set_checkpoint_hold("x", emergency_msg)
                            self.notify_ui("x_status", emergency_msg)
                            if get_setting("telegram_alerts_enabled", "1") == "1" or get_setting("x_telegram_alerts_enabled", "1") == "1":
                                TelegramNotifier.send_message(f"🛑 <b>[𝕏 XÁC MINH BẢO MẬT]</b>\n{emergency_msg}\n👉 Vui lòng mở app bấm nút <b>Đăng nhập 𝕏</b> để tích xác minh trong trình duyệt.")
                            self.stop()
                            return
                        else:
                            self.notify_ui("x_status", f"Lỗi cào 𝕏: {err_scan}")
                            posts = []
                    commented_this_round = 0

                    for p in posts:
                        if not self.is_running:
                            break
                        if self.count_today_comments() >= daily_limit:
                            self.notify_ui("x_status", "Đã đạt giới hạn bình luận trong ngày; dừng gửi.")
                            self.is_running = False
                            break
                        if hourly_limit > 0 and self.count_past_hour_comments() >= hourly_limit:
                            self.notify_ui("x_status", "Đã đạt giới hạn bình luận trong 60 phút; tạm dừng lượt gửi.")
                            break
                        reason = post_quality_error(p, "x", int(get_setting("max_post_age_hours", "24")))
                        if reason:
                            self.notify_ui("x_status", f"Bỏ qua bài: {reason}")
                            log_skipped_post("x_comment_logs", p.get("url", ""), p.get("content", "")[:100], "", reason)
                            continue

                        post_url = p["url"]
                        post_content = p["content"]

                        if is_x_post_already_commented(post_url):
                            continue

                        target_mode = get_setting("x_target_mode", "viral")
                        is_movie = is_movie_related(post_content)
                        if target_mode == "movie_only" and not is_movie:
                            continue

                        is_general = p.get("is_general_post", not is_movie)

                        # Sinh bình luận thông minh bằng Gemini (nhắc tự nhiên: ghé flexphim, trên flexphim...)
                        if is_general:
                            self.notify_ui("x_status", f"AI đang tạo cmt bắt trend cho Tweet viral: {post_url[:35]}...")
                        else:
                            self.notify_ui("x_status", f"AI đang phân tích Tweet phim: {post_url[:35]}...")

                        comment_text = AIEngine.generate_comment(
                            post_content, 
                            fanpage_name="Flexphim",
                            platform="𝕏 (Twitter)",
                            is_general_post=is_general,
                            require_ai=True
                        )
                        reason = comment_quality_error(comment_text, recent_sent_comments("x_comment_logs"))
                        if reason:
                            self.notify_ui("x_status", f"Bỏ qua bình luận: {reason}")
                            log_skipped_post("x_comment_logs", post_url, post_content[:100], comment_text, reason)
                            continue

                        if get_setting("review_required", "1") == "1":
                            try:
                                queued = queue_comment("x", post_url, post_content[:400], comment_text,
                                                       selected_comment_image())
                            except (ValueError, OSError) as exc:
                                self.notify_ui("x_status", f"Không thể đưa vào hàng chờ: {exc}")
                                continue
                            self.notify_ui("x_status", "Đã đưa bình luận vào hàng chờ duyệt." if queued
                                           else "Bài đã có trong hàng chờ hoặc hàng chờ đã đầy.")
                            continue

                        # Thực hiện bình luận trên X
                        self.notify_ui("x_status", f"Đang gửi bình luận '{comment_text[:28]}...' vào 𝕏: {post_url[:30]}...")
                        try:
                            image_path = selected_comment_image()
                        except ValueError as exc:
                            self.notify_ui("x_status", str(exc))
                            log_skipped_post("x_comment_logs", post_url, post_content[:100], comment_text, str(exc))
                            continue
                        success, msg = self.engine.comment_on_tweet(post_url, comment_text, image_path=image_path)
                        if "chưa xác nhận" in msg.lower() or "không xác nhận" in msg.lower():
                            log_x_comment(post_url, post_content, comment_text, status="Cần kiểm tra", error=msg)
                            self.last_stop_reason = "Chưa xác nhận được kết quả gửi. Kiểm tra bài viết thủ công trước khi chạy tiếp."
                            self.notify_ui("x_status", self.last_stop_reason)
                            self.is_running = False
                            break

                        if success:
                            consecutive_errors = 0
                            commented_this_round += 1
                            log_x_comment(post_url, post_content, comment_text, status="Đã gửi")
                            self.notify_ui("x_status", f"Đã gửi cmt thành công lên Tweet 𝕏: {post_url[:35]}! Đang chờ an toàn...")

                            # Bắn thông báo Telegram
                            if get_setting("telegram_alerts_enabled", "1") == "1" or get_setting("x_telegram_alerts_enabled", "1") == "1":
                                today_count = self.count_today_comments()
                                daily_limit = int(get_setting("x_daily_limit", "100"))
                                TelegramNotifier.notify_x_comment(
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
                            min_delay = int(get_setting("x_min_delay", "110"))
                            max_delay = int(get_setting("x_max_delay", "130"))
                            chosen_delay = random.randint(min_delay, max_delay)

                            for remaining in range(chosen_delay, 0, -1):
                                if not self.is_running:
                                    break
                                mins = remaining // 60
                                secs = remaining % 60
                                self.notify_ui("x_countdown", f"⏱️ Chờ an toàn bài tiếp: {mins}:{secs:02d}")
                                time.sleep(1)
                            self.notify_ui("x_countdown", "")
                            self.notify_ui("x_status", "Hết thời gian chờ an toàn. Đang quét tiếp...")

                        else:
                            # TỰ ĐỘNG DỪNG KHẨN CẤP NẾU PHÁT HIỆN CHECKPOINT / BỊ KHÓA
                            if is_checkpoint_message(msg):
                                emergency_msg = f"🚨 [ANTI-BAN X KHẨN CẤP] Phát hiện tài khoản X gặp Checkpoint / Xác minh danh tính! ({msg}). Bot đã TỰ ĐỘNG DỪNG ngay lập tức để bảo vệ tài khoản của bạn."
                                self.last_stop_reason = emergency_msg
                                set_checkpoint_hold("x", emergency_msg)
                                self.notify_ui("x_status", emergency_msg)
                                log_x_comment(post_url, post_content, comment_text, status="Checkpoint Khẩn Cấp", error=msg)
                                if get_setting("telegram_alerts_enabled", "1") == "1" or get_setting("x_telegram_alerts_enabled", "1") == "1":
                                    TelegramNotifier.send_message(f"🛑 <b>[𝕏 BẢO VỆ TÀI KHOẢN KHẨN CẤP]</b>\n{emergency_msg}\n👉 Hãy mở giao diện web và bấm <b>Đăng nhập 𝕏</b> để xác minh thủ công!")
                                self.stop()
                                return

                            consecutive_errors += 1
                            log_x_comment(post_url, post_content, comment_text, status="Lỗi", error=msg)
                            self.notify_ui("x_status", f"Lỗi cmt 𝕏: {msg}")

                            if consecutive_errors >= 4:
                                self.notify_ui("x_status", "Phát hiện 4 lỗi liên tiếp. Dừng bot 𝕏 để bảo vệ tài khoản.")
                                if get_setting("telegram_alerts_enabled", "1") == "1" or get_setting("x_telegram_alerts_enabled", "1") == "1":
                                    TelegramNotifier.send_message(f"⚠️ <b>[𝕏 Bot Cảnh Báo]</b> 4 lỗi liên tiếp ({msg}). Đã tự dừng!")
                                self.stop()
                                return

                            time.sleep(15)

                    if commented_this_round == 0 and self.is_running:
                        scan_interval = int(get_setting("x_scan_interval", "2"))
                        self.notify_ui("x_status", f"Lượt cào vừa rồi đã xong hoặc chưa có tweet mới. Lần cào tiếp sau {scan_interval} phút...")
                        wait_seconds = max(15, scan_interval * 60)
                        for remaining in range(wait_seconds, 0, -1):
                            if not self.is_running:
                                break
                            mins = remaining // 60
                            secs = remaining % 60
                            self.notify_ui("x_countdown", f"cào đợt tiếp: {mins}:{secs:02d}")
                            time.sleep(1)
                        self.notify_ui("x_countdown", "")

            except Exception as e:
                err_text = str(e)
                print("Lỗi tiến trình 𝕏 Worker:", err_text)
                self.last_stop_reason = ("𝕏 yêu cầu xác minh. Hãy xử lý thủ công trong trình duyệt."
                                         if is_checkpoint_message(err_text) else f"Lỗi 𝕏: {err_text}")
                if is_checkpoint_message(err_text):
                    set_checkpoint_hold("x", self.last_stop_reason)
                self.notify_ui("x_status", self.last_stop_reason)
            finally:
                if self.engine:
                    try:
                        self.engine.close()
                    except Exception:
                        pass
                    self.engine = None
                self.is_running = False
                set_setting("x_auto_comment_enabled", "0")
                self.notify_ui("x_auto_state_changed", False)
                self.notify_ui("x_countdown", "")
                self.notify_ui("x_status", self.last_stop_reason or "Hệ thống 𝕏 (Twitter) Auto Bot đã dừng.")

        self.worker_thread = threading.Thread(target=_loop, daemon=True)
        self.worker_thread.start()
        return True

    def stop(self):
        """Dừng tiến trình 𝕏"""
        self.is_running = False
        self.notify_ui("x_auto_state_changed", False)
        self.notify_ui("x_countdown", "")
        self.notify_ui("x_status", "Đang dừng 𝕏 (Twitter) Auto Bot...")
        # The worker closes its own Playwright instance in its finally block.

