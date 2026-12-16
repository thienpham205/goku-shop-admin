import { type FormEvent, type ReactNode, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { del, post, query, useApi } from "../api";
import { BrandChips } from "../components/BrandChips";
import { BrandMark } from "../components/BrandMark";
import { Details, Icon, Metric, Metrics, Notice, PageHeading, Panel, Pending, Status, Table, Tabs, useNotice } from "../components/ui";
import { dateLabel, formValues, searchText, sellerLabel, stock, vnd } from "../format";

type Listing = {
  id: number;
  seller: string;
  bot: string;
  sku: string;
  name: string;
  description: string;
  brand: string;
  price: number;
  min_price: number;
  updated: number;
  stock: number | null;
};

const TABS: [string, string][] = [
  ["", "Sản phẩm trên chợ"],
  ["mine", "Quản lý sản phẩm chợ"],
  ["reselling", "Sản phẩm đang treo"],
  ["trades", "Đơn hàng chợ"],
  ["ranking", "Xếp hạng"],
  ["wallet", "Ví chợ"],
];

export function Market() {
  const [params] = useSearchParams();
  const tab = TABS.some(([key]) => key === params.get("tab")) ? params.get("tab")! : "";
  const { notice, run } = useNotice();
  return (
    <>
      <PageHeading title="Chợ">Gói tài khoản các seller trên web này đăng bán cho nhau.</PageHeading>
      <Tabs
        label="Chợ"
        items={TABS.map(([key, label]) => ({
          to: "/market" + query({ tab: key }),
          label,
          current: key === tab,
        }))}
      />
      <Notice notice={notice} />
      {tab === "" && <Browse run={run} />}
      {tab === "mine" && <Mine run={run} />}
      {tab === "reselling" && <Reselling run={run} />}
      {tab === "trades" && <Trades />}
      {tab === "ranking" && <Ranking />}
      {tab === "wallet" && <Wallet run={run} />}
    </>
  );
}

type Run = ReturnType<typeof useNotice>["run"];

function Browse({ run }: { run: Run }) {
  const { data, error, status, reload } = useApi<(Listing & { resold: boolean })[]>("/market/listings");
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const brand = params.get("brand") ?? "";
  if (!data) return <Pending error={error} status={status} />;
  const term = searchText(q);
  const rows = data.filter((listing) => (!brand || listing.brand === brand) && (!term || searchText(`${listing.name} ${listing.bot} ${listing.brand}`).includes(term)));
  const search = (
    <form className="filters" onSubmit={(event) => event.preventDefault()}>
      <label className="search">
        <Icon name="search" />
        <input
          aria-label="Tìm trên chợ"
          value={q}
          placeholder="Tìm theo tên gói hoặc người bán…"
          onChange={(event) =>
            setParams(query({ q: event.target.value, brand }), {
              replace: true,
            })
          }
        />
      </label>
    </form>
  );
  return (
    <Panel title="Sản phẩm trên chợ" controls={search}>
      <BrandChips brands={data.map((listing) => listing.brand)} current={brand} to={(value) => "/market" + query({ q, brand: value })} />
      <p className="context">
        Lấy xuống treo và đặt giá để bán gói trong bot của bạn, giá bot từ giá tối thiểu treo trở lên. Khi khách mua, ví chợ của bạn bị trừ giá chợ;
        gói của seller khác giao từ kho người bán, gói Nguồn hàng được mua tự động ở nguồn với giá chợ bằng giá nguồn.
      </p>
      <Table
        columns={["#", "Người bán", "Tên sản phẩm", "Giá chợ", "Giá tối thiểu treo", "Chưa bán", "Hành động"]}
        empty="Chợ chưa có gói nào từ seller khác."
        kind="market"
        rows={rows.map((listing, index) => [
          index + 1,
          <strong>{sellerLabel(listing.bot)}</strong>,
          <>
            <BrandMark label={listing.brand} /> <strong>{listing.name}</strong>
            {listing.description && <small>{listing.description.slice(0, 300)}</small>}
          </>,
          <span className="number">{vnd(listing.price)}</span>,
          <span className="number">{vnd(listing.min_price)}</span>,
          <span className="number">{stock(listing.stock)}</span>,
          listing.resold ? (
            <button className="secondary" onClick={() => run(() => del(`/market/listings/${listing.id}/resell`), "Đã gỡ gói khỏi bot của bạn.", reload)}>
              Gỡ
            </button>
          ) : (
            <button
              onClick={() => {
                const price = prompt(
                  `Giá bán trong bot của bạn cho "${listing.name}" (từ ${vnd(listing.min_price)} trở lên):`,
                  String(listing.min_price),
                );
                if (price !== null) run(() => post(`/market/listings/${listing.id}/resell`, { price }), "Đã lấy gói về treo trong bot.", reload);
              }}
            >
              Lấy xuống treo
            </button>
          ),
        ])}
      />
    </Panel>
  );
}

function PriceInputs({ price, minPrice }: { price?: number; minPrice?: number }) {
  return (
    <>
      <label>
        Giá chợ <input name="price" inputMode="numeric" maxLength={13} required defaultValue={price} />
      </label>
      <label>
        Giá tối thiểu treo <input name="min_price" inputMode="numeric" maxLength={13} required defaultValue={minPrice} />
      </label>
    </>
  );
}

function Mine({ run }: { run: Run }) {
  const { data, error, status, reload } = useApi<{ listings: (Listing & { resellers: string[] })[]; choices: { sku: string; name: string; price: number }[] }>(
    "/market/mine",
  );
  if (!data) return <Pending error={error} status={status} />;
  const list = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    run(() => post("/market/listings", formValues(event.currentTarget)), "Đã lưu gói trên chợ.", reload);
  };
  return (
    <>
      <Panel title="Quản lý sản phẩm chợ">
        <p className="context">Giá chợ là giá seller khác trả bạn cho mỗi tài khoản, cộng vào ví chợ của bạn khi bot của họ giao hàng.</p>
        <Table
          columns={["#", "Tên sản phẩm", "Giá chợ", "Giá tối thiểu treo", "Chưa bán", "Seller đang treo", "Cập nhật lần cuối", "Hành động"]}
          empty="Bạn chưa đăng gói nào lên chợ."
          kind="market-mine"
          rows={data.listings.map((listing, index) => [
            index + 1,
            <>
              <BrandMark label={listing.brand} /> <strong>{listing.name}</strong>
            </>,
            <span className="number">{vnd(listing.price)}</span>,
            <span className="number">{vnd(listing.min_price)}</span>,
            <span className="number">{stock(listing.stock)}</span>,
            listing.resellers.length ? listing.resellers.map((bot) => <span key={bot} className="tag">@{bot}</span>) : "—",
            dateLabel(listing.updated),
            <div className="visitor-row-actions">
              <form className="inline-prices" onSubmit={list} key={`${listing.price}-${listing.min_price}`}>
                <input type="hidden" name="sku" value={listing.sku} />
                <PriceInputs price={listing.price} minPrice={listing.min_price} />
                <button>Lưu</button>
              </form>
              <button className="secondary" onClick={() => run(() => del(`/market/listings/${listing.id}`), "Đã gỡ gói khỏi chợ.", reload)}>
                Xóa
              </button>
            </div>,
          ])}
        />
      </Panel>
      <Panel title="Thêm lên chợ">
        {data.choices.length ? (
          <form className="config-form" onSubmit={list}>
            <label>
              Sản phẩm của bạn{" "}
              <select name="sku" required>
                {data.choices.map((choice) => (
                  <option key={choice.sku} value={choice.sku}>
                    {choice.name} · {vnd(choice.price)}
                  </option>
                ))}
              </select>
              <small>Seller khác thấy tên, mô tả và danh mục bạn đặt; tài khoản vẫn nằm trong kho của bạn tới khi bán.</small>
            </label>
            <PriceInputs />
            <div>
              <button>Thêm lên chợ</button>
            </div>
          </form>
        ) : (
          <p>
            Mọi sản phẩm tự nhập của bạn đã ở trên chợ. <Link to="/products/new">Thêm sản phẩm</Link> để có thêm gói.
          </p>
        )}
      </Panel>
    </>
  );
}

