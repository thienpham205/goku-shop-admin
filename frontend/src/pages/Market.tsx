import type { FormEvent, ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { del, post, query, useApi } from "../api";
import { BrandChips } from "../components/BrandChips";
import { BrandMark } from "../components/BrandMark";
import { Details, Icon, Metric, Metrics, Notice, PageHeading, Panel, Pending, Status, Table, Tabs, useNotice } from "../components/ui";
import { dateLabel, formValues, searchText, stock, vnd } from "../format";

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
  ["wallet", "Ví chợ"],
];

export function Market() {
  const [params] = useSearchParams();
  const tab = TABS.some(([key]) => key === params.get("tab")) ? params.get("tab")! : "";
  const { notice, run } = useNotice();
  return (
    <>
      <PageHeading title="Chợ">Gói tài khoản các seller trên web này đăng bán cho nhau.</PageHeading>
      <Tabs label="Chợ" items={TABS.map(([key, label]) => ({ to: "/market" + query({ tab: key }), label, current: key === tab }))} />
      <Notice notice={notice} />
      {tab === "" && <Browse run={run} />}
      {tab === "mine" && <Mine run={run} />}
      {tab === "reselling" && <Reselling run={run} />}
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
          onChange={(event) => setParams(query({ q: event.target.value, brand }), { replace: true })}
        />
      </label>
    </form>
  );
  return (
    <Panel title="Sản phẩm trên chợ" controls={search}>
      <BrandChips brands={data.map((listing) => listing.brand)} current={brand} to={(value) => "/market" + query({ q, brand: value })} />
      <p className="context">
        Lấy xuống treo để bán gói trong bot của bạn với giá bot từ giá tối thiểu treo trở lên. Khi khách mua, tài khoản giao từ kho người bán và ví chợ
        của bạn bị trừ giá chợ.
      </p>
      <Table
        columns={["#", "Người bán", "Tên sản phẩm", "Giá chợ", "Giá tối thiểu treo", "Chưa bán", "Hành động"]}
        empty="Chợ chưa có gói nào từ seller khác."
        kind="market"
        rows={rows.map((listing, index) => [
          index + 1,
          <strong>@{listing.bot}</strong>,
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
            <button onClick={() => run(() => post(`/market/listings/${listing.id}/resell`), "Đã lấy gói về treo trong bot.", reload)}>Lấy xuống treo</button>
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

function Reselling({ run }: { run: Run }) {
  const { data, error, status, reload } = useApi<(Listing & { ref: string; sale_price: number | null; orders: number; revenue: number })[]>("/market/reselling");
  if (!data) return <Pending error={error} status={status} />;
  return (
    <Panel title="Sản phẩm đang treo">
      <p className="context">Gói bạn lấy từ chợ hiện trong bot như gói thường. Sửa để đổi giá bot, ẩn hoặc giới hạn số bán.</p>
      <Table
        columns={["#", "Sản phẩm", "Nguồn", "Giá nhập → bán", "Lợi nhuận/đơn", "Doanh thu thực tế", "Tồn kho", "Thao tác"]}
        empty="Bạn chưa lấy gói nào từ chợ. Mở Sản phẩm trên chợ để chọn."
        kind="market-resale"
        rows={data.map((listing, index) => {
          const sale = listing.sale_price || listing.price;
          const profit = sale - listing.price;
          return [
            index + 1,
            <>
              <BrandMark label={listing.brand} /> <strong>{listing.name}</strong>
            </>,
            <span className="tag">@{listing.bot}</span>,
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
              <button className="secondary" onClick={() => run(() => del(`/market/listings/${listing.id}/resell`), "Đã gỡ gói khỏi bot của bạn.", reload)}>
                Gỡ
              </button>
            </div>,
          ];
        })}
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

/** A BEP20 TxID opens on BscScan; a Binance transfer ID has nowhere public to look. */
export const Txid = ({ deposit }: { deposit: Deposit }) =>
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
  return (
    <>
      <Metrics label="Ví chợ">
        <Metric label="Số dư ví chợ" value={vnd(data.balance)} icon="safe" tone="tone-green" />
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
      <Panel title="Lịch sử nạp/rút và giao dịch chợ">
        <p className="context">
          Ví chợ trả tiền nhập gói từ chợ và nhận tiền khi seller khác bán gói của bạn. Liên hệ quản trị viên để rút ví chợ.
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
