import os
import sys
import time
import random
import re
import urllib.parse
import threading
from playwright.sync_api import sync_playwright
from core.db import get_setting, log_threads_comment, is_threads_post_already_commented, claim_scan_slot, threads_account_key
from core.ai_engine import is_vietnamese_text, is_blocked_post, is_movie_related
from core.guardrails import valid_post_url, checkpoint_reason, confirm_comment_visible, normalize_image_paths
from core.comment_image import attach_comment_image
from core.paths import DATA_ROOT

THREADS_DATA_DIR = str(DATA_ROOT / "threads_user_data")
os.makedirs(THREADS_DATA_DIR, exist_ok=True)
BASE_URL = "https://www.threads.com"


def _log(*parts):
    """Keep diagnostics from interrupting a scan on legacy Windows consoles."""
    if sys.stdout is None:
        return
    message = " ".join(str(part) for part in parts) + "\n"
    try:
        sys.stdout.write(message)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        sys.stdout.write(message.encode(encoding, errors="replace").decode(encoding))


def _caption_visible_on_threads(caption, profile_text):
    """Threads renders a linked URL as its domain instead of the typed scheme."""
    expected = re.sub(r"https?://(?:www\.)?", "", " ".join(caption.split()), flags=re.IGNORECASE)
    return bool(expected) and expected in " ".join(profile_text.split())


