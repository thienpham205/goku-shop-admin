import { type FormEvent, useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { post, query, useApi } from "../api";
import { Customer, Details, Icon, Metric, Metrics, Notice, PageHeading, Pager, Panel, Pending, Status, Table, Tabs, useNotice } from "../components/ui";
import { dateLabel, formValues, optionalVnd, vnd } from "../format";

type CustomerData = { buyer: number; name: string; username: string; known: boolean };
type Order = {
  code: string;
  title: string;
  inputs: string[];
  quantity: number;
  amount: number;
  customer: CustomerData;
  state: string;
  state_label: string;
  tone: string;
  paid: number | null;
  method: string;
  created: number;
  paid_at: number | null;
  cancellable: boolean;
  cancel_requested: boolean;
};
type Counts = { waiting: number; warranty: number };

const PAGE_SIZES = [40, 100, 200, 500];

function OrderTabs({ active, counts }: { active: string; counts: Counts }) {
  return (
    <Tabs
      label="Nhóm đơn hàng"
      items={[
        { to: "/orders", label: "Tất cả đơn hàng", current: active === "" },
        { to: "/orders?view=waiting", label: "Đơn hàng chờ", current: active === "waiting", count: counts.waiting },
        { to: "/warranty", label: "Đơn bảo hành", current: active === "warranty", count: counts.warranty },
      ]}
    />
  );
}

const Inputs = ({ lines }: { lines: string[] }) => (
  <>
    {lines.map((line) => (
      <small key={line}>{line}</small>
    ))}
  </>
);

export function Orders() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const filters = {
    view: params.get("view") === "waiting" ? "waiting" : "",
    q: params.get("q") ?? "",
    state: params.get("state") ?? "",
    buyer: params.get("buyer") ?? "",
    limit: params.get("limit") ?? "",
  };
  const page = Math.max(1, Number(params.get("page")) || 1);
  const path = query({ ...filters, page });
  const { data, error, status, reload } = useApi<{
    rows: Order[];
    more: boolean;
    total: number;
    fulfilled: number;
    review: number;
    states: Record<string, string>;
    counts: Counts;
    customer: { buyer: number; name: string; known: boolean } | null;
  }>("/orders" + path);
  if (!data) return <Pending error={error} status={status} />;

  const filter = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    navigate("/orders" + query({ ...formValues(event.currentTarget), view: filters.view, buyer: filters.buyer }));
  };
  const filtered = filters.q || filters.state in data.states || filters.buyer || filters.view;
  const controls = (
    <form className="filters" onSubmit={filter} key={path}>
      <label className="search">
        <Icon name="search" />
        <input name="q" aria-label="Tìm giao dịch" defaultValue={filters.q} placeholder="Tìm mã, tên, @username hoặc Telegram ID" />
      </label>
      <label className="page-limit">
        Trạng thái{" "}
        <select name="state" defaultValue={filters.state}>
          <option value="">Tất cả</option>
          {Object.entries(data.states).map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label className="page-limit">
        Giới hạn{" "}
        <select name="limit" defaultValue={filters.limit || "40"}>
          {PAGE_SIZES.map((size) => (
            <option key={size}>{size}</option>
          ))}
        </select>
      </label>
      <button>Lọc</button>
      <a className="outline-button" href={"/api/orders/export" + path}>
        Tải xuống
      </a>
      <button type="button" className="outline-button" onClick={reload}>
        Làm mới
      </button>
      {filtered && (
        <Link className="quiet-link" to="/orders">
          Bỏ lọc
        </Link>
      )}
    </form>
  );
  const rows = data.rows.map((order) => [
    <>
      <Link className="record-link" to={`/orders/${order.code}`}>
        <code>{order.code}</code>
      </Link>
      <small>{dateLabel(order.created)}</small>
    </>,
    <>
      {order.title}
      <Inputs lines={order.inputs} />
    </>,
    order.quantity,
    <span className="number">{vnd(order.amount)}</span>,
    <Customer customer={order.customer} />,
    <Status text={order.state_label} tone={order.tone} />,
    <>
      <strong className="number">{optionalVnd(order.paid)}</strong>
      <small>
        {order.method} · {dateLabel(order.paid_at)}
      </small>
    </>,
    <div className="order-delivery">
      <small>{order.state === "fulfilled" ? "Đã giao" : order.cancel_requested ? "Đang hủy" : "Chưa giao"}</small>
      <Link className="outline-button" to={`/orders/${order.code}`}>
        Xem chi tiết
      </Link>
      {order.cancellable && !order.cancel_requested && (
        <Link className="outline-button" to={`/orders/${order.code}#cancel`}>
          Hủy
        </Link>
      )}
    </div>,
  ]);
  return (
    <>
      <PageHeading title="Đơn hàng của bạn">Danh sách đơn hàng được tạo từ bot Telegram của bạn.</PageHeading>
      <OrderTabs active={filters.view} counts={data.counts} />
      {data.customer && (
        <section className="panel customer-scope">
          <p>
            {data.customer.name && <strong>{data.customer.name} · </strong>}Telegram ID <code>{data.customer.buyer}</code>
          </p>
          {data.customer.known && (
            <nav className="related-tabs" aria-label="Hoạt động khách hàng">
              <Link className="outline-button" to={`/visitors/${data.customer.buyer}`}>
                Hồ sơ ví
              </Link>
            </nav>
          )}
        </section>
      )}
      <Panel
        title="Danh sách đơn hàng"
        controls={controls}
        summary={
          <Metrics label="Tổng quan theo bộ lọc">
            <Metric label="Tổng kết quả" value={data.total} icon="receipt" tone="tone-blue" />
            <Metric label="Đã giao" value={data.fulfilled} icon="receipt" tone="tone-green" />
            <Metric label="Cần đối soát" value={data.review} icon="clock" tone="tone-gold" />
          </Metrics>
        }
      >
        <Table
          columns={["Mã đơn", "Sản phẩm", "SL", "Số tiền", "Khách hàng", "Trạng thái", "Thanh toán", "Hành động"]}
          rows={rows}
          empty={filtered ? "Không có đơn hàng phù hợp." : "Chưa có đơn hàng."}
          kind="orders"
        />
        <Pager page={page} more={data.more} to={(target) => "/orders" + query({ ...filters, page: target })} />
      </Panel>
    </>
  );
}

