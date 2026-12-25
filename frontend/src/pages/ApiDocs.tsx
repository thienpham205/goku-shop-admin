import type { ReactNode } from "react";

import { Table } from "../components/ui";
import { LanguageSwitch } from "../i18n/LanguageSwitch";

const URL_BASE = `${location.origin}/api/partner`;

const PRODUCT = `{
  "id": "3f0c9a1e5b7d2468ace01357",
  "name": "ChatGPT Plus",
  "description": "...",
  "category": "ChatGPT",
  "type": "account",
  "price": 54000,
  "currency": "vnd",
  "stock": 12,
  "in_stock": true,
  "min_quantity": 1,
  "max_quantity": 1000,
  "instant": true,
  "inputs": [],
  "promotions": [{ "min_quantity": 5, "percent": 10 }]
}`;
const BUY = `curl -X POST "${URL_BASE}/orders" \\
  -H "X-API-Key: YOUR_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{
    "product": "3f0c9a1e5b7d2468ace01357",
    "quantity": 2,
    "client_order_id": "ORDER-0001",
    "max_amount": 108000
  }'`;
const ORDER = `{
  "code": "TMS0123456789AB",
  "client_order_id": "ORDER-0001",
  "product_id": "3f0c9a1e5b7d2468ace01357",
  "product": "ChatGPT Plus",
  "quantity": 2,
  "amount": 108000,
  "currency": "vnd",
  "status": "completed",
  "created": 1798189200,
  "delivered_at": 1798189203,
  "inputs": {},
  "items": ["user1@example.com|password1", "user2@example.com|password2"],
  "delivery": "user1@example.com|password1\\nuser2@example.com|password2",
  "guide": "..."
}`;

const code = (text: string) => <code>{text}</code>;

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="panel">
      <h2>{title}</h2>
      {children}
    </section>
  );
}