type Resale = Listing & {
  ref: string;
  sale_price: number | null;
  orders: number;
  revenue: number;
};
const RESALE_SORTS: Record<string, [string, (listing: Resale) => number]> = {
  "": ["Mặc định", () => 0],
  profit: ["Lợi nhuận/đơn", (listing) => (listing.sale_price || listing.price) - listing.price],
  percent: ["% lợi nhuận", (listing) => ((listing.sale_price || listing.price) - listing.price) / listing.price],
  revenue: ["Doanh thu", (listing) => listing.revenue],
};

function Reselling({ run }: { run: Run }) {
  const { data, error, status, reload } = useApi<Resale[]>("/market/reselling");
  const changes = useApi<{ name: string; note: string; created: number }[]>("/market/changes");
  const [sort, setSort] = useState("");
  if (!data) return <Pending error={error} status={status} />;
  const rows = sort ? [...data].sort((a, b) => RESALE_SORTS[sort][1](b) - RESALE_SORTS[sort][1](a)) : data;
  const sorter = (
    <label className="filters">
      Sắp xếp
      <select value={sort} onChange={(event) => setSort(event.target.value)}>
        {Object.entries(RESALE_SORTS).map(([key, [label]]) => (
          <option key={key} value={key}>
            {label}
          </option>
        ))}
      </select>
    </label>
  );
  return (
    <>
      {!!changes.data?.length && (
        <Panel title="Người bán vừa đổi gói">
          <p className="context">
            Bot của bạn đã tự dùng tên và giá mới. Nếu giá tối thiểu treo tăng cao hơn giá bot của bạn, gói sẽ ẩn khỏi bot cho tới khi bạn sửa giá.
          </p>
          <Table
            columns={["Thời gian", "Gói", "Thay đổi"]}
            empty=""
            kind="market-changes"
            rows={changes.data.map((row) => [dateLabel(row.created), row.name, row.note])}
          />
        </Panel>
      )}
      <Panel title="Sản phẩm đang treo" controls={sorter}>
        <p className="context">Gói bạn lấy từ chợ hiện trong bot như gói thường. Sửa để đổi giá bot, ẩn hoặc giới hạn số bán.</p>
        <Table
          columns={["#", "Sản phẩm", "Nguồn", "Giá nhập → bán", "Lợi nhuận/đơn", "Doanh thu thực tế", "Tồn kho", "Thao tác"]}
          empty="Bạn chưa lấy gói nào từ chợ. Mở Sản phẩm trên chợ để chọn."
          kind="market-resale"
          rows={rows.map((listing, index) => {
            const sale = listing.sale_price || listing.price;
            const profit = sale - listing.price;
            return [
              index + 1,
              <>
                <BrandMark label={listing.brand} /> <strong>{listing.name}</strong>
              </>,
              <span className="tag">{sellerLabel(listing.bot)}</span>,
              <>
                <span className="number">{vnd(listing.price)}</span>
                <small>↓ {vnd(sale)}</small>
              </>,
              <>
                <span className="number">+{vnd(profit)}</span>
                <small>{((profit * 100) / listing.price).toFixed(1)}%</small>
              </>,
              listing.orders ? (
                <>
                  <span className="number">{vnd(listing.revenue)}</span>
                  <small>{listing.orders} đơn</small>
                </>
              ) : (
                "Chưa có đơn"
              ),
              <span className="number">{stock(listing.stock)}</span>,
              <div className="visitor-row-actions">
                <Link className="outline-button" to={`/products/${listing.ref}`}>
                  Sửa
                </Link>
                <button
                  className="secondary"
                  onClick={() => run(() => del(`/market/listings/${listing.id}/resell`), "Đã gỡ gói khỏi bot của bạn.", reload)}
                >
                  Gỡ
                </button>
              </div>,
            ];
          })}
        />
      </Panel>
    </>
  );
}

