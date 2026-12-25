import { type FormEvent, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { BrandChips } from "../components/BrandChips";
import { BrandMark } from "../components/BrandMark";
import { post, put, query, useApi } from "../api";
import { Icon, Metric, Metrics, Notice, PageHeading, Panel, Pending, Status, Table, Tabs, useNotice } from "../components/ui";
import { dateLabel, formValues, group, optionalVnd, searchText, vnd } from "../format";
import { tr } from "../i18n";

type Run = ReturnType<typeof useNotice>["run"];

/** The main source and the admin's other sources, one tab each. */
export function Sources() {
  const sources = useApi<{ kind: string; name: string; key: boolean }[]>("/sources");
  const { notice, run } = useNotice();
  const [params] = useSearchParams();
  const tab = params.get("tab") ?? "";
  return (
    <>
      <PageHeading title="Nguồn hàng">Các nguồn API quản trị viên nhập hàng: khóa, số dư và danh mục của từng nguồn.</PageHeading>
      <Tabs
        label="Nguồn hàng"
        items={[
          { to: "/sources", label: "Nguồn chính", current: tab === "" },
          ...(sources.data ?? []).map((source) => ({
            to: "/sources" + query({ tab: source.kind }),
            label: source.key ? source.name + " ✓" : source.name,
            current: tab === source.kind,
          })),
        ]}
      />
      <Notice notice={notice} />
      {tab === "" ? <SourcePanel run={run} /> : <ProviderPanel key={tab} kind={tab} run={run} done={sources.reload} />}
    </>
  );
}

type Provider = {
  name: string;
  currency: string;
  rate: number;
  key: boolean;
  synced: number;
  balance: string | null;
  balance_vnd: number | null;
  error: string;
  products: number;
  markup: number;
  items: Item[];
};

/** One other source: its key, balance and catalog as its API last answered. */
function ProviderPanel({ kind, run, done }: { kind: string; run: Run; done: () => void }) {
  const { data, error, status, reload } = useApi<Provider>(`/sources/${kind}`);
  if (!data) return <Pending error={error} status={status} />;
  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = formValues(form);
    run(() => put(`/sources/${kind}`, { key: values.key ?? "", forget: "forget" in values }), `Đã lưu khóa ${data.name}.`, () => {
      form.reset();
      reload();
      done();
    });
  };
  return (
    <Panel
      title={data.name}
      controls={
        data.key && (
          <button className="outline-button" onClick={() => run(() => post(`/sources/${kind}/sync`), `Đã đồng bộ ${data.name}.`, reload)}>
            Đồng bộ ngay
          </button>
        )
      }
      summary={
        data.key && (
          <Metrics label={data.name}>
            <Metric label={`Số dư tại nguồn · ${data.currency}`} value={data.balance ?? "—"} icon="deposit" tone="tone-green" />
            <Metric label="Quy ra VND" value={optionalVnd(data.balance_vnd)} icon="safe" tone="tone-gold" />
            <Metric label="Gói tại nguồn" value={data.products} icon="stock" tone="tone-blue" />
          </Metrics>
        )
      }
    >
      <p className="context">
        Gói của nguồn này nằm chung trên chợ với các nguồn khác, dưới tên Nguồn hàng. Đặt % lợi nhuận ở dưới để hưởng phần chênh. Khi khách mua,
        bot mua ở nguồn bằng khóa này (trừ tiền thật ở nguồn) rồi trừ giá chợ ở ví chợ của seller. Tự đồng bộ 5 phút một lần
        {data.synced ? `, lần gần nhất ${dateLabel(data.synced)}` : ""}.
        {data.currency !== "VND" && data.rate > 0 && ` Giá ${data.currency} quy ra VND theo tỷ giá ví chợ: ${group(data.rate)} đ.`}
      </p>
      {data.error && <Notice notice={{ text: data.error, error: true }} />}
      {data.currency !== "VND" && !data.rate && (
        <Notice notice={{ text: "Chưa có tỷ giá USDT nên gói của nguồn này chưa lên chợ: lưu tỷ giá ở Ví chợ › Cấu hình nạp rồi đồng bộ lại.", error: true }} />
      )}
      <form className="config-form" onSubmit={save}>
        <label>
          Khóa API {data.name}
          <input name="key" type="password" maxLength={300} autoComplete="off" placeholder={data.key ? "Đã lưu · dán khóa mới để thay" : "Dán khóa API"} />
        </label>
        {data.key && (
          <label className="config-checkbox">
            <input type="checkbox" name="forget" /> Xóa khóa đã lưu (gói của nguồn này trên chợ chuyển sang hết hàng)
          </label>
        )}
        <div>
          <button>Lưu khóa</button>
        </div>
      </form>
      {data.key && <SourceTable items={data.items} markup={data.markup} tab={kind} currency={data.currency} run={run} reload={reload} />}
    </Panel>
  );
}