/** The partner API (backend/goku_admin/api/partner.py) for the customers' programmers; open without signing in. */
export function ApiDocs() {
  return (
    <main className="api-docs">
      <header>
        <h1>API mua hàng</h1>
        <LanguageSwitch />
      </header>

      <Section title="Bắt đầu">
        <ol>
          <li>Mở bot của shop, gửi lệnh /api để lấy API key.</li>
          <li>Nạp tiền vào ví trong bot. API dùng chung số dư ví và mức giá với bot.</li>
          <li>Gọi thử lệnh dưới đây để xem số dư.</li>
        </ol>
        <pre>{`curl "${URL_BASE}/me" -H "X-API-Key: YOUR_API_KEY"`}</pre>
        <p>Có thể gửi key bằng một trong hai header:</p>
        <pre>{"X-API-Key: YOUR_API_KEY\nAuthorization: Bearer YOUR_API_KEY"}</pre>
        <p>Chỉ gọi API từ máy chủ của bạn. Ai có key đều tiêu được tiền trong ví; nếu lộ key, gửi /api trong bot rồi bấm Đổi key.</p>
      </Section>

      <Section title="Các lệnh">
        <Table
          kind="api"
          empty=""
          columns={["Lệnh", "Kết quả"]}
          rows={[
            [code("GET /me"), "Số dư ví và thông tin tài khoản."],
            [code("GET /products"), "Tất cả sản phẩm shop đang bán, theo giá của bạn."],
            [code("GET /products/{id}?quantity=5"), "Một sản phẩm. Có quantity thì trả thêm quote: tổng tiền sau khuyến mãi (amount) và số lượng tặng thêm (bonus)."],
            [code("POST /orders"), "Mua hàng, trừ tiền trong ví."],
            [code("GET /orders/{code}"), "Trạng thái đơn và hàng đã giao. Dùng mã đơn hoặc client_order_id của bạn."],
            [code("GET /orders?page=1&limit=50"), "Lịch sử đơn, mới nhất trước, tối đa 100 đơn mỗi trang. Không kèm nội dung hàng."],
          ]}
        />
        <p>Địa chỉ gốc của mọi lệnh:</p>
        <pre>{URL_BASE}</pre>
      </Section>

      <Section title="Sản phẩm">
        <pre>{PRODUCT}</pre>
        <Table
          kind="api"
          empty=""
          columns={["Trường", "Ý nghĩa"]}
          rows={[
            [code("price"), "Giá cho min_quantity sản phẩm, đã theo giá cộng tác viên nếu có. Key của bot Global tính bằng USDT."],
            [code("stock"), "Số lượng còn lại; null là shop không giới hạn."],
            [code("min_quantity, max_quantity"), "Số lượng được mua mỗi đơn."],
            [code("instant"), "true: giao tự động ngay. false: shop xử lý rồi mới giao."],
            [code("inputs"), "Thông tin phải gửi khi mua: customer_email là một email, customer_accounts là danh sách tài khoản, mỗi sản phẩm một tài khoản."],
            [code("promotions"), "Khuyến mãi khi mua từ min_quantity: percent là phần trăm giảm, price là giá mới mỗi sản phẩm, bonus là số lượng tặng thêm."],
          ]}
        />
      </Section>

      <Section title="Mua hàng">
        <pre>{BUY}</pre>
        <Table
          kind="api"
          empty=""
          columns={["Trường", "Ý nghĩa"]}
          rows={[
            [code("product"), "id của sản phẩm. Bắt buộc."],
            [code("quantity"), "Số lượng mua. Bỏ trống là min_quantity."],
            [code("inputs"), "Ví dụ {\"customer_email\": \"a@example.com\"}. Chỉ gửi khi sản phẩm yêu cầu."],
            [code("client_order_id"), "Mã đơn của bạn, 1 đến 80 ký tự chữ, số và các dấu _ . : - Có thể gửi bằng header Idempotency-Key."],
            [code("max_amount"), "Tổng tiền tối đa bạn chấp nhận. Giá cao hơn thì đơn bị từ chối và không trừ tiền."],
          ]}
        />
        <p>Nên luôn gửi client_order_id và lưu lại trước khi gọi. Khi mất kết nối, hãy gửi lại đúng yêu cầu cũ: mã đã mua sẽ trả về đơn cũ (HTTP 200, replayed là true) và không trừ tiền lần nữa.</p>
        <p>Đơn mới trả HTTP 201, hàng được giao sau đó vài giây. Hỏi lại trạng thái đơn mỗi 3 đến 5 giây cho tới khi status là completed hoặc refunded; sản phẩm có instant là false thì hỏi thưa hơn, vài phút một lần.</p>
      </Section>

      <Section title="Đơn hàng">
        <pre>{ORDER}</pre>
        <Table
          kind="api"
          empty=""
          columns={["status", "Ý nghĩa"]}
          rows={[
            [code("processing"), "Đã trừ tiền, đang giao hàng."],
            [code("completed"), "Đã giao. Hàng nằm trong items, mỗi sản phẩm một dòng; delivery là nguyên văn."],
            [code("refunded"), "Không giao được, tiền đã hoàn vào ví."],
            [code("pending, cancelled"), "Chỉ có ở đơn chuyển khoản đặt trong bot: chờ thanh toán, đã hủy."],
          ]}
        />
        <p>Thời gian là số giây Unix (UTC). Số lượng trong đơn đã gồm hàng tặng thêm.</p>
      </Section>

      <Section title="Lỗi">
        <pre>{`{ "error": "out_of_stock", "detail": "..." }`}</pre>
        <p>Chương trình nên xét theo error, còn detail là câu giải thích để đọc.</p>
        <Table
          kind="api"
          empty=""
          columns={["HTTP", "error", "Ý nghĩa"]}
          rows={[
            [400, code("invalid_request"), "Dữ liệu gửi lên sai."],
            [400, code("invalid_quantity"), "Số lượng ngoài khoảng min_quantity đến max_quantity."],
            [400, code("invalid_inputs"), "Thiếu hoặc sai thông tin trong inputs."],
            [401, code("unauthorized"), "Key sai, đã đổi hoặc tài khoản bị chặn."],
            [402, code("insufficient_balance"), "Ví không đủ tiền."],
            [404, code("product_not_found, order_not_found"), "Không có sản phẩm hoặc đơn này."],
            [409, code("out_of_stock"), "Không đủ hàng."],
            [409, code("price_changed"), "Giá đã đổi hoặc cao hơn max_amount."],
            [409, code("idempotency_conflict"), "client_order_id đã dùng cho một yêu cầu khác."],
            [429, code("rate_limited"), "Gọi quá nhanh. Chờ số giây trong header Retry-After."],
            [503, code("temporarily_unavailable"), "Shop tạm thời chưa bán được, chưa trừ tiền. Thử lại sau."],
          ]}
        />
        <p>Mỗi phút một key được 60 lần xem sản phẩm, 60 lần mua và 300 lần gọi khác. Gặp lỗi 5xx hoặc hết giờ chờ, hãy gửi lại với cùng client_order_id.</p>
      </Section>
    </main>
  );
}
