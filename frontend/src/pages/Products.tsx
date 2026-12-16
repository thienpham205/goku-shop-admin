import { type FormEvent, type ReactNode, useEffect } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { del, post, put, query, useApi } from "../api";
import { BrandChips } from "../components/BrandChips";
import { Details, Icon, Metric, Metrics, Notice, PageHeading, Pager, Panel, Pending, Status, Table, useNotice } from "../components/ui";
import { dateLabel, formValues, group, searchText, sellerLabel, stock, usdt, vnd } from "../format";

export type Product = {
  ref: string;
  name: string;
  brand: string;
  source: "own" | "market" | "supplier";
  bot: string;
  listing: number | null;
  price: number | null;
  price_label: string;
  source_price: number | null;
  sale_price: number | null;
  ctv_price: number | null;
  kind: string;
  remaining: number | null;
  stock: number | null;
  hidden: boolean;
  featured: boolean;
};

type ProductDetailData = Product & {
  stock_limit: number | null;
  rate: number | null;
  market: { id: number; bot: string; price: number; min_price: number } | null;
  own: {
    name: string;
    price: number;
    category: string;
    kind: string;
    description: string;
    guide: string;
    sold: boolean;
    items: {
      id: number;
      content: string;
      created: number | null;
      market: boolean;
      order: string;
    }[];
  } | null;
};

const PAGE = 50;
const MAX_DESCRIPTION = 1000;
const MAX_GUIDE = 3000;

const sourceLabel = (product: Product) =>
  product.source === "own" ? "Hàng của shop" : product.source === "market" ? `Chợ · ${sellerLabel(product.bot)}` : product.brand;

export function Products() {
  const { data, error, status, reload } = useApi<{
    products: Product[];
    updated: number | null;
    on_sale: number;
    rate: number | null;
  }>("/products");
  const [params, setParams] = useSearchParams();
  const { notice, run } = useNotice();
  const q = params.get("q") ?? "";
  const brand = params.get("brand") ?? "";
  const page = Math.max(1, Number(params.get("page")) || 1);
  if (!data) return <Pending error={error} status={status} />;

  const term = searchText(q);
  const rows = data.products.filter(
    (product) => (!brand || product.brand === brand) && (!term || searchText(`${product.name} ${product.brand}`).includes(term)),
  );
  const link = (values: Record<string, string | number>) => "/" + query({ q, brand, ...values });
  const toggle = (product: Product) =>
    run(
      () =>
        post(`/products/${product.ref}/visibility`, {
          hidden: !product.hidden,
        }),
      product.hidden ? "Đã hiện gói trong bot." : "Đã ẩn gói khỏi bot.",
      reload,
    );
  const drop = (product: Product) => run(() => del(`/market/listings/${product.listing}/resell`), "Đã gỡ gói chợ khỏi bot.", reload);

  const table = rows.slice((page - 1) * PAGE, page * PAGE).map((product, index) => {
    const own = product.source === "own";
    return [
      (page - 1) * PAGE + index + 1,
      <>
        <strong>{product.name}</strong>
        <br />
        <span className="tag">{sourceLabel(product)}</span>
        {product.hidden && <Status text="Đang ẩn" tone="attention" />}
        {product.featured && <Status text="Nổi bật" tone="success" />}
      </>,
      product.price === null ? (
        <>
          <span className="number">{product.price_label}</span>
          <small>Chưa hỗ trợ giao tự động</small>
        </>
      ) : (
        <>
          <strong className="number">{vnd(product.price)}</strong>
          {product.source === "supplier" && product.sale_price && product.source_price !== null && <small>Giá nguồn {vnd(product.source_price)}</small>}
        </>
      ),
      <span className="number">{usdt(product.price, data.rate)}</span>,
      <>
        <span className="number">{stock(product.remaining)}</span>
        {own && <small>Kho {stock(product.stock)}</small>}
      </>,
      <div className="visitor-row-actions">
        {own && (
          <Link className="outline-button" to={`/products/${product.ref}#stock`}>
            Xem
          </Link>
        )}
        <Link className="outline-button" to={`/products/${product.ref}`}>
          Sửa
        </Link>
        {own && (
          <Link className="outline-button" to={`/products/${product.ref}#add-stock`}>
            Thêm TK
          </Link>
        )}
        {(product.price !== null || own) && (
          <button className="secondary" onClick={() => toggle(product)}>
            {product.hidden ? "Hiện" : "Ẩn"}
          </button>
        )}
        {product.listing !== null && (
          <button className="secondary" onClick={() => drop(product)}>
            Gỡ
          </button>
        )}
      </div>,
    ];
  });

  const filters = (
    <form className="filters" onSubmit={(event) => event.preventDefault()}>
      <label className="search">
        <Icon name="search" />
        <input
          aria-label="Tìm sản phẩm"
          value={q}
          placeholder="Tìm sản phẩm…"
          onChange={(event) =>
            setParams(query({ q: event.target.value, brand }), {
              replace: true,
            })
          }
        />
      </label>
      <button type="button" className="outline-button" onClick={reload}>
        Làm mới
      </button>
      <Link className="outline-button" to="/products/new">
        Thêm sản phẩm
      </Link>
    </form>
  );
  return (
    <>
      <PageHeading title="Sản phẩm">Gói từ nguồn hàng, hàng tự nhập và gói lấy từ chợ, bán trực tiếp trong bot.</PageHeading>
      <Notice notice={notice} />
      <Panel
        title="Sản phẩm và tồn kho"
        controls={filters}
        summary={
          <Metrics label="Tình trạng danh mục">
            <Metric label="Sản phẩm" value={group(data.products.length)} icon="grid" tone="tone-green" />
            <Metric label="Đang bán trong bot" value={group(data.on_sale)} icon="stock" tone="tone-gold" />
            <Metric label="Nguồn hàng cập nhật · GMT+7" value={data.updated ? dateLabel(data.updated) : "Chưa có dữ liệu"} icon="clock" tone="tone-blue" />
          </Metrics>
        }
      >
        <BrandChips brands={data.products.map((product) => product.brand)} current={brand} to={(value) => "/" + query({ q, brand: value })} />
        <p className="context">
          <strong>{rows.length} sản phẩm</strong> · Giá bot là giá khách trả; để trống khi sửa để bán theo giá nguồn. Chọn và sắp xếp gói Nổi bật trong{" "}
          <Link to="/bot-config?tab=featured">Cấu hình bot › Sản phẩm nổi bật</Link>.{" "}
          {data.rate ? `Giá USDT theo tỷ giá ${vnd(data.rate)}/USDT.` : "Đặt tỷ giá USDT trong Cấu hình bot › Binance để xem giá USDT."}
        </p>
        <Table columns={["#", "Tên sản phẩm", "Giá bot", "Giá USDT", "Chưa bán", "Hành động"]} rows={table} empty="Không có sản phẩm phù hợp." kind="products" />
        <Pager page={page} more={page * PAGE < rows.length} to={(target) => link({ page: target })} />
      </Panel>
    </>
  );
}

