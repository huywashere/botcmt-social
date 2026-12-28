import os
import sys
import time
import random
import urllib.parse
from playwright.sync_api import sync_playwright
from core.db import get_setting, log_x_comment, is_x_post_already_commented
from core.ai_engine import is_vietnamese_text, is_blocked_post, is_movie_related
from core.guardrails import valid_post_url, checkpoint_reason, confirm_comment_visible, normalize_image_paths
from core.comment_image import attach_comment_image

X_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "x_user_data")
os.makedirs(X_DATA_DIR, exist_ok=True)
BASE_URL = "https://x.com"

class XEngine:
    _active_instance = None

    def __init__(self, headless=True, proxy=None):
        self.headless = headless
        self.proxy = proxy or get_setting("proxy_string", "")
        self.playwright = None
        self.context = None
        self.page = None

    @staticmethod
    def get_system_chrome_path():
        candidates = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expanduser(r"~\AppData\Local\Google\Chrome\Application\chrome.exe")
        ]
        for p in candidates:
            if os.path.exists(p):
                return p
        return None

    @staticmethod
    def check_cookie_login():
        """Kiểm tra tức thì (5ms) cookie auth_token hoặc twid của X (Twitter) trong User Data"""
        candidates = [
            os.path.join(X_DATA_DIR, "Default", "Network", "Cookies"),
            os.path.join(X_DATA_DIR, "Default", "Cookies")
        ]
        for p in candidates:
            if os.path.exists(p):
                try:
                    import sqlite3
                    clean_path = p.replace('\\', '/')
                    conn = sqlite3.connect(f"file:{clean_path}?immutable=1", uri=True)
                    cur = conn.cursor()
                    cur.execute("""
                        SELECT count(*) FROM cookies 
                        WHERE (host_key LIKE '%x.com%' OR host_key LIKE '%twitter.com%') 
                        AND name IN ('auth_token', 'twid')
                    """)
                    cnt = cur.fetchone()[0]
                    conn.close()
                    if cnt > 0:
                        return True
                except Exception:
                    pass
        return False

    @staticmethod
    def close_conflicting_chrome():
        """Đóng các tiến trình Chrome thủ công đang dùng thư mục x_user_data để tránh xung đột SingletonLock"""
        try:
            import psutil
            for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
                try:
                    name = (proc.info.get('name') or '').lower()
                    cmdline = " ".join(proc.info.get('cmdline') or [])
                    if 'chrome' in name and 'x_user_data' in cmdline:
                        proc.terminate()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            time.sleep(1.5)
        except Exception:
            pass

    @staticmethod
    def parse_proxy(proxy_str):
        if not proxy_str or not proxy_str.strip():
            return None
        proxy_str = proxy_str.strip()
        parts = proxy_str.split(":")
        if len(parts) == 4:
            ip, port, user, pwd = parts
            return {
                "server": f"http://{ip}:{port}",
                "username": user,
                "password": pwd
            }
        if "@" in proxy_str:
            clean = proxy_str.replace("http://", "").replace("https://", "")
            auth, host = clean.split("@")
            user, pwd = auth.split(":")
            return {
                "server": f"http://{host}",
                "username": user,
                "password": pwd
            }
        if not proxy_str.startswith("http"):
            proxy_str = f"http://{proxy_str}"
        return {"server": proxy_str}

    def start(self):
        """Khởi động trình duyệt Playwright với User Data riêng biệt cho X (Twitter)"""
        if self.page:
            return self.page

        if XEngine._active_instance and XEngine._active_instance != self:
            raise RuntimeError("Phiên 𝕏 đang được tác vụ khác sử dụng; hãy đóng phiên đó rồi thử lại")

        self.playwright = sync_playwright().start()

        args = [
            "--disable-blink-features=AutomationControlled",
            "--disable-infobars",
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-dev-shm-usage",
            "--lang=vi-VN,vi,en-US,en"
        ]

        proxy_config = XEngine.parse_proxy(self.proxy)
        chrome_path = XEngine.get_system_chrome_path()
        channel = "chrome" if chrome_path else None

        launch_kwargs = {
            "user_data_dir": X_DATA_DIR,
            "headless": self.headless,
            "viewport": {"width": 1280, "height": 800},
            "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "locale": "vi-VN",
            "timezone_id": "Asia/Ho_Chi_Minh",
            "proxy": proxy_config,
            "ignore_default_args": ["--enable-automation"],
            "args": args
        }
        if channel:
            launch_kwargs["channel"] = channel

        # Thử mở trình duyệt (tự động thử lại 3 lần nếu có độ trễ giải phóng file lock)
        for attempt in range(3):
            try:
                self.context = self.playwright.chromium.launch_persistent_context(**launch_kwargs)
                break
            except Exception as e:
                if attempt == 2:
                    raise e
                time.sleep(2.0)

        XEngine._active_instance = self

        if len(self.context.pages) > 0:
            self.page = self.context.pages[0]
            for p in self.context.pages[1:]:
                try:
                    p.close()
                except Exception:
                    pass
        else:
            self.page = self.context.new_page()

        # Stealth evasion toàn diện chống bot detection của Twitter / Cloudflare / Arkose
        self.page.add_init_script("""
            // 1. Ẩn navigator.webdriver
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });

            // 2. Mock languages & plugins chuẩn Chrome Windows
            Object.defineProperty(navigator, 'languages', { get: () => ['vi-VN', 'vi', 'en-US', 'en'] });
            Object.defineProperty(navigator, 'plugins', {
                get: () => [
                    { name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer', description: 'Portable Document Format' },
                    { name: 'Chrome PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai', description: '' },
                    { name: 'Native Client', filename: 'internal-nacl-plugin', description: '' }
                ]
            });

            // 3. Mock chrome runtime object
            window.chrome = {
                app: { isInstalled: false },
                webstore: { onInstallStageChanged: {}, onDownloadProgress: {} },
                runtime: { PlatformOs: { MAC: 'mac', WIN: 'win', ANDROID: 'android', CROS: 'cros', LINUX: 'linux', OPENBSD: 'openbsd' } }
            };

            // 4. Mock notification permission query
            const originalQuery = window.navigator.permissions && window.navigator.permissions.query;
            if (originalQuery) {
                window.navigator.permissions.query = (parameters) => (
                    parameters.name === 'notifications' ?
                        Promise.resolve({ state: Notification.permission }) :
                        originalQuery(parameters)
                );
            }
        """)
        return self.page

    def detect_checkpoint(self):
        """
        Phát hiện sớm 100% các dấu hiệu Checkpoint / Khóa tài khoản / Yêu cầu xác minh trên 𝕏.
        Giúp hệ thống ngắt tự động NGAY LẬP TỨC để cứu tài khoản, tránh bị ban vĩnh viễn.
        """
        if not self.page:
            return False, ""
        try:
            cur_url = self.page.url.lower()
            checkpoint_urls = [
                "/account/access",
                "/account/suspended",
                "/account/locked",
                "/i/flow/consent_flow",
                "/account/login_challenge"
            ]
            for u in checkpoint_urls:
                if u in cur_url:
                    return True, f"Phát hiện URL Checkpoint: {u}"

            body_text = self.page.inner_text("body").lower()
            checkpoint_signals = [
                "tài khoản của bạn đã bị khóa",
                "your account has been locked",
                "xác nhận bạn là con người",
                "authenticate your account",
                "hoạt động bất thường",
                "unusual activity",
                "xác nhận số điện thoại",
                "verify your phone",
                "tài khoản đã bị tạm ngưng",
                "account suspended",
                "bạn tạm thời bị hạn chế thực hiện hành động này",
                "temporarily restricted",
                "thực hiện xác minh bảo mật",
                "xác minh bạn không phải là bot",
                "chờ một chút",
                "verify you are human"
            ]
            for sig in checkpoint_signals:
                if sig in body_text:
                    return True, f"Phát hiện thông báo Checkpoint: '{sig}'"

            return False, ""
        except Exception:
            return False, ""

    def run_warmup(self, duration_sec=30):
        """
        Mô phỏng người thật lướt xem Bảng tin Trang chủ 𝕏 (Pre-Action Warm-Up).
        Tạo tương tác telemetry tự nhiên giúp tài khoản đạt điểm uy tín cao, chống bị đánh dấu bot.
        """
        self.start()
        print(f"[X] Bắt đầu phiên làm ấm tài khoản ({duration_sec}s)...")
        try:
            self.page.goto(f"{BASE_URL}/home", wait_until="domcontentloaded", timeout=20000)
            time.sleep(3)

            start = time.time()
            while time.time() - start < duration_sec:
                scroll_y = random.randint(400, 750)
                self.page.mouse.wheel(0, scroll_y)
                time.sleep(random.uniform(2.5, 4.5))

                # 25% cơ hội cuộn ngược lại như đang đọc tweet
                if random.random() < 0.25:
                    self.page.mouse.wheel(0, -random.randint(150, 300))
                    time.sleep(random.uniform(1.5, 3.0))

            print("[X] Làm ấm tài khoản hoàn tất! Phiên duyệt web tự nhiên đã sẵn sàng.")
            return True
        except Exception as e:
            print(f"[X] Lỗi làm ấm: {str(e)}")
            return False

    def close(self):
        """Đóng an toàn trình duyệt X"""
        try:
            if self.context:
                self.context.close()
            if self.playwright:
                self.playwright.stop()
        except Exception:
            pass
        finally:
            if XEngine._active_instance == self:
                XEngine._active_instance = None
            self.context = None
            self.playwright = None
            self.page = None

    def open_for_login(self):
        """Mở cửa sổ Chrome thật để người dùng tự do đăng nhập X (Twitter) và ghi nhớ phiên vĩnh viễn"""
        self.close()
        chrome_path = XEngine.get_system_chrome_path()
        if chrome_path:
            import subprocess
            subprocess.Popen([
                chrome_path,
                f"--user-data-dir={X_DATA_DIR}",
                "--no-first-run",
                "--no-default-browser-check",
                f"{BASE_URL}/home"
            ])
            return True
        else:
            self.headless = False
            self.start()
            self.page.goto(f"{BASE_URL}/home", timeout=60000)
            return True

    def check_is_logged_in(self):
        """Kiểm tra xem tài khoản X đã được đăng nhập chưa"""
        self.start()
        try:
            self.page.goto(f"{BASE_URL}/home", wait_until="domcontentloaded", timeout=15000)
            time.sleep(2.5)
            if checkpoint_reason(self.page):
                return False

            current_url = self.page.url.lower()
            if "login" in current_url or "i/flow" in current_url:
                return False

            # Kiểm tra các dấu hiệu đăng nhập thành công của X
            # Nút tạo tweet / Profile icon / Nav / Textarea
            has_nav = self.page.query_selector('[data-testid="SideNav_NewTweet_Button"], [data-testid="AppTabBar_Profile_Link"], [data-testid="tweetTextarea_0"], nav[role="navigation"] a[href*="/home"]')
            if has_nav:
                return True

            body_text = self.page.inner_text("body").lower()
            if "dành cho bạn" in body_text or "for you" in body_text or "đang theo dõi" in body_text:
                return True

            return False

        except Exception as e:
            print("Lỗi kiểm tra trạng thái login X:", str(e))
            return False

    def publish_post(self, caption, image_path, dry_run=False):
        """Publish one image post on X and verify it appears on the profile."""
        image_paths = normalize_image_paths(image_path)
        if not caption or len(caption) > 280 or not image_paths:
            return False, "Caption X quá dài hoặc thiếu ảnh", ""
        submitted = False
        try:
            self.start()
            self.page.goto(f"{BASE_URL}/home", wait_until="domcontentloaded", timeout=18000)
            reason = checkpoint_reason(self.page)
            if reason:
                return False, f"CHECKPOINT_DETECTED: {reason}", ""
            profile_href = self.page.locator('[data-testid="AppTabBar_Profile_Link"]').first.get_attribute("href", timeout=5000)
            if not profile_href or not profile_href.startswith("/"):
                return False, "Không xác định được trang cá nhân X", ""
            self.page.goto(f"{BASE_URL}/compose/post", wait_until="domcontentloaded", timeout=18000)
            reason = checkpoint_reason(self.page)
            if reason:
                return False, f"CHECKPOINT_DETECTED: {reason}", ""
            editor = self.page.locator('[data-testid="tweetTextarea_0"][contenteditable="true"]').first
            editor.wait_for(timeout=8000)
            editor.fill(caption)
            file_input = self.page.locator('input[type="file"][accept*="image"]').first
            file_input.set_input_files(list(image_paths), timeout=8000)
            self.page.wait_for_function(
                "needed => document.querySelectorAll('[data-testid=attachments] img, [data-testid=tweetPhoto] img').length >= needed",
                arg=len(image_paths), timeout=15000,
            )
            if caption not in editor.inner_text():
                return False, "Caption chưa có trong trình soạn X", ""
            button = self.page.locator('[data-testid="tweetButton"], [data-testid="tweetButtonInline"]').first
            if not button.is_enabled():
                return False, "Nút đăng X chưa sẵn sàng", ""
            if dry_run:
                return True, "Đã kiểm tra khung soạn X và ảnh xem trước; chưa đăng", ""
            submitted = True
            try:
                button.click(timeout=10000)
            except Exception:
                pass
            profile_url = f"{BASE_URL}{profile_href}"
            self.page.goto(profile_url, wait_until="domcontentloaded", timeout=18000)
            reason = checkpoint_reason(self.page)
            if reason:
                return False, f"CHECKPOINT_DETECTED: {reason}", ""
            try:
                self.page.get_by_text(caption, exact=True).first.wait_for(timeout=12000)
                return True, "Đã xác nhận bài đăng trên trang cá nhân X", profile_url
            except Exception:
                return False, "Chưa xác nhận được bài đăng X; hãy kiểm tra thủ công, không tự gửi lại", ""
        except Exception as exc:
            reason = checkpoint_reason(self.page) if self.page else ""
            if reason:
                return False, f"CHECKPOINT_DETECTED: {reason}", ""
            if submitted:
                return False, "Chưa xác nhận được bài đăng X; hãy kiểm tra thủ công, không tự gửi lại", ""
            return False, f"Không hoàn tất soạn bài X: {exc}", ""
    def scan_movie_tweets(self, keywords=None, max_posts=10):
        """
        Tự động tìm kiếm các bài thảo luận về phim ảnh trên X (Twitter).
        Sử dụng cơ chế cào thông minh theo từ khóa phim ảnh.
        Nếu không có bài phim nào -> Tự động cào tweet thường văn bản.
        """
        self.start()

        if not keywords:
            raw_kw = get_setting("x_keywords", "phim, review phim, web phim, phim hay, netflix, phim rạp, cày phim, mọt phim, phim bộ")
            keywords = [k.strip() for k in raw_kw.split(",") if k.strip()]

        if not keywords:
            keywords = ["phim", "review phim", "web phim", "phim hay"]

        # Chọn 1-2 từ khóa ngẫu nhiên trong mỗi đợt quét để đa dạng hóa
        chosen_keywords = random.sample(keywords, min(len(keywords), 2))
        scanned_results = []
        seen_urls = set()

        blacklist_raw = get_setting("blacklist_keywords", "tuyển dụng, bán hàng, giá rẻ, vay tiền, scam, lừa đảo, cờ bạc")
        blacklist = [b.strip().lower() for b in blacklist_raw.split(",") if b.strip()]

        target_mode = get_setting("x_target_mode", "viral")
        search_type = get_setting("x_search_type", "top")

        for kw in chosen_keywords:
            if len(scanned_results) >= max_posts:
                break

            # Đảm bảo 100% kết quả từ cộng đồng người Việt Nam trên X
            # Nếu là search_type == "top" -> Tìm theo Top Thịnh Hành (Nhiều view nhất, không có &f=live)
            search_query = kw if "lang:" in kw else f"{kw} lang:vi"
            if search_type == "top":
                search_url = f"{BASE_URL}/search?q={urllib.parse.quote(search_query)}"
            else:
                search_url = f"{BASE_URL}/search?q={urllib.parse.quote(search_query)}&f=live"
            try:
                self.page.goto(search_url, wait_until="domcontentloaded", timeout=18000)
                time.sleep(random.uniform(2.5, 3.5))

                # Kiểm tra Checkpoint / Cloudflare xác minh
                is_cp, cp_reason = self.detect_checkpoint()
                if is_cp:
                    raise RuntimeError(f"CHECKPOINT_DETECTED: {cp_reason}")

                # Lướt nhẹ 2 lần để tải thêm tweet mới
                for _ in range(2):
                    self.page.mouse.wheel(0, random.randint(600, 1000))
                    time.sleep(random.uniform(1.5, 2.0))

                # Tìm tất cả tweet trên X
                tweet_elements = self.page.query_selector_all('article[data-testid="tweet"]')
                for article in tweet_elements:
                    if len(scanned_results) >= max_posts:
                        break

                    # Tìm link tweet permalink /username/status/id
                    # Permalink ở mốc thời gian thuộc Tweet chính, tránh nhầm Quote Tweet.
                    status_link = article.query_selector('a[href*="/status/"]:has(time)')
                    if not status_link:
                        continue

                    href = status_link.get_attribute("href")
                    if not href:
                        continue

                    full_url = href if href.startswith("http") else f"{BASE_URL}{href}"
                    clean_url = full_url.split("?")[0].replace("twitter.com", "x.com")
                    if not valid_post_url(clean_url, "x"):
                        continue

                    if clean_url in seen_urls:
                        continue
                    seen_urls.add(clean_url)

                    # Bỏ qua nếu tweet này đã từng cmt thành công trước đó
                    if is_x_post_already_commented(clean_url):
                        continue

                    # Trích xuất tác giả và nội dung
                    author = ""
                    try:
                        author_el = article.query_selector('div[data-testid="User-Name"]')
                        if author_el:
                            author = author_el.inner_text().split("\n")[0].strip()
                    except Exception:
                        pass

                    snippet = ""
                    try:
                        text_el = article.query_selector('div[data-testid="tweetText"]')
                        if text_el:
                            snippet = text_el.inner_text().strip()
                    except Exception:
                        pass

                    snippet_clean = snippet.replace("\n", " ").strip()
                    if len(snippet_clean) < 15:
                        continue

                    # Trích xuất handle từ URL nếu chưa có author
                    if not author:
                        import re
                        m_x = re.search(r'(?:x|twitter)\.com/([^/?]+)/status/', clean_url)
                        if m_x:
                            author = m_x.group(1)

                    # Né các trang/kênh bị chặn (như chợ phim, tô phim, sofaflix...)
                    if is_blocked_post(author=author, url=clean_url, content=snippet_clean):
                        print(f"[X] Bỏ qua tweet từ trang né cmt: {author} ({clean_url})")
                        continue

                    # Lọc nghiêm ngặt: Chỉ lấy bài viết tiếng Việt của người Việt Nam
                    if not is_vietnamese_text(snippet_clean):
                        continue

                    # Kiểm tra chủ đề phim (nếu cài đặt chỉ cào bài phim)
                    is_movie = is_movie_related(snippet_clean, keywords)
                    if target_mode == "movie_only" and not is_movie:
                        continue

                    # Lọc từ khóa cấm / blacklist
                    snippet_lower = snippet_clean.lower()
                    if any(bad in snippet_lower for bad in blacklist):
                        continue

                    scanned_results.append({
                        "url": clean_url,
                        "content": snippet_clean[:280],
                        "author": author[:50],
                        "posted_at": (article.query_selector("time").get_attribute("datetime")
                                      if article.query_selector("time") else ""),
                        "keyword": kw,
                        "is_general_post": not is_movie
                    })

            except Exception as e:
                print(f"Lỗi quét 𝕏 với từ khóa '{kw}':", str(e))
                if "CHECKPOINT_DETECTED" in str(e):
                    raise
                continue

        # NẾU KHÔNG CÓ TWEET PHIM NÀO HOẶC ĐÃ BÌNH LUẬN HẾT:
        # Tự động chuyển sang cào các tweet thường văn bản trên bảng tin Trang chủ X
        if len(scanned_results) == 0 and get_setting("fallback_to_general_posts", "1") == "1":
            print("[X] Không tìm thấy tweet phim mới trong tìm kiếm. Tự động chuyển sang cào bảng tin tweet thường...")
            try:
                self.page.goto(f"{BASE_URL}/home", wait_until="domcontentloaded", timeout=18000)
                time.sleep(random.uniform(2.5, 3.5))

                is_cp, cp_reason = self.detect_checkpoint()
                if is_cp:
                    raise RuntimeError(f"CHECKPOINT_DETECTED: {cp_reason}")

                for _ in range(3):
                    self.page.mouse.wheel(0, random.randint(500, 900))
                    time.sleep(random.uniform(1.2, 2.0))

                tweet_elements = self.page.query_selector_all('article[data-testid="tweet"]')
                for article in tweet_elements:
                    if len(scanned_results) >= max_posts:
                        break

                    status_link = article.query_selector('a[href*="/status/"]:has(time)')
                    if not status_link:
                        continue

                    href = status_link.get_attribute("href")
                    if not href:
                        continue

                    full_url = href if href.startswith("http") else f"{BASE_URL}{href}"
                    clean_url = full_url.split("?")[0].replace("twitter.com", "x.com")
                    if not valid_post_url(clean_url, "x"):
                        continue

                    if clean_url in seen_urls or is_x_post_already_commented(clean_url):
                        continue
                    seen_urls.add(clean_url)

                    author = ""
                    try:
                        author_el = article.query_selector('div[data-testid="User-Name"]')
                        if author_el:
                            author = author_el.inner_text().split("\n")[0].strip()
                    except Exception:
                        pass

                    snippet = ""
                    try:
                        text_el = article.query_selector('div[data-testid="tweetText"]')
                        if text_el:
                            snippet = text_el.inner_text().strip()
                    except Exception:
                        pass

                    snippet_clean = snippet.replace("\n", " ").strip()
                    if len(snippet_clean) < 15:
                        continue

                    # Trích xuất handle từ URL nếu chưa có author
                    if not author:
                        import re
                        m_x = re.search(r'(?:x|twitter)\.com/([^/?]+)/status/', clean_url)
                        if m_x:
                            author = m_x.group(1)

                    # Né các trang/kênh bị chặn (như chợ phim, tô phim, sofaflix...)
                    if is_blocked_post(author=author, url=clean_url, content=snippet_clean):
                        print(f"[X] Bỏ qua tweet từ trang né cmt: {author} ({clean_url})")
                        continue

                    # Lọc nghiêm ngặt: Chỉ lấy bài viết tiếng Việt của người Việt Nam
                    if not is_vietnamese_text(snippet_clean):
                        continue

                    # Kiểm tra chủ đề phim (nếu cài đặt chỉ cào bài phim)
                    is_movie = is_movie_related(snippet_clean, keywords)
                    if target_mode == "movie_only" and not is_movie:
                        continue

                    if any(bad in snippet_clean.lower() for bad in blacklist):
                        continue

                    scanned_results.append({
                        "url": clean_url,
                        "content": snippet_clean[:280],
                        "author": author[:50],
                        "posted_at": (article.query_selector("time").get_attribute("datetime")
                                      if article.query_selector("time") else ""),
                        "keyword": "Bảng tin Hot (Dành cho bạn)",
                        "is_general_post": not is_movie
                    })
            except Exception as e:
                print("[X] Lỗi cào bảng tin tweet thường:", str(e))
                if "CHECKPOINT_DETECTED" in str(e):
                    raise

        return scanned_results

    def comment_on_tweet(self, tweet_url, comment_text, image_path="", dry_run=False):
        """
        Điều hướng tới Tweet X và thực hiện bình luận thông minh chuẩn xác 100%.
        Đảm bảo nhập đầy đủ nội dung chữ vào ô soạn thảo và bấm nút Đăng thành công.
        """
        if not valid_post_url(tweet_url, "x"):
            return False, "URL Tweet không hợp lệ"
        if not comment_text.strip() and not image_path:
            return False, "Nội dung bình luận trống"

        # Kiểm tra trước khi mở trình duyệt
        if is_blocked_post(url=tweet_url):
            print(f"[X] Bỏ qua cmt: URL thuộc trang né cmt: {tweet_url}")
            return False, "Trang thuộc danh sách chặn né bình luận (chợ phim, tô phim, sofaflix, mâm phim, vườn phim...)"

        self.start()
        try:
            tweet_url = tweet_url.replace("twitter.com", "x.com")
            print(f"[X] Đang mở Tweet: {tweet_url}")
            self.page.goto(tweet_url, wait_until="domcontentloaded", timeout=25000)

            # BẮT BUỘC: Đợi tweet tải xong hoàn toàn (thoát khỏi màn hình loading spinner)
            tweet_el = None
            try:
                tweet_el = self.page.wait_for_selector('article[data-testid="tweet"]', timeout=15000)
            except Exception:
                pass

            if not tweet_el:
                time.sleep(3.0)
                tweet_el = self.page.query_selector('article[data-testid="tweet"]')

            # Kiểm tra Tweet bị xóa hoặc 404
            page_text = self.page.inner_text("body")
            if "Hmm...this page doesn’t exist" in page_text or "This Tweet was deleted" in page_text or "Trang này không tồn tại" in page_text:
                return False, "Tweet trên 𝕏 không tồn tại hoặc đã bị xóa."

            # Kiểm tra an toàn sau khi tải trang thực tế
            current_url = self.page.url
            if is_blocked_post(url=current_url, content=page_text[:600]):
                print(f"[X] Phát hiện trang thuộc danh sách né cmt: {current_url}")
                return False, "Trang thuộc danh sách chặn né bình luận (chợ phim, tô phim, sofaflix, mâm phim, vườn phim...)"

            # VŨ KHÍ ANTI-BAN 1: Tự động phát hiện Checkpoint/Khóa tài khoản 𝕏 và ngắt khẩn cấp
            is_cp, cp_reason = self.detect_checkpoint()
            if is_cp:
                return False, f"CHECKPOINT_DETECTED: {cp_reason}"

            # VŨ KHÍ ANTI-BAN 2: Mô phỏng hành vi người thật dừng đọc bài (Human Dwell Time)
            if get_setting("x_human_dwell_enabled", "1") == "1":
                dwell_sec = random.uniform(2.5, 4.5)
                time.sleep(dwell_sec)
                try:
                    self.page.mouse.wheel(0, random.randint(150, 250))
                    time.sleep(0.8)
                    self.page.mouse.wheel(0, -random.randint(80, 150))
                    time.sleep(0.4)
                except Exception:
                    pass

            # 1. Tự động thả Tim (Like) Tweet trước khi bình luận (nếu bật)
            if not dry_run and get_setting("auto_like_enabled", "0") == "1":
                try:
                    like_btn = (tweet_el or self.page).query_selector('button[data-testid="like"]')
                    if like_btn:
                        like_btn.click()
                        time.sleep(random.uniform(0.8, 1.2))
                except Exception:
                    pass

            # 2. MỞ KHUNG SOẠN THẢO TRẢ LỜI (Ưu tiên Modal Reply - Ổn định nhất trên Twitter)
            reply_btn = (tweet_el or self.page).query_selector('button[data-testid="reply"], div[data-testid="reply"]')
            if reply_btn:
                try:
                    reply_btn.click()
                    time.sleep(random.uniform(1.5, 2.0))
                except Exception:
                    pass

            # Đợi dialog modal xuất hiện
            try:
                self.page.wait_for_selector('div[role="dialog"]', timeout=5000)
            except Exception:
                pass

            dialog = self.page.query_selector('div[role="dialog"]')
            container = dialog if dialog else self.page

            # Tìm ô nhập văn bản (contenteditable / draft editor)
            input_box = container.query_selector(
                'div[data-testid="tweetTextarea_0"], '
                'div[role="textbox"][contenteditable="true"], '
                'div[data-lexical-editor="true"]'
            )

            # Nếu chưa thấy hoặc chưa có dialog, thử click vào nhãn inline 'Post your reply'
            if not input_box:
                inline_trigger = self.page.query_selector(
                    'div[data-testid="tweetTextarea_0_label"], '
                    'div[data-testid="tweetTextarea_0"]'
                )
                if inline_trigger:
                    try:
                        inline_trigger.click()
                        time.sleep(1.2)
                    except Exception:
                        pass
                input_box = self.page.query_selector('div[data-testid="tweetTextarea_0"], div[role="textbox"][contenteditable="true"]')

            if not input_box:
                return False, "Không tìm thấy khung soạn thảo trả lời trên Tweet 𝕏."

            # 3. NHẬP NỘI DUNG VĂN BẢN VÀO Ô SOẠN THẢO
            try:
                input_box.scroll_into_view_if_needed()
                input_box.click(force=True)
            except Exception:
                pass
            time.sleep(0.4)

            # Focus trực tiếp vào contenteditable
            input_box.evaluate('el => { el.focus(); }')
            time.sleep(0.3)

            attachment_error = attach_comment_image(container, self.page, image_path, "x")
            if attachment_error:
                return False, attachment_error
            if comment_text.strip():
                input_box.click(force=True)
                # Nhập nội dung bằng keyboard.insert_text (tương thích React / Draft.js)
                try:
                    self.page.keyboard.insert_text(comment_text)
                except Exception:
                    try:
                        self.page.keyboard.type(comment_text, delay=random.randint(15, 25))
                    except Exception:
                        pass

                time.sleep(1.0)
                content_in_box = input_box.evaluate('el => (el.innerText || el.textContent || "").trim()')
                if not content_in_box or len(content_in_box) < 4:
                    try:
                        input_box.click()
                        self.page.keyboard.press("Control+A")
                        self.page.keyboard.press("Backspace")
                        for char in comment_text:
                            self.page.keyboard.insert_text(char)
                    except Exception:
                        pass
                    content_in_box = input_box.evaluate('el => (el.innerText || el.textContent || "").trim()')
                if not content_in_box:
                    return False, "Không thể điền nội dung bình luận vào ô soạn thảo 𝕏."

            # 5. TÌM NÚT ĐĂNG (TWEET / REPLY BUTTON)
            post_btn = container.query_selector('button[data-testid="tweetButton"]')
            if not post_btn:
                post_btn = container.query_selector(
                    'button[data-testid="tweetButtonInline"], '
                    'button:has-text("Reply"), '
                    'button:has-text("Trả lời")'
                )
            if not post_btn:
                post_btn = self.page.query_selector('button[data-testid="tweetButton"], button[data-testid="tweetButtonInline"]')

            # Đợi nút Đăng chuyển sang trạng thái enabled (aria-disabled="false")
            if post_btn:
                for _ in range(8):
                    aria_dis = post_btn.get_attribute("aria-disabled")
                    is_dis = post_btn.get_attribute("disabled")
                    if aria_dis != "true" and is_dis is None:
                        break
                    time.sleep(0.5)

                if post_btn.get_attribute("aria-disabled") == "true" or post_btn.get_attribute("disabled") is not None:
                    return False, "Nút gửi bình luận X chưa sẵn sàng; chưa gửi"

                if dry_run:
                    return True, "Đã kiểm tra ảnh xem trước và nút gửi bình luận X; chưa gửi"

                try:
                    post_btn.click(timeout=6000)
                except Exception:
                    # A timed-out click can still have submitted. Verify, never click twice.
                    if not comment_text.strip():
                        return False, "Chưa xác nhận được bình luận chỉ có ảnh; kiểm tra bài viết thủ công"
                    return confirm_comment_visible(self.page, tweet_url, comment_text, "x", require_image=bool(image_path))
            else:
                if dry_run:
                    return False, "Không tìm thấy nút gửi trong khung bình luận X"
                self.page.keyboard.press("Control+Enter")

            time.sleep(random.uniform(3.0, 4.5))

            if not comment_text.strip():
                return False, "Chưa xác nhận được bình luận chỉ có ảnh; kiểm tra bài viết thủ công"
            return confirm_comment_visible(self.page, tweet_url, comment_text, "x", require_image=bool(image_path))

        except Exception as e:
            err_msg = str(e)
            print(f"[X] Lỗi gửi bình luận: {err_msg}")
            return False, err_msg

