"""Trang đối soát tiền vào SePay."""

from datetime import datetime
from html import escape

from app.services.payments.sepay import SepayError, TOPUP_CODE

from .layout import management_panel, metric, metric_strip, page_heading, table_html, vnd

def sepay_page(sepay):
    controls = ("<nav class='related-tabs' aria-label='Đối soát SePay'>"
                "<a class='outline-button' href='/wallet'>Yêu cầu nạp ví</a>"
                "<a class='outline-button' href='/sepay'>Làm mới</a></nav>")
    heading = page_heading("Tiền vào SePay", "Đối soát giao dịch nhận tiền theo mã đơn hoặc mã nạp ví.")
    title = "Giao dịch gần nhất · Sandbox" if sepay.sandbox else "Giao dịch gần nhất"
    rows = []
    total = 0
    empty = "Chưa kết nối SePay."
    if sepay.ready:
        try:
            transactions = sepay.transactions(per_page=5,
                fields="amount_in,transfer_type,bank_account_id,transaction_date,transaction_content,code")
        except SepayError as error:
            empty = escape(str(error))
        else:
            empty = "Chưa có giao dịch tiền vào."
            for item in transactions[:5]:
                amount = item.get("amount_in")
                if type(amount) is not int or amount <= 0:
                    continue
                try:
                    date = datetime.fromisoformat(item.get("transaction_date")).strftime("%d/%m/%Y %H:%M")
                except (ValueError, TypeError):
                    continue
                codes = {code.upper() for field in ("code", "transaction_content")
                         if isinstance(value := item.get(field), str) for code in TOPUP_CODE.findall(value)}
                reference = "—"
                if len(codes) == 1:
                    code = codes.pop()
                    destination = "wallet" if code.startswith("TMSW") else "orders"
                    reference = f"<a href='/{destination}?q={code}'><code>{code}</code></a>"
                rows.append((date, f"<strong class='number'>{vnd(amount)}</strong>", reference))
                total += amount
    summary = metric_strip("Giao dịch hiển thị", metric("Giao dịch hiển thị", len(rows), "receipt", "tone-blue"),
                           metric("Tổng tiền hiển thị", vnd(total), "bank", "tone-green")) if rows else ""
    table = table_html(("Thời gian", "Tiền vào", "Mã đối soát"), rows, empty=empty, kind="sepay")
    return heading + management_panel(title, table, controls=controls, summary=summary)
