import { type FormEvent, type ReactNode, useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { post, query, useApi } from "../api";
import { Holds } from "./Market";
import { ask, Customer, Details, Icon, Metric, Metrics, Notice, PageHeading, Pager, Panel, Pending, SellerName, Status, Table, Tabs, useNotice } from "../components/ui";
import { dateLabel, formValues, optionalVnd, sellerLabel, vnd } from "../format";
import { useSession } from "../session";

type CustomerData = { buyer: number; name: string; username: string; known: boolean };
type Order = {
  code: string;
  title: string;
  inputs: string[];
  quantity: number;
  /** Null for a wallet change in USDT, which has no VND value. */
  amount: number | null;
  /** A wallet deposit, or the admin's change of a wallet: listed with the orders but nothing to deliver. */
  entry?: boolean;
  /** Its product is sold as "Tài khoản không có sẵn". */
  manual: boolean;
  customer: CustomerData;
  state: string;
  state_label: string;
  tone: string;
  paid: number | null;
  paid_label: string;
  method: string;
  created: number;
  paid_at: number | null;
  cancellable: boolean;
  cancel_requested: boolean;
  delivery: string;
  delivered_at: number | null;
  /** The market seller's bot when the shop resold another seller's product: "" for the admin's source, null for other products. */
  seller: string | null;
};
type Counts = { waiting: number; warranty: number };

const MarketSeller = ({ bot }: { bot: string | null }) =>
  bot !== null && (
    <small>
      Hàng chợ · Seller: <SellerName bot={bot} />
    </small>
  );

const PAGE_SIZES = [40, 100, 200, 500];
const LIST_VIEWS = ["", "preorder", "waiting"];
const MARKET_VIEWS = ["market", "hold"];

function OrderTabs({ active, counts }: { active: string; counts?: Counts }) {
  return (
    <Tabs
      label="Nhóm đơn hàng"
      items={[
        { to: "/orders", label: "Tất cả đơn hàng", current: active === "" },
        { to: "/orders?view=preorder", label: "Đơn đặt trước", current: active === "preorder" },
        { to: "/orders?view=waiting", label: "Đơn hàng chờ", current: active === "waiting", count: counts?.waiting },
        { to: "/warranty", label: "Đơn bảo hành", current: active === "warranty", count: counts?.warranty },
        { to: "/orders?view=market", label: "Đơn hàng chợ", current: active === "market" },
        { to: "/orders?view=hold", label: "Đơn đang hold tiền", current: active === "hold" },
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

const Heading = () => <PageHeading title="Đơn hàng của bạn">Danh sách đơn hàng được tạo từ bot Telegram của bạn.</PageHeading>;

export function Orders() {
  const [params] = useSearchParams();
  const view = params.get("view") ?? "";
  return MARKET_VIEWS.includes(view) ? <MarketOrders view={view} /> : <OrderList view={LIST_VIEWS.includes(view) ? view : ""} />;
}

function OrderList({ view }: { view: string }) {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const filters = {
    view,
    q: params.get("q") ?? "",
    state: params.get("state") ?? "",
    buyer: params.get("buyer") ?? "",
    limit: params.get("limit") ?? "",
  };
  const page = Math.max(1, Number(params.get("page")) || 1);
  const size = PAGE_SIZES.includes(Number(filters.limit)) ? Number(filters.limit) : PAGE_SIZES[0];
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
  const { notice, run } = useNotice();
  const unfinished = useSession().session.attention.orders;
  useEffect(reload, [unfinished, reload]); // an order came in or was finished: show it without a page change
  if (!data) return <Pending error={error} status={status} />;

  const filter = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    navigate("/orders" + query({ ...formValues(event.currentTarget), view: filters.view, buyer: filters.buyer }));
  };
  const filtered = filters.q || filters.state in data.states || filters.buyer;
  const controls = (
    <form className="filters" onSubmit={filter} key={path}>
      <label className="search">
        <Icon name="search" />
        <input name="q" type="search" aria-label="Tìm kiếm đơn hàng" defaultValue={filters.q} placeholder="Khách hàng, sản phẩm, mã đơn, đã giao..." />
      </label>
      <button type="button" className="outline-button" aria-expanded={open} onClick={() => setOpen(!open)}>
        Bộ lọc
      </button>
      <div className="filters" hidden={!open}>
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
          <select name="limit" defaultValue={String(size)}>
            {PAGE_SIZES.map((size) => (
              <option key={size}>{size}</option>
            ))}
          </select>
        </label>
        <a className="outline-button" href={"/api/orders/export" + path}>
          Tải xuống
        </a>
        <button type="button" className="outline-button" onClick={reload}>
          Làm mới
        </button>
      </div>
      <button>Lọc</button>
      {filtered && (
        <Link className="quiet-link" to={"/orders" + query({ view })}>
          Bỏ lọc
        </Link>
      )}
    </form>
  );
  const cancel = async (order: Order) => {
    const effect = order.paid ? `Khách được hoàn ${order.paid_label} vào ví bot và nhận thông báo.` : "Đơn chưa nhận tiền sẽ chuyển sang Đã hết hạn.";
    if ((await ask(`Hủy đơn ${order.code} (${order.title})? ${effect}`, { title: "Hủy đơn", confirm: "Hủy đơn" })) === null) return;
    run(() => post(`/orders/${order.code}/cancel`), "Đã gửi yêu cầu hủy. Bot hoàn tiền cho khách trong vài giây.", reload);
  };
  const actions = (order: Order) => (
    <div className="order-delivery">
      {order.state === "manual" && (
        <Link className="outline-button" to={`/orders/${order.code}#complete`}>
          Giao hàng
        </Link>
      )}
      <Link className="outline-button" to={`/orders/${order.code}`}>
        Xem chi tiết
      </Link>
      {order.cancellable && !order.cancel_requested && (
        <button type="button" className="outline-button" onClick={() => cancel(order)}>
          Hủy đơn
        </button>
      )}
    </div>
  );
  const delivered = (order: Order) =>
    order.delivery ? <code className="delivery-preview">{order.delivery.slice(0, 160)}</code> : <small>{order.cancel_requested ? "Đang hủy" : order.state === "fulfilled" ? "Đã xong" : "Chưa giao"}</small>;
  const rows = data.rows.map((order, index) => [
    (page - 1) * size + index + 1,
    order.entry ? (
      <code className="record-code" title={order.code}>
        {order.code.slice(0, 16)}
      </code>
    ) : (
      <Link className="record-link" to={`/orders/${order.code}`}>
        <code>{order.code}</code>
      </Link>
    ),
    <>
      {order.title}
      {order.manual && <span className="tag source-own">Tài khoản không có sẵn</span>}
      <Inputs lines={order.inputs} />
      <MarketSeller bot={order.seller} />
    </>,
    order.quantity,
    <>
      <span className="number">{optionalVnd(order.amount)}</span>
      {!order.entry && order.method.includes("USDT") && <small>{order.paid_label}</small>}
    </>,
    <Customer customer={order.customer} />,
    <Status text={order.state_label} tone={order.tone} />,
    <>
      <strong className="number">{order.paid_label || optionalVnd(order.paid)}</strong>
      <small>
        {order.method} · {dateLabel(order.paid_at ?? order.created)}
      </small>
    </>,
    ...(view === "preorder" ? [dateLabel(order.delivered_at), delivered(order), actions(order)] : []),
    ...(view === "waiting" ? [actions(order)] : []),
    ...(view === "" ? [
      order.entry ? (
        <Link className="outline-button" to={`/visitors/${order.customer.buyer}`}>
          Ví khách
        </Link>
      ) : (
        <>
          {delivered(order)}
          {actions(order)}
        </>
      ),
    ] : []),
  ]);
  const columns = ["#", "Mã đơn", "Sản phẩm", "SL", "Số tiền", "Khách hàng", "Trạng thái", "Thanh toán"];
  return (
    <>
      <Heading />
      <OrderTabs active={filters.view} counts={data.counts} />
      <Notice notice={notice} />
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
        title={{ "": "Danh sách đơn hàng", preorder: "Đơn đặt trước", waiting: "Đơn hàng chờ" }[view]}
        controls={controls}
        summary={
          <Metrics label="Tổng quan theo bộ lọc">
            <Metric label="Tổng kết quả" value={data.total} icon="receipt" tone="tone-blue" />
            <Metric label="Đã giao" value={data.fulfilled} icon="receipt" tone="tone-green" />
            <Metric label="Cần đối soát" value={data.review} icon="clock" tone="tone-gold" />
          </Metrics>
        }
      >
        {view === "preorder" && (
          <p className="context">Đơn của sản phẩm "Tài khoản không có sẵn": khách đã trả tiền, shop giao tay sau. Bấm Giao hàng để gửi tài khoản cho khách.</p>
        )}
        {view === "waiting" && <p className="context">Đơn slot (khách để lại email) và các đơn đang cần shop xử lý.</p>}
        <Table
          columns={[
            ...columns,
            ...(view === "preorder" ? ["Giao lúc", "Tài khoản đã giao", "Hành động"] : view === "waiting" ? ["Hành động"] : ["Tài khoản đã giao"]),
          ]}
          rows={rows}
          empty={filtered ? "Không có đơn hàng phù hợp." : "Chưa có đơn hàng nào."}
          kind="orders"
        />
        <Pager page={page} more={data.more} to={(target) => "/orders" + query({ ...filters, page: target })} />
      </Panel>
    </>
  );
}

type Trade = {
  code: string;
  name: string;
  quantity: number;
  cost: number;
  email: string;
  created: number;
  role: "Nhập" | "Bán";
  state: string;
  state_label: string;
  sale: number | null;
  profit: number | null;
  held: number;
  hold_state: string;
  seller_bot: string;
  buyer_bot: string;
  trusted: boolean;
  balance_after: number;
  held_after: number;
};

const dayKey = (stamp: number, month = false) => new Date(stamp * 1000).toLocaleDateString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh", ...(month ? { month: "numeric", year: "numeric" } : {}) });

/** The market tabs of the orders page: trades through the market, and money held from this shop's market sales. */
function MarketOrders({ view }: { view: string }) {
  const counts = useApi<Counts>("/orders/counts");
  const { notice, run } = useNotice();
  return (
    <>
      <Heading />
      <OrderTabs active={view} counts={counts.data ?? undefined} />
      <Notice notice={notice} />
      {view === "market" ? <MarketTrades /> : <Holds run={run} sold />}
    </>
  );
}

function MarketTrades() {
  const { data, error, status, reload } = useApi<{ rows: Trade[] }>("/market/trades");
  if (!data) return <Pending error={error} status={status} />;
  const now = Math.floor(Date.now() / 1000);
  const done = data.rows.filter((row) => row.state === "done");
  const today = done.filter((row) => dayKey(row.created) === dayKey(now));
  const month = done.filter((row) => dayKey(row.created, true) === dayKey(now, true));
  const profit = (rows: Trade[]) => vnd(rows.reduce((sum, row) => sum + (row.profit ?? 0), 0));
  const controls = (
    <button type="button" className="outline-button" onClick={reload}>
      Làm mới
    </button>
  );
  return (
    <Panel
      title="Đơn hàng chợ"
      controls={controls}
      summary={
        <Metrics label="Lợi nhuận chợ">
          <Metric label="Lợi nhuận hôm nay" value={<>{profit(today)}<small className="metric-note">Số đơn hoàn tất hôm nay: {today.length}</small></>} icon="chart" tone="tone-green" />
          <Metric label="Lợi nhuận tháng này" value={<>{profit(month)}<small className="metric-note">Số đơn hoàn tất tháng này: {month.length}</small></>} icon="chart" tone="tone-blue" />
        </Metrics>
      }
    >
      <p className="context">Đơn bạn nhập từ seller khác (bán lại trong bot của bạn) và đơn seller khác bán gói của bạn. Lợi nhuận chỉ tính trên đơn bạn bán lại.</p>
      <Table
        columns={["#", "Mã đơn", "Người bán", "Người mua", "Sản phẩm", "SL", "Giá mua", "Giá bán", "Lợi nhuận", "Trạng thái giao dịch", "Thời điểm", "Số dư sau GD", ""]}
        empty="Chưa có đơn hàng chợ nào."
        kind="market-trades"
        rows={data.rows.map((row, index) => {
          const buying = row.role === "Nhập";
          return [
            index + 1,
            <code>{row.code}</code>,
            <SellerName bot={row.seller_bot} />,
            sellerLabel(row.buyer_bot),
            <>
              {row.name}
              <small>×{row.quantity}</small>
              {row.email && <small>Email slot: {row.email}</small>}
              {row.trusted && <small className="gain">✓ Được tin tưởng</small>}
            </>,
            row.quantity,
            buying ? <span className="number">{vnd(row.cost)}</span> : "-",
            <>
              <span className="number">{buying ? optionalVnd(row.sale) : vnd(row.cost)}</span>
              {row.hold_state === "held" && <small>Đang hold: {vnd(row.held)}</small>}
            </>,
            row.profit === null ? "-" : <span className={"number " + (row.profit > 0 ? "gain" : row.profit < 0 ? "loss" : "")}>{vnd(row.profit)}</span>,
            <Status text={row.state_label} tone={row.state === "done" ? "success" : row.state === "failed" ? "" : "attention"} />,
            dateLabel(row.created),
            <>
              <span className="number">{vnd(row.balance_after ?? 0)}</span>
              {!!row.held_after && <small>Hold sau GD: {vnd(row.held_after)}</small>}
            </>,
            buying ? (
              <Link className="outline-button" to={`/orders/${row.code}`}>
                Xem chi tiết
              </Link>
            ) : (
              ""
            ),
          ];
        })}
      />
    </Panel>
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
                {data.manual && <span className="tag source-own">Tài khoản không có sẵn</span>}
                <Inputs lines={data.inputs} />
              </>,
            ],
            ...(data.seller === null ? [] : [["Người bán", <SellerName bot={data.seller} />] as [string, ReactNode]]),
            ["Số lượng", data.quantity],
            ["Trạng thái", <Status text={data.state_label} tone={data.tone} />],
            ["Tổng đơn", optionalVnd(data.amount)],
            ["Đã thu", data.paid_label || optionalVnd(data.paid)],
            ["Phương thức", data.method],
            ["Thời gian tạo", dateLabel(data.created)],
            ["Thời gian nhận tiền", dateLabel(data.paid_at)],
            ["Mã giao dịch", data.transaction_id || "—"],
            ["Mã đơn nguồn hàng", data.provider_code || "—"],
          ]}
        />
      </section>
      {(data.state === "manual" || data.state === "review") && (
        <section className="panel" id="complete">
          <h2>{data.state === "manual" ? "Shop xử lý đơn slot" : "Giao tay cho khách"}</h2>
          {data.state === "review" && (
            <p className="context">
              {data.provider_code
                ? "Nguồn hàng đã nhận đơn nhưng chưa trả tài khoản qua API (hàng chưa có sẵn). Khi nguồn giao, tài khoản được gửi về Telegram của chủ khóa nguồn: dán vào đây để bot gửi cho khách."
                : "Bot chưa giao được đơn này. Dán tài khoản để bot gửi cho khách, hoặc hủy đơn để hoàn tiền vào ví bot của khách."}
            </p>
          )}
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
                placeholder={
                  data.state === "manual"
                    ? "Ví dụ: Đã thêm email của bạn vào gói gia đình, kiểm tra hộp thư để chấp nhận lời mời."
                    : "Tài khoản / mã: …\nMật khẩu: …"
                }
              />
            </label>
            <div>
              <button>{data.state === "manual" ? "Đã xong" : "Giao cho khách"}</button>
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
              <p>{data.paid ? `Bot sẽ hoàn ${data.paid_label} vào ví Telegram của khách và báo cho khách.` : "Đơn chưa nhận tiền sẽ chuyển sang Đã hết hạn."}</p>
              <button onClick={() => run(() => post(`/orders/${code}/cancel`), "Đã gửi yêu cầu hủy.", reload)}>Hủy đơn này</button>
            </>
          )}
        </section>
      )}
      {data.state === "supplier_pending" && !data.cancellable && (
        <section className="panel">
          <h2>Hủy đơn</h2>
          <p>Nguồn hàng đã nhận đơn này và API của nguồn không có lệnh hủy, nên chưa hủy tự động được. Nếu nguồn tự hủy, bot hoàn tiền cho khách ngay.</p>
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
  inputs: string[];
  seller: string | null;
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
  paid_label: string;
  own_stock: boolean;
};

const WARRANTY_REPLIES: Record<string, (row: WarrantyRow) => string> = {
  fixed: () => "",
  replaced: () => "Shop đã cấp bù tài khoản mới cho bạn:",
  refunded: (row) => `Shop đã hoàn ${row.paid_label} vào ví của bạn trong bot.`,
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
          {row.refundable && <option value="refunded">Hoàn {row.paid_label} vào ví khách</option>}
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
  const reply = (row: WarrantyRow) => async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const values = formValues(event.currentTarget);
    if (values.outcome === "refunded" && (await ask(`Hoàn ${row.paid_label} vào ví bot của khách và đóng đơn ${row.order}?`, { confirm: "Hoàn tiền" })) === null)
      return;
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
        <p className="context">Hiển thị tối đa 100 yêu cầu; đơn chờ lâu nhất được ưu tiên xử lý trước.</p>
        <Table
          columns={["Mã yêu cầu", "Đơn nguồn", "Sản phẩm", "Tài khoản / slot", "Người mua", "Trạng thái", "Thời gian", "Hành động"]}
          empty="Chưa có yêu cầu bảo hành."
          kind="warranty"
          rows={data.rows.map((row) => [
            <code className="record-code">{row.code}</code>,
            <Link className="record-link" to={`/orders/${row.order}`}>
              <code>{row.order}</code>
            </Link>,
            <>
              {row.title}
              <MarketSeller bot={row.seller} />
            </>,
            <>
              <Inputs lines={row.inputs} />
              {row.delivery ? (
                <>
                  <button type="button" className="outline-button" title="Sao chép tất cả" onClick={() => navigator.clipboard?.writeText(row.delivery)}>
                    Sao chép
                  </button>
                  <pre>{row.delivery}</pre>
                </>
              ) : (
                "—"
              )}
              {row.state !== "open" && row.reply && (
                <>
                  <small>Nội dung sửa</small>
                  <p>{row.reply}</p>
                </>
              )}
              <small>Ghi chú người mua</small>
              <p style={{ whiteSpace: "pre-line" }}>{row.note}</p>
              {row.photo && (
                <a href={`/api/warranty/${row.code}/photo`} target="_blank" rel="noopener">
                  Xem ảnh lỗi (1)
                </a>
              )}
            </>,
            <Customer customer={row.customer} />,
            row.state === "open" ? <Status text="Chờ xử lý" tone="attention" /> : <Status text={row.outcome} tone="success" />,
            <>
              {dateLabel(row.created)}
              {row.state !== "open" && (
                <small>
                  Xử lý lúc {dateLabel(row.resolved)} · {row.notified ? "Đã gửi cho khách" : "Đang chờ bot gửi"}
                </small>
              )}
            </>,
            row.state === "open" ? <WarrantyReply row={row} send={reply(row)} /> : "—",
          ])}
        />
      </Panel>
    </>
  );
}