function CategoryInput({ value }: { value: string }) {
  const { data } = useApi<string[]>("/categories");
  if (!data) return null;
  return (
    <label>
      Danh mục{" "}
      <select name="category" defaultValue={value}>
        <option value="">Tự nhận theo tên sản phẩm</option>
        {data.map((label) => (
          <option key={label}>{label}</option>
        ))}
      </select>
      <small>Bot xếp sản phẩm vào mục thương hiệu này và dùng emoji của mục đó.</small>
    </label>
  );
}

/** Account stock is handed over from the inventory; a slot asks the buyer for an email and the shop finishes it by hand. */
const KindInput = ({ value = "account" }: { value?: string }) => (
  <label>
    Loại sản phẩm
    <select name="kind" defaultValue={value}>
      <option value="account">Tài khoản cấp sẵn (giao từ kho)</option>
      <option value="slot">Slot (khách nhập email, shop xử lý tay)</option>
    </select>
    <small>Đơn slot vào Đơn hàng chờ; làm xong bấm Đã xong để gửi kết quả cho khách, hoặc Hủy để hoàn tiền.</small>
  </label>
);

const CtvInput = ({ value }: { value: number | null }) => (
  <label>
    Giá CTV (VND) <input name="ctv_price" inputMode="numeric" maxLength={13} defaultValue={value ?? ""} placeholder="Để trống: CTV trả giá thường" />
    <small>Khách được đánh dấu CTV ở trang Người truy cập bot sẽ trả giá này.</small>
  </label>
);

