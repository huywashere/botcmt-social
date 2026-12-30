import time
import random
import threading
from datetime import datetime, timedelta
from core.db import (
    get_setting, set_setting, log_comment, 
    is_post_already_commented, get_recent_logs,
    get_pending_target_urls, mark_post_status,
    get_selected_fanpage, get_fanpages, count_sent_comments, recent_sent_comments, log_skipped_post,
    get_checkpoint_hold, set_checkpoint_hold, claim_scan_slot
)
from core.guardrails import post_quality_error, comment_quality_error, is_checkpoint_message, conservative_scan_minutes
from core.comment_image import selected_comment_image
from core.approval_queue import queue_comment
from core.ai_engine import AIEngine, is_movie_related
from core.browser_engine import BrowserEngine
from core.hot_film_publisher import valid_facebook_page_url
from core.telegram_notifier import TelegramNotifier

class BotWorker:
    def __init__(self, ui_callback=None):
        self.is_running = False
        self.worker_thread = None
        self.ui_callback = ui_callback
        self.browser = None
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
                print("Lỗi callback UI:", str(e))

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

    def scan_only(self):
        """Chức năng 'Quét thử - chưa gửi' để xem trước danh sách bài và cmt dự kiến"""
        if get_checkpoint_hold("facebook"):
            self.notify_ui("status", "Facebook đang tạm dừng để xác minh. Đăng nhập rồi bấm Kiểm tra đăng nhập.")
            return False
        with self._scan_lock:
            if self.is_running or self.scan_running:
                self.notify_ui("status", "Facebook đang quét hoặc tự chạy; hãy đợi lượt hiện tại hoàn tất.")
                return False
            self.scan_running = True
        def _job():
            self.notify_ui("status", "Đang quét bài viết ngầm...")
            browser = None
            try:
                browser = BrowserEngine(headless=True)
                posts = browser.scan_newsfeed_posts(max_posts=5)
                self.last_scanned_posts = []
                for p in posts:
                    if post_quality_error(p, "facebook"):
                        continue
                    # Tạo bình luận mẫu bằng AI
                    predicted_comment = AIEngine.generate_comment(p["content"], require_ai=True)
                    item = {
                        "post_url": p["url"],
                        "post_snippet": p["content"],
                        "author": p.get("author", ""),
                        "posted_at": p.get("posted_at", ""),
                        "comment_content": predicted_comment,
                        "status": "Chưa gửi (Quét thử)"
                    }
                    self.last_scanned_posts.append(item)
                    self.notify_ui("new_post_scanned", item)
                self.notify_ui("status", f"Quét thử hoàn tất. Tìm thấy {len(self.last_scanned_posts)} bài viết.")
            except Exception as e:
                if is_checkpoint_message(str(e)):
                    set_checkpoint_hold("facebook", str(e))
                self.notify_ui("status", f"Lỗi quét thử: {str(e)}")
            finally:
                try:
                    if browser:
                        browser.close()
                finally:
                    with self._scan_lock:
                        self.scan_running = False

        threading.Thread(target=_job, daemon=True).start()
        return True

    def count_today_comments(self):
        """Đếm số bình luận đã gửi thành công trong ngày hôm nay"""
        today = datetime.now().date()
        return count_sent_comments("comment_logs", str(today), str(today + timedelta(days=1)))

    @staticmethod
    def review_required():
        return get_setting("facebook_review_required", get_setting("review_required", "1")) != "0"

    def start_auto(self):
        """Bắt đầu chu trình tự động bình luận theo lịch"""
        if get_checkpoint_hold("facebook"):
            self.notify_ui("status", "Facebook đang tạm dừng để xác minh. Đăng nhập rồi bấm Kiểm tra đăng nhập.")
            return False
        if not get_setting("gemini_api_key", "").strip():
            self.notify_ui("status", "Cần cấu hình Gemini API key để tạo bình luận theo ngữ cảnh trước khi bật tự động.")
            return False
        selected_page = get_selected_fanpage()
        page = next((item for item in get_fanpages() if item["page_name"] == selected_page), None)
        if not page or not valid_facebook_page_url(page.get("page_url")):
            self.notify_ui("status", "Fanpage Facebook đang chọn thiếu URL hợp lệ; hãy chọn hoặc thêm lại Page trong Tài khoản & Page.")
            return False
        with self._scan_lock:
            if self.is_running or self.scan_running:
                self.notify_ui("status", "Facebook đang quét hoặc tự chạy; hãy đợi lượt hiện tại hoàn tất.")
                return False
            self.is_running = True

        self.last_stop_reason = ""
        set_setting("auto_comment_enabled", "1")
        self.notify_ui("auto_state_changed", True)

        def _loop():
            self.browser = BrowserEngine(headless=True)
            self.notify_ui("status", "Hệ thống tự động bình luận đã khởi động ngầm...")
            if not self.browser.check_is_logged_in():
                self.last_stop_reason = "Phiên Facebook không hợp lệ hoặc cần xác minh thủ công."
                set_checkpoint_hold("facebook", self.last_stop_reason)
                self.notify_ui("status", self.last_stop_reason)
                return
            
            session_start_time = time.time()
            consecutive_errors = 0
            empty_scan_streak = 0

            # Cấu hình danh sách Fanpage xoay vòng
            fanpages_raw = get_setting("fanpage_rotation_list", "Flexphim").strip()
            fanpages = [fp.strip() for fp in fanpages_raw.split(",") if fp.strip()]
            current_page_idx = 0
            current_page_comments_count = 0
            rotate_threshold = int(get_setting("rotate_every_n_comments", "5"))

            # 1. TỰ ĐỘNG CHUYỂN ĐỔI SANG FANPAGE ĐẠI DIỆN TRƯỚC TIÊN (NGAY KHI MỞ)
            active_page = get_selected_fanpage() or (fanpages[0] if fanpages else "Flexphim")
            if active_page in fanpages:
                current_page_idx = fanpages.index(active_page)
            if active_page:
                self.notify_ui("status", f"Đang tự động chuyển đổi danh tính sang Fanpage '{active_page}'...")
                switched, message = self.browser.switch_to_fanpage(active_page)
                if not switched:
                    self.last_stop_reason = f"Dừng trước khi gửi: {message}"
                    self.notify_ui("status", self.last_stop_reason)
                    return

            # 2. Chế độ làm ấm session trên chính Fanpage (Warm-Up nhẹ 10s)
            if get_setting("warmup_enabled", "0") == "1":
                self.notify_ui("status", "Đang lướt nhẹ làm ấm session...")
                self.browser.run_warmup(duration_sec=10)

            while self.is_running:
                # 1. Kiểm tra hẹn giờ phiên chạy (Session Duration)
                duration_mins = int(get_setting("session_duration_minutes", "0"))
                if duration_mins > 0:
                    elapsed_mins = (time.time() - session_start_time) / 60
                    if elapsed_mins >= duration_mins:
                        msg = f"Đã hết thời hạn phiên chạy ({duration_mins} phút). Đã tự dừng an toàn!"
                        self.notify_ui("status", msg)
                        if get_setting("telegram_alerts_enabled", "0") == "1":
                            TelegramNotifier.send_message(f"⏹️ <b>[FB Bot]</b> {msg}")
                        break

                # 2. Kiểm tra giới hạn bình luận tối đa trong ngày (Daily Quota Protection)
                daily_limit = int(get_setting("daily_limit", "25"))
                today_count = self.count_today_comments()
                if today_count >= daily_limit:
                    msg = f"Đã đạt giới hạn {today_count}/{daily_limit} bình luận hôm nay. Bot đã dừng."
                    self.notify_ui("status", msg)
                    if get_setting("telegram_alerts_enabled", "0") == "1":
                        TelegramNotifier.send_message(f"🏆 <b>[FB Bot Hoàn Thành]</b> {msg}")
                    break

                # 3. Kiểm tra khung giờ cho phép (Active Hours)
                if not self.check_active_time():
                    self.notify_ui("status", "Đang ngoài khung giờ hoạt động (sau 23h hoặc trước 8h). Tạm nghỉ bảo vệ nick...")
                    for _ in range(600):
                        if not self.is_running:
                            break
                        time.sleep(1)
                    continue

                source_type = get_setting("feed_source", "for_you")
                posts = []

                if source_type == "custom_urls":
                    self.notify_ui("status", "Đang lấy danh sách bài viết từ URL chỉ định...")
                    pending_targets = get_pending_target_urls(limit=2)
                    if pending_targets:
                        remaining = claim_scan_slot("facebook")
                        if remaining:
                            raise RuntimeError(f"Hãy đợi {remaining // 60 + 1} phút trước lượt quét Facebook tiếp theo")
                    for item in pending_targets:
                        target_url = item["post_url"]
                        self.notify_ui("status", f"Đang trích xuất nội dung bài: {target_url[:35]}...")
                        data = self.browser.extract_single_post_content(target_url)
                        posts.append({
                            "url": target_url,
                            "content": data.get("content", ""),
                            "image_url": data.get("image_url", ""),
                            "source": "Custom URL"
                        })
                elif source_type == "groups":
                    group_url = get_setting("target_group_url", "").strip()
                    if group_url:
                        self.notify_ui("status", f"Đang quét bài viết mới trong Nhóm: {group_url[:35]}...")
                        posts = self.browser.scan_group_posts(group_url, max_posts=6)
                    else:
                        self.notify_ui("status", "Chưa nhập link Group Facebook mục tiêu. Tự động chuyển quét Newsfeed...")
                        posts = self.browser.scan_newsfeed_posts(max_posts=6)
                else:
                    self.notify_ui("status", "Đang quét bài viết mới trên Facebook...")
                    posts = self.browser.scan_newsfeed_posts(max_posts=6)

                # Lọc bài theo từ khóa nếu có cấu hình
                keywords_raw = get_setting("keywords", "").strip()
                keywords = [k.strip().lower() for k in keywords_raw.split(",") if k.strip()]

                # Danh sách đen từ khóa loại trừ
                blacklist_raw = get_setting("blacklist_keywords", "").strip()
                blacklist = [b.strip().lower() for b in blacklist_raw.split(",") if b.strip()]

                max_age_hours = int(get_setting("max_post_age_hours", "24"))
                commented_this_round = 0

                # Lọc danh sách bài hợp lệ (chưa cmt, không dính blacklist, không quá cũ)
                valid_posts = []
                for p in posts:
                    post_content = p.get("content", "")
                    post_url = p.get("url", "")
                    if not post_url or is_post_already_commented(post_url):
                        continue
                    if blacklist and any(bad in post_content.lower() for bad in blacklist):
                        continue
                    valid_posts.append(p)

                # 1. BẮT BUỘC bài viết phải chung chủ đề hoặc liên quan tới phim ảnh (dù liên quan nhẹ)
                movie_posts = []
                for p in valid_posts:
                    if is_movie_related(p.get("content", ""), keywords):
                        movie_posts.append(p)

                posts_to_process = movie_posts
                if movie_posts:
                    self.notify_ui("status", f"Tìm thấy {len(movie_posts)} bài viết liên quan phim ảnh. Đang tiến hành bình luận...")
                else:
                    self.notify_ui("status", "Lượt quét vừa rồi không có bài nào liên quan phim ảnh. Lần quét tiếp sau ít phút...")
                    posts_to_process = []

                for p in posts_to_process:
                    if not self.is_running:
                        break

                    if self.count_today_comments() >= daily_limit:
                        self.notify_ui("status", "Đã đạt giới hạn bình luận trong ngày; dừng gửi.")
                        self.is_running = False
                        break

                    reason = post_quality_error(p, "facebook", max_age_hours)
                    if reason:
                        self.notify_ui("status", f"Bỏ qua bài: {reason}")
                        log_skipped_post("comment_logs", p.get("url", ""), p.get("content", "")[:100], "", reason, active_page)
                        continue

                    post_content = p["content"]
                    post_url = p["url"]
                    is_general = p not in movie_posts

                    # Xác định Fanpage đại diện đang active
                    current_fanpage_name = active_page or (fanpages[current_page_idx] if fanpages else "Flexphim")

                    # Sinh bình luận thông minh bằng Gemini
                    if is_general:
                        self.notify_ui("status", f"AI đang tạo bình luận tự nhiên cho bài viết thường: '{post_content[:35]}...'")
                    else:
                        self.notify_ui("status", f"AI đang phân tích ngữ cảnh phim & hình ảnh cho '{current_fanpage_name}'...")

                    comment_text = AIEngine.generate_comment(
                        post_content, 
                        current_fanpage_name, 
                        image_url=p.get("image_url", ""),
                        platform="Facebook",
                        is_general_post=is_general,
                        require_ai=True
                    )
                    reason = comment_quality_error(comment_text, recent_sent_comments("comment_logs"))
                    if reason:
                        self.notify_ui("status", f"Bỏ qua bình luận: {reason}")
                        log_skipped_post("comment_logs", post_url, post_content[:100], comment_text, reason, current_fanpage_name)
                        continue

                    if self.review_required():
                        try:
                            queued = queue_comment("facebook", post_url, post_content[:400], comment_text,
                                                   selected_comment_image(), current_fanpage_name)
                        except (ValueError, OSError) as exc:
                            self.notify_ui("status", f"Không thể đưa vào hàng chờ: {exc}")
                            continue
                        self.notify_ui("status", "Đã đưa bình luận vào hàng chờ duyệt." if queued
                                       else "Bài đã có trong hàng chờ hoặc hàng chờ đã đầy.")
                        continue

                    # Gửi thông tin về UI
                    self.notify_ui("current_processing", {
                        "url": post_url,
                        "snippet": post_content,
                        "comment": comment_text,
                        "page": current_fanpage_name
                    })

                    self.notify_ui("status", f"Đang gửi bình luận vào bài: {post_url[:35]}...")
                    try:
                        image_path = selected_comment_image()
                    except ValueError as exc:
                        self.notify_ui("status", str(exc))
                        log_skipped_post("comment_logs", post_url, post_content[:100], comment_text, str(exc), current_fanpage_name)
                        continue
                    success, msg = self.browser.comment_on_post(post_url, comment_text, image_path=image_path)

                    if is_checkpoint_message(msg):
                        self.last_stop_reason = "Facebook yêu cầu xác minh. Hãy xử lý thủ công trong trình duyệt."
                        set_checkpoint_hold("facebook", self.last_stop_reason)
                        self.notify_ui("status", self.last_stop_reason)
                        self.is_running = False
                    uncertain = "chưa xác nhận" in msg.lower() or "không xác nhận" in msg.lower()
                    status_str = "Đã gửi" if success else ("Cần kiểm tra" if uncertain else "Lỗi")
                    if success:
                        commented_this_round += 1
                    log_comment(post_url, post_content[:100], comment_text, current_fanpage_name, status_str, msg)
                    mark_post_status(post_url, "sent" if success else "failed")
                    if uncertain:
                        self.last_stop_reason = "Chưa xác nhận được kết quả gửi. Hãy kiểm tra bài viết thủ công trước khi chạy tiếp."
                        self.notify_ui("status", self.last_stop_reason)
                        self.is_running = False

                    # Gửi thông báo Telegram nếu được bật
                    if success and get_setting("telegram_alerts_enabled", "0") == "1":
                        TelegramNotifier.send_message(
                            f"🔔 <b>[FB Auto Comment]</b>\n"
                            f"🏷️ <b>Page</b>: {current_fanpage_name}\n"
                            f"🎬 <b>Bài viết</b>: {post_content[:65]}...\n"
                            f"💬 <b>Bình luận</b>: {comment_text}\n"
                            f"📊 <b>Tiến độ hôm nay</b>: {self.count_today_comments()}/{daily_limit}"
                        )

                    # Cơ chế ngắt khẩn cấp (Emergency Circuit Breaker)
                    if not success:
                        consecutive_errors += 1
                        if consecutive_errors >= 2:
                            warn_msg = "Facebook báo lỗi 2 lần liên tiếp. Bot đã dừng để kiểm tra tài khoản."
                            self.notify_ui("status", warn_msg)
                            if get_setting("telegram_alerts_enabled", "0") == "1":
                                TelegramNotifier.send_message(f"🚨 <b>[CẢNH BÁO DỪNG BOT]</b>\n{warn_msg}")
                            self.stop()
                            break
                    else:
                        consecutive_errors = 0

                    self.notify_ui("comment_completed", {
                        "post_snippet": post_content[:80],
                        "comment_content": comment_text,
                        "status": status_str,
                        "time": datetime.now().strftime("%H:%M:%S")
                    })

                    # Kiểm tra xoay vòng Fanpage
                    if rotate_threshold > 0 and fanpages and len(fanpages) > 1 and success:
                        current_page_comments_count += 1
                        if current_page_comments_count >= rotate_threshold:
                            current_page_idx = (current_page_idx + 1) % len(fanpages)
                            next_page = fanpages[current_page_idx]
                            self.notify_ui("status", f"Đạt ngưỡng {rotate_threshold} cmt. Đang tự động đổi danh tính sang Fanpage: '{next_page}'...")
                            switched, message = self.browser.switch_to_fanpage(next_page)
                            if not switched:
                                self.last_stop_reason = f"Dừng trước khi gửi bài tiếp: {message}"
                                self.notify_ui("status", self.last_stop_reason)
                                self.is_running = False
                                break
                            active_page = next_page
                            current_page_comments_count = 0

                    # Nghỉ ngẫu nhiên giữa 2 lần bình luận (~2 phút theo cấu hình)
                    min_d = int(get_setting("min_delay", "110"))
                    max_d = int(get_setting("max_delay", "130"))
                    delay_time = random.randint(min_d, max_d)

                    for sec in range(delay_time, 0, -1):
                        if not self.is_running:
                            break
                        mins = sec // 60
                        s = sec % 60
                        self.notify_ui("countdown", f"Chờ bài tiếp theo: {mins}p {s:02d}s")
                        time.sleep(1)

                # Nghỉ tối thiểu theo scan_interval; tăng thời gian nghỉ khi liên tiếp không có bình luận.
                scan_minutes = conservative_scan_minutes(get_setting("scan_interval", "10"))
                empty_scan_streak = min(3, empty_scan_streak + 1) if commented_this_round == 0 else 0
                wait_seconds = scan_minutes * 60 * (2 ** max(0, empty_scan_streak - 1))
                if commented_this_round == 0:
                    self.notify_ui("status", f"Chưa có bình luận phù hợp. Nghỉ {wait_seconds // 60} phút trước lượt quét tiếp.")
                else:
                    self.notify_ui("status", f"Đã bình luận xong lượt này ({commented_this_round} bài). Lần quét tiếp sau {wait_seconds // 60} phút...")

                for sec in range(wait_seconds, 0, -1):
                    if not self.is_running:
                        break
                    mins = sec // 60
                    s = sec % 60
                    if mins > 0:
                        self.notify_ui("countdown", f"Lượt quét tiếp: {mins}p {s:02d}s")
                    else:
                        self.notify_ui("countdown", f"Lượt quét tiếp: {sec}s")
                    time.sleep(1)

            if self.browser:
                self.browser.close()
            self.notify_ui("status", self.last_stop_reason or "Đã dừng tự động bình luận.")

        def _safe_loop():
            try:
                _loop()
            except Exception as exc:
                if is_checkpoint_message(str(exc)):
                    self.last_stop_reason = "Facebook yêu cầu đăng nhập hoặc xác minh. Bot đã dừng để xử lý thủ công."
                    set_checkpoint_hold("facebook", self.last_stop_reason)
                else:
                    self.last_stop_reason = f"Bot Facebook dừng do lỗi: {exc}"
                self.notify_ui("status", self.last_stop_reason)
            finally:
                self.is_running = False
                set_setting("auto_comment_enabled", "0")
                self.notify_ui("auto_state_changed", False)
                if self.browser:
                    try:
                        self.browser.close()
                    except Exception:
                        pass
                    self.browser = None

        self.worker_thread = threading.Thread(target=_safe_loop, daemon=True)
        self.worker_thread.start()
        return True

    def stop(self):
        """Dừng tác vụ tự động"""
        self.is_running = False
        set_setting("auto_comment_enabled", "0")
        self.notify_ui("auto_state_changed", False)
        self.notify_ui("status", "Đang gửi lệnh dừng...")
        # Playwright sync API must be closed by the worker thread that created it.

