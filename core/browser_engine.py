import os
import sys
import time
import random
import asyncio
import requests
import urllib.parse
from playwright.sync_api import sync_playwright
from core.db import get_setting, log_comment, is_post_already_commented, claim_scan_slot
from core.ai_engine import is_vietnamese_text, is_blocked_post, is_movie_related
from core.guardrails import valid_post_url, checkpoint_reason, confirm_comment_visible, normalize_image_paths
from core.comment_image import attach_comment_image
from core.paths import DATA_ROOT

DATA_DIR = str(DATA_ROOT / "user_data")
os.makedirs(DATA_DIR, exist_ok=True)

class BrowserEngine:
    _active_instance = None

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
    def parse_proxy(proxy_str):
        """Chuẩn hóa cấu hình proxy hỗ trợ IP:Port:User:Pass hoặc http://..."""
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

    @staticmethod
    def test_proxy(proxy_str):
        """Kiểm tra địa chỉ IP thực tế qua Proxy"""
        cfg = BrowserEngine.parse_proxy(proxy_str)
        if not cfg:
            return {"success": False, "message": "Định dạng Proxy không hợp lệ"}
        try:
            if "username" in cfg and "password" in cfg:
                server = cfg["server"].replace("http://", "")
                proxies = {
                    "http": f"http://{cfg['username']}:{cfg['password']}@{server}",
                    "https": f"http://{cfg['username']}:{cfg['password']}@{server}"
                }
            else:
                proxies = {
                    "http": cfg["server"],
                    "https": cfg["server"]
                }
            resp = requests.get("https://api.ipify.org?format=json", proxies=proxies, timeout=10)
            if resp.status_code == 200:
                ip = resp.json().get("ip", "")
                return {"success": True, "ip": ip, "message": f"Proxy hoạt động! IP mới: {ip}"}
            return {"success": False, "message": f"Proxy phản hồi mã {resp.status_code}"}
        except Exception:
            return {"success": False, "message": "Không kết nối được qua Proxy; kiểm tra địa chỉ và thông tin đăng nhập"}

    @staticmethod
    def clean_facebook_url(url):
        """Làm sạch URL bài viết Facebook, giữ nguyên định danh bài viết và loại bỏ tham số theo dõi"""
        if not url:
            return ""
        try:
            from urllib.parse import urlparse, parse_qs, urlencode, urlunparse
            parsed = urlparse(url)
            if "/photo" in url or "story_fbid" in url or "permalink" in url:
                qs = parse_qs(parsed.query)
                keep_keys = {"fbid", "set", "story_fbid", "id"}
                filtered_qs = {k: v for k, v in qs.items() if k in keep_keys}
                clean_query = urlencode(filtered_qs, doseq=True)
                return urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, clean_query, ''))
            else:
                return url.split('?')[0]
        except Exception:
            return url.split('?')[0] if url else ""

    @staticmethod
    def clean_managed_page_url(href):
        """Keep the id needed by profile.php Page links found during a Page scan."""
        absolute = urllib.parse.urljoin("https://www.facebook.com", href or "")
        parsed = urllib.parse.urlsplit(absolute)
        if parsed.scheme != "https" or parsed.hostname not in {"facebook.com", "www.facebook.com"}:
            return ""
        if parsed.path.rstrip("/") == "/profile.php":
            page_id = urllib.parse.parse_qs(parsed.query).get("id", [""])[0]
            return f"https://www.facebook.com/profile.php?id={page_id}" if page_id.isdigit() else ""
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))

    @staticmethod
    def is_valid_post_url(url):
        """Kiểm tra URL có thực sự là bài viết/video/ảnh hay không (tránh nhầm link trang cá nhân)"""
        return valid_post_url(url, "facebook")

    def __init__(self, headless=True, proxy=None):
        self.headless = headless
        # Tự động lấy proxy từ settings nếu không truyền vào
        if not proxy:
            proxy = get_setting("proxy_string", "")
        self.proxy = proxy
        self.playwright = None
        self.context = None
        self.page = None

    def start(self):
        """Khởi động trình duyệt với user-data-dir để lưu trữ session vĩnh viễn (Chạy ngầm 100%)"""
        # Nếu có instance trước đó đang giữ lock, đóng trước
        if BrowserEngine._active_instance and BrowserEngine._active_instance != self:
            raise RuntimeError("Phiên Facebook đang được tác vụ khác sử dụng; hãy đóng phiên đó rồi thử lại")

        if self.playwright is None:
            self.playwright = sync_playwright().start()

        args = [
            "--disable-blink-features=AutomationControlled",
            "--disable-infobars",
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-dev-shm-usage",
            "--lang=vi-VN,vi,en-US,en"
        ]

        proxy_config = BrowserEngine.parse_proxy(self.proxy)

        chrome_path = BrowserEngine.get_system_chrome_path()
        channel = "chrome" if chrome_path else None

        launch_kwargs = {
            "user_data_dir": DATA_DIR,
            "headless": self.headless,
            "viewport": {"width": 1280, "height": 800},
            "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            "locale": "vi-VN",
            "timezone_id": "Asia/Ho_Chi_Minh",
            "proxy": proxy_config,
            "ignore_default_args": ["--enable-automation"],
            "args": args
        }
        if channel:
            launch_kwargs["channel"] = channel

        self.context = self.playwright.chromium.launch_persistent_context(**launch_kwargs)

        BrowserEngine._active_instance = self

        if len(self.context.pages) > 0:
            self.page = self.context.pages[0]
            # Tự động đóng tất cả các tab thừa được Chrome khôi phục (như tab Meta Business Suite)
            for p in self.context.pages[1:]:
                try:
                    p.close()
                except Exception:
                    pass
        else:
            self.page = self.context.new_page()

        # Đảm bảo tab không bị kẹt ở business.facebook.com
        try:
            if "business.facebook.com" in (self.page.url or ""):
                self.page.goto("https://www.facebook.com", timeout=30000)
        except Exception:
            pass

        # Áp dụng stealth script tránh phát hiện bot
        self.page.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            window.chrome = { runtime: {} };
        """)
        return self.page

    def close(self):
        """Đóng an toàn trình duyệt"""
        try:
            if self.context:
                self.context.close()
            if self.playwright:
                self.playwright.stop()
        except Exception:
            pass
        finally:
            if BrowserEngine._active_instance == self:
                BrowserEngine._active_instance = None
            self.context = None
            self.playwright = None
            self.page = None

    def open_for_login(self):
        """Mở trình duyệt trực quan để người dùng tự đăng nhập và vượt 2FA (dùng Chrome thật không dính cờ bot Arkose Labs)"""
        self.close()
        chrome_path = BrowserEngine.get_system_chrome_path()
        if chrome_path:
            import subprocess
            subprocess.Popen([
                chrome_path,
                f"--user-data-dir={DATA_DIR}",
                "--no-first-run",
                "--no-default-browser-check",
                "https://www.facebook.com"
            ])
            return True
        else:
            self.headless = False
            self.start()
            self.page.goto("https://www.facebook.com", timeout=60000)
            return True

    def check_is_logged_in(self):
        """Kiểm tra tài khoản đã đăng nhập Facebook hay chưa"""
        try:
            if not self.page:
                self.start()
            self.page.goto("https://www.facebook.com", timeout=30000)
            time.sleep(3)
            if checkpoint_reason(self.page):
                return False
            current_url = self.page.url
            if "login" in current_url:
                return False
            # Facebook có thể mở dưới danh tính Page và không render div[role="feed"].
            has_feed = self.page.locator('div[role="feed"]').count() > 0 or \
                       self.page.locator('div[aria-label="Tài khoản của bạn"]').count() > 0 or \
                       self.page.locator('div[aria-label="Your profile"]').count() > 0 or \
                       self.page.locator('[aria-label="Tài khoản, trang cá nhân của bạn"]').count() > 0 or \
                       self.page.locator('[aria-label="Account, your profile"]').count() > 0
            return has_feed
        except Exception:
            return False

    def scan_newsfeed_posts(self, max_posts=10):
        """Quét các bài viết trên Newsfeed Facebook (tương thích đa giao diện Fanpage lẫn Nick cá nhân)"""
        remaining = claim_scan_slot("facebook")
        if remaining:
            raise RuntimeError(f"Hãy đợi {remaining // 60 + 1} phút trước lượt quét Facebook tiếp theo")
        if not self.page:
            self.start()

        max_posts = max(1, min(int(max_posts), 6))
        posts = []
        try:
            cur_url = self.page.url
            parsed_url = urllib.parse.urlparse(cur_url)
            if parsed_url.hostname == "www.facebook.com" and parsed_url.path in {"", "/"}:
                response = self.page.reload(wait_until="domcontentloaded", timeout=30000)
            else:
                response = self.page.goto("https://www.facebook.com", wait_until="domcontentloaded", timeout=30000)
            if response and response.status in {403, 429}:
                raise RuntimeError(f"CHECKPOINT_DETECTED: Facebook giới hạn truy cập (HTTP {response.status})")
            if response and response.status >= 500:
                raise RuntimeError(f"Facebook tạm lỗi HTTP {response.status}; dừng quét")
            time.sleep(1.5)
            reason = checkpoint_reason(self.page)
            if reason:
                raise RuntimeError(f"CHECKPOINT_DETECTED: {reason}")
            self.page.evaluate("window.scrollTo(0, 0)")

            seen_urls = set()
            # Read the initial feed, then at most two additional viewport loads.
            for scan_round in range(3):
                if scan_round:
                    self.page.evaluate("window.scrollBy(0, 650)")
                    time.sleep(1.0)
                reason = checkpoint_reason(self.page)
                if reason:
                    raise RuntimeError(f"CHECKPOINT_DETECTED: {reason}")

                # Trích xuất bài viết qua DOM traversal tối ưu, quét từ các điểm neo hành động
                extracted = self.page.evaluate("""() => {
                    const results = [];
                    // Quét qua nút Bình luận và nút Hành động trên feed
                    const cmtButtons = Array.from(document.querySelectorAll('[aria-label*="Bình luận"], [aria-label*="Comment"]'));
                    const actionButtons = Array.from(document.querySelectorAll('[aria-label*="Hành động đối với bài viết"], [aria-label*="Actions for this post"]'));
                    
                    const anchors = [...cmtButtons, ...actionButtons];
                    const seenCards = new Set();

                    for (const anchor of anchors) {
                        let card = anchor;
                        for (let i = 0; i < 14; i++) {
                            if (card && card.parentElement && card.parentElement.tagName !== 'BODY') {
                                const txt = card.innerText || '';
                                if (txt.length > 50 && (txt.includes('Thích') || txt.includes('Like') || txt.includes('Chia sẻ') || txt.includes('Share'))) {
                                    break;
                                }
                                card = card.parentElement;
                            }
                        }

                        if (!card || seenCards.has(card)) continue;
                        seenCards.add(card);

                        // Tìm link bài viết (permalink, posts, photo, videos, watch, story)
                        const links = Array.from(card.querySelectorAll('a')).map(a => a.href).filter(Boolean);
                        let postUrl = links.find(h => 
                            (h.includes('/posts/') || h.includes('/videos/') || h.includes('story_fbid') || 
                             h.includes('/permalink/') || h.includes('/photo') || (h.includes('/watch') && !h.includes('/hashtag/'))) &&
                            !h.includes('/stories/') && !h.includes('/story.php') && !h.includes('/hashtag/') &&
                            !h.includes('/latest/inbox') && !h.includes('/ad_center') && !h.includes('business.facebook.com')
                        );

                        // Nếu chưa thấy, tìm link timestamp có cấu trúc bài viết thực thụ
                        if (!postUrl) {
                            const timeLink = card.querySelector('a[role="link"][tabindex="0"]');
                            if (timeLink && timeLink.href && (timeLink.href.includes('/posts/') || timeLink.href.includes('/photo') || timeLink.href.includes('/permalink/') || timeLink.href.includes('/videos/') || timeLink.href.includes('fbid=') || timeLink.href.includes('/reel/'))) {
                                postUrl = timeLink.href;
                            }
                        }

                        // Chỉ lấy phần nội dung bài gốc; không ghép bình luận hay nút hành động.
                        const message = card.querySelector('[data-ad-preview="message"], [data-ad-comet-preview="message"]');
                        if (!message) continue;
                        const cleanText = (message.innerText || '').replace(/\\s+/g, ' ').trim();
                        if (cleanText.length < 15) continue;

                        const author = card.querySelector('h2 a, h3 a')?.innerText?.trim() || '';
                        const postedAt = card.querySelector('time')?.getAttribute('datetime') || '';

                        // Tìm ảnh đính kèm bài viết nếu có (cho Gemini Multimodal Vision)
                        const img = card.querySelector('img[src*="scontent"], img[src*="fbcdn"]');
                        const imgUrl = img ? img.src : '';

                        results.push({
                            url: postUrl ? postUrl.split('?')[0] : '',
                            fullUrl: postUrl || '',
                            content: cleanText.slice(0, 400),
                            author,
                            posted_at: postedAt,
                            image_url: imgUrl
                        });
                    }
                    return results;
                }""")

                for item in extracted:
                    if len(posts) >= max_posts:
                        break
                    raw_url = item.get("fullUrl") or item.get("url") or ""
                    p_url = BrowserEngine.clean_facebook_url(raw_url)
                    if not BrowserEngine.is_valid_post_url(p_url):
                        continue

                    if p_url in seen_urls:
                        continue
                    seen_urls.add(p_url)

                    # Lọc nghiêm ngặt: Chỉ cmt bài viết tiếng Việt của người Việt Nam
                    if not is_vietnamese_text(item.get("content", "")):
                        continue

                    # BẮT BUỘC: Bài viết phải chung chủ đề hoặc liên quan tới phim ảnh (dù nhẹ)
                    if not is_movie_related(item.get("content", "")):
                        continue

                    # Né các trang/kênh đối thủ bị chặn (chợ phim, tô phim, sofaflix...)
                    if is_blocked_post(url=p_url, content=item.get("content", "")):
                        continue

                    if not is_post_already_commented(p_url):
                        posts.append({
                            "url": p_url,
                            "content": item["content"],
                            "author": item.get("author", ""),
                            "posted_at": item.get("posted_at", ""),
                            "image_url": item.get("image_url", ""),
                            "source": "Newsfeed"
                        })

                if len(posts) >= max_posts:
                    break
        except Exception as e:
            try:
                print("Lỗi khi quét Newsfeed:", str(e))
            except UnicodeEncodeError:
                pass
            raise

        return posts

    def human_type(self, locator, text):
        """Gõ chữ mô phỏng hành vi người thật với độ trễ biến thiên an toàn"""
        for char in text:
            self.page.keyboard.type(char, delay=random.randint(25, 60))
            if random.random() < 0.05:
                # Thỉnh thoảng khựng lại 0.15 - 0.3s như người đang suy nghĩ
                time.sleep(random.uniform(0.15, 0.3))

    def comment_on_post(self, post_url, comment_text, fanpage_name="", image_path="", dry_run=False):
        """Thực hiện bình luận vào bài viết chỉ định"""
        if not BrowserEngine.is_valid_post_url(post_url):
            return False, "URL bài viết Facebook không hợp lệ"
        if not self.page:
            self.start()

        try:
            # 1. Điều hướng đến bài viết nếu có link cụ thể và hợp lệ
            self.page.goto(post_url, timeout=45000)
            time.sleep(random.uniform(3, 4.5))
            reason = checkpoint_reason(self.page)
            if reason:
                return False, f"CHECKPOINT_DETECTED: {reason}"

            # Cuộn nhẹ trang như người đang đọc
            self.page.evaluate(f"window.scrollBy(0, {random.randint(200, 450)})")
            time.sleep(random.uniform(1.5, 2.5))

            # Thả Like nhẹ như người dùng thật (Warm-up Like chống bot detection)
            auto_like = get_setting("auto_like_enabled", "0") == "1"
            if auto_like and not dry_run:
                try:
                    like_btn = self.page.locator('div[aria-label="Thích"], div[aria-label="Like"], div[role="button"]:has-text("Thích")').first
                    if like_btn.count() > 0 and like_btn.is_visible():
                        like_btn.click()
                        time.sleep(random.uniform(1.2, 2.0))
                except Exception:
                    pass

            # Nếu chưa thấy ô nhập ngay, thử click nút 'Bình luận' trên bài viết để kích hoạt ô nhập
            try:
                cmt_trigger = self.page.locator('div[role="button"]:has-text("Bình luận"), div[aria-label*="Để lại bình luận"], div[aria-label*="Bình luận về bài viết"], div[aria-label*="Comment on"]').first
                if cmt_trigger.count() > 0 and cmt_trigger.is_visible():
                    cmt_trigger.click()
                    time.sleep(1.5)
            except Exception:
                pass

            # Tìm ô bình luận trên Facebook (chỉ tìm thẻ nhập text, tuyệt đối không nhầm sang comment cũ)
            comment_selectors = [
                'div[role="textbox"][contenteditable="true"]',
                'div[contenteditable="true"][aria-label*="Bình luận"]',
                'div[contenteditable="true"][aria-label*="Viết"]',
                'div[contenteditable="true"][aria-label*="Comment"]',
                'div[role="textbox"][aria-label*="Bình luận"]',
                'div[role="textbox"][aria-label*="Comment"]',
                'form div[role="textbox"]',
                'div[role="textbox"]'
            ]

            input_box = None
            for sel in comment_selectors:
                loc = self.page.locator(sel).first
                if loc.count() > 0 and loc.is_visible():
                    input_box = loc
                    break

            if not input_box:
                return False, "Không tìm thấy ô nhập bình luận trên bài viết này"

            # Di chuột và click vào ô nhập để kích hoạt con trỏ (force=True tránh bị lớp phủ cản)
            try:
                input_box.click(timeout=6000, force=True)
            except Exception:
                try:
                    input_box.focus()
                except Exception:
                    pass
            time.sleep(random.uniform(1.0, 1.8))

            attachment_error = attach_comment_image(input_box, self.page, image_path, "facebook")
            if attachment_error:
                return False, attachment_error
            if not comment_text.strip() and not image_path:
                return False, "Nội dung bình luận trống"
            # Gõ nội dung bình luận mô phỏng người thật
            if comment_text.strip():
                input_box.click(timeout=6000, force=True)
                self.human_type(input_box, comment_text)
                if comment_text.strip() not in input_box.inner_text():
                    return False, "Chữ chưa nằm trong khung bình luận Facebook; chưa gửi"
            time.sleep(random.uniform(1.5, 2.5))

            if dry_run:
                return True, "Đã kiểm tra ảnh xem trước trong khung bình luận Facebook; chưa gửi"

            # Nhấn Enter để gửi bình luận
            self.page.keyboard.press("Enter")
            time.sleep(random.uniform(3, 4.5))

            if not comment_text.strip():
                return False, "Chưa xác nhận được bình luận chỉ có ảnh; kiểm tra bài viết thủ công"
            return confirm_comment_visible(self.page, post_url, comment_text, "facebook", require_image=bool(image_path))

        except Exception as e:
            return False, f"Lỗi thao tác: {str(e)}"

    def reply_to_comment_on_post(self, post_url, comment_text):
        """Ưu tiên trả lời (Reply) trực tiếp vào bình luận của người hỏi để bắn thông báo chuông"""
        if not BrowserEngine.is_valid_post_url(post_url):
            return False, "URL bài viết Facebook không hợp lệ"
        if not self.page:
            self.start()

        try:
            self.page.goto(post_url, timeout=45000)
            time.sleep(random.uniform(3, 5))
            reason = checkpoint_reason(self.page)
            if reason:
                return False, f"CHECKPOINT_DETECTED: {reason}"

            # Cuộn xuống phần bình luận
            self.page.evaluate(f"window.scrollBy(0, {random.randint(300, 550)})")
            time.sleep(random.uniform(2, 3))

            # Tìm nút "Phản hồi" hoặc "Reply" của bình luận đầu tiên
            reply_buttons = self.page.locator('div[role="button"]:has-text("Phản hồi"), div[role="button"]:has-text("Reply")').all()
            if reply_buttons and len(reply_buttons) > 0:
                # Chọn nút phản hồi đầu tiên
                target_btn = reply_buttons[0]
                target_btn.click()
                time.sleep(random.uniform(1.2, 2.0))

                # Tìm ô nhập reply vừa mở
                reply_input = self.page.locator('div[role="textbox"][contenteditable="true"]').last
                if reply_input.count() > 0:
                    reply_input.click()
                    time.sleep(1)
                    self.human_type(reply_input, comment_text)
                    time.sleep(random.uniform(1.2, 2.0))
                    self.page.keyboard.press("Enter")
                    time.sleep(random.uniform(3, 4))
                    return confirm_comment_visible(self.page, post_url, comment_text, "facebook")

            # Nếu bài chưa có cmt để reply, tự động fallback sang bình luận trực tiếp bài viết
            return self.comment_on_post(post_url, comment_text)

        except Exception as e:
            # The reply might have been submitted already. Never retry blindly.
            return False, f"Không xác nhận được trả lời: {e}; cần kiểm tra thủ công"

    def extract_single_post_content(self, post_url):
        """Mở 1 link bài viết cụ thể và trích xuất nội dung bài viết kèm ảnh (nếu có)"""
        if not BrowserEngine.is_valid_post_url(post_url):
            return {"content": "", "image_url": "", "error": "URL bài viết không hợp lệ"}
        if not self.page:
            self.start()

        try:
            self.page.goto(post_url, timeout=45000)
            time.sleep(random.uniform(3, 5))
            reason = checkpoint_reason(self.page)
            if reason:
                raise RuntimeError(f"CHECKPOINT_DETECTED: {reason}")

            img_url = ""
            try:
                for img in self.page.locator('div[role="article"] img, div[data-ad-preview] img').all():
                    src = img.get_attribute("src") or ""
                    if "scontent" in src or "fbcdn" in src:
                        img_url = src
                        break
            except Exception:
                pass

            # Tìm nội dung bài viết
            selectors = [
                'div[role="article"] [data-ad-preview="message"]',
                'div[role="article"] [data-ad-comet-preview="message"]',
                'div[data-ad-preview="message"]',
                'div[data-ad-comet-preview="message"]',
            ]
            for sel in selectors:
                loc = self.page.locator(sel).first
                if loc.count() > 0:
                    text = loc.inner_text().strip()
                    if len(text) > 15:
                        return {"content": text[:500], "image_url": img_url}

            return {"content": "", "image_url": img_url, "error": "Không xác định được nội dung bài viết"}
        except Exception as e:
            if "CHECKPOINT_DETECTED" in str(e):
                raise
            return {"content": "", "image_url": "", "error": str(e)}

    def run_warmup(self, duration_sec=60):
        """Mô phỏng người thật lướt xem tin tức 60s để làm ấm session (Pre-Action Warm-Up)"""
        if not self.page:
            self.start()
        try:
            self.page.goto("https://www.facebook.com", timeout=30000)
            time.sleep(3)
            start = time.time()
            while time.time() - start < duration_sec:
                scroll_y = random.randint(300, 600)
                self.page.evaluate(f"window.scrollBy(0, {scroll_y})")
                time.sleep(random.uniform(3.5, 7.0))
                if random.random() < 0.3:
                    self.page.evaluate("window.scrollBy(0, -200)")
                    time.sleep(random.uniform(2.0, 4.0))
            return True
        except Exception:
            return False

    def switch_to_fanpage(self, page_name=""):
        """Hỗ trợ tự động chuyển đổi sang Profile Fanpage (New Page Experience) siêu tốc & không bao giờ bị treo"""
        if not self.page:
            self.start()

        if not page_name:
            return False, "Chưa chọn Fanpage"

        try:
            # 1. Đảm bảo đang ở trang Facebook
            current_url = self.page.url
            if "facebook.com" not in current_url:
                self.page.goto("https://www.facebook.com", timeout=25000, wait_until="domcontentloaded")
                time.sleep(2)

            # 2. Page mode đặt tên Page trong khung soạn, không nhất thiết trong header.
            is_already = self.page.evaluate("""(name) => {
                const composer = [...document.querySelectorAll('[role="region"][aria-label="Tạo bài viết"], [role="region"][aria-label="Create post"]')]
                    .some(el => el.innerText.toLowerCase().includes(name.toLowerCase()));
                const dashboard = document.body.innerText.includes('Bảng điều khiển dành cho doanh nghiệp') ||
                    document.body.innerText.includes('Professional dashboard');
                return composer && dashboard;
            }""", page_name)
            if is_already:
                return True, f"Hiện tại đã là Fanpage {page_name}"

            # 3. Click vào Avatar góc trên cùng bên phải theo tọa độ hình học (100% trúng đích mọi giao diện)
            clicked = self.page.evaluate("""() => {
                const triggers = Array.from(document.querySelectorAll('[aria-label*="cá nhân"], [aria-label*="profile"], [aria-label*="Tài khoản"], [role="navigation"] [role="button"], [role="banner"] [role="button"], svg image'));
                for (const el of triggers) {
                    const rect = el.getBoundingClientRect();
                    if (rect.right > window.innerWidth - 160 && rect.top < 85 && rect.width > 15 && rect.height > 15) {
                        let clickTarget = el;
                        if (el.tagName === 'image') {
                            clickTarget = el.closest('div[role="button"]') || el.parentElement;
                        }
                        clickTarget.click();
                        return true;
                    }
                }
                return false;
            }""")

            time.sleep(2.5)

            # 4. Tìm và click trực tiếp vào Fanpage trong menu vừa hiện
            switched = self.page.evaluate("""(name) => {
                const elements = Array.from(document.querySelectorAll('div[role="dialog"] *, div[role="menu"] *, [role="navigation"] *'));
                for (const el of elements) {
                    if (el.children.length === 0 && el.textContent.trim().toLowerCase() === name.toLowerCase()) {
                        let cur = el;
                        while (cur && cur.getAttribute('role') !== 'button' && cur.tagName !== 'A' && cur.parentElement) {
                            cur = cur.parentElement;
                            if (cur && (cur.getAttribute('role') === 'button' || cur.tagName === 'A')) break;
                        }
                        if (cur) { cur.click(); return true; }
                        el.click();
                        return true;
                    }
                }
                return false;
            }""", page_name)

            if switched:
                time.sleep(4)
                confirmed = self.page.evaluate("""(name) => {
                    const header = document.querySelector('header, div[role="banner"], [role="navigation"]');
                    return !!header && header.innerText.toLowerCase().includes(name.toLowerCase());
                }""", page_name)
                return (True, f"Đã chuyển sang Fanpage: {page_name}") if confirmed else (False, "Chưa xác nhận được Fanpage đang dùng")

            # 5. Nếu chưa thấy, thử click 'Xem tất cả trang cá nhân'
            self.page.evaluate("""() => {
                const btns = Array.from(document.querySelectorAll('div[role="dialog"] [role="button"], div[role="menu"] [role="button"]'));
                for (const b of btns) {
                    const t = b.innerText.toLowerCase();
                    if (t.includes("xem tất cả") || t.includes("see all")) {
                        b.click();
                        return true;
                    }
                }
                return false;
            }""")

            time.sleep(2)
            self.page.evaluate("""(name) => {
                const elements = Array.from(document.querySelectorAll('div[role="dialog"] *, div[role="menu"] *'));
                for (const el of elements) {
                    if (el.children.length === 0 && el.textContent.trim().toLowerCase() === name.toLowerCase()) {
                        let cur = el;
                        while (cur && cur.getAttribute('role') !== 'button' && cur.tagName !== 'A' && cur.parentElement) {
                            cur = cur.parentElement;
                            if (cur && (cur.getAttribute('role') === 'button' || cur.tagName === 'A')) break;
                        }
                        if (cur) { cur.click(); return true; }
                        el.click();
                        return true;
                    }
                }
                return false;
            }""", page_name)

            time.sleep(3)
            confirmed = self.page.evaluate("""(name) => {
                const header = document.querySelector('header, div[role="banner"], [role="navigation"]');
                return !!header && header.innerText.toLowerCase().includes(name.toLowerCase());
            }""", page_name)
            return (True, f"Đã chuyển sang Fanpage: {page_name}") if confirmed else (False, "Chưa xác nhận được Fanpage đang dùng")
        except Exception as e:
            print("Lỗi chuyển Fanpage:", str(e))
            return False, str(e)

    def publish_post(self, caption, image_path, fanpage_name, fanpage_url, dry_run=False):
        """Publish once to a configured Facebook Page; never retry a click."""
        image_paths = normalize_image_paths(image_path)
        if not caption or not image_paths:
            return False, "Thiếu caption hoặc ảnh để đăng", ""
        parsed = urllib.parse.urlparse(fanpage_url or "")
        if parsed.scheme != "https" or parsed.hostname not in {"facebook.com", "www.facebook.com"} or parsed.path in {"", "/"}:
            return False, "Chưa có URL Fanpage hợp lệ; hãy quét và chọn Fanpage trước", ""
        submitted = False
        try:
            switched, message = self.switch_to_fanpage(fanpage_name)
            if not switched:
                return False, message, ""
            self.page.goto(fanpage_url, wait_until="domcontentloaded", timeout=20000)
            reason = checkpoint_reason(self.page)
            if reason:
                return False, f"CHECKPOINT_DETECTED: {reason}", ""
            composer = self.page.locator(
                '[aria-label*="Viết bài"], [aria-label*="Write a post"], '
                '[role="button"]:has-text("Bạn đang nghĩ gì"), '
                '[role="button"]:has-text("Write something")'
            ).first
            if composer.count() == 0:
                return False, "Không tìm thấy trình soạn bài của Fanpage", ""
            composer.click(timeout=7000)
            dialog = self.page.locator('[role="dialog"]').last
            editor = dialog.locator('[contenteditable="true"][role="textbox"], [contenteditable="true"][data-lexical-editor="true"]').first
            editor.wait_for(timeout=8000)
            editor.fill(caption)
            file_input = dialog.locator('input[type="file"]').first
            if file_input.count() == 0:
                photo_button = dialog.get_by_role("button", name="Ảnh/video").or_(
                    dialog.get_by_role("button", name="Photo/video")
                ).first
                if photo_button.count() > 0:
                    photo_button.click(timeout=5000)
                file_input = dialog.locator('input[type="file"]').first
            if file_input.count() == 0:
                return False, "Không tìm thấy nút đính kèm ảnh trong trình soạn Fanpage", ""
            image_count = dialog.locator("img").count()
            file_input.set_input_files(list(image_paths))
            try:
                self.page.wait_for_function(
                    "([count, needed]) => [...document.querySelectorAll('[role=dialog]')].at(-1)?.querySelectorAll('img').length >= count + needed",
                    arg=[image_count, len(image_paths)], timeout=15000,
                )
            except Exception:
                return False, "Chưa xác nhận được ảnh đã gắn vào bài Facebook", ""
            if caption not in editor.inner_text():
                return False, "Caption chưa có trong trình soạn Facebook", ""
            post_button = dialog.get_by_role("button", name="Đăng", exact=True)
            if post_button.count() == 0:
                post_button = dialog.get_by_role("button", name="Post", exact=True)
            if post_button.count() == 0 or not post_button.is_enabled():
                return False, "Nút đăng Fanpage chưa sẵn sàng", ""
            if dry_run:
                return True, "Đã kiểm tra khung soạn Facebook và ảnh xem trước; chưa đăng", ""
            submitted = True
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
                detail = click_error or "khung soạn vẫn mở"
                return False, f"Chưa xác nhận được bài đăng Facebook ({detail}); kiểm tra thủ công, không tự gửi lại", ""
            self.page.wait_for_timeout(2500)
            for attempt in range(5):
                self.page.goto(fanpage_url, wait_until="domcontentloaded", timeout=20000)
                reason = checkpoint_reason(self.page)
                if reason:
                    return False, f"CHECKPOINT_DETECTED: {reason}", ""
                try:
                    self.page.locator('[role="feed"], [role="main"]').first.wait_for(timeout=5000)
                    body = " ".join(self.page.locator("body").inner_text(timeout=8000).split())
                    if " ".join(caption.split()) in body:
                        return True, "Đã xác nhận bài đăng trên Fanpage", fanpage_url
                except Exception:
                    pass
                if attempt < 4:
                    time.sleep(6)
            return False, "Chưa xác nhận được bài đăng Facebook trên Fanpage; hãy kiểm tra thủ công, không tự gửi lại", ""
        except Exception as exc:
            reason = checkpoint_reason(self.page) if self.page else ""
            if reason:
                return False, f"CHECKPOINT_DETECTED: {reason}", ""
            if submitted:
                return False, "Chưa xác nhận được bài đăng Facebook; hãy kiểm tra thủ công, không tự gửi lại", ""
            return False, f"Không hoàn tất soạn bài Facebook: {exc}", ""

    def scan_managed_fanpages(self):
        """Tự động quét danh sách các Fanpage mà tài khoản đang quản lý trên Facebook"""
        if not self.page:
            self.start()

        pages = []
        try:
            self.page.goto("https://www.facebook.com/pages/?category=your_pages", timeout=35000)
            time.sleep(4)

            # Lấy danh sách thẻ link đại diện cho các Fanpage của bạn
            links = self.page.locator('div[role="main"] a[role="link"]').all()
            found_names = set()
            for l in links:
                href = l.get_attribute("href") or ""
                text = l.inner_text().strip()
                if "/" in href and len(text) > 1 and text not in ["Trang chủ", "Home", "Video", "Nhóm", "Groups"]:
                    if any(skip in href.lower() for skip in ["inbox", "ad_center", "business", "settings", "notifications"]):
                        continue
                    lines = [line.strip() for line in text.split("\n") if line.strip()]
                    if lines and lines[0] not in found_names and len(lines[0]) < 60:
                        page_name = lines[0]
                        clean_url = BrowserEngine.clean_managed_page_url(href)
                        if not clean_url:
                            continue
                        found_names.add(page_name)
                        pages.append({"name": page_name, "url": clean_url})
        except Exception as e:
            print("Lỗi quét Fanpage:", str(e))
        return pages

    def scan_group_posts(self, group_url, max_posts=6):
        """Quét các bài viết mới nhất trong Hội Nhóm Facebook (Group)"""
        max_posts = max(1, min(int(max_posts), 6))
        posts = []
        try:
            parsed = urllib.parse.urlparse(group_url or "")
            if parsed.scheme != "https" or parsed.hostname not in {"facebook.com", "www.facebook.com"} or not parsed.path.startswith("/groups/"):
                raise ValueError("URL nhóm Facebook không hợp lệ")
            remaining = claim_scan_slot("facebook")
            if remaining:
                raise RuntimeError(f"Hãy đợi {remaining // 60 + 1} phút trước lượt quét Facebook tiếp theo")
            if not self.page:
                self.start()
            response = self.page.goto(group_url, wait_until="domcontentloaded", timeout=30000)
            if response and response.status in {403, 429}:
                raise RuntimeError(f"CHECKPOINT_DETECTED: Facebook giới hạn truy cập (HTTP {response.status})")
            time.sleep(1.5)
            reason = checkpoint_reason(self.page)
            if reason:
                raise RuntimeError(f"CHECKPOINT_DETECTED: {reason}")

            self.page.evaluate("window.scrollBy(0, 600)")
            time.sleep(1.0)
            reason = checkpoint_reason(self.page)
            if reason:
                raise RuntimeError(f"CHECKPOINT_DETECTED: {reason}")

            articles = self.page.locator('div[role="feed"] > div, div[role="article"]').all()
            for article in articles:
                if len(posts) >= max_posts:
                    break

                message = article.locator('[data-ad-preview="message"], [data-ad-comet-preview="message"]').first
                if message.count() == 0:
                    continue
                text = message.inner_text().strip()
                if len(text) < 25:
                    continue

                lines = [l.strip() for l in text.split("\n") if l.strip()]
                filtered_lines = [l for l in lines if l not in ["Thích", "Bình luận", "Chia sẻ", "Gửi", "Like", "Comment", "Share"]]
                clean_text = " ".join(filtered_lines[:10])

                post_url = ""
                links = article.locator("a").all()
                for link in links:
                    href = link.get_attribute("href") or ""
                    if "/posts/" in href or "/permalink/" in href:
                        post_url = href.split("?")[0]
                        if not post_url.startswith("http"):
                            post_url = "https://www.facebook.com" + post_url
                        break

                if not BrowserEngine.is_valid_post_url(post_url):
                    continue

                if not is_vietnamese_text(clean_text):
                    continue

                # BẮT BUỘC: Bài viết Group phải liên quan tới phim ảnh (dù nhẹ)
                if not is_movie_related(clean_text):
                    continue

                if is_blocked_post(url=post_url, content=clean_text):
                    continue

                if not is_post_already_commented(post_url):
                    posts.append({
                        "url": post_url,
                        "content": clean_text[:400],
                        "source": "Group"
                    })
        except Exception as e:
            print("Lỗi quét Group:", str(e))
            raise
        return posts

