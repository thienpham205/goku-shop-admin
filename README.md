# Web quản trị GoKu Shop

Web quản trị theo dõi sản phẩm nguồn hàng, đơn hàng và tiền nạp ví của khách mua hàng trong Telegram. Chạy trên cùng máy với [bot Telegram](https://github.com/thienpham205/goku-shop-bot) để đọc cơ sở dữ liệu SQLite dùng chung.

## Chạy trên Windows

Web gồm hai phần: **backend** FastAPI (Python) chỉ trả JSON dưới `/api`, và **frontend** React + TypeScript build bằng Vite thành tệp tĩnh. Backend phục vụ luôn bản build trong `frontend/dist`, nên khi chạy thật chỉ có một tiến trình Python.

Cần Python 3.10 trở lên, Git và Node.js 20 trở lên (chỉ để build giao diện). Khởi động bot trước để tạo cơ sở dữ liệu. Tại thư mục web admin, tạo môi trường Python riêng, cài thư viện dùng chung từ phiên bản đã ghim trong `backend/requirements.txt`, rồi build giao diện.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
Copy-Item .env.example .env
cd frontend; npm install; npm run build; cd ..
```

Điền `SHOP_DATABASE` trong `.env` bằng đường dẫn tệp `data/shop-<bot_id>.sqlite3` đang dùng. Với bot thử nghiệm, dùng `data/shop-test-<bot_id>.sqlite3`. Admin tự đọc tệp danh mục nằm cùng thư mục. `TELEGRAM_BOT_USERNAME` dùng cho liên kết mở bot.

```powershell
cd backend
..\.venv\Scripts\python.exe -m goku_admin.auth
..\.venv\Scripts\python.exe -X utf8 -B -m goku_admin
```

Các lệnh `python -m goku_admin…` chạy trong thư mục `backend`. Khi sửa giao diện, để backend chạy rồi mở thêm `npm run dev` trong `frontend`: Vite phục vụ giao diện ở `http://localhost:5173` và chuyển `/api` sang backend cổng `4194`.

Chạy `goku_admin.auth` một lần để cấp tài khoản quản trị. Mở [web admin](http://127.0.0.1:4194/) trên máy chạy bot và dùng thông tin trong `.env.admin-login`. Cất mật khẩu vào trình quản lý mật khẩu rồi có thể xóa tệp này. Web dùng tài khoản cấp tại máy và không có trang đăng ký.

Tài khoản quản trị chỉ thấy trang **Người dùng** (tạo tài khoản cho cộng tác viên, đặt lại mật khẩu, khóa đăng nhập, chạy hoặc dừng bot của họ, xem số khách, đơn, doanh thu của từng bot, bật tắt **Nguồn hàng**: tắt thì chợ và bot của tài khoản đó không hiện gói nguồn nào, bật lại thì các gói đã treo hiện như cũ; bật tắt **Thu phí**: 200.000 đ cho 30 ngày, trả bằng USDT BEP20 vào địa chỉ ở Ví chợ › Cấu hình nạp. Chưa đóng hoặc hết hạn thì web của tài khoản đó chỉ hiện màn hình đóng phí và tự mở khi TxID khớp, bot vẫn chạy), **Ví chợ** (bấm Kiểm tra để đối chiếu TxID rồi duyệt hoặc từ chối yêu cầu nạp, đánh dấu Đã chuyển hoặc từ chối yêu cầu rút, xem số dư ví chợ của mọi người, cấu hình địa chỉ USDT BEP20, Binance ID, tỷ giá và khóa API Binance chỉ đọc, cùng khóa API **Nguồn hàng** đưa toàn bộ nguồn lên chợ) và **Bảo mật**. Bot chạy từ `SHOP_DATABASE` thuộc về tài khoản ghi trong `SHOP_OWNER`. Tài khoản đó đăng nhập như một cộng tác viên và quản lý bot chính.

Có thể cấp tài khoản từ dòng lệnh bằng `python -m goku_admin.auth add-user TÊN`. Tài khoản lưu trong `tenants.sqlite3` của `TENANT_ROOT` và có hiệu lực ngay. Tài khoản còn ghi trong `ADMIN_WEB_USERS` của `.env` cũ được chép sang khi web khởi động. Mỗi tài khoản kết nối một bot riêng bằng token BotFather. Người dùng cấu hình Telegram, SePay/QR và Binance, xem dữ liệu của bot mình và điều khiển chạy hoặc dừng trong tab **Cấu hình bot**. `TENANT_ROOT` lưu cấu hình và SQLite riêng của các bot.

Chạy `python -m goku_admin.tenant_worker` để vận hành các bot riêng. Dùng cùng đường dẫn `TENANT_ROOT` như web và đặt `BOT_SOURCE` thành thư mục chứa `app/main.py` của repo bot. Trên VPS, có thể đặt hai biến trong dịch vụ [goku-shop-tenants.service](deploy/goku-shop-tenants.service).

Có thể nhập cấu hình bot từ tệp riêng với `python -m goku_admin.tenant_import TÊN < shop.env` trong shell hỗ trợ chuyển hướng đầu vào. Lệnh hỗ trợ tên biến của dự án và các tên tương đương cho token Telegram, tài khoản QR SePay và khóa Binance Pay. SePay vẫn cần token API và UUID tài khoản để đọc giao dịch.

Để dùng web từ ngoài VPS, đặt `PUBLIC_WEB_ORIGIN` thành URL HTTPS và cấu hình reverse proxy đến `127.0.0.1:4195` theo [mẫu Caddy](deploy/goku-shop-public.Caddyfile). Quản trị viên và chủ cửa hàng đăng nhập chung tại địa chỉ này. Tài khoản quản trị vào trang quản trị, còn tài khoản chủ cửa hàng chỉ thấy bot của mình. Cổng `4194` vẫn dùng được qua đường hầm SSH.

- **Cấu hình bot** gồm Telegram, SePay/QR, Binance, **Sản phẩm nổi bật** (thêm gói, sắp xếp bằng ↑ ↓, bỏ ra, kèm bản xem trước menu danh mục trên bot: lưới thương hiệu rồi tới từng gói nổi bật) và Hướng dẫn nhanh dựng bot. Dưới bản xem trước có **Thứ tự thư mục** để sắp các nút thương hiệu bằng ↑ ↓; bot đọc thứ tự mới ngay.
- **Sản phẩm** lọc theo thương hiệu bằng các nút kèm số lượng, tìm theo tên, xem giá bot, giá USDT (theo `BINANCE_USDT_VND_RATE`) và số còn bán được. Sửa từng gói để đặt giá bot riêng (khách trả giá này, cửa hàng vẫn mua ở nguồn theo giá nguồn), giới hạn bán, hoặc Ẩn/Hiện gói khỏi bot. **Thêm sản phẩm** tạo hàng tự nhập với danh mục, mô tả và hướng dẫn sử dụng: nhập tài khoản mỗi dòng một cái (Thêm TK), bot bán qua chuyển khoản hoặc ví và tự giao lần lượt từng tài khoản. Chọn loại **Đơn slot** cho gói shop tự xử lý tay (nâng cấp, gia hạn…): gói không cần kho, khách trả tiền xong đơn chuyển sang Chờ shop xử lý, quản trị viên nhận tin trên Telegram, rồi dán nội dung bàn giao ở trang đơn để bot gửi khách (hoặc hủy để hoàn ví). Mỗi gói có thể đặt thêm **giá CTV** cho khách được đánh dấu CTV. Gói hết hàng tự ẩn khỏi bot.
- **Chợ** cho các tài khoản trên web bán sỉ hàng tự nhập cho nhau. **Quản lý sản phẩm chợ** đăng gói của mình với giá chợ và giá tối thiểu treo. **Sản phẩm trên chợ** liệt kê gói của seller khác, bấm Lấy xuống treo để gói hiện trong bot mình (giá bot từ giá tối thiểu treo trở lên). **Sản phẩm đang treo** xem giá nhập, lợi nhuận, doanh thu và gỡ gói. Khi khách mua, bot giao tài khoản từ kho người bán, trừ giá chợ ở ví chợ người treo và cộng vào ví chợ người bán; giao không được thì hoàn ví chợ và khách. Ví chợ chỉ nạp bằng USDT qua BEP20 hoặc Binance ID: người dùng chuyển tiền tới nơi nhận quản trị viên cấu hình, dán TxID ở tab Ví chợ, và ví chỉ được cộng (theo tỷ giá VND cho 1 USDT) khi quản trị viên bấm Duyệt. Mỗi TxID dùng được một lần. Nút Kiểm tra đọc TxID BEP20 trên BNB Smart Chain (RPC công khai, không cần khóa); mã Binance Pay chỉ kiểm tra được khi quản trị viên lưu khóa API Binance chỉ đọc, khóa này không bao giờ gửi lại trình duyệt. Người dùng tự gửi lệnh rút về ví BEP20 hoặc Binance ID cùng tỷ giá: tiền trừ khỏi ví chợ ngay, quản trị viên chuyển xong đánh dấu Đã chuyển (kèm TxID nếu có), từ chối thì tiền được hoàn lại ví chợ. Quản trị viên vẫn ghi nhận rút tay được trong trang từng người dùng. Quản trị viên có thể **giữ một phần tiền bán** (phần trăm và số ngày bảo hành) cho tới khi hết hạn, đánh dấu người bán tin cậy để bỏ giữ, hoặc trả hết sớm; khi đơn chợ được hoàn tiền bảo hành, phần đang giữ được trả lại người treo. Tab **Đơn hàng chợ** liệt kê đơn đã mua và đã bán kèm lợi nhuận, tab **Xếp hạng** xếp người bán theo doanh thu. **Sản phẩm đang treo** sắp xếp được và hiện thay đổi tên, giá chợ, giá tối thiểu của người bán trong 14 ngày gần nhất. **Nguồn hàng** của quản trị viên cũng nằm trên chợ: quản trị viên lưu khóa API nguồn hàng ở trang Ví chợ (khóa không bao giờ gửi lại trình duyệt), mọi gói của nguồn hiện trên chợ với người bán là Nguồn hàng, giá chợ và giá tối thiểu bằng giá nguồn. Bot của mọi cửa hàng, kể cả bot chính, không còn khóa nguồn riêng: muốn bán gói nguồn phải bấm Lấy xuống treo và nhập giá bán (từ giá nguồn trở lên). Khi khách mua, bot mua ở nguồn bằng khóa của quản trị viên, và khi nguồn nhận đơn thì ví chợ cửa hàng bị trừ giá nguồn, cộng vào ví chợ của quản trị viên; nguồn hủy đơn thì tiền về lại ví chợ cửa hàng. `goku_admin.tenant_worker` đồng bộ nguồn 5 phút một lần vào `source.sqlite3` cạnh `market.sqlite3`; bot làm mới danh mục này lúc khách thanh toán. `CANBOSO_API_KEY` còn trong `.env` cũ chỉ để xử lý nốt các đơn nguồn tạo trước khi chuyển. Dữ liệu chợ nằm trong `market.sqlite3` của `TENANT_ROOT`; bot riêng tự nhận đường dẫn này, bot chính cần `MARKET_DB` và `MARKET_ACCOUNT` (tên tài khoản `SHOP_OWNER`) trong `.env`.
- **Đơn hàng** có tab Tất cả đơn hàng, Đơn hàng chờ (đã thu tiền nhưng chưa giao hoặc cần đối soát) và Đơn bảo hành, lọc theo trạng thái, giới hạn số dòng và tải CSV. Mở mã đơn để xem bàn giao hoặc hủy đơn chưa giao: bot hoàn tiền đã thu vào ví khách, đơn chưa trả tiền chuyển sang hết hạn. Đơn chờ người bán khác trên chợ giao tay cũng hủy được; đơn đang giao hoặc đã mua ở nguồn hàng thì không (API nguồn không có lệnh hủy). Đơn bảo hành hiện tài khoản đã giao, ghi chú và ảnh lỗi của khách, và đóng yêu cầu theo một trong ba cách: Đã sửa (chỉ trả lời), Cấp bù (dán tài khoản mới, hoặc để trống để lấy một tài khoản còn trong kho tự nhập; tài khoản mới được ghi thêm vào bàn giao của đơn) hoặc Hoàn tiền (hoàn đủ số khách đã trả vào ví bot, một lần cho mỗi đơn, đơn chuyển sang Đã hoàn ví).
- **Người truy cập bot** cộng hoặc trừ ví theo VND, USDT hoặc CNY. Ví bot lưu bằng VND nên USDT và CNY được quy đổi theo tỷ giá, mặc định lấy `BINANCE_USDT_VND_RATE`, và cần xác nhận trước khi ghi. Có thêm Top người mua, Danh sách chặn (bot bỏ qua khách bị chặn), xuất và nhập JSON (nhập thêm khách, không ghi đè ví). Ô tìm kiếm khớp cả email, tài khoản đã giao và mã đơn trong đơn của khách. Trang từng khách bật hoặc tắt CTV và hiện người đã mời khách đó.
- **Doanh thu** vẽ biểu đồ doanh thu, lợi nhuận hoặc số đơn theo ngày trong tháng hoặc theo tháng trong năm, chỉ tính đơn đã nhận tiền và chưa hoàn ví, kèm bảng doanh thu theo sản phẩm trong kỳ đang xem.
- **Thông báo bot** gửi tin nhắn, có thể kèm ảnh và ghim, tới mọi khách chưa bị chặn. Bot gửi dần khoảng 20 khách mỗi giây và có thể bỏ ghim sau.
- **Thông báo** ghi gói mới, đổi tên, đổi giá, hết hàng, có hàng lại và ngừng bán sau mỗi lần đồng bộ Nguồn hàng của quản trị viên, kèm nút Xem ngay thay đổi và Gỡ treo/Treo lại cho gói cửa hàng đã lấy xuống treo. Mỗi cửa hàng có mốc đã xem riêng.
- **Tool** có Tổng tài sản (số dư ví chợ so với tiền khách giữ trong ví và giá vốn đơn chưa giao, quy đổi USDT, kèm lịch sử theo ngày ghi lại mỗi lần mở trang) và Refund Finder tra mọi khoản bot đã hoàn vào ví khách.
- **Cài đặt** bật hoặc tắt từng loại tin bot nhắn cho quản trị viên (đơn hàng, đơn bảo hành, sản phẩm tự nhập hết hàng). Tab **Bán hàng** đặt khuyến mãi nạp ví (phần trăm tặng thêm, mức nạp tối thiểu, ngày hết hạn), thưởng giới thiệu (phần trăm đơn giao xong đầu tiên của người được mời, cộng vào ví người mời một lần; khách lấy link ở Hồ sơ trong bot) và tin báo khách khi có hàng mới. Tab **Tài khoản** đổi mật khẩu, bật xác thực 2 bước bằng ứng dụng xác thực (mã 6 số mỗi lần đăng nhập) và xem hoặc đăng xuất các thiết bị đang đăng nhập; tài khoản quản trị có cùng các mục này ở trang **Bảo mật**.

Hủy đơn, gửi thông báo, trả lời bảo hành và giao hàng tự nhập do bot đang chạy thực hiện, nên bot phải đang chạy.

## Cấu trúc thư mục

```text
backend/                     máy chủ Python (FastAPI)
  goku_admin/
    __init__.py              ROOT (thư mục gốc dự án) và đọc .env
    __main__.py              python -m goku_admin chạy web
    server.py                mở cổng 4194 (máy) và 4195 (công khai) bằng uvicorn
    auth.py                  tài khoản, mật khẩu và phiên đăng nhập
    bot_config.py            đọc và ghi .env của bot
    tenants.py               danh sách bot riêng của chủ cửa hàng
    tenant_import.py         nhập cấu hình bot từ tệp
    tenant_worker.py         chạy và dừng các bot riêng
    api/                     các nhóm API JSON dưới /api
      __init__.py            tạo ứng dụng: chặn Host/Origin lạ, nén gzip, phục vụ frontend/dist
      context.py             Site, Workspace và quyền truy cập (đăng nhập, cửa hàng, quản trị)
      common.py              hàm và hằng dùng chung cho sản phẩm, giá, khách
      session.py             đăng nhập, đăng xuất, phiên hiện tại
      products.py            Sản phẩm và hàng tự nhập
      market.py              Chợ và ví chợ
      orders.py              Đơn hàng và Đơn bảo hành
      visitors.py            Người truy cập bot và điều chỉnh ví
      revenue.py             Doanh thu
      broadcasts.py          Thông báo bot
      notifications.py       Thông báo thay đổi của Nguồn hàng trên chợ
      tools.py               Tổng tài sản và Refund Finder
      settings.py            Cài đặt và đổi mật khẩu
      bot.py                 Cấu hình bot, chạy/dừng bot, Sản phẩm nổi bật
      users.py               trang Người dùng của tài khoản quản trị
  tests/                     kiểm thử API
  requirements.txt           thư viện khi chạy
  requirements-dev.txt       thêm thư viện để chạy kiểm thử
frontend/                    giao diện React + TypeScript (Vite)
  src/
    main.tsx, App.tsx        khởi động, đăng nhập và định tuyến theo loại tài khoản
    api.ts                   gọi /api, useApi
    session.ts, format.ts    phiên đăng nhập; định dạng tiền, ngày, tìm kiếm
    components/              khung trang, menu, bảng, logo thương hiệu
    pages/                   mỗi trang một tệp
    styles/admin.css         giao diện
    brand-icons.json         logo thương hiệu (SVG)
  dist/                      bản build (npm run build), không đưa vào Git
deploy/                      mẫu Caddy và dịch vụ systemd
```

Logo trong `brand-icons.json` lấy từ Lobe Icons (MIT), Simple Icons (CC0), theSVG (MIT), SVG Logos (CC0) và Material Design Icons (Apache-2.0); tên và logo thuộc về chủ thương hiệu. Thương hiệu chưa có logo hiện chữ cái đầu trên nền màu.

`.env`, `.env.admin-login` và `data/` vẫn nằm ở thư mục gốc dự án. Đường dẫn tương đối trong `.env` được tính từ thư mục gốc.

Trên VPS, dịch vụ web và [goku-shop-tenants.service](deploy/goku-shop-tenants.service) đặt `WorkingDirectory` là thư mục `backend`. Máy chủ không cần Node.js: build `frontend/dist` ở máy khác rồi chép lên cùng mã nguồn.

## Kiểm thử

```powershell
cd backend
..\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
..\.venv\Scripts\python.exe -X utf8 -B -m unittest -v
cd ..\frontend
npm run check
```

Kiểm thử backend dùng cơ sở dữ liệu tạm để xác minh API đọc đúng dữ liệu bot, chặn Host/Origin lạ, tách dữ liệu giữa các cửa hàng, thao tác cộng/trừ ví và ngăn xử lý trùng. `npm run check` kiểm tra kiểu TypeScript của giao diện.
