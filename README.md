# Web quản trị GoKu Shop

Web quản trị theo dõi sản phẩm Canboso, đơn hàng, tiền nạp và yêu cầu rút ví của khách mua hàng trong Telegram. Chạy trên cùng máy với [bot Telegram](https://github.com/thienpham205/goku-shop-bot) để đọc cơ sở dữ liệu SQLite dùng chung.

## Chạy trên Windows

Cần Python 3.10 trở lên và Git. Khởi động bot trước để tạo cơ sở dữ liệu và đồng bộ danh mục Canboso. Tại thư mục web admin, tạo môi trường Python riêng và cài thư viện dùng chung từ phiên bản đã ghim trong `requirements.txt`.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Điền `SHOP_DATABASE` trong `.env` bằng đường dẫn tệp `data/shop-<bot_id>.sqlite3` đang dùng. Với bot thử nghiệm, dùng `data/shop-test-<bot_id>.sqlite3`. Admin tự đọc `canboso.sqlite3` nằm cùng thư mục. `TELEGRAM_BOT_USERNAME` dùng cho liên kết mở bot. Điền `SEPAY_API_TOKEN` và `SEPAY_BANK_ACCOUNT_ID` nếu cần xem giao dịch tiền vào SePay.

```powershell
.\.venv\Scripts\python.exe -m admin_auth
.\.venv\Scripts\python.exe -X utf8 -B admin_web.py
```

Chạy `admin_auth` một lần để cấp tài khoản quản trị. Mở [web admin](http://127.0.0.1:4194/) trên máy chạy bot và dùng thông tin trong `.env.admin-login`. Cất mật khẩu vào trình quản lý mật khẩu rồi có thể xóa tệp này. Web dùng tài khoản cấp tại máy và không có trang đăng ký.

Để cấp tài khoản chủ cửa hàng, chạy `python -m admin_auth add-user TÊN` bằng Python của dự án rồi khởi động lại web. Mỗi tài khoản kết nối một bot riêng bằng token BotFather. Người dùng cấu hình Telegram, SePay/QR, Binance và Canboso, xem dữ liệu của bot mình và điều khiển chạy hoặc dừng trong tab **Cấu hình bot**. `TENANT_ROOT` lưu cấu hình và SQLite riêng của các bot.

Chạy `tenant_worker` để vận hành các bot riêng. Dùng cùng đường dẫn `TENANT_ROOT` như web và đặt `BOT_SOURCE` thành thư mục chứa `app/main.py` của repo bot. Trên VPS, có thể đặt hai biến trong dịch vụ [goku-shop-tenants.service](deploy/goku-shop-tenants.service).

Có thể nhập cấu hình bot từ tệp riêng với `python -m tenant_import TÊN < shop.env` trong shell hỗ trợ chuyển hướng đầu vào. Lệnh hỗ trợ tên biến của dự án và các tên tương đương cho token Telegram, tài khoản QR SePay và khóa Binance Pay. SePay vẫn cần token API và UUID tài khoản để đọc giao dịch.

Để chủ cửa hàng dùng web từ ngoài VPS, đặt `PUBLIC_WEB_ORIGIN` thành URL HTTPS của họ và cấu hình reverse proxy đến `127.0.0.1:4195` theo [mẫu Caddy](deploy/goku-shop-public.Caddyfile). Để đăng nhập quản trị từ máy khác, đặt `PUBLIC_ADMIN_ORIGIN` thành một URL HTTPS riêng và trỏ proxy đến `127.0.0.1:4196` theo [mẫu quản trị](deploy/goku-shop-operator.Caddyfile). Cổng `4194` vẫn dùng được qua đường hầm SSH.

- **Sản phẩm** xem giá và tồn Canboso, lọc theo thương hiệu và đặt giới hạn bán.
- **Đơn hàng** xem khách mua, sản phẩm, số lượng, trạng thái và tiền thực nhận. Mở mã đơn để xem thông tin bàn giao.
- **Nạp ví** xem khách nạp, phương thức, tiền thực nhận và khoản đã cộng vào ví.
- **Rút ví** nhận xử lý yêu cầu, ghi mã chuyển khoản sau khi chi tiền thủ công hoặc hoàn lại ví nếu từ chối trước khi chuyển. Bot báo kết quả qua Telegram.

## Kiểm thử

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest -v
```

Bài kiểm thử dùng cơ sở dữ liệu tạm để xác minh web đọc đúng dữ liệu bot, thao tác rút ví và ngăn xử lý trùng.
