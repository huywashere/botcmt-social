# Facebook, Threads & X Auto Commenter

Ứng dụng desktop dùng Playwright để quét bài viết và chuẩn bị bình luận cho Facebook, Threads và X. Gemini tạo bình luận theo ngữ cảnh; bình luận tự động cần API key hợp lệ. Lịch tự đăng bài dùng caption mẫu và không cần Gemini.

Kết quả gửi chỉ được ghi là **Đã gửi** khi tải lại bài và tìm thấy đúng nội dung bình luận. Nếu chưa xác nhận được, log ghi **Cần kiểm tra** và bot dừng để tránh gửi trùng. Khi gặp trang đăng nhập hoặc xác minh, bot dừng để người dùng xử lý trong trình duyệt; ứng dụng không bảo đảm tránh checkpoint.

---

## 🌟 Tính Năng Nổi Bật

1. **🧵 Threads Auto Bot - Tự Động Cào Chủ Đề Phim & Bình Luận Thông Minh**:
   - Tự động cào các bài thảo luận về phim ảnh mới nhất trên Threads (từ khóa: *phim, review phim, web phim, netflix, cày phim, mọt phim, phim bộ*).
   - Gemini AI đọc ngữ cảnh từng bài và viết câu trả lời dí dỏm, khéo léo giới thiệu thương hiệu `flexphim chấm top`.
   - Lưu trữ phiên đăng nhập Threads độc lập trong thư mục `threads_user_data/` (không ảnh hưởng Facebook).
   - Nút **"Đăng nhập Threads"** mở Chrome thật để bạn đăng nhập tài khoản một lần vĩnh viễn.

2. **⚡ Facebook Page Auto Commenter**:
   - Tự động nhận diện và chuyển đổi ngữ cảnh bình luận dưới danh nghĩa **Fanpage** (Meta New Pages Experience).
   - Quét Newsfeed, Groups hoặc danh sách URL chỉ định.
   - Quét bài theo URL thật; bỏ qua bài không lấy được nội dung gốc rõ ràng.

3. **Công nghệ AI Gemini 2.5 Flash**:
   - Tự đọc nội dung bài viết và hình ảnh poster phim (Multimodal Vision).
   - Tự động sinh câu bình luận ngắn gọn, tự nhiên như người dùng mạng xã hội thực thụ (tối đa 25-30 từ).
   - Khéo léo nhắc đến thương hiệu: `qua Flex Phim thử đi nè => flexphim chấm top`.

4. **Điều phối và theo dõi**:
   - **Playwright Chromium**: Chạy trình duyệt theo từng phiên đăng nhập riêng.
   - **Jitter Delay (~2 phút/bài)**: Khoảng chờ 110s - 130s giữa các bài viết với đồng hồ đếm ngược trực tiếp.
   - **Gõ phím ngẫu nhiên (Human Typing)**: Mô phỏng tốc độ gõ phím của người thật.
   - **Thông báo Telegram Bot**: Gửi thông báo tức thì về điện thoại kèm trích đoạn bài viết, nội dung bình luận và link bài.
   - **Xuất báo cáo Excel/CSV**: Xuất lịch sử bình luận Facebook và Threads với mã hóa tiếng Việt chuẩn `utf-8-sig`.

---

## 🛠️ Cấu Trúc Dự Án

```
c:\bot-cmt fb\
├── main.py                     # Khởi chạy ứng dụng Desktop (PyWebView)
├── run.bat                     # File kích hoạt nhanh bằng 1 click trên Windows
├── requirements.txt            # Danh sách thư viện Python cần thiết
├── core/
│   ├── db.py                   # Quản lý cơ sở dữ liệu SQLite
│   ├── ai_engine.py            # Kết nối Google Gemini API & Phân giải Spintax
│   ├── browser_engine.py       # Tự động hóa Playwright Chromium Stealth
│   └── bot_worker.py           # Điều phối lịch trình quét và bình luận ngẫu nhiên
└── web/                        # Giao diện người dùng Desktop (Tailwind CSS)
    ├── index.html              # Khung giao diện chính
    └── js/
        └── app.js              # Xử lý logic giao diện và kết nối API
```

---

## 🚀 Hướng Dẫn Sử Dụng

