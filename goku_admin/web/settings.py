"""Trang cài đặt tài khoản cửa hàng và hướng dẫn nhanh dựng bot."""

from html import escape

from ..bot_config import CONFIG_TABS, DEFAULT_ON
from .layout import FORM_TOKEN, management_panel, page_heading

SETTINGS_TABS = {"": "Cài đặt chung", "account": "Tài khoản"}


NOTIFY_HELP = {
    "NOTIFY_ORDERS": "Thông báo đơn hàng thanh toán thành công, đơn cần đối soát và khách nạp ví.",
    "NOTIFY_WARRANTY": "Thông báo yêu cầu bảo hành mới của khách.",
    "NOTIFY_SOLDOUT": "Thông báo khi kho hàng tự nhập của bạn hết hàng sau khi bán.",
}


SAVED = {"1": "Đã lưu cài đặt. Bot đang chạy sẽ đọc cấu hình mới ở chu kỳ tiếp theo.", "password": "Đã đổi mật khẩu."}


def settings_page(config, tab, username, *, saved="", error=""):
    tab = tab if tab in SETTINGS_TABS else ""
    tabs = "".join(f"<a class='outline-button' href='/settings{'?tab=' + key if key else ''}'"
                   f"{' aria-current=true' if key == tab else ''}>{label}</a>" for key, label in SETTINGS_TABS.items())
    if tab == "account":
        body = management_panel("Đổi mật khẩu", (
            f"<p class='context'>Đăng nhập với tên <strong>{escape(username)}</strong>.</p>"
            "<form class='config-form' method='post' action='/settings/password'>"
            f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
            "<label>Mật khẩu hiện tại <input type='password' name='current' autocomplete='current-password' maxlength='256' required></label>"
            "<label>Mật khẩu mới <input type='password' name='password' autocomplete='new-password' minlength='8' maxlength='256' required></label>"
            "<label>Nhập lại mật khẩu mới <input type='password' name='confirm' autocomplete='new-password' minlength='8' maxlength='256' required></label>"
            "<div><button>Đổi mật khẩu</button></div></form>"))
    elif not config.available:
        body = management_panel("Thông báo", "<p>Chưa tìm thấy tệp cấu hình bot.</p>")
    else:
        try:
            values = config.read()
        except (OSError, UnicodeError):
            values = {}
            error = error or "Không đọc được cấu hình bot."
        switches = "".join(
            f"<label class='config-checkbox'><input type='checkbox' name='{key}' value='1'"
            f"{' checked' if values.get(key, '1' if key in DEFAULT_ON else '') == '1' else ''}> "
            f"<span><strong>{label}</strong><small>{NOTIFY_HELP[key]}</small></span></label>"
            for key, label, _, _ in CONFIG_TABS["notifications"][1])
        body = management_panel("Thông báo", (
            "<p class='context'>Chọn loại thông báo bot nhắn Telegram cho quản trị viên. Mặc định bật tất cả. "
            "Bot gửi tới các Telegram ID trong Cấu hình bot › Telegram › Tùy chọn nâng cao.</p>"
            "<form class='config-form' method='post' action='/settings'>"
            f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>{switches}"
            "<div><button>Lưu cài đặt</button></div></form>"))
    notice = (f"<p class='notice notice-error' role='alert'>{escape(error)}</p>" if error else
              f"<p class='notice' role='status'>{SAVED[saved]}</p>" if saved in SAVED else "")
    return (page_heading("Cài đặt", "Quản lý các tùy chọn chung cho tài khoản của bạn.")
            + f"<nav class='related-tabs order-shortcuts' aria-label='Cài đặt'>{tabs}</nav>" + notice + body)


BOT_GUIDE = management_panel("Hướng dẫn nhanh", """
<ol class='guide'>
<li><strong>Tạo bot Telegram.</strong> Mở <a href='https://t.me/BotFather' target='_blank' rel='noopener noreferrer'>@BotFather</a>,
gửi <code>/newbot</code>, đặt tên và username kết thúc bằng <code>bot</code>. Sao chép token BotFather gửi lại,
dán vào <a href='/bot-config?tab=telegram'>Cấu hình Telegram</a> › Token rồi bấm Lưu và Kiểm tra Telegram.</li>
<li><strong>Cấp quyền quản trị.</strong> Nhắn <code>/id</code> cho bot để lấy Telegram ID, điền vào
Tùy chọn Telegram nâng cao › Telegram ID của quản trị viên. ID này nhận thông báo đơn, bảo hành và hết hàng.</li>
<li><strong>Nhận tiền qua SePay.</strong> Liên kết tài khoản ngân hàng trong SePay, tạo API token và lấy UUID tài khoản nhận.
Nhập cùng mã ngân hàng và số tài khoản ở tab <a href='/bot-config?tab=sepay'>SePay và mã QR</a>. Bot tự tạo QR và xác nhận
chuyển khoản theo mã đơn, đơn chưa trả sau 5 phút sẽ tự hủy.</li>
<li><strong>Kết nối nguồn hàng.</strong> Nhập khóa API ở tab <a href='/bot-config?tab=supplier'>Nguồn hàng</a>. Bot đồng bộ
giá và tồn kho, mua hàng tự động khi khách thanh toán.</li>
<li><strong>Nạp USDT (tùy chọn).</strong> Ở tab <a href='/bot-config?tab=binance'>Binance</a>, dùng API key chỉ đọc,
Binance Pay ID và tỷ giá VND cho 1 USDT.</li>
<li><strong>Bày bán.</strong> Vào <a href='/'>Sản phẩm</a> để đặt giá bot, ẩn gói, hoặc
<a href='/products/new'>Thêm sản phẩm</a> và Thêm TK để bán tài khoản bạn tự nhập kho. Chọn gói hiện ngay dưới các
thương hiệu ở tab <a href='/bot-config?tab=featured'>Sản phẩm nổi bật</a>.</li>
<li><strong>Mời khách.</strong> Gửi liên kết <code>https://t.me/&lt;username bot&gt;</code> ở tab Cấu hình Telegram cho khách bấm Start.</li>
</ol>""")