type Item = {
  id: number;
  name: string;
  brand: string;
  price: number;
  own_price: number | null;
  own_markup: number | null;
  hidden: boolean;
  source_price: number | null;
  amount?: string | null;
  stock: number;
  resellers: { account: string; bot: string }[];
};

/** Hundredths of a percent as typed: 1250 is "12,5". */
const percent = (markup: number) => String(markup / 100).replace(".", ",");
const custom = (item: Item) => item.own_price !== null || item.own_markup !== null;

/** What a source has on the market, by brand, with the admin's profit on all of it and on each product. */
function SourceTable({ items, markup, tab, currency, run, reload }: { items: Item[]; markup: number; tab: string; currency?: string; run: Run; reload: () => void }) {
  const [term, setTerm] = useState("");
  const [params] = useSearchParams();
  const brand = params.get("brand") ?? "";
  return (
    <>
      <form
        className="config-form source-markup"
        key={markup}
        onSubmit={(event) => {
          event.preventDefault();
          run(() => put(`/sources/${tab || "main"}/markup`, { markup: formValues(event.currentTarget).markup ?? "" }), "Đã áp dụng lợi nhuận chung.", reload);
        }}
      >
        <label>
          Lợi nhuận chung của nguồn này (%)
          <input name="markup" defaultValue={percent(markup)} inputMode="decimal" maxLength={8} required />
        </label>
        <button>Áp dụng</button>
        <p className="context">
          Giá chợ = giá nguồn + % này, tự tăng giảm theo giá nguồn. Gói đã đặt % hoặc giá riêng ở bảng dưới giữ mức riêng. Seller nào đang bán thấp
          hơn giá chợ mới thì gói đó tạm ẩn trong bot của họ cho đến khi họ tăng giá bán.
        </p>
      </form>
      <label className="search source-search">
        <Icon name="search" />
        <input aria-label="Tìm gói nguồn" placeholder="Nhập tên gói nguồn…" value={term} onChange={(event) => setTerm(event.target.value)} />
      </label>
      <BrandChips brands={items.map((item) => item.brand)} current={brand} to={(value) => "/sources" + query({ tab, brand: value })} />
      <Table
        kind="source-prices"
        empty={term ? "Không có gói nào khớp." : "Chưa có gói nào từ nguồn. Bấm Đồng bộ ngay."}
        columns={["Gói nguồn", "Giá nguồn", "Giá chợ", "Seller đang treo", "Trên chợ"]}
        // a source lists hundreds of products: show the ones the admin looks for, priced or hidden ones first
        rows={items
          .filter((item) => (!brand || item.brand === brand) && (!term || searchText(item.name).includes(searchText(term))))
          .sort((a, b) => Number(b.hidden || custom(b)) - Number(a.hidden || custom(a)) || b.resellers.length - a.resellers.length)
          .slice(0, brand || term ? 100 : 20)
          .map((item) => [
          <>
            <span className="product-name">
              <BrandMark label={item.brand} /> <strong>{item.name}</strong>
            </span>
            <small>{item.stock >= 999_999 ? "Không giới hạn" : `Còn ${item.stock}`}</small>
          </>,
          <>
            {optionalVnd(item.source_price)}
            {currency && currency !== "VND" && item.amount && <small>{item.amount} {currency}</small>}
          </>,
          <form
            className="inline-price"
            key={`${item.id}:${item.price}:${item.own_price}:${item.own_markup}`}
            onSubmit={(event) => {
              event.preventDefault();
              const { value = "", unit = "markup" } = formValues(event.currentTarget);
              run(() => put(`/wallets/source/${item.id}/price`, { [unit]: value }), value ? "Đã lưu giá chợ." : "Đã về lợi nhuận chung.", reload);
            }}
          >
            <input name="value" inputMode="decimal" maxLength={14} placeholder={percent(markup)} aria-label={`Lợi nhuận hoặc giá chợ của ${item.name}`}
              defaultValue={item.own_price !== null ? group(item.own_price) : item.own_markup !== null ? percent(item.own_markup) : ""} />
            <select name="unit" defaultValue={item.own_price !== null ? "price" : "markup"} aria-label={`Cách tính giá chợ của ${item.name}`}>
              <option value="markup">% lợi nhuận</option>
              <option value="price">đ cố định</option>
            </select>
            <button className="outline-button">Lưu</button>
            <small>Đang bán {vnd(item.price)}{item.source_price && item.price > item.source_price ? ` · lời ${vnd(item.price - item.source_price)}` : ""}</small>
            <small>{item.own_price !== null ? "Giá cố định riêng" : item.own_markup !== null ? `Lợi nhuận riêng ${percent(item.own_markup)}%` : `Theo lợi nhuận chung ${percent(markup)}%`}</small>
          </form>,
          item.resellers.length ? (
            <div className="seller-list">
              <strong>{item.resellers.length} seller</strong>
              {item.resellers.map((seller) => (
                <div key={seller.account}>
                  <Link to={`/users/${encodeURIComponent(seller.account)}`}>{seller.account}</Link>
                  {seller.bot && <small>@{seller.bot}</small>}
                </div>
              ))}
            </div>
          ) : (
            "0"
          ),
          <div className="order-delivery">
            {item.hidden ? <Status text="Đang ẩn" tone="attention" /> : <Status text="Đang hiện" tone="success" />}
            <button
              className="outline-button"
              aria-label={`${tr(item.hidden ? "Hiện" : "Ẩn")} ${item.name}`}
              onClick={() =>
                run(
                  () => put(`/wallets/source/${item.id}/visibility`, { hidden: !item.hidden }),
                  item.hidden ? `Đã hiện lại "${item.name}" trên chợ và bot của các seller đang treo.` : `Đã ẩn "${item.name}" khỏi chợ và bot của mọi seller.`,
                  reload,
                )
              }
            >
              <Icon name={item.hidden ? "eye" : "eye-off"} /> {item.hidden ? "Hiện" : "Ẩn"}
            </button>
          </div>,
        ])}
      />
      {!brand && !term && items.length > 20 && (
        <p className="context">Hiện 20 gói đầu: chọn hãng ở trên hoặc gõ tên để xem các gói khác trong {items.length} gói.</p>
      )}
    </>
  );
}