function TextInputs({ description = "", guide = "" }: { description?: string; guide?: string }) {
  return (
    <>
      <label>
        Mô tả sản phẩm{" "}
        <textarea name="description" rows={4} maxLength={MAX_DESCRIPTION} defaultValue={description} placeholder="Ví dụ: Tài khoản dùng riêng, bảo hành 30 ngày" />
        <small>Hiện trong trang chi tiết sản phẩm trên bot.</small>
      </label>
      <label>
        Hướng dẫn sử dụng{" "}
        <textarea name="guide" rows={4} maxLength={MAX_GUIDE} defaultValue={guide} placeholder="Ví dụ: Đăng nhập trên web, không đổi mật khẩu" />
        <small>Bot gửi cho khách ngay sau tài khoản đã mua.</small>
      </label>
    </>
  );
}

export function NewProduct() {
  const navigate = useNavigate();
  const { notice, run } = useNotice();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = formValues(event.currentTarget);
    await run(async () => {
      const { ref } = await post<{ ref: string }>("/products", values);
      navigate(`/products/${ref}`, { state: { notice: "Đã thêm sản phẩm." } });
    });
  }

  return (
    <>
      <Link className="back-link" to="/">
        ← Sản phẩm
      </Link>
      <PageHeading title="Thêm sản phẩm">Bán tài khoản bạn tự nhập kho.</PageHeading>
      <Notice notice={notice} />
      <Panel title="Sản phẩm mới">
        <form className="config-form" onSubmit={submit}>
          <label>
            Tên sản phẩm <input name="name" maxLength={120} required placeholder="Ví dụ: Netflix Premium 1 tháng" />
          </label>
          <CategoryInput value="" />
          <label>
            Giá bán (VND) <input name="price" inputMode="numeric" maxLength={13} required placeholder="Ví dụ: 50000" />
          </label>
          <KindInput />
          <TextInputs />
          <label>
            Tài khoản ban đầu (tùy chọn) <textarea name="items" rows={6} placeholder="Mỗi dòng một tài khoản, ví dụ email|mật khẩu" />
            <small>Bot giao lần lượt từng dòng cho khách sau khi thanh toán.</small>
          </label>
          <div className="adjustment-buttons">
            <button>Thêm sản phẩm</button>
            <Link className="outline-button" to="/">
              Quay lại
            </Link>
          </div>
        </form>
      </Panel>
    </>
  );
}