type Trade = {
  code: string;
  name: string;
  quantity: number;
  cost: number;
  created: number;
  role: string;
  state: string;
  other: string;
  sale: number | null;
  profit: number | null;
  held: number;
  hold_state: string;
};
const TRADE_STATES: Record<string, [string, string]> = {
  done: ["Đã giao", "success"],
  taking: ["Đang lấy hàng", "progress"],
  failed: ["Đã hoàn ví", "attention"],
};
const HOLD_STATES: Record<string, string> = {
  held: "Đang giữ",
  released: "Đã trả",
  refunded: "Đã hoàn người nhập",
};

/** Market purchases and sales of this shop, with the profit on what it resold. */
function Trades() {
  const { data, error, status } = useApi<{
    rows: Trade[];
    profit: number;
    sales: number;
  }>("/market/trades");
  if (!data) return <Pending error={error} status={status} />;
  return (
    <>
      <Metrics label="Đơn hàng chợ">
        <Metric label="Lợi nhuận bán lại" value={vnd(data.profit)} icon="chart" tone="tone-green" />
        <Metric label="Bán qua chợ" value={vnd(data.sales)} icon="safe" tone="tone-gold" />
        <Metric label="Số đơn" value={data.rows.length} icon="stock" tone="tone-blue" />
      </Metrics>
      <Panel title="Đơn hàng chợ">
        <Table
          columns={["Thời gian", "Loại", "Gói", "Với", "Giá chợ", "Bán cho khách", "Lợi nhuận", "Trạng thái"]}
          empty="Chưa có đơn nào qua chợ."
          kind="market-trades"
          rows={data.rows.map((row) => [
            <>
              {dateLabel(row.created)}
              <small>
                <code>{row.code}</code>
              </small>
            </>,
            row.role,
            <>
              {row.name}
              <small>×{row.quantity}</small>
            </>,
            row.other,
            <span className="number">{vnd(row.cost)}</span>,
            row.sale === null ? "—" : vnd(row.sale),
            row.profit === null ? "—" : <span className="number">{(row.profit >= 0 ? "+" : "") + vnd(row.profit)}</span>,
            <>
              <Status text={TRADE_STATES[row.state]?.[0] ?? row.state} tone={TRADE_STATES[row.state]?.[1] ?? ""} />
              {row.held > 0 && (
                <small>
                  Giữ bảo hành {vnd(row.held)} · {HOLD_STATES[row.hold_state] ?? row.hold_state}
                </small>
              )}
            </>,
          ])}
        />
      </Panel>
    </>
  );
}