### Bước 1: Khởi động phần mềm
- Nhấp đúp **Social Comment Bot** trên Desktop để mở `SocialCommentBot.exe` không có cửa sổ terminal; có thể ghim file `.exe` hoặc icon cửa sổ đang mở lên taskbar. Bấm lần nữa sẽ đưa cửa sổ đang chạy lên trước. File `.exe` và mã nguồn dùng chung `bot_database.db` cùng các thư mục phiên đăng nhập trong thư mục dự án. File `run.bat` dành cho lúc cần xem lỗi trực tiếp trong terminal. Nếu khởi động thất bại, xem `bot_startup_error.log` trong thư mục dự án.

### Bước 2: Đăng nhập Facebook
- Vào tab **Tài khoản & Page** -> Bấm **"Mở trình duyệt đăng nhập Facebook"**.
- Trình duyệt Chrome sẽ mở ra để bạn đăng nhập tài khoản sở hữu Fanpage và xác thực 2FA.
- Sau khi đăng nhập xong, bạn có thể đóng trình duyệt; phiên đăng nhập đã được tự động lưu.

### Bước 3: Cấu hình AI & Kịch bản
- Vào tab **Cài đặt và giới hạn** -> Nhập **Google Gemini API Key** tại [aistudio.google.com](https://aistudio.google.com).
- Vào tab **Soạn bài & Kịch bản** -> Nhập chủ đề, giọng văn và từ khóa mong muốn.

### Bước 4: Chạy bình luận

- Chế độ quét thận trọng: Facebook chỉ đọc phần feed ban đầu và tối đa hai lần cuộn thêm; Threads mở một trang tìm kiếm và cuộn thêm tối đa một lần. Bot nghỉ ít nhất 10 phút giữa các lượt, và tăng thời gian nghỉ khi liên tiếp không có bình luận phù hợp. Nếu trang báo giới hạn truy cập, yêu cầu xác minh hoặc quét lỗi, bot dừng để kiểm tra thủ công.
- Khi nâng cấp từ cấu hình cũ, bot lưu các giá trị quét trước đó dưới tên `scan_safety_previous_*`, rồi tắt tự Like, chuyển Page tự động, lướt thêm trước khi bình luận và quét thêm bảng tin Threads. Không có cấu hình nào bảo đảm tránh checkpoint; hãy dùng nút **Quét thử** để kiểm tra chất lượng dữ liệu trước khi bật tự động.

- Trong tab **Soạn bài & Kịch bản AI**, tải một ảnh ở mục **Ảnh dùng cho bình luận**. Ảnh này sẽ được đính kèm vào mọi bình luận thủ công và tự động trên Facebook, Threads và X cho tới khi bạn thay ảnh hoặc bấm **Bỏ ảnh**. Hỗ trợ PNG/JPG/WebP tối đa 8 MB; ảnh được lưu cục bộ trong `comment_images/`.
- Bot kiểm tra ảnh đọc được trước khi lưu; khi thay hoặc bỏ ảnh, bot xóa file ảnh cũ đã chọn và dọn file ảnh cũ do bot tạo. Bấm **Kiểm tra ảnh, không gửi** ở bài đã chọn để thử khung bình luận mà không thả Like hoặc gửi.
- Bình luận thủ công có thể chỉ có ảnh. Nếu sau khi gửi không xác nhận được kết quả, bot đánh dấu **Cần kiểm tra** và không tự gửi lại bài đó.
- Vào tab **Newsfeed**:
  - Chọn tần suất quét (tối thiểu `10 phút`).
  - Bấm **"Quét thử - chưa gửi"** để xem trước AI sinh bình luận thế nào.
  - Bật **Tự gửi bình luận FB** nếu muốn bot gửi bình luận phù hợp mà không chờ duyệt, rồi bấm **Bật tự bình luận**. Khi tắt công tắc này, bot chỉ đưa bình luận vào hàng chờ duyệt. Bình luận tự động cần khóa Gemini, Fanpage có URL hợp lệ và phiên Facebook đã đăng nhập.

### Đăng một bài Threads từ FlexPhim

- Tab Threads cho phép thêm nhiều tài khoản. Chọn một tài khoản rồi bấm **Đăng nhập Threads**; mỗi tài khoản có profile trình duyệt, giới hạn ngày, thời gian nghỉ quét và trạng thái xác minh riêng. Bấm **Chạy tất cả** để chạy các worker đồng thời; mặc định worker chỉ tạo đề xuất chờ duyệt. Đóng cửa sổ Chrome đăng nhập của tài khoản đó trước khi quét. Nút đăng một bài Threads dùng tài khoản đang chọn; lịch đăng phim hot cho phép chọn nhiều tài khoản.
- Đăng nhập Threads, đóng cửa sổ Chrome đăng nhập và bấm **Kiểm tra đăng nhập**.
- Trong tab Threads, bấm **Chụp phim & đăng Threads**. Mỗi lần bấm chỉ xử lý một phim bằng tài khoản đang chọn. Bấm **Chụp thử PC/mobile · không đăng** để xem hai ảnh WebP và caption trước khi dùng chức năng đăng.
- Bot đọc bảng phim xem nhiều của FlexPhim, chụp trang chi tiết ở kích thước PC/mobile, viết caption Gen Z nhẹ giới thiệu web phim mà không ghi tên hoặc link web, rồi đưa cả hai ảnh vào khung soạn Threads.
- Kết quả và phim đã chọn được lưu để tránh đăng trùng. Nếu kết quả đăng chưa xác nhận được, hãy kiểm tra trang cá nhân Threads; bot không tự gửi lại bài đó.

### Đăng phim đang hot lên Facebook Page, Threads và X

- Trong tab **Newsfeed**, mở **Tự đăng bài Facebook Page** để xem trước hai ảnh và caption, đăng một bài, hoặc hẹn lịch Facebook. Khi lịch đa nền tảng đã bật, nút bật Facebook thêm Page vào lịch đang chạy; nút dừng chỉ gỡ Facebook khỏi lịch.
- Page dạng `profile.php` phải có tham số `id`, ví dụ `https://www.facebook.com/profile.php?id=123`; bot giữ tham số này khi quét Page và báo lỗi ngay nếu bạn thêm/chọn URL thiếu ID. Cần đăng nhập lại và xử lý xác minh Facebook thủ công nếu phiên bị giữ.
- Lịch tự đăng dùng caption mẫu giới thiệu web phim, không cần khóa Gemini; khóa Gemini vẫn cần cho bình luận tự động theo ngữ cảnh.
- Trong tab Threads, chọn các nền tảng rồi bấm **Chọn phim hot & đăng 1 lượt** để đăng một lần. Hoặc chọn giờ, tích các tài khoản Threads cần đăng rồi bấm **Bật lịch tự đăng**. Lịch mặc định tắt, tối đa một phim mỗi ngày và tiếp tục sau khi mở lại ứng dụng nếu đã được bật. Nút **Dừng lịch** ngừng các lượt tiếp theo; lượt đang xử lý sẽ hoàn tất hoặc dừng ở trạng thái cần kiểm tra.
- Mỗi tài khoản Threads phải được thêm và đăng nhập riêng trong tab Threads. Lịch ghi kết quả riêng cho từng tài khoản đã chọn, xử lý lần lượt và không tự gửi lại bài chưa xác nhận. Nếu ứng dụng bị ngắt giữa lúc đăng, lịch dừng để kiểm tra thủ công.
- Bot kiểm tra trước mọi phiên đăng nhập đã chọn. Với Facebook, cần chọn Fanpage có URL thật trong tab Tài khoản & Page.
- Nguồn xếp hạng là bảng `top-viewed` của FlexPhim; bot chọn phim có trang chi tiết chụp được, chụp giao diện PC và mobile, tự nén hai ảnh sang WebP trong `social_post_images/`, rồi viết caption ngắn giới thiệu web phim và nhắc tên phim như một ví dụ.
- Sau khi tất cả nền tảng đã chọn xác nhận đăng thành công, bot tự xóa hai ảnh chụp tạm. Nếu có kết quả cần kiểm tra, bot giữ ảnh để đối chiếu. Nút đăng một bài Threads cũng tự xóa ảnh tạm sau khi đăng thành công.
- Bấm **Kiểm tra khung soạn, không đăng** để thử hai ảnh WebP trên những nền tảng đã chọn. Nếu một lượt đăng dở dang, từng nền tảng hiện trạng thái riêng: mở trang gốc kiểm tra, chọn **Đã đăng** hoặc **Chưa đăng**, sau đó bấm **Tiếp tục phần chưa gửi**. Bot không tự gửi lại lượt chưa xác nhận.
- Bot ghi kết quả riêng cho từng nền tảng, không tự thử lại nếu chưa xác nhận được bài đã lên. Nếu FlexPhim tạm thời không trả bảng xếp hạng, tác vụ dừng mà không đăng bài.
- Caption giới thiệu web phim được tạo từ mẫu ngắn theo phim đã chọn; không cần khóa Gemini hay mô tả cốt truyện. Caption không chứa tên hoặc link web. Sau khi bấm đăng Threads, bot kiểm tra trang cá nhân nhiều lượt; khi chưa thấy bài, trạng thái là **Cần kiểm tra**, giữ ảnh và tắt lịch tự đăng cho tới khi bạn đối chiếu thủ công.

### Tải ảnh để bình luận

- Ở khung bình luận thủ công của Facebook, Threads hoặc X, chọn **Ảnh bình luận**. Ảnh xem trước và trạng thái xuất hiện ngay dưới nút gửi. Ảnh đã chọn được dùng cho bình luận thủ công và đề xuất bình luận tự động trên cả ba nền tảng. Có thể bỏ ảnh tại cùng vị trí hoặc trong tab Soạn bài & Kịch bản.

### Trước khi bật tự động

- Mặc định bot chỉ **quét và tạo đề xuất**. Mở tab **Duyệt bình luận**, dừng lượt quét của nền tảng rồi mở bài gốc trước khi bấm **Duyệt & gửi** cho từng đề xuất. Hàng chờ lưu trong database, tối đa 10 đề xuất đang chờ mỗi nền tảng. Nếu kết quả gửi chưa rõ, chọn **Đã thấy** hoặc **Chưa thấy** sau khi kiểm tra bài gốc; bot không tự thử gửi lại.
- Giới hạn mặc định là 5 bình luận/ngày cho mỗi nền tảng và 3 bình luận X/giờ. Khi nâng cấp, giá trị cũ cao hơn mức này được lưu dưới tên `review_previous_*`, rồi giảm về mức mặc định. Có thể chỉnh giới hạn trong giao diện; không có mức nào bảo đảm tránh checkpoint.
- Khóa Gemini, Telegram và proxy được mã hóa bằng Windows DPAPI theo tài khoản Windows hiện tại. Giao diện chỉ báo đã lưu hay chưa; để trống khi lưu sẽ giữ giá trị cũ, nút **Xóa** sẽ xóa giá trị đã lưu. Khi chuyển sang tài khoản Windows hoặc máy khác, cần nhập lại các giá trị này. Các bản sao database `.db.dpapi` cũng chỉ giải mã được bằng tài khoản Windows đã tạo chúng.
- Kiểm tra các dòng quét thử: URL, nội dung bài và bình luận dự kiến phải khớp.
- AI chỉ trả bình luận khi trích được một chi tiết nguyên văn từ phần chữ bài viết và nhắc tới chi tiết đó. Bài thiếu ngữ cảnh hoặc câu trả lời không đạt kiểm tra sẽ bị bỏ qua; vẫn nên đọc lại bản quét thử.
- Nếu trạng thái là **Cần kiểm tra**, mở bài gốc rồi chọn **Đã thấy** hoặc **Chưa thấy** trong bảng chi tiết. Bot sẽ không tự gửi lại khi chưa có kết quả kiểm tra.
- Khi gặp trang đăng nhập hoặc checkpoint, nền tảng đó được tạm dừng kể cả sau khi khởi động lại ứng dụng. Hãy xử lý trong trình duyệt đăng nhập, đóng cửa sổ trình duyệt, rồi bấm **Kiểm tra đăng nhập**. Chỉ khi kiểm tra thành công, bot mới được chạy tiếp. Đây là cơ chế dừng an toàn, không đảm bảo nền tảng sẽ không yêu cầu xác minh.
- Đóng cửa sổ Chrome đăng nhập của cùng nền tảng trước khi quét hoặc bật bot; hai cửa sổ không thể dùng chung một profile cùng lúc.
- Giới hạn ngày/giờ được kiểm tra trước mỗi lần gửi. Không dùng giới hạn này như cam kết tài khoản sẽ tránh bị hạn chế.
- Facebook hiện gửi bình luận trực tiếp dưới bài gốc. Chế độ tự chọn một bình luận của người khác để trả lời đã được tắt vì chưa xác định được ngữ cảnh bình luận đích.