export function ProductDetail() {
  const { reference = "" } = useParams();
  const { data, error, status, reload } = useApi<ProductDetailData>(`/products/${reference}`);
  const { notice, run } = useNotice();
  const navigate = useNavigate();
  const location = useLocation();
  const loaded = !!data;
  useEffect(() => {
    if (loaded && location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
  }, [loaded, location.hash]);
  if (!data) return <Pending error={error} status={status} />;

  const { own, market } = data;
  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    run(() => put(`/products/${reference}`, formValues(event.currentTarget)), "Đã lưu sản phẩm.", reload);
  };
  const toggle = () => run(() => post(`/products/${reference}/visibility`, { hidden: !data.hidden }), data.hidden ? "Đã hiện gói trong bot." : "Đã ẩn gói khỏi bot.", reload);
  const addStock = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    run(() => post(`/products/${reference}/stock`, formValues(form)), "Đã nhập thêm tài khoản vào kho.", () => {
      form.reset();
      reload();
    });
  };
  const remove = () => {
    if (confirm("Xóa sản phẩm cùng mọi tài khoản chưa bán trong kho?"))
      run(() => del(`/products/${reference}`), undefined, () => navigate("/", { state: { notice: "Đã xóa sản phẩm." } }));
  };

  const fields: [string, ReactNode][] = [
    ["Nguồn", own ? "Hàng của shop" : market ? `Chợ · ${sellerLabel(market.bot)}` : "Nguồn hàng"],
    ["Thương hiệu", data.brand],
  ];
  if (market) fields.push(["Giá chợ", vnd(market.price)], ["Giá tối thiểu treo", vnd(market.min_price)]);
  else if (!own) fields.push(["Giá nguồn", data.price_label]);
  fields.push(
    ["Giá bot", data.price !== null ? vnd(data.price) : "Chưa hỗ trợ giao tự động"],
    ["Giá USDT", usdt(data.price, data.rate)],
    ["Chưa bán", stock(data.remaining)],
    ["Trạng thái", data.hidden ? "Đang ẩn khỏi bot" : "Đang bán"],
    [
      "Nổi bật",
      <>
        {data.featured ? "Có" : "Không"} · <Link to="/bot-config?tab=featured">Sửa trong Cấu hình bot</Link>
      </>,
    ],
  );

  return (
    <>
      <Link className="back-link" to="/">
        ← Sản phẩm
      </Link>
      <PageHeading title={data.name} />
      <Notice notice={notice} />
      <section className="panel">
        <Details items={fields} />
        <div className="related-tabs">
          <button className="secondary" onClick={toggle}>
            {data.hidden ? "Hiện" : "Ẩn"}
          </button>
        </div>
      </section>
      <Panel title="Sửa sản phẩm">
        {/* key: the form shows fresh values after each save */}
        <form className="config-form" onSubmit={save} key={JSON.stringify([own, data.sale_price, data.ctv_price, data.stock_limit])}>
          {own ? (
            <>
              <label>
                Tên sản phẩm <input name="name" maxLength={120} required defaultValue={own.name} />
              </label>
              <CategoryInput value={own.category} />
              <label>
                Giá bán (VND) <input name="price" inputMode="numeric" maxLength={13} required defaultValue={own.price} />
              </label>
              <CtvInput value={data.ctv_price} />
              <KindInput value={own.kind} />
              <TextInputs description={own.description} guide={own.guide} />
            </>
          ) : (
            <>
              <label>
                Giá bot (VND){" "}
                <input
                  name="sale_price"
                  inputMode="numeric"
                  maxLength={13}
                  required={!!market}
                  defaultValue={data.sale_price ?? ""}
                  placeholder={market ? `Từ ${vnd(market.min_price)}` : `Theo giá nguồn${data.source_price ? ` · ${vnd(data.source_price)}` : ""}`}
                />
                <small>
                  {market
                    ? "Khách trả giá này; ví chợ của bạn trả giá chợ cho người bán. Không thấp hơn giá tối thiểu treo."
                    : "Khách trả giá này; cửa hàng vẫn mua ở nguồn theo giá nguồn. Để trống để bán theo giá nguồn."}
                </small>
              </label>
              <label>
                Giới hạn bán <input type="number" min={0} max={100000} name="limit" defaultValue={data.stock_limit ?? ""} placeholder="Theo kho" />
                <small>Để trống để bán theo tồn kho, nhập 0 để ẩn gói.</small>
              </label>
              <CtvInput value={data.ctv_price} />
            </>
          )}
          <div className="adjustment-buttons">
            <button>Lưu</button>
            <button type="button" className="outline-button" onClick={reload}>
              Tải lại
            </button>
          </div>
        </form>
      </Panel>
      {own && own.kind !== "slot" && (
        <>
          <section className="panel" id="add-stock">
            <h2>Thêm tài khoản</h2>
            <form className="config-form" onSubmit={addStock}>
              <label>
                Tài khoản <textarea name="items" rows={6} required placeholder="Mỗi dòng một tài khoản, ví dụ email|mật khẩu" />
                <small>Dòng trùng với tài khoản đã có sẽ được bỏ qua.</small>
              </label>
              <div>
                <button>Thêm vào kho</button>
              </div>
            </form>
          </section>
          <section id="stock">
            <h2 className="history-heading">Kho tài khoản</h2>
            <Table
              columns={["Tài khoản", "Trạng thái", "Thao tác"]}
              empty="Kho trống."
              kind="stock"
              rows={own.items.map((item) => [
                <code>{item.content}</code>,
                item.market ? (
                  <>
                    <Status text="Bán qua chợ" tone="success" />
                    <small>{dateLabel(item.created)}</small>
                  </>
                ) : item.order ? (
                  <>
                    <Status text="Đã bán" tone="success" />
                    <small>
                      <Link to={`/orders/${item.order}`}>{item.order}</Link> · {dateLabel(item.created)}
                    </small>
                  </>
                ) : (
                  <Status text="Chưa bán" />
                ),
                item.order || item.market ? (
                  ""
                ) : (
                  <button className="secondary" onClick={() => run(() => del(`/products/${reference}/items/${item.id}`), "Đã xóa tài khoản khỏi kho.", reload)}>
                    Xóa
                  </button>
                ),
              ])}
            />
          </section>
          <section className="panel">
            <h2>Xóa sản phẩm</h2>
            {own.sold ? (
              <p>Sản phẩm đã có đơn nên chỉ ẩn được, không xóa được.</p>
            ) : (
              <>
                <p>Xóa sản phẩm cùng mọi tài khoản chưa bán trong kho.</p>
                <button className="secondary" onClick={remove}>
                  Xóa sản phẩm
                </button>
              </>
            )}
          </section>
        </>
      )}
    </>
  );
}
