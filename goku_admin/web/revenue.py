"""Trang thống kê doanh thu với biểu đồ SVG dựng sẵn phía server."""

from datetime import datetime
from html import escape
import re

from app.services.payments.sepay_orders import VN_TIME

from .layout import management_panel, metric, metric_strip, page_heading, table_html, vnd

# Orders whose money was received and not handed back to the buyer.
REVENUE_STATES = ("paid", "sending", "fulfilled", "supplier_pending", "awaiting_supplier_funds")


REVENUE_METRICS = {"revenue": "Doanh thu", "profit": "Lợi nhuận", "orders": "Số đơn"}


REVENUE_MODES = {"day": "Theo ngày (trong tháng)", "month": "Theo tháng (trong năm)"}


CHART_KINDS = {"line": "Biểu đồ đường", "bar": "Biểu đồ cột"}


def revenue_chart(labels, values, kind, money):
    width, height, left, right, top, bottom = 960, 340, 118, 24, 22, 44
    plot_w, plot_h = width - left - right, height - top - bottom
    peak = max(values) or 1
    step = plot_w / max(len(values) - 1, 1) if kind == "line" else plot_w / len(values)
    fmt = vnd if money else str
    parts = []
    for i in range(5):
        y = top + plot_h - plot_h * i / 4
        parts.append(f"<line class='chart-grid' x1='{left}' x2='{width - right}' y1='{y:.1f}' y2='{y:.1f}'/>"
                     f"<text class='chart-axis' x='{left - 12}' y='{y + 5:.1f}' text-anchor='end'>"
                     f"{fmt(round(peak * i / 4))}</text>")
    every = max(1, -(-len(labels) // 10))
    points = []
    for i, (label, value) in enumerate(zip(labels, values)):
        x = left + (i * step if kind == "line" else i * step + step / 2)
        y = top + plot_h - plot_h * value / peak
        tip = f"<title>{escape(label)}: {fmt(value)}</title>"
        if kind == "bar":
            parts.append(f"<rect class='chart-bar' x='{x - step * .32:.1f}' y='{y:.1f}' width='{step * .64:.1f}' "
                         f"height='{top + plot_h - y:.1f}'>{tip}</rect>")
        else:
            points.append((x, y, tip))
        if i % every == 0 or i == len(labels) - 1:
            parts.append(f"<text class='chart-axis' x='{x:.1f}' y='{height - 14}' text-anchor='middle'>{escape(label)}</text>")
    if points:
        path = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in points)
        parts.append(f"<polyline class='chart-line' points='{path}'/>")
        parts.extend(f"<circle class='chart-dot' cx='{x:.1f}' cy='{y:.1f}' r='6'>{tip}</circle>" for x, y, tip in points)
    return (f"<svg class='chart' viewBox='0 0 {width} {height}' role='img' aria-label='Biểu đồ'>"
            + "".join(parts) + "</svg>")


def revenue_page(orders, query, today):
    def pick(name, options):
        value = query.get(name, [""])[0]
        return value if value in options else next(iter(options))

    mode, measure, kind = pick("mode", REVENUE_MODES), pick("metric", REVENUE_METRICS), pick("chart", CHART_KINDS)
    month = query.get("month", [""])[0]
    match = re.fullmatch(r"(20[0-9]{2})-(0[1-9]|1[0-2])", month)
    year, number = (int(match[1]), int(match[2])) if match else (today.year, today.month)
    if mode == "day":
        start = datetime(year, number, 1, tzinfo=VN_TIME)
        end = datetime(year + number // 12, number % 12 + 1, 1, tzinfo=VN_TIME)
        buckets = [f"{day:02d}" for day in range(1, (end - start).days + 1)]
        labels = [f"{day}-{number:02d}" for day in buckets]
        bucket, period = "%d", f"tháng {number:02d}/{year}"
    else:
        start, end = datetime(year, 1, 1, tzinfo=VN_TIME), datetime(year + 1, 1, 1, tzinfo=VN_TIME)
        buckets = [f"{m:02d}" for m in range(1, 13)]
        labels = [f"T{m}" for m in range(1, 13)]
        bucket, period = "%m", f"năm {year}"
    marks = ",".join("?" * len(REVENUE_STATES))
    rows = {row[0]: row[1:] for row in orders.db.execute(f"""
        SELECT strftime(?, paid_at + 25200, 'unixepoch'), sum(amount), sum(amount - cost), count(*)
        FROM bank_orders WHERE state IN ({marks}) AND paid_at >= ? AND paid_at < ? GROUP BY 1
    """, (bucket, *REVENUE_STATES, int(start.timestamp()), int(end.timestamp())))}
    column = tuple(REVENUE_METRICS).index(measure)
    values = [rows.get(key, (0, 0, 0))[column] for key in buckets]
    revenue, profit, count = (sum(row[i] for row in rows.values()) for i in range(3))
    lifetime = orders.db.execute(f"SELECT coalesce(sum(amount), 0) FROM bank_orders WHERE state IN ({marks})",
                                 REVENUE_STATES).fetchone()[0]
    summary = metric_strip("Tổng quan doanh thu",
                           metric("Tổng doanh thu (mọi thời điểm)", vnd(lifetime), "chart", "tone-green"),
                           metric(f"Doanh thu {period}", vnd(revenue), "receipt", "tone-blue"),
                           metric(f"Lợi nhuận {period}", vnd(profit), "stock", "tone-gold"),
                           metric(f"Số đơn {period}", count, "receipt", "tone-green"))

    def select(name, options, current):
        return (f"<select name='{name}'>" + "".join(
            f"<option value='{key}'{' selected' if key == current else ''}>{label}</option>"
            for key, label in options.items()) + "</select>")

    controls = ("<form class='filters chart-filters'>"
                f"<label>Chế độ xem {select('mode', REVENUE_MODES, mode)}</label>"
                f"<label>Chỉ số {select('metric', REVENUE_METRICS, measure)}</label>"
                f"<label>Chọn tháng <input type='month' name='month' value='{year}-{number:02d}'></label>"
                f"<label>Kiểu biểu đồ {select('chart', CHART_KINDS, kind)}</label>"
                "<button>Xem</button><a class='outline-button' href='/revenue'>Làm mới</a></form>")
    money = measure != "orders"
    table = table_html(("Thời gian", "Doanh thu", "Lợi nhuận", "Số đơn"), (
        (label, f"<span class='number'>{vnd(rows[key][0])}</span>", f"<span class='number'>{vnd(rows[key][1])}</span>",
         rows[key][2]) for key, label in zip(buckets, labels) if key in rows
    ), empty=f"Chưa có đơn đã thu tiền trong {period}.", kind="revenue")
    body = (f"<p class='context'>{REVENUE_METRICS[measure]} {period} · tính trên đơn đã nhận tiền và chưa hoàn ví, "
            "theo thời điểm thanh toán (GMT+7).</p>" + revenue_chart(labels, values, kind, money) + table)
    return (page_heading("Doanh thu", f"Tổng doanh thu: <strong>{vnd(lifetime)}</strong>") + summary
            + management_panel("Biểu đồ doanh thu", body, controls=controls))