/** The listings that sold the most across the whole market. */
function Ranking() {
  const { data, error, status } = useApi<
    {
      listing_id: number;
      name: string;
      seller: string;
      sold: number;
      revenue: number;
      resellers: number;
    }[]
  >("/market/ranking");
  if (!data) return <Pending error={error} status={status} />;
  return (
    <Panel title="Bảng xếp hạng chợ">
      <p className="context">Gói bán chạy nhất qua chợ, tính theo số tài khoản đã giao cho mọi người treo.</p>
      <Table
        columns={["#", "Gói", "Người bán", "Đã bán", "Doanh thu chợ", "Số shop treo"]}
        empty="Chợ chưa có đơn nào."
        kind="market-ranking"
        rows={data.map((row, index) => [index + 1, row.name, row.seller, row.sold, vnd(row.revenue), row.resellers])}
      />
    </Panel>
  );
}

export type Deposit = {
  id: number;
  account: string;
  method: string;
  method_label: string;
  txid: string;
  usdt: string;
  amount: number;
  state: string;
  state_label: string;
  tone: string;
  note: string;
  created: number;
};

export type Withdrawal = Deposit & { address: string };

/** A BEP20 TxID opens on BscScan; a Binance transfer ID has nowhere public to look. */
export const Txid = ({ deposit }: { deposit: { method: string; txid: string } }) =>
  deposit.method === "bep20" ? (
    <a className="record-link" href={`https://bscscan.com/tx/${deposit.txid}`} target="_blank" rel="noopener noreferrer">
      <code>{deposit.txid.slice(0, 10)}…{deposit.txid.slice(-6)}</code>
    </a>
  ) : (
    <code>{deposit.txid}</code>
  );