export function OrderDetail() {
  const { code = "" } = useParams();
  const { data, error, status, reload } = useApi<Order & { transaction_id: string; provider_code: string; delivery: string; notified: boolean }>(`/orders/${code}`);
  const { notice, run } = useNotice();
  const location = useLocation();
  const loaded = !!data;
  useEffect(() => {
    if (loaded && location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
  }, [loaded, location.hash]);
  if (!data) return <Pending error={error} status={status} />;
  return (
    <>
      <Link className="back-link" to="/orders">
        ← Đơn hàng
      </Link>
      <PageHeading title={`Đơn ${data.code}`} />
      <Notice notice={notice} />
      <section className="panel">
        <Details
          items={[
            ["Khách hàng", <Customer customer={data.customer} />],
            [
              "Sản phẩm",
              <>
                {data.title}
                <Inputs lines={data.inputs} />
              </>,
            ],
            ["Số lượng", data.quantity],
            ["Trạng thái", <Status text={data.state_label} tone={data.tone} />],
            ["Tổng đơn", vnd(data.amount)],
            ["Đã thu", optionalVnd(data.paid)],
            ["Phương thức", data.method],
            ["Thời gian tạo", dateLabel(data.created)],
            ["Thời gian nhận tiền", dateLabel(data.paid_at)],
            ["Mã giao dịch", data.transaction_id || "—"],
            ["Mã đơn nguồn hàng", data.provider_code || "—"],
          ]}
        />
      </section>
      {data.state === "manual" && (
        <section className="panel" id="complete">
          <h2>Shop xử lý đơn slot</h2>
          <form
            className="config-form"
            onSubmit={(event) => {
              event.preventDefault();
              run(() => post(`/orders/${code}/complete`, formValues(event.currentTarget)), "Đã xong. Bot sẽ gửi kết quả cho khách.", reload);
            }}
          >
            <label>
              Kết quả gửi khách{" "}
              <textarea
                name="reply"
                maxLength={3000}
                rows={3}
                required
                placeholder="Ví dụ: Đã thêm email của bạn vào gói gia đình, kiểm tra hộp thư để chấp nhận lời mời."
              />
            </label>
            <div>
              <button>Đã xong</button>
            </div>
          </form>
        </section>
      )}
      {data.cancellable && (
        <section className="panel" id="cancel">
          <h2>Hủy đơn</h2>
          {data.cancel_requested ? (
            <p>Đã gửi yêu cầu hủy. Bot đang chạy sẽ hủy đơn trong vài giây.</p>
          ) : (
            <>
              <p>{data.paid ? `Bot sẽ hoàn ${vnd(data.paid)} vào ví Telegram của khách và báo cho khách.` : "Đơn chưa nhận tiền sẽ chuyển sang Đã hết hạn."}</p>
              <button onClick={() => run(() => post(`/orders/${code}/cancel`), "Đã gửi yêu cầu hủy.", reload)}>Hủy đơn này</button>
            </>
          )}
        </section>
      )}
      <section className="panel">
        <h2>Bàn giao</h2>
        {data.delivery ? (
          <>
            <p>{data.notified ? "Đã gửi qua Telegram." : "Đang chờ gửi qua Telegram."}</p>
            <pre>{data.delivery}</pre>
          </>
        ) : (
          <p>Chưa có dữ liệu bàn giao.</p>
        )}
      </section>
    </>
  );
}

type WarrantyRow = {
  code: string;
  created: number;
  order: string;
  title: string;
  delivery: string;
  customer: CustomerData;
  note: string;
  photo: boolean;
  state: string;
  reply: string;
  notified: boolean;
  resolved: number | null;
  outcome: string;
  refundable: boolean;
  paid: number;
  own_stock: boolean;
};

const WARRANTY_REPLIES: Record<string, (row: WarrantyRow) => string> = {
  fixed: () => "",
  replaced: () => "Shop đã cấp bù tài khoản mới cho bạn:",
  refunded: (row) => `Shop đã hoàn ${vnd(row.paid)} vào ví của bạn trong bot.`,
};

/** Close a request: fixed, a new account (pasted, or the next one in the shop's own stock), or a refund to the bot wallet. */
function WarrantyReply({ row, send }: { row: WarrantyRow; send: (event: FormEvent<HTMLFormElement>) => void }) {
  const [outcome, setOutcome] = useState("fixed");
  return (
    <form className="config-form" onSubmit={send}>
      <label>
        Cách xử lý
        <select name="outcome" value={outcome} onChange={(event) => setOutcome(event.target.value)}>
          <option value="fixed">Đã sửa / hướng dẫn lại</option>
          <option value="replaced">Cấp bù tài khoản</option>
          {row.refundable && <option value="refunded">Hoàn {vnd(row.paid)} vào ví khách</option>}
        </select>
      </label>
      {outcome === "replaced" && (
        <label>
          Tài khoản cấp bù
          <textarea
            name="account"
            maxLength={3000}
            rows={2}
            required={!row.own_stock}
            placeholder={row.own_stock ? "Để trống để lấy 1 tài khoản còn trong kho" : "Dán tài khoản mới, ví dụ user|pass"}
          />
        </label>
      )}
      <label>
        Trả lời khách
        <textarea
          key={outcome}
          name="reply"
          maxLength={1000}
          rows={3}
          required
          defaultValue={WARRANTY_REPLIES[outcome](row)}
          placeholder="Ví dụ: Shop đã đổi mật khẩu, bạn đăng nhập lại nhé."
        />
      </label>
      <div>
        <button>Gửi và đóng yêu cầu</button>
      </div>
    </form>
  );
}

export function Warranty() {
  const [params] = useSearchParams();
  const state = params.get("state") === "resolved" ? "resolved" : "open";
  const { data, error, status, reload } = useApi<{ rows: WarrantyRow[]; open: number; resolved: number; counts: Counts }>(`/warranty?state=${state}`);
  const { notice, run } = useNotice();
  if (!data) return <Pending error={error} status={status} />;
  const reply = (row: WarrantyRow) => (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const values = formValues(event.currentTarget);
    if (values.outcome === "refunded" && !confirm(`Hoàn ${vnd(row.paid)} vào ví bot của khách và đóng đơn ${row.order}?`)) return;
    run(() => post(`/warranty/${row.code}/reply`, values), "Đã xử lý. Bot sẽ gửi trả lời cho khách trong vài giây.", reload);
  };
  const filters = (
    <Tabs
      label="Lọc bảo hành"
      className="related-tabs"
      items={[
        { to: "/warranty?state=open", label: "Đang chờ xử lý", current: state === "open", count: data.open },
        { to: "/warranty?state=resolved", label: "Đã xử lý", current: state === "resolved", count: data.resolved },
      ]}
    />
  );
  return (
    <>
      <PageHeading title="Đơn hàng của bạn">Danh sách đơn hàng được tạo từ bot Telegram của bạn.</PageHeading>
      <OrderTabs active="warranty" counts={data.counts} />
      <Notice notice={notice} />
      <Panel title="Đơn bảo hành" controls={filters}>
        <p className="context">
          Khách bấm Bảo hành trong bot, chọn đơn đã giao rồi mô tả lỗi (có thể kèm ảnh). Mỗi đơn chỉ có một yêu cầu mở cùng lúc. Cấp bù gửi tài khoản
          mới cho khách; hoàn tiền trả số tiền khách đã trả vào ví bot, một lần cho mỗi đơn.
        </p>
        <Table
          columns={["Mã yêu cầu", "Đơn nguồn", "Tài khoản / slot", "Người mua", "Ghi chú người mua", "Hành động"]}
          empty="Chưa có yêu cầu bảo hành."
          kind="warranty"
          rows={data.rows.map((row) => [
            <>
              <code className="record-code">{row.code}</code>
              <small>{dateLabel(row.created)}</small>
            </>,
            <>
              <Link className="record-link" to={`/orders/${row.order}`}>
                <code>{row.order}</code>
              </Link>
              <small>{row.title}</small>
            </>,
            row.delivery ? <pre>{row.delivery}</pre> : "—",
            <Customer customer={row.customer} />,
            <>
              <p>{row.note}</p>
              {row.photo && (
                <a href={`/api/warranty/${row.code}/photo`} target="_blank" rel="noopener">
                  Xem ảnh lỗi (1)
                </a>
              )}
            </>,
            row.state === "open" ? (
              <WarrantyReply row={row} send={reply(row)} />
            ) : (
              <>
                <Status text={row.outcome} tone="success" />
                <p>{row.reply}</p>
                <small>
                  {row.notified ? "Đã gửi cho khách" : "Đang chờ bot gửi"} · {dateLabel(row.resolved)}
                </small>
              </>
            ),
          ])}
        />
      </Panel>
    </>
  );
}