type Source = {
  key: boolean;
  seller: string;
  synced: number | null;
  listed: number;
  balance: number | null;
  error: string;
  earned: number;
  markup: number;
  items: Item[];
};

/** The source API behind the admin's key: every product there is on the market as the admin's. */
function SourcePanel({ run }: { run: ReturnType<typeof useNotice>["run"] }) {
  const { data, error, status, reload } = useApi<Source>("/wallets/source");
  if (!data)
    return (
      <Panel title="Nguồn hàng">
        <Pending error={error} status={status} />
      </Panel>
    );
  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = formValues(form);
    run(
      () =>
        put("/wallets/source", {
          key: values.key ?? "",
          forget: "forget" in values,
        }),
      "Đã lưu khóa nguồn hàng.",
      () => {
        form.reset();
        reload();
      },
    );
  };
  return (
    <Panel
      title="Nguồn hàng"
      controls={
        data.key && (
          <button className="outline-button" onClick={() => run(() => post("/wallets/source/sync"), "Đã đồng bộ nguồn hàng.", reload)}>
            Đồng bộ ngay
          </button>
        )
      }
      summary={
        data.key && (
          <Metrics label="Nguồn hàng">
            <Metric label="Số dư tại nguồn" value={optionalVnd(data.balance)} icon="deposit" tone="tone-green" />
            <Metric label="Gói nguồn trên chợ" value={data.listed} icon="stock" tone="tone-blue" />
            <Metric label={`Seller đã trả · ví chợ ${data.seller}`} value={vnd(data.earned)} icon="safe" tone="tone-gold" />
          </Metrics>
        )
      }
    >
      <p className="context">
        Mọi gói của nguồn hàng hiện trên chợ dưới tên Nguồn hàng. Đặt % lợi nhuận ở dưới để hưởng phần chênh. Seller lấy gói xuống treo và tự đặt giá bán. Khi khách mua, hệ thống mua ở nguồn bằng khóa này (trừ số dư tại nguồn đúng giá nguồn)
        rồi trừ giá chợ ở ví chợ của seller. Tự đồng bộ 5 phút một lần
        {data.synced ? `, lần gần nhất ${dateLabel(data.synced)}` : ""}.
      </p>
      {data.error && <Notice notice={{ text: data.error, error: true }} />}
      <form className="config-form" onSubmit={save}>
        <label>
          Khóa API nguồn hàng
          <input
            name="key"
            type="password"
            maxLength={200}
            autoComplete="off"
            placeholder={data.key ? "Đã lưu · dán khóa mới để thay" : "Dán khóa API"}
          />
        </label>
        {data.key && (
          <label className="config-checkbox">
            <input type="checkbox" name="forget" /> Xóa khóa đã lưu (gói nguồn trên chợ chuyển sang hết hàng)
          </label>
        )}
        <div>
          <button>Lưu khóa</button>
        </div>
      </form>
      {data.key && <SourceTable items={data.items} markup={data.markup} tab="" run={run} reload={reload} />}
    </Panel>
  );
}