function Wallet({ run }: { run: Run }) {
  const { data, error, status, reload } = useApi<{
    balance: number;
    sales: number;
    purchases: number;
    history: { created: number; kind: string; delta: number; note: string }[];
    deposit: { bep20: string; binance_pay: string; rate: number };
    deposits: Deposit[];
    withdrawals: Withdrawal[];
    withdrawing: number;
    held: number;
    hold: { percent: number; days: number };
    trusted: boolean;
  }>("/market/wallet");
  if (!data) return <Pending error={error} status={status} />;
  const { bep20, binance_pay, rate } = data.deposit;
  const methods: [string, string][] = [];
  if (bep20) methods.push(["bep20", "USDT (BEP20)"]);
  if (binance_pay) methods.push(["binance_pay", "Binance ID"]);

  const send = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    run(() => post("/market/deposits", formValues(form)), "Đã gửi TxID. Quản trị viên kiểm tra xong sẽ cộng ví chợ.", () => {
      form.reset();
      reload();
    });
  };
  const withdraw = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    run(() => post("/market/withdrawals", formValues(form)), "Đã gửi lệnh rút. Tiền đã trừ khỏi ví chợ và sẽ hoàn lại nếu lệnh bị từ chối.", reload);
  };
  const last = data.withdrawals[0];
  return (
    <>
      <Metrics label="Ví chợ">
        <Metric label="Số dư ví chợ" value={vnd(data.balance)} icon="safe" tone="tone-green" />
        <Metric label="Đang chờ rút" value={vnd(data.withdrawing)} icon="clock" tone="tone-gold" />
        <Metric label="Đang giữ bảo hành" value={vnd(data.held)} icon="clock" tone="tone-blue" />
        <Metric label="Bán qua chợ" value={vnd(data.sales)} icon="chart" tone="tone-gold" />
        <Metric label="Nhập hàng chợ" value={vnd(data.purchases)} icon="stock" tone="tone-blue" />
      </Metrics>
      <Panel title="Nạp ví chợ">
        {methods.length && rate ? (
          <>
            <p className="context">
              Chỉ nhận USDT qua BEP20 (BNB Smart Chain) hoặc chuyển Binance ID. Chuyển xong, dán TxID hoặc mã giao dịch để quản trị viên đối soát. Ví
              được cộng theo tỷ giá 1 USDT = {vnd(rate)} sau khi duyệt.
            </p>
            <Details
              items={[
                ...(bep20 ? [["Địa chỉ USDT BEP20", <code>{bep20}</code>] as [string, ReactNode]] : []),
                ...(binance_pay ? [["Binance ID", <code>{binance_pay}</code>] as [string, ReactNode]] : []),
              ]}
            />
            <form className="config-form" onSubmit={send}>
              <label>
                Phương thức
                <select name="method">
                  {methods.map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Số USDT đã chuyển <input name="amount" inputMode="decimal" maxLength={20} required placeholder="Ví dụ: 50" />
              </label>
              <label>
                TxID hoặc mã giao dịch Binance <input name="txid" maxLength={200} autoComplete="off" required placeholder="0x… hoặc mã trong lịch sử Binance Pay" />
              </label>
              <div>
                <button>Gửi xác nhận</button>
              </div>
            </form>
          </>
        ) : (
          <p>Quản trị viên chưa mở nạp ví chợ.</p>
        )}
        <Table
          columns={["Thời gian", "Phương thức", "TxID", "Số tiền", "Trạng thái"]}
          empty="Chưa gửi yêu cầu nạp nào."
          kind="market-deposits"
          rows={data.deposits.map((row) => [
            dateLabel(row.created),
            row.method_label,
            <Txid deposit={row} />,
            <>
              <strong className="number">{row.usdt}</strong>
              <small>{vnd(row.amount)}</small>
            </>,
            <>
              <Status text={row.state_label} tone={row.tone} />
              {row.note && <small>{row.note}</small>}
            </>,
          ])}
        />
      </Panel>
      <Panel title="Rút ví chợ">
        {rate ? (
          <>
            <p className="context">
              Rút USDT về ví BEP20 hoặc Binance ID của bạn theo tỷ giá 1 USDT = {vnd(rate)}. Tiền trừ khỏi ví chợ ngay khi gửi lệnh; quản trị viên
              chuyển xong sẽ đánh dấu Đã chuyển, nếu từ chối thì tiền được hoàn lại.
            </p>
            <form className="config-form" onSubmit={withdraw} key={last?.id ?? 0}>
              <label>
                Nhận qua
                <select name="method" defaultValue={last?.method ?? "bep20"}>
                  <option value="bep20">USDT (BEP20)</option>
                  <option value="binance_pay">Binance ID</option>
                </select>
              </label>
              <label>
                Địa chỉ BEP20 hoặc Binance ID nhận tiền
                <input
                  name="address"
                  defaultValue={last?.address ?? ""}
                  maxLength={42}
                  autoComplete="off"
                  required
                  placeholder="0x… hoặc dãy số Binance ID"
                />
              </label>
              <label>
                Số USDT muốn rút <input name="amount" inputMode="decimal" maxLength={20} required placeholder="Ví dụ: 50" />
              </label>
              <div>
                <button>Gửi lệnh rút</button>
              </div>
            </form>
          </>
        ) : (
          <p>Quản trị viên chưa mở rút ví chợ.</p>
        )}
        <Table
          columns={["Thời gian", "Nhận qua", "Số tiền", "Trạng thái"]}
          empty="Chưa gửi lệnh rút nào."
          kind="market-withdrawals"
          rows={data.withdrawals.map((row) => [
            dateLabel(row.created),
            <>
              {row.method_label}
              <small>{row.address}</small>
            </>,
            <>
              <strong className="number">{row.usdt}</strong>
              <small>{vnd(row.amount)}</small>
            </>,
            <>
              <Status text={row.state_label} tone={row.tone} />
              {row.txid && (
                <small>
                  <Txid deposit={row} />
                </small>
              )}
              {row.note && <small>{row.note}</small>}
            </>,
          ])}
        />
      </Panel>
      <Panel title="Lịch sử nạp/rút và giao dịch chợ">
        <p className="context">
          Ví chợ trả tiền nhập gói từ chợ và nhận tiền khi seller khác bán gói của bạn.{" "}
          {data.trusted
            ? "Bạn là người bán được tin tưởng: nhận đủ tiền ngay khi bán."
            : data.hold.percent
              ? `Mỗi lần bán, ${data.hold.percent}% được giữ ${data.hold.days} ngày để bảo hành rồi mới cộng vào ví.`
              : ""}
        </p>
        <Table
          columns={["Thời gian", "Loại", "Số tiền", "Ghi chú / mã"]}
          empty="Ví chợ chưa có giao dịch."
          kind="market-ledger"
          rows={data.history.map((row) => [dateLabel(row.created), row.kind, <span className="number">{(row.delta > 0 ? "+" : "") + vnd(row.delta)}</span>, row.note])}
        />
      </Panel>
    </>
  );
}