class ThreadsEngine:
    _active_instances = {}
    _active_lock = threading.Lock()

    def __init__(self, headless=True, proxy=None, account_id="default"):
        self.account_id = account_id
        self.account_key = threads_account_key(account_id)
        root = str(DATA_ROOT)
        self.data_dir = THREADS_DATA_DIR if account_id == "default" else os.path.join(root, "threads_profiles", account_id)
        os.makedirs(self.data_dir, exist_ok=True)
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
        """Kiểm tra tức thì (5ms) cookie sessionid trong User Data mà không cần mở trình duyệt"""
        candidates = [
            os.path.join(THREADS_DATA_DIR, "Default", "Network", "Cookies"),
            os.path.join(THREADS_DATA_DIR, "Default", "Cookies")
        ]
        for p in candidates:
            if os.path.exists(p):
                try:
                    import sqlite3
                    clean_path = p.replace('\\', '/')
                    conn = sqlite3.connect(f"file:{clean_path}?immutable=1", uri=True)
                    cur = conn.cursor()
                    cur.execute("SELECT count(*) FROM cookies WHERE (host_key LIKE '%threads.com%' OR host_key LIKE '%instagram.com%') AND name = 'sessionid'")
                    cnt = cur.fetchone()[0]
                    conn.close()
                    if cnt > 0:
                        return True
                except Exception:
                    pass
        return False

    @staticmethod
    def close_conflicting_chrome():
        """Đóng các tiến trình Chrome thủ công đang dùng thư mục threads_user_data để tránh xung đột SingletonLock"""
        try:
            import psutil
            for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
                try:
                    name = (proc.info.get('name') or '').lower()
                    cmdline = " ".join(proc.info.get('cmdline') or [])
                    if 'chrome' in name and 'threads_user_data' in cmdline:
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
        """Khởi động trình duyệt Playwright với User Data riêng biệt cho Threads"""
        if self.page:
            return self.page

        with ThreadsEngine._active_lock:
            active = ThreadsEngine._active_instances.get(self.account_id)
            if active and active is not self:
                raise RuntimeError("Phiên Threads này đang được tác vụ khác sử dụng; hãy đợi hoặc đóng phiên đăng nhập")
            ThreadsEngine._active_instances[self.account_id] = self

        try:
            self.playwright = sync_playwright().start()
        except Exception:
            with ThreadsEngine._active_lock:
                ThreadsEngine._active_instances.pop(self.account_id, None)
            raise

        args = [
            "--disable-blink-features=AutomationControlled",
            "--disable-infobars",
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-dev-shm-usage",
            "--lang=vi-VN,vi,en-US,en"
        ]

        proxy_config = ThreadsEngine.parse_proxy(self.proxy)
        chrome_path = ThreadsEngine.get_system_chrome_path()
        channel = "chrome" if chrome_path else None

        launch_kwargs = {
            "user_data_dir": self.data_dir,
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

        try:
            # Chrome còn mở profile này thì lần kiểm tra có thể thất bại.
            for attempt in range(3):
                try:
                    self.context = self.playwright.chromium.launch_persistent_context(**launch_kwargs)
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    time.sleep(2.0)

            if self.context.pages:
                self.page = self.context.pages[0]
                for page in self.context.pages[1:]:
                    try:
                        page.close()
                    except Exception:
                        pass
            else:
                self.page = self.context.new_page()

            self.page.add_init_script("""
                Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                window.chrome = { runtime: {} };
            """)
            return self.page
        except Exception:
            self.close()
            raise

    def close(self):
        """Đóng an toàn trình duyệt Threads"""
        try:
            if self.context:
                self.context.close()
            if self.playwright:
                self.playwright.stop()
        except Exception:
            pass
        finally:
            with ThreadsEngine._active_lock:
                if ThreadsEngine._active_instances.get(self.account_id) is self:
                    ThreadsEngine._active_instances.pop(self.account_id, None)
            self.context = None
            self.playwright = None
            self.page = None

    def open_for_login(self):
        """Mở cửa sổ Chrome thật để người dùng tự do đăng nhập Threads và ghi nhớ phiên vĩnh viễn"""
        self.close()
        chrome_path = ThreadsEngine.get_system_chrome_path()
        if chrome_path:
            import subprocess
            subprocess.Popen([
                chrome_path,
                f"--user-data-dir={self.data_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                f"{BASE_URL}/"
            ])
            return True
        else:
            self.headless = False
            self.start()
            self.page.goto(f"{BASE_URL}/", timeout=60000)
            return True

    def check_is_logged_in(self):
        """Kiểm tra xem tài khoản Threads đã được đăng nhập chưa"""
        self.start()
        try:
            self.page.goto(f"{BASE_URL}/", wait_until="domcontentloaded", timeout=15000)
            time.sleep(2.5)
            if checkpoint_reason(self.page):
                return False

            current_url = self.page.url.lower()
            if "login" in current_url:
                return False

            # Kiểm tra modal ép đăng nhập
            dialogs = self.page.query_selector_all('div[role="dialog"]')
            for d in dialogs:
                txt = d.inner_text().lower()
                if "tiếp tục bằng instagram" in txt or "continue with instagram" in txt or "sign up to chime in" in txt:
                    return False

            # Kiểm tra nút Đăng nhập hiển thị
            login_btns = self.page.query_selector_all('button:has-text("Đăng nhập"), button:has-text("Log in"), a[href*="/login"]')
            for btn in login_btns:
                if btn.is_visible():
                    return False

            # Kiểm tra các dấu hiệu đăng nhập thành công
            body_text = self.page.inner_text("body").lower()
            if "có gì mới?" in body_text or "có gì mới" in body_text or "what's new" in body_text or "dành cho bạn" in body_text:
                return True

            # Kiểm tra icon Profile / Nav
            nav_profile = self.page.query_selector('a[href*="/@"][role="link"], svg[aria-label*="Profile"], svg[aria-label*="cá nhân"], [aria-label="Tạo bài viết mới"], [aria-label="Create thread"]')
            if nav_profile:
                return True

            # Kiểm tra nút Post/Đăng trên home feed
            post_btn = self.page.query_selector('div[role="button"]:has-text("Post"), button:has-text("Post"), div[role="button"]:has-text("Đăng"), button:has-text("Đăng")')
            if post_btn:
                return True

            return False
        except Exception as e:
            _log("Lỗi kiểm tra trạng thái login Threads:", str(e))
            return False

    def scan_movie_threads(self, keywords=None, max_posts=10):
        """
        Tự động tìm kiếm các bài thảo luận về phim ảnh trên Threads.
        Sử dụng cơ chế cào thông minh theo từ khóa phim ảnh.
        Nếu không có bài phim nào -> Tự động cào bài viết thường văn bản.
        """
        remaining = claim_scan_slot(self.account_key)
        if remaining:
            raise RuntimeError(f"Hãy đợi {remaining // 60 + 1} phút trước lượt quét Threads tiếp theo")
        self.start()
        max_posts = max(1, min(int(max_posts), 6))

        if not keywords:
            raw_kw = get_setting("threads_keywords", "phim, review phim, web phim, phim hay, netflix, phim rạp, cày phim, mọt phim, phim bộ")
            keywords = [k.strip() for k in raw_kw.split(",") if k.strip()]

        if not keywords:
            keywords = ["phim", "review phim", "web phim", "phim hay"]

        # One search page per scan; additional searches increase account load.
        chosen_keywords = random.sample(keywords, 1)
        scanned_results = []
        seen_urls = set()

        blacklist_raw = get_setting("blacklist_keywords", "tuyển dụng, bán hàng, giá rẻ, vay tiền, scam, lừa đảo, cờ bạc")
        blacklist = [b.strip().lower() for b in blacklist_raw.split(",") if b.strip()]

        for kw in chosen_keywords:
            if len(scanned_results) >= max_posts:
                break

            search_url = f"{BASE_URL}/search?q={urllib.parse.quote(kw)}&serp_type=default"
            try:
                response = self.page.goto(search_url, wait_until="domcontentloaded", timeout=18000)
                if response and response.status in {403, 429}:
                    raise RuntimeError(f"CHECKPOINT_DETECTED: Threads giới hạn truy cập (HTTP {response.status})")
                if response and response.status >= 500:
                    raise RuntimeError(f"Threads tạm lỗi HTTP {response.status}; dừng quét")
                time.sleep(1.5)
                reason = checkpoint_reason(self.page)
                if reason:
                    raise RuntimeError(f"CHECKPOINT_DETECTED: {reason}")

                # At most one additional viewport load.
                self.page.mouse.wheel(0, 600)
                time.sleep(1.0)
                reason = checkpoint_reason(self.page)
                if reason:
                    raise RuntimeError(f"CHECKPOINT_DETECTED: {reason}")

                # Tìm tất cả link bài viết Threads dạng /@username/post/post_id
                links = self.page.query_selector_all('a[href*="/post/"]')[:30]
                for link in links:
                    if len(scanned_results) >= max_posts:
                        break

                    href = link.get_attribute("href")
                    if not href:
                        continue

                    # Làm sạch URL bỏ param và media subpath, chuyển thành URL chuẩn threads.com
                    full_url = href if href.startswith("http") else f"{BASE_URL}{href}"
                    clean_url = full_url.split("?")[0].replace("/media", "").replace("threads.net", "threads.com")
                    if not valid_post_url(clean_url, "threads"):
                        continue

                    if clean_url in seen_urls:
                        continue
                    seen_urls.add(clean_url)

                    # Bỏ qua nếu bài này đã từng cmt thành công trước đó
                    if is_threads_post_already_commented(clean_url):
                        continue

                    # Trích xuất nội dung thảo luận bài viết
                    snippet = ""
                    author = ""
                    try:
                        container = link.evaluate_handle("""el => {
                            return el.closest("div[data-pressable-container='true']") || 
                                   el.closest("article") || 
                                   el.closest("div[tabindex='-1']") || 
                                   el.parentElement.parentElement.parentElement;
                        }""")
                        if container:
                            raw_text = container.inner_text().strip()
                            lines = [l.strip() for l in raw_text.split("\n") if l.strip()]
                            if lines:
                                author = lines[0]
                                content_lines = [l for l in lines[1:] if l not in ["Like", "Comment", "Repost", "Share", "Thích", "Bình luận", "Chia sẻ"]]
                                snippet = " ".join(content_lines)
                    except Exception:
                        pass

                    snippet_clean = snippet.replace("\n", " ").strip()
                    if len(snippet_clean) < 15:
                        continue

                    # Trích xuất username từ URL nếu chưa có author
                    if not author:
                        import re
                        m_th = re.search(r'/@([^/?]+)', clean_url)
                        if m_th:
                            author = m_th.group(1)

                    # Né các trang/kênh bị chặn (như chợ phim, tô phim, sofaflix...)
                    if is_blocked_post(author=author, url=clean_url, content=snippet_clean):
                        _log(f"[Threads] Bỏ qua bài từ trang né cmt: {author} ({clean_url})")
                        continue

                    # Lọc nghiêm ngặt: Chỉ lấy bài viết tiếng Việt của người Việt Nam
                    if not is_vietnamese_text(snippet_clean):
                        continue

                    # BẮT BUỘC: Bài viết phải chung chủ đề hoặc liên quan tới phim ảnh (dù liên quan nhẹ)
                    if not is_movie_related(snippet_clean, keywords):
                        continue

                    # Lọc từ khóa cấm / blacklist
                    snippet_lower = snippet_clean.lower()
                    if any(bad in snippet_lower for bad in blacklist):
                        continue

                    scanned_results.append({
                        "url": clean_url,
                        "content": snippet_clean[:280],
                        "author": author[:50],
                        "posted_at": link.evaluate("el => el.closest('article, [data-pressable-container]')?.querySelector('time')?.getAttribute('datetime') || ''"),
                        "keyword": kw,
                        "is_general_post": False
                    })

            except Exception as e:
                _log(f"Lỗi quét Threads với từ khóa '{kw}':", str(e))
                raise

        # NẾU KHÔNG CÓ BÀI THẢO LUẬN PHIM NÀO HOẶC ĐÃ BÌNH LUẬN HẾT:
        # Tự động chuyển sang cào các bài viết thường văn bản trên bảng tin Threads
        if len(scanned_results) == 0 and get_setting("fallback_to_general_posts", "0") == "1":
            _log("[Threads] Không tìm thấy bài phim mới trong tìm kiếm. Tự động chuyển sang cào bảng tin bài viết thường...")
            try:
                response = self.page.goto(f"{BASE_URL}/", wait_until="domcontentloaded", timeout=18000)
                if response and response.status in {403, 429}:
                    raise RuntimeError(f"CHECKPOINT_DETECTED: Threads giới hạn truy cập (HTTP {response.status})")
                time.sleep(1.5)
                reason = checkpoint_reason(self.page)
                if reason:
                    raise RuntimeError(f"CHECKPOINT_DETECTED: {reason}")

                self.page.mouse.wheel(0, 600)
                time.sleep(1.0)
                reason = checkpoint_reason(self.page)
                if reason:
                    raise RuntimeError(f"CHECKPOINT_DETECTED: {reason}")

                links = self.page.query_selector_all('a[href*="/post/"]')[:30]
                for link in links:
                    if len(scanned_results) >= max_posts:
                        break

                    href = link.get_attribute("href")
                    if not href:
                        continue

                    full_url = href if href.startswith("http") else f"{BASE_URL}{href}"
                    clean_url = full_url.split("?")[0].replace("/media", "").replace("threads.net", "threads.com")
                    if not valid_post_url(clean_url, "threads"):
                        continue

                    if clean_url in seen_urls or is_threads_post_already_commented(clean_url):
                        continue
                    seen_urls.add(clean_url)

                    snippet = ""
                    author = ""
                    try:
                        container = link.evaluate_handle("""el => {
                            return el.closest("div[data-pressable-container='true']") || 
                                   el.closest("article") || 
                                   el.closest("div[tabindex='-1']") || 
                                   el.parentElement.parentElement.parentElement;
                        }""")
                        if container:
                            raw_text = container.inner_text().strip()
                            lines = [l.strip() for l in raw_text.split("\n") if l.strip()]
                            if lines:
                                author = lines[0]
                                content_lines = [l for l in lines[1:] if l not in ["Like", "Comment", "Repost", "Share", "Thích", "Bình luận", "Chia sẻ"]]
                                snippet = " ".join(content_lines)
                    except Exception:
                        pass

                    snippet_clean = snippet.replace("\n", " ").strip()
                    if len(snippet_clean) < 15:
                        continue

                    # Trích xuất username từ URL nếu chưa có author
                    if not author:
                        import re
                        m_th = re.search(r'/@([^/?]+)', clean_url)
                        if m_th:
                            author = m_th.group(1)

                    # Né các trang/kênh bị chặn (như chợ phim, tô phim, sofaflix...)
                    if is_blocked_post(author=author, url=clean_url, content=snippet_clean):
                        _log(f"[Threads] Bỏ qua bài từ trang né cmt: {author} ({clean_url})")
                        continue

                    # Lọc nghiêm ngặt: Chỉ lấy bài viết tiếng Việt của người Việt Nam
                    if not is_vietnamese_text(snippet_clean):
                        continue

                    # BẮT BUỘC: Bài viết phải chung chủ đề hoặc liên quan tới phim ảnh (dù liên quan nhẹ)
                    if not is_movie_related(snippet_clean, keywords):
                        continue

                    if any(bad in snippet_clean.lower() for bad in blacklist):
                        continue

                    scanned_results.append({
                        "url": clean_url,
                        "content": snippet_clean[:280],
                        "author": author[:50],
                        "posted_at": link.evaluate("el => el.closest('article, [data-pressable-container]')?.querySelector('time')?.getAttribute('datetime') || ''"),
                        "keyword": "Bài viết thường (Tự động chuyển)",
                        "is_general_post": True
                    })
            except Exception as e:
                _log("[Threads] Lỗi cào bảng tin bài viết thường:", str(e))
                raise

        return scanned_results

    def publish_post(self, caption, image_path, dry_run=False):
        """Publish one new image post and verify it appears on the account profile."""
        image_paths = normalize_image_paths(image_path)
        if not caption or not image_paths:
            return False, "Thiếu caption hoặc ảnh để đăng", ""
        self.start()
        submitted = False
        try:
            self.page.goto(f"{BASE_URL}/", wait_until="domcontentloaded", timeout=18000)
            reason = checkpoint_reason(self.page)
            if reason:
                return False, f"CHECKPOINT_DETECTED: {reason}", ""
            self.page.get_by_text("Có gì mới?", exact=True).first.click(timeout=7000)
            dialog = self.page.locator('[role="dialog"]').first
            editor = dialog.locator('[contenteditable="true"][role="textbox"]').first
            editor.wait_for(timeout=7000)
            lines = [line.strip() for line in dialog.inner_text().splitlines() if line.strip()]
            heading_index = lines.index("Thread mới") if "Thread mới" in lines else -1
            account = lines[heading_index + 1] if heading_index >= 0 and len(lines) > heading_index + 1 else ""
            if not re.fullmatch(r"[\w.]{2,50}", account):
                return False, "Không xác nhận được tài khoản Threads trong trình soạn", ""
            editor.fill(caption)
            before_images = dialog.locator("img").count()
            dialog.locator('input[type="file"]').first.set_input_files(list(image_paths))
            self.page.wait_for_function(
                "([count, needed]) => document.querySelector('[role=dialog]')?.querySelectorAll('img').length >= count + needed",
                arg=[before_images, len(image_paths)], timeout=15000,
            )
            if caption not in editor.inner_text():
                return False, "Caption chưa được nhập vào trình soạn Threads", ""
            post_button = dialog.get_by_role("button", name="Đăng", exact=True)
            try:
                post_button.wait_for(state="visible", timeout=7000)
                ready = post_button.is_enabled(timeout=3000)
            except Exception:
                return False, "Không thấy nút Đăng trong khung soạn Threads; kiểm tra phiên đăng nhập và khung soạn", ""
            if not ready:
                return False, "Nút Đăng Threads chưa sẵn sàng; kiểm tra ảnh và caption", ""
            if dry_run:
                return True, "Đã kiểm tra khung soạn Threads và ảnh xem trước; chưa đăng", ""
            # The click can submit even if navigation times out. Never click twice.
            submitted = True
            http_errors = []
            self.page.on("response", lambda response: http_errors.append(response.status)
                         if response.request.method == "POST" and response.status >= 400 else None)
            click_error = ""
            try:
                post_button.click(timeout=10000)
            except Exception as exc:
                click_error = str(exc).splitlines()[0][:120]
            try:
                dialog.wait_for(state="hidden", timeout=45000)
            except Exception:
                reason = checkpoint_reason(self.page)
                if reason:
                    return False, f"CHECKPOINT_DETECTED: {reason}", ""
                try:
                    alerts = [text.strip() for text in self.page.locator('[role="alert"]').all_inner_texts(timeout=2000) if text.strip()]
                except Exception:
                    alerts = []
                detail = (alerts[-1][:160] if alerts else click_error) or "nút Đăng chưa hoàn tất"
                return False, f"Chưa xác nhận được bài đăng: khung soạn vẫn mở ({detail}); kiểm tra thủ công, không tự gửi lại", ""
            self.page.wait_for_timeout(2500)
            try:
                feedback = [text.strip() for text in self.page.locator('[role="alert"]').all_inner_texts(timeout=2000) if text.strip()]
            except Exception:
                feedback = []
            profile_url = f"{BASE_URL}/@{account}"
            for attempt in range(7):
                self.page.goto(profile_url, wait_until="domcontentloaded", timeout=18000)
                reason = checkpoint_reason(self.page)
                if reason:
                    return False, f"CHECKPOINT_DETECTED: {reason}", ""
                try:
                    self.page.locator('a[href*="/post/"]').first.wait_for(timeout=6000)
                except Exception:
                    pass
                body = " ".join(self.page.locator("body").inner_text(timeout=8000).split())
                if _caption_visible_on_threads(caption, body):
                    link = ""
                    try:
                        link = self.page.locator(f'a[href^="{profile_url}/post/"]').first.get_attribute("href", timeout=3000) or ""
                        if link.startswith("/"):
                            link = BASE_URL + link
                    except Exception:
                        pass
                    return True, "Đã xác nhận bài đăng trên trang cá nhân Threads", link or profile_url
                if attempt < 6:
                    time.sleep(8)
            detail = (feedback[-1][:140] if feedback else "") or (
                "HTTP " + ", ".join(str(code) for code in http_errors[-3:]) if http_errors else ""
            )
            suffix = f" ({detail})" if detail else ""
            return False, "Chưa xác nhận được bài đăng: chưa thấy trên trang cá nhân Threads" + suffix + "; hãy kiểm tra thủ công, không tự gửi lại", ""
        except Exception as exc:
            message = str(exc)
            if checkpoint_reason(self.page):
                return False, f"CHECKPOINT_DETECTED: {checkpoint_reason(self.page)}", ""
            if submitted:
                return False, "Chưa xác nhận được bài đăng; hãy kiểm tra Threads thủ công, không tự gửi lại", ""
            return False, f"Không hoàn tất đăng Threads: {message}", ""

    def comment_on_thread(self, post_url, comment_text, image_path="", dry_run=False):
        """
        Điều hướng tới bài viết Threads và thực hiện bình luận thông minh.
        """
        if not valid_post_url(post_url, "threads"):
            return False, "URL bài viết Threads không hợp lệ"
        # Kiểm tra trước khi mở trình duyệt
        if is_blocked_post(url=post_url):
            _log(f"[Threads] Bỏ qua cmt: URL thuộc trang né cmt: {post_url}")
            return False, "Trang thuộc danh sách chặn né bình luận (chợ phim, tô phim, sofaflix, mâm phim, vườn phim...)"

        self.start()
        try:
            # Đảm bảo dùng domain chuẩn threads.com
            post_url = post_url.replace("threads.net", "threads.com")
            _log(f"[Threads] Đang mở bài viết: {post_url}")
            self.page.goto(post_url, wait_until="domcontentloaded", timeout=18000)
            time.sleep(random.uniform(2.5, 3.5))
            reason = checkpoint_reason(self.page)
            if reason:
                return False, f"CHECKPOINT_DETECTED: {reason}"

            # Kiểm tra bài viết bị xóa hoặc 404
            page_text = self.page.inner_text("body")
            if "Không phải cứ biến mất là mất tích" in page_text or "This page isn't available" in page_text:
                return False, "Bài viết Threads không tồn tại hoặc đã bị xóa."

            # Kiểm tra an toàn sau khi tải trang thực tế
            current_url = self.page.url
            if is_blocked_post(url=current_url, content=page_text[:600]):
                _log(f"[Threads] Phát hiện trang thuộc danh sách né cmt: {current_url}")
                return False, "Trang thuộc danh sách chặn né bình luận (chợ phim, tô phim, sofaflix, mâm phim, vườn phim...)"

            # Tự động thả Tim (Like) bài viết Threads trước khi bình luận
            if not dry_run and get_setting("auto_like_enabled", "0") == "1":
                try:
                    like_btn = self.page.query_selector('svg[aria-label="Thích"], svg[aria-label="Like"], div[role="button"][aria-label*="Thích"], div[role="button"][aria-label*="Like"]')
                    if like_btn:
                        like_btn.click()
                        time.sleep(random.uniform(0.8, 1.5))
                except Exception:
                    pass

            # 1. Tìm nút 'Mở rộng công cụ soạn' (Expand composer) hoặc click vào ô soạn thảo inline
            expand_btn = self.page.query_selector('div[role="button"][aria-label*="Mở rộng"], div[role="button"][aria-label*="Expand"]')
            if not expand_btn:
                inline_tb = self.page.query_selector('div[data-lexical-editor="true"][role="textbox"], div[role="textbox"]')
                if inline_tb:
                    try:
                        inline_tb.click()
                        time.sleep(1)
                    except Exception:
                        pass
                expand_btn = self.page.query_selector('div[role="button"][aria-label*="Mở rộng"], div[role="button"][aria-label*="Expand"]')

            if expand_btn:
                try:
                    expand_btn.click()
                except Exception:
                    expand_btn.evaluate('el => el.click()')
                time.sleep(1.5)

            # 2. Tìm khung soạn thảo (trong Modal dialog hoặc trên trang)
            dialog = self.page.query_selector('div[role="dialog"]')
            target_container = dialog if dialog else self.page

            input_box = target_container.query_selector('div[data-lexical-editor="true"][role="textbox"], div[role="textbox"], div[contenteditable="true"]')
            if not input_box:
                return False, "Không tìm thấy ô nhập bình luận trên bài viết Threads."

            # Focus và nhập bình luận mô phỏng gõ phím người thật
            input_box.click(force=True)
            time.sleep(0.5)

            attachment_error = attach_comment_image(target_container, self.page, image_path, "threads")
            if attachment_error:
                return False, attachment_error
            if not comment_text.strip() and not image_path:
                return False, "Nội dung bình luận trống"
            if comment_text.strip():
                input_box.click(force=True)
                try:
                    self.page.keyboard.type(comment_text, delay=random.randint(18, 32))
                except Exception:
                    input_box.fill(comment_text)
                if comment_text.strip() not in input_box.inner_text():
                    return False, "Chữ chưa nằm trong khung bình luận Threads; chưa gửi"

            time.sleep(random.uniform(1.2, 2.0))

            # 3. Tìm nút Đăng / Post
            post_btn = target_container.query_selector('div[role="button"]:has-text("Đăng"), div[role="button"]:has-text("Post"), button:has-text("Đăng"), button:has-text("Post")')
            
            if post_btn:
                aria_dis = post_btn.get_attribute("aria-disabled")
                if aria_dis == "true":
                    time.sleep(1.0)
                if post_btn.get_attribute("aria-disabled") == "true" or post_btn.get_attribute("disabled") is not None:
                    return False, "Nút gửi bình luận Threads chưa sẵn sàng; chưa gửi"
                if dry_run:
                    return True, "Đã kiểm tra ảnh xem trước và nút gửi bình luận Threads; chưa gửi"
                try:
                    post_btn.click(timeout=5000)
                except Exception:
                    # A timed-out click can still have submitted. Verify, never click twice.
                    if not comment_text.strip():
                        return False, "Chưa xác nhận được bình luận chỉ có ảnh; kiểm tra bài viết thủ công"
                    return confirm_comment_visible(self.page, post_url, comment_text, "threads", require_image=bool(image_path))
            else:
                if dry_run:
                    return False, "Không tìm thấy nút gửi trong khung bình luận Threads"
                self.page.keyboard.press("Control+Enter")

            time.sleep(random.uniform(3.0, 4.5))

            if not comment_text.strip():
                return False, "Chưa xác nhận được bình luận chỉ có ảnh; kiểm tra bài viết thủ công"
            return confirm_comment_visible(self.page, post_url, comment_text, "threads", require_image=bool(image_path))

        except Exception as e:
            err_msg = str(e)
            _log(f"[Threads] Lỗi gửi bình luận: {err_msg}")
            return False, err_msg
