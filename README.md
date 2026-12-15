# Web quản trị GoKu Shop

Web quản trị theo dõi sản phẩm nguồn hàng, đơn hàng và tiền nạp ví của khách mua hàng trong Telegram. Chạy trên cùng máy với [bot Telegram](https://github.com/thienpham205/goku-shop-bot) để đọc cơ sở dữ liệu SQLite dùng chung.

## Chạy trên Windows

Cần Python 3.10 trở lên và Git. Khởi động bot trước để tạo cơ sở dữ liệu và đồng bộ danh mục nguồn hàng. Tại thư mục web admin, tạo môi trường Python riêng và cài thư viện dùng chung từ phiên bản đã ghim trong `requirements.txt`.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Điền `SHOP_DATABASE` trong `.env` bằng đường dẫn tệp `data/shop-<bot_id>.sqlite3` đang dùng. Với bot thử nghiệm, dùng `data/shop-test-<bot_id>.sqlite3`. Admin tự đọc tệp danh mục nằm cùng thư mục. `TELEGRAM_BOT_USERNAME` dùng cho liên kết mở bot. Điền `SEPAY_API_TOKEN` và `SEPAY_BANK_ACCOUNT_ID` nếu cần xem giao dịch tiền vào SePay.

```powershell
.\.venv\Scripts\python.exe -m goku_admin.auth
.\.venv\Scripts\python.exe -X utf8 -B -m goku_admin
```

Chạy `goku_admin.auth` một lần để cấp tài khoản quản trị. Mở [web admin](http://127.0.0.1:4194/) trên máy chạy bot và dùng thông tin trong `.env.admin-login`. Cất mật khẩu vào trình quản lý mật khẩu rồi có thể xóa tệp này. Web dùng tài khoản cấp tại máy và không có trang đăng ký.

Tài khoản quản trị chỉ thấy trang **Người dùng**: tạo tài khoản cho cộng tác viên, đặt lại mật khẩu, khóa đăng nhập, chạy hoặc dừng bot của họ, và xem số khách, đơn, doanh thu của từng bot. Bot chạy từ `SHOP_DATABASE` thuộc về tài khoản ghi trong `SHOP_OWNER`. Tài khoản đó đăng nhập như một cộng tác viên và quản lý bot chính.

Có thể cấp tài khoản từ dòng lệnh bằng `python -m goku_admin.auth add-user TÊN`. Tài khoản lưu trong `tenants.sqlite3` của `TENANT_ROOT` và có hiệu lực ngay. Tài khoản còn ghi trong `ADMIN_WEB_USERS` của `.env` cũ được chép sang khi web khởi động. Mỗi tài khoản kết nối một bot riêng bằng token BotFather. Người dùng cấu hình Telegram, SePay/QR, Binance và nguồn hàng, xem dữ liệu của bot mình và điều khiển chạy hoặc dừng trong tab **Cấu hình bot**. `TENANT_ROOT` lưu cấu hình và SQLite riêng của các bot.

Chạy `python -m goku_admin.tenant_worker` để vận hành các bot riêng. Dùng cùng đường dẫn `TENANT_ROOT` như web và đặt `BOT_SOURCE` thành thư mục chứa `app/main.py` của repo bot. Trên VPS, có thể đặt hai biến trong dịch vụ [goku-shop-tenants.service](deploy/goku-shop-tenants.service).

Có thể nhập cấu hình bot từ tệp riêng với `python -m goku_admin.tenant_import TÊN < shop.env` trong shell hỗ trợ chuyển hướng đầu vào. Lệnh hỗ trợ tên biến của dự án và các tên tương đương cho token Telegram, tài khoản QR SePay và khóa Binance Pay. SePay vẫn cần token API và UUID tài khoản để đọc giao dịch.

Để dùng web từ ngoài VPS, đặt `PUBLIC_WEB_ORIGIN` thành URL HTTPS và cấu hình reverse proxy đến `127.0.0.1:4195` theo [mẫu Caddy](deploy/goku-shop-public.Caddyfile). Quản trị viên và chủ cửa hàng đăng nhập chung tại địa chỉ này. Tài khoản quản trị vào trang quản trị, còn tài khoản chủ cửa hàng chỉ thấy bot của mình. Cổng `4194` vẫn dùng được qua đường hầm SSH.

- **Sản phẩm** xem giá và tồn nguồn hàng, lọc theo thương hiệu, đặt giới hạn bán và đánh dấu gói Nổi bật (hiện ở mục 🔥 đầu danh mục bot).
- **Đơn hàng** xem khách mua, sản phẩm, số lượng, trạng thái và tiền thực nhận. Mở mã đơn để xem thông tin bàn giao hoặc hủy đơn chưa giao: bot hoàn tiền đã thu vào ví khách, đơn chưa trả tiền chuyển sang hết hạn. Đơn đang giao không hủy được.
- **Nạp ví** xem khách nạp, phương thức, tiền thực nhận và khoản đã cộng vào ví.
- **Người truy cập bot** cộng hoặc trừ ví theo VND, USDT hoặc CNY. Ví bot lưu bằng VND nên USDT và CNY được quy đổi theo tỷ giá, mặc định lấy `BINANCE_USDT_VND_RATE`, và cần xác nhận trước khi ghi. Có thêm Top người mua, Danh sách chặn (bot bỏ qua khách bị chặn) và xuất JSON.
- **Bảo hành** nhận yêu cầu khách gửi từ nút Bảo hành trong bot (mô tả lỗi, có thể kèm ảnh) và gửi trả lời cho khách.
- **Gửi thông báo** gửi tin nhắn, có thể kèm ảnh và ghim, tới mọi khách chưa bị chặn. Bot gửi dần khoảng 20 khách mỗi giây và có thể bỏ ghim sau.
- **Biến động nguồn hàng** ghi gói mới, đổi tên, đổi giá, hết hàng, có hàng lại và ngừng bán sau mỗi lần đồng bộ.
- **Doanh thu** vẽ biểu đồ doanh thu, lợi nhuận hoặc số đơn theo ngày trong tháng hoặc theo tháng trong năm, chỉ tính đơn đã nhận tiền và chưa hoàn ví.
- **Tài sản** so số dư nhập hàng với tiền khách giữ trong ví và giá vốn đơn chưa giao.

Trong Cấu hình bot › Telegram có hai công tắc báo quản trị viên qua Telegram khi có đơn mới, khách nạp ví hoặc yêu cầu bảo hành. Hủy đơn, gửi thông báo và trả lời bảo hành do bot đang chạy thực hiện, nên bot phải đang chạy.

## Cấu trúc thư mục

```text
goku_admin/            mã nguồn web quản trị
  __init__.py          ROOT (thư mục dự án) và đọc .env
  __main__.py          python -m goku_admin chạy web
  auth.py              tài khoản, mật khẩu và phiên đăng nhập
  bot_config.py        đọc và ghi .env của bot
  tenants.py           danh sách bot riêng của chủ cửa hàng
  tenant_import.py     nhập cấu hình bot từ tệp
  tenant_worker.py     chạy và dừng các bot riêng
  web/
    server.py          máy chủ HTTP, định tuyến, đăng nhập, cấu hình bot
    accounts.py        trang Người dùng của tài khoản quản trị
    layout.py          khung trang, menu, bảng và định dạng dùng chung
    catalog.py         trang Sản phẩm
    orders.py          trang Đơn hàng, Nạp ví
    wallet.py          trang Người truy cập bot và điều chỉnh ví
    revenue.py         trang Doanh thu
    tools.py           trang Bảo hành, Gửi thông báo, Biến động nguồn hàng, Tài sản
    sepay_page.py      trang Tiền vào SePay
    admin.css          giao diện
tests/                 kiểm thử
deploy/                mẫu Caddy và dịch vụ systemd
```

`.env`, `.env.admin-login` và `data/` vẫn nằm ở thư mục gốc dự án. Đường dẫn tương đối trong `.env` được tính từ thư mục gốc.

## Kiểm thử

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest -v
```

Bài kiểm thử dùng cơ sở dữ liệu tạm để xác minh web đọc đúng dữ liệu bot, thao tác cộng/trừ ví và ngăn xử lý trùng.
