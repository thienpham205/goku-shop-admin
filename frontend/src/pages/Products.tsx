import { type FormEvent, type ReactNode, useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { del, post, put, query, useApi } from "../api";
import { BrandChips } from "../components/BrandChips";
import { BrandMark } from "../components/BrandMark";
import { ask, Details, Icon, Metric, Metrics, Notice, PageHeading, Pager, Panel, Pending, SellerName, Status, Table, useModal, useNotice } from "../components/ui";
import { botUsdt, dateLabel, formValues, group, searchText, stock, vnd } from "../format";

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
  usdt_price: number | null;
  margin: string | null;
  promotions: Tier[];
  kind: string;
  remaining: number | null;
  stock: number | null;
  hidden: boolean;
  featured: boolean;
  on_market: number | null;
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
      added: number | null;
      market: boolean;
      hand: boolean;
      order: string;
    }[];
  } | null;
};

/** A quantity promotion as the bot stores it; usdt is the Global price per unit in cents. */
type Tier = { kind: "bonus" | "percent" | "price"; min: number; bonus?: number; percent?: number; price?: number; usdt?: number };

const PROMOTION_KINDS = { bonus: "Mua nhiều tặng thêm", percent: "Mua nhiều giảm giá", price: "Mua nhiều set giá" } as const;

const tierLabel = (tier: Tier) =>
  tier.kind === "bonus"
    ? `Mua ${tier.min} tặng ${tier.bonus}`
    : tier.kind === "percent"
      ? `Mua từ ${tier.min} giảm ${tier.percent}%`
      : `Mua từ ${tier.min} giá ${vnd(tier.price ?? 0)}`;

const PAGE = 50;

export function Products() {
  const { data, error, status, reload } = useApi<{
    products: Product[];
    updated: number | null;
    on_sale: number;
    rate: number | null;
  }>("/products");
  const [params, setParams] = useSearchParams();
  const { notice, run } = useNotice();
  const [open, setOpen] = useState<{ kind: "edit" | "stock" | "add-stock" | "promotions"; product: Product } | null>(null);
  const [sales, setSales] = useState<"wallet" | "affiliate" | null>(null);
  const q = params.get("q") ?? "";
  const brand = params.get("brand") ?? "";
  const adding = params.get("add") === "1";
  const page = Math.max(1, Number(params.get("page")) || 1);
  if (!data) return <Pending error={error} status={status} />;

  const term = searchText(q);
  const rows = data.products.filter(
    (product) => (!brand || product.brand === brand) && (!term || searchText(`${product.name} ${product.brand}`).includes(term)),
  );
  const link = (values: Record<string, string | number>) => "/" + query({ q, brand, ...values });
  const toggle = (product: Product) =>
    run(() => post(`/products/${product.ref}/visibility`, { hidden: !product.hidden }), product.hidden ? "Đã hiện gói trong bot." : "Đã ẩn gói khỏi bot.", reload);
  const confirmThen = async (message: ReactNode, title: string, confirm: string, action: () => Promise<unknown>, done: string) => {
    if ((await ask(message, { title, confirm })) !== null) run(action, done, reload);
  };
  const named = (product: Product, text: ReactNode) => (
    <>
      <p>
        <BrandMark label={product.brand} /> <strong>{product.name}</strong>
      </p>
      <p>{text}</p>
    </>
  );
  const remove = (product: Product) =>
    product.source === "own"
      ? confirmThen(
          named(product, "Xóa sản phẩm cùng mọi tài khoản chưa bán trong kho? Sản phẩm đã có đơn chỉ ẩn được, không xóa được."),
          "Xóa sản phẩm",
          "Xóa",
          () => del(`/products/${product.ref}`),
          "Đã xóa sản phẩm.",
        )
      : confirmThen(
          named(product, "Gỡ gói này khỏi bot và trang Sản phẩm của bạn? Sản phẩm gốc trên chợ không bị ảnh hưởng."),
          "Gỡ sản phẩm",
          "Gỡ",
          () => del(`/market/listings/${product.listing}/resell`),
          "Đã gỡ gói chợ khỏi bot.",
        );
  const unlist = (product: Product) =>
    confirmThen(
      named(product, "Gỡ sản phẩm này khỏi chợ? Seller đang treo sẽ mất gói này; sản phẩm và kho của bạn vẫn giữ nguyên."),
      "Gỡ khỏi chợ",
      "Gỡ",
      () => del(`/market/listings/${product.on_market}`),
      "Đã gỡ sản phẩm khỏi chợ.",
    );
  const closeAdd = (saved: boolean) => {
    setParams(query({ q, brand }), { replace: true });
    if (saved) run(async () => {}, "Đã thêm sản phẩm.", reload);
  };
  const closeOpen = (text?: string) => {
    setOpen(null);
    if (text) run(async () => {}, text, reload);
  };

  const table = rows.slice((page - 1) * PAGE, page * PAGE).map((product, index) => {
    const own = product.source === "own";
    return [
      (page - 1) * PAGE + index + 1,
      <>
        <span className="product-name">
          <BrandMark label={product.brand} /> <strong>{product.name}</strong>
        </span>
        {product.source === "market" ? (
          <span className="tag source-market">
            Nguồn: <SellerName bot={product.bot} />
          </span>
        ) : (
          <span className={`tag source-${product.source}`}>{product.source === "own" ? "Hàng của shop" : product.brand}</span>
        )}
        {product.promotions.length > 0 && (
          <button type="button" className="tag source-own" title={product.promotions.map(tierLabel).join("\n")} onClick={() => setOpen({ kind: "promotions", product })}>
            Đang áp dụng {product.promotions.length} khuyến mãi
          </button>
        )}
        {product.kind !== "account" && KINDS[product.kind] && <span className="tag">{KINDS[product.kind][0]}</span>}
        {product.on_market && <span className="tag source-market">Đang treo chợ</span>}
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
      <span className="number">{botUsdt(product.price, data.rate, product.usdt_price)}</span>,
      product.price === null ? (
        "—"
      ) : (
        <>
          <span className="number">{vnd(product.ctv_price ?? product.price)}</span>
          <small>{botUsdt(product.ctv_price ?? product.price, data.rate, product.ctv_price ? null : product.usdt_price)}</small>
        </>
      ),
      <>
        <span className="number">{stock(product.remaining)}</span>
        {own && product.kind === "account" && <small>Kho {stock(product.stock)}</small>}
      </>,
      <div className="visitor-row-actions">
        {own && product.kind === "account" && (
          <button className="outline-button tone-view" onClick={() => setOpen({ kind: "stock", product })}>
            <Icon name="eye" /> Xem
          </button>
        )}
        {own ? (
          <button className="outline-button tone-edit" onClick={() => setOpen({ kind: "edit", product })}>
            <Icon name="pencil" /> Sửa
          </button>
        ) : (
          <Link className="outline-button tone-edit" to={`/products/${product.ref}`}>
            <Icon name="pencil" /> Sửa
          </Link>
        )}
        {own && product.kind === "account" && (
          <button className="outline-button tone-add" onClick={() => setOpen({ kind: "add-stock", product })}>
            <Icon name="user-plus" /> Thêm TK
          </button>
        )}
        {(product.price !== null || own) && (
          <button className="outline-button" onClick={() => toggle(product)}>
            <Icon name={product.hidden ? "eye" : "eye-off"} /> {product.hidden ? "Hiện" : "Ẩn"}
          </button>
        )}
        {own ? (
          <details className="row-menu">
            <summary aria-label={`Thêm thao tác cho ${product.name}`}>…</summary>
            <div>
              <button className="outline-button tone-promo" onClick={() => setOpen({ kind: "promotions", product })}>
                <Icon name="tag" /> Khuyến mãi
              </button>
              {product.on_market && (
                <button className="outline-button" onClick={() => unlist(product)}>
                  Gỡ khỏi chợ
                </button>
              )}
              <button className="outline-button tone-danger" onClick={() => remove(product)}>
                <Icon name="trash" /> Xóa
              </button>
            </div>
          </details>
        ) : (
          <>
            {product.price !== null && (
              <button className="outline-button tone-promo" onClick={() => setOpen({ kind: "promotions", product })}>
                <Icon name="tag" /> Khuyến mãi
              </button>
            )}
            {product.listing !== null && (
              <button className="outline-button tone-danger" onClick={() => remove(product)}>
                <Icon name="trash" /> Xóa
              </button>
            )}
          </>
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
      <button type="button" className="outline-button" onClick={() => setSales("wallet")}>
        Khuyến mãi ví
      </button>
      <button type="button" className="outline-button" onClick={() => setSales("affiliate")}>
        Affiliate
      </button>
      <button type="button" onClick={() => setParams(query({ q, brand, add: 1 }), { replace: true })}>
        Thêm sản phẩm
      </button>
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
          <strong>{rows.length} sản phẩm</strong> · Giá bot là giá khách trả cho 1 sản phẩm, đã tính khuyến mãi từ 1 sản phẩm; Giá CTV là giá khách
          CTV trả (bằng giá bot khi chưa đặt riêng). Chọn và sắp xếp gói Nổi bật trong{" "}
          <Link to="/bot-config?tab=featured">Cấu hình bot › Thiết kế folder</Link>.{" "}
          {data.rate
            ? `Giá bot Global: giá USDT riêng của sản phẩm, hoặc giá VND quy theo tỷ giá ${vnd(data.rate)}/USDT (làm tròn lên).`
            : "Đặt tỷ giá trong Cấu hình bot › Binance để bot Global bán được hàng."}
        </p>
        <Table columns={["#", "Tên sản phẩm", "Giá bot", "Giá USDT", "Giá CTV", "Chưa bán", "Hành động"]} rows={table} empty="Không có sản phẩm phù hợp." kind="products" />
        <Pager page={page} more={page * PAGE < rows.length} to={(target) => link({ page: target })} />
      </Panel>
      {adding && <ProductDialog rate={data.rate} close={closeAdd} />}
      {open?.kind === "edit" && <ProductDialog rate={data.rate} product={open.product} close={(saved) => closeOpen(saved ? "Đã lưu sản phẩm." : undefined)} />}
      {open?.kind === "stock" && <StockDialog product={open.product} close={closeOpen} />}
      {open?.kind === "add-stock" && <AddStockDialog product={open.product} close={closeOpen} />}
      {open?.kind === "promotions" && <PromotionDialog product={open.product} close={closeOpen} />}
      {sales && <SalesDialog kind={sales} close={(text) => { setSales(null); if (text) run(async () => {}, text); }} />}
    </>
  );
}

export function CategoryInput({ value }: { value: string }) {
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

/** How a paid order is handed over: label and help for each kind. */
const KINDS: Record<string, [string, string]> = {
  account: ["Account cấp sẵn", "Bot giao ngay một tài khoản trong kho cho khách."],
  manual: ["Tài khoản không có sẵn", "Khách thanh toán rồi chờ shop giao tay; đơn vào Đơn hàng › chờ xử lý, làm xong bấm Đã xong."],
  slot: ["Slot (khách gửi email)", "Khách để lại email để shop thêm vào gói, ví dụ add family Google One; làm xong bấm Đã xong."],
};

const KindInput = ({ value = "account", onChange }: { value?: string; onChange?: (kind: string) => void }) => (
  <label>
    Loại sản phẩm
    <select name="kind" defaultValue={value} onChange={(event) => onChange?.(event.target.value)}>
      {Object.entries(KINDS).map(([key, [label]]) => (
        <option key={key} value={key}>
          {label}
        </option>
      ))}
    </select>
    <small>Chỉ Account cấp sẵn có kho tài khoản. Hai loại còn lại không cần kho; chợ bán được Account cấp sẵn và Tài khoản không có sẵn (giao tay ở Chợ › Đơn chờ giao).</small>
  </label>
);

/** The Global bot's own USDT price; empty converts the VND price at the shop's rate. */
/** locked: the VND price follows the market, so the USDT price is always converted from it. */
export function UsdtInput({ value, price, rate, locked = false }: { value: number | null; price: number | null; rate: number | null; locked?: boolean }) {
  return (
    <label>
      Giá bot Global (USDT){" "}
      <input name="usdt_price" inputMode="decimal" maxLength={12} disabled={locked} defaultValue={value && !locked ? (value / 100).toFixed(2) : ""} placeholder={botUsdt(price, rate)} />
      <small>Để trống để tự quy đổi từ giá VND theo tỷ giá trong Cấu hình bot › Binance (làm tròn lên).</small>
    </label>
  );
}

const CtvInput = ({ value }: { value: number | null }) => (
  <label>
    Giá CTV (VND) <input name="ctv_price" inputMode="numeric" maxLength={13} defaultValue={value ?? ""} placeholder="Để trống: CTV trả giá thường" />
    <small>Khách được đánh dấu CTV ở trang Người truy cập bot sẽ trả giá này.</small>
  </label>
);

export function TextInputs({ description = "", guide = "", lockDescription = false }: { description?: string; guide?: string; lockDescription?: boolean }) {
  return (
    <>
      <label>
        Mô tả sản phẩm{" "}
        <textarea name="description" rows={4} disabled={lockDescription} defaultValue={description} placeholder="Ví dụ: Tài khoản dùng riêng, bảo hành 30 ngày" />
        <small>Hiện trong trang chi tiết sản phẩm trên bot.</small>
      </label>
      <label>
        Hướng dẫn sử dụng{" "}
        <textarea name="guide" rows={4} defaultValue={guide} placeholder="Ví dụ: Đăng nhập trên web, không đổi mật khẩu" />
        <small>Bot gửi cho khách ngay sau tài khoản đã mua.</small>
      </label>
    </>
  );
}

/** Add an own product, or edit one (product given): everything the bot shows and charges for it. */
function ProductDialog({ product, rate, close }: { product?: Product; rate: number | null; close: (saved: boolean) => void }) {
  const dialog = useModal();
  const { notice, run } = useNotice();
  const detail = useApi<ProductDetailData>(product ? `/products/${product.ref}` : "/categories");
  const [kind, setKind] = useState(product?.kind ?? "account");
  const [price, setPrice] = useState("");
  const own = product ? (detail.data as ProductDetailData | undefined)?.own : null;
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const values = formValues(event.currentTarget);
    if (await run(() => (product ? put(`/products/${product.ref}`, values) : post("/products", values)))) close(true);
  };
  const editing = product && detail.data ? (detail.data as ProductDetailData) : null;
  return (
    <dialog ref={dialog} className="dialog dialog-wide" aria-labelledby="product-title" onClose={() => close(false)}>
      <form className="config-form" onSubmit={submit}>
        <div className="dialog-head">
          <h2 id="product-title">{product ? "Sửa sản phẩm" : "Thêm sản phẩm mới"}</h2>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        {product && !own ? (
          <Pending error={detail.error} status={detail.status} />
        ) : (
          <>
            <Notice notice={notice} />
            <label>
              Tên sản phẩm
              <input name="name" maxLength={200} required autoFocus defaultValue={own?.name} placeholder="Ví dụ: ChatGPT Plus 1 tháng BH 1 tháng" />
            </label>
            <CategoryInput value={own?.category ?? ""} />
            <div className="dialog-grid">
              <label>
                Giá bot (VND)
                <input
                  name="price"
                  inputMode="numeric"
                  maxLength={13}
                  required
                  defaultValue={own?.price}
                  placeholder="Nhập giá bán"
                  onChange={(event) => setPrice(event.target.value)}
                />
              </label>
              <UsdtInput value={editing?.usdt_price ?? null} price={Number((price || String(own?.price ?? "")).replace(/\D/g, "")) || null} rate={rate} />
            </div>
            <CtvInput value={editing?.ctv_price ?? null} />
            {!product && (
              <div className="dialog-grid">
                <label>
                  Giá bán trên chợ (VND)
                  <input name="market_price" inputMode="numeric" maxLength={13} placeholder="Để trống = không treo chợ" />
                  <small>Seller khác trả giá này khi bán gói của bạn. Chỉ Account cấp sẵn bán được trên chợ.</small>
                </label>
                <label>
                  Giá tối thiểu treo (VND)
                  <input name="market_min_price" inputMode="numeric" maxLength={13} placeholder="Mặc định bằng giá chợ" />
                  <small>Seller khác không được bán trong bot của họ thấp hơn giá này.</small>
                </label>
              </div>
            )}
            <KindInput value={own?.kind ?? kind} onChange={setKind} />
            <p className="context">{KINDS[kind]?.[1]}</p>
            <TextInputs description={own?.description} guide={own?.guide} />
            {!product && kind === "account" && (
              <label>
                Tài khoản ban đầu (tùy chọn)
                <textarea name="items" rows={5} placeholder="Mỗi dòng một tài khoản: user|pass|email|hạn dùng|ghi chú" />
                <small>Bot giao lần lượt từng dòng cho khách sau khi thanh toán.</small>
              </label>
            )}
            <div className="dialog-actions">
              <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
                Hủy
              </button>
              <button>{product ? "Lưu sản phẩm" : "Thêm sản phẩm"}</button>
            </div>
          </>
        )}
      </form>
    </dialog>
  );
}

/** Quantity promotions of one product: of each kind only the highest tier the quantity reaches applies. */
function PromotionDialog({ product, close }: { product: Product; close: (text?: string) => void }) {
  const dialog = useModal();
  const { notice, run } = useNotice();
  const [tiers, setTiers] = useState(() =>
    product.promotions.map((tier) => ({
      kind: tier.kind as string,
      min: String(tier.min),
      value: String(tier.bonus ?? tier.percent ?? tier.price ?? ""),
      usdt: tier.usdt ? (tier.usdt / 100).toFixed(2) : "",
    })),
  );
  const change = (index: number, key: string, value: string) => setTiers(tiers.map((tier, at) => (at === index ? { ...tier, [key]: value } : tier)));
  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (await run(() => put(`/products/${product.ref}/promotions`, { tiers }))) close("Đã lưu khuyến mãi.");
  };
  return (
    <dialog ref={dialog} className="dialog dialog-wide" aria-labelledby="promotion-title" onClose={() => close()}>
      <form className="config-form" onSubmit={save}>
        <div className="dialog-head">
          <h2 id="promotion-title">Thiết lập khuyến mãi</h2>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        <p>
          <BrandMark label={product.brand} /> <strong>{product.name}</strong> · Giá bot {product.price === null ? "—" : vnd(product.price)}
        </p>
        <Notice notice={notice} />
        <p className="context">
          Mỗi loại khuyến mãi chỉ lấy mức cao nhất đủ điều kiện; giảm giá và set giá cùng đạt thì khách được giá thấp hơn. Khi có mức từ 2 sản
          phẩm trở lên, bot hỏi khách số lượng muốn mua.
        </p>
        {tiers.length === 0 && <p className="context">Chưa có khuyến mãi nào.</p>}
        {tiers.map((tier, index) => (
          <div className="dialog-grid promotion-row" key={index}>
            <label>
              Loại khuyến mãi
              <select value={tier.kind} onChange={(event) => change(index, "kind", event.target.value)}>
                {Object.entries(PROMOTION_KINDS).map(([kind, label]) => (
                  <option key={kind} value={kind}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Số lượng tối thiểu (A)
              <input inputMode="numeric" maxLength={5} required value={tier.min} onChange={(event) => change(index, "min", event.target.value)} />
            </label>
            <label>
              {tier.kind === "bonus" ? "Số lượng tặng thêm (B)" : tier.kind === "percent" ? "Giảm giá (%)" : "Giá áp dụng mỗi tài khoản (VNĐ)"}
              <input inputMode="numeric" maxLength={13} required value={tier.value} onChange={(event) => change(index, "value", event.target.value)} />
            </label>
            {tier.kind === "price" && (
              <label>
                Giá mỗi tài khoản ($, tùy chọn)
                <input inputMode="decimal" maxLength={12} value={tier.usdt} placeholder="Tự quy đổi" onChange={(event) => change(index, "usdt", event.target.value)} />
              </label>
            )}
            <div>
              <button type="button" className="secondary danger" onClick={() => setTiers(tiers.filter((_, at) => at !== index))}>
                Xóa
              </button>
            </div>
          </div>
        ))}
        <div className="dialog-actions">
          <button type="button" className="outline-button" disabled={tiers.length >= 20} onClick={() => setTiers([...tiers, { kind: "percent", min: "2", value: "", usdt: "" }])}>
            Thêm khuyến mãi
          </button>
          <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
            Hủy
          </button>
          <button>Lưu khuyến mãi</button>
        </div>
      </form>
    </dialog>
  );
}

type Sales = { topup_bonus_percent: string; topup_bonus_min: string; topup_bonus_until: string; referral_percent: string; referral_amount: string };

/** Wallet top-up promotion or referral reward: each saves only its own settings. */
function SalesDialog({ kind, close }: { kind: "wallet" | "affiliate"; close: (text?: string) => void }) {
  const dialog = useModal();
  const { notice, run } = useNotice();
  const { data, error, status } = useApi<Sales>("/settings/sales");
  const [fixed, setFixed] = useState<boolean | null>(null);
  const wallet = kind === "wallet";
  const byAmount = fixed ?? Number(data?.referral_amount) > 0;
  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const values = formValues(event.currentTarget);
    const body = wallet
      ? values
      : { referral_amount: byAmount ? values.reward : "0", referral_percent: byAmount ? "0" : values.reward };
    if (await run(() => put("/settings/sales", body))) close(wallet ? "Đã lưu khuyến mãi ví." : "Đã lưu affiliate.");
  };
  return (
    <dialog ref={dialog} className="dialog" aria-labelledby="sales-title" onClose={() => close()}>
      <form className="config-form" onSubmit={save}>
        <div className="dialog-head">
          <h2 id="sales-title">{wallet ? "Khuyến mãi ví" : "Affiliate"}</h2>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        {!data ? (
          <Pending error={error} status={status} />
        ) : (
          <>
            <Notice notice={notice} />
            {wallet ? (
              <>
                <label>
                  Nạp tối thiểu (VNĐ)
                  <input name="topup_bonus_min" inputMode="numeric" maxLength={13} defaultValue={data.topup_bonus_min} placeholder="Ví dụ: 100000" />
                </label>
                <label>
                  Khuyến mãi (%)
                  <input name="topup_bonus_percent" inputMode="numeric" maxLength={3} defaultValue={data.topup_bonus_percent} placeholder="0 = tắt" />
                  <small>Áp dụng tặng thêm số dư khi nạp từ mức tối thiểu, ghi là Thưởng trong ví khách.</small>
                </label>
                <label>
                  Đến hết ngày (tùy chọn)
                  <input type="date" name="topup_bonus_until" defaultValue={data.topup_bonus_until} />
                  <small>Để trống để không hết hạn.</small>
                </label>
              </>
            ) : (
              <>
                <label>
                  Kiểu thưởng
                  <select value={byAmount ? "amount" : "percent"} onChange={(event) => setFixed(event.target.value === "amount")}>
                    <option value="amount">Số tiền cố định (VNĐ)</option>
                    <option value="percent">Phần trăm đơn hàng</option>
                  </select>
                </label>
                <label>
                  {byAmount ? "Số tiền (VNĐ)" : "Phần trăm (%)"}
                  <input
                    key={String(byAmount)}
                    name="reward"
                    inputMode="numeric"
                    maxLength={byAmount ? 13 : 3}
                    defaultValue={byAmount ? (data.referral_amount === "0" ? "" : data.referral_amount) : data.referral_percent === "0" ? "" : data.referral_percent}
                    placeholder={byAmount ? "Ví dụ: 2000" : "Ví dụ: 5"}
                  />
                  <small>
                    Thưởng sẽ được cộng vào ví người giới thiệu khi người được mời có đơn hàng đầu tiên. Khách lấy link giới thiệu ở Hồ sơ trong bot. Để
                    trống để tắt. Xem top người giới thiệu ở <Link to="/settings?tab=sales">Cài đặt › Bán hàng</Link>.
                  </small>
                </label>
              </>
            )}
            <div className="dialog-actions">
              <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
                Hủy
              </button>
              <button>Lưu</button>
            </div>
          </>
        )}
      </form>
    </dialog>
  );
}

/** An account line as columns: split on | when it has one, else on spaces; the rest goes into the extra info. */
function accountColumns(content: string) {
  const parts = content.includes("|") ? content.split("|") : content.trim().split(/\s+/);
  return [parts[0] ?? "", parts[1] ?? "", parts[2] ?? "", parts[3] ?? "", parts.slice(4).join(" | ")].map((part) => part.trim());
}

type StockItem = NonNullable<ProductDetailData["own"]>["items"][number];

const itemState = (item: StockItem) => (item.hand ? "Đã bán (đánh dấu tay)" : item.market ? "Bán qua chợ" : item.order ? "Đã bán" : "Chưa bán");

/** The accounts of an own product: read, pick, mark sold, edit, delete, export. */
function StockDialog({ product, close }: { product: Product; close: (text?: string) => void }) {
  const dialog = useModal();
  const { notice, run } = useNotice();
  const { data, error, status, reload } = useApi<ProductDetailData>(`/products/${product.ref}`);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [changed, setChanged] = useState(false);
  const items = data?.own?.items ?? [];
  const unsold = items.filter((item) => !item.order && !item.market);
  const done = (text: string) => () => {
    setPicked(new Set());
    setChanged(true);
    reload();
    return text;
  };
  const act = (path: string, ids: number[], text: string) => run(() => post(`/products/${product.ref}/items/${path}`, { ids }), text, done(text));
  const markSold = async (ids: number[]) => {
    if (ids.length && (await ask(`Đánh dấu ${ids.length} tài khoản là đã bán? Bot sẽ không giao các tài khoản này nữa.`, { confirm: "Đánh dấu" })) !== null)
      act("sold", ids, `Đã đánh dấu ${ids.length} tài khoản đã bán.`);
  };
  const remove = async (ids: number[]) => {
    if (ids.length && (await ask(`Xóa ${ids.length} tài khoản chưa bán khỏi kho?`, { title: "Xóa tài khoản", confirm: "Xóa" })) !== null)
      act("remove", ids, `Đã xóa ${ids.length} tài khoản.`);
  };
  const change = async (item: StockItem) => {
    const content = await ask("Sửa tài khoản (một dòng, ví dụ user|pass|email|hạn dùng|ghi chú):", { title: "Sửa tài khoản", input: item.content, confirm: "Lưu" });
    if (content !== null && content.trim() !== item.content) run(() => put(`/products/${product.ref}/items/${item.id}`, { content }), "Đã sửa tài khoản.", done(""));
  };
  const exportRows = () => {
    const rows = (picked.size ? items.filter((item) => picked.has(item.id)) : items).map((item) => [
      ...accountColumns(item.content),
      item.added ? dateLabel(item.added) : "",
      item.order || item.market ? dateLabel(item.created) : "",
      itemState(item),
      item.content,
    ]);
    const cell = (value: string) => `"${value.replaceAll('"', '""')}"`;
    const text = [["User", "Password", "Email", "Hạn sử dụng", "Thông tin thêm", "Ngày tạo", "Ngày bán", "Trạng thái", "Dòng gốc"], ...rows]
      .map((row) => row.map(cell).join(","))
      .join("\r\n");
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob(["\ufeff" + text], { type: "text/csv;charset=utf-8" }));
    link.download = `tai-khoan-${product.name.replace(/[^\p{L}\p{N}]+/gu, "-").slice(0, 40)}.csv`;
    link.click();
    URL.revokeObjectURL(link.href);
  };
  const flip = (id: number) =>
    setPicked((old) => {
      const next = new Set(old);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  return (
    <dialog ref={dialog} className="dialog dialog-xl" aria-labelledby="stock-title" onClose={() => close(changed ? "Đã cập nhật kho tài khoản." : undefined)}>
      <div className="dialog-body">
        <div className="dialog-head">
          <h2 id="stock-title">
            Danh sách tài khoản: <BrandMark label={product.brand} /> {product.name}
          </h2>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        {!data ? (
          <Pending error={error} status={status} />
        ) : (
          <>
            <Notice notice={notice} />
            <div className="dialog-toolbar">
              <button type="button" className="outline-button" onClick={() => setPicked(new Set(unsold.map((item) => item.id)))}>
                Chọn tất cả chưa bán
              </button>
              <button type="button" className="outline-button" disabled={!picked.size} onClick={() => markSold([...picked])}>
                Đánh dấu đã bán
              </button>
              <button type="button" className="outline-button" disabled={!picked.size} onClick={() => remove([...picked])}>
                Xóa
              </button>
              <button type="button" className="outline-button" disabled={!items.length} onClick={exportRows}>
                Xuất Excel
              </button>
              <small>
                Đã chọn {picked.size} / {unsold.length} tài khoản chưa bán · tổng {items.length}
              </small>
            </div>
            <Table
              columns={["", "User", "Password", "Email", "Hạn sử dụng", "Thông tin thêm", "Ngày tạo", "Ngày bán", "Trạng thái", "Hành động"]}
              empty="Kho trống. Bấm Thêm TK để nhập tài khoản."
              kind="stock-list"
              rows={items.map((item) => {
                const sold = !!(item.order || item.market);
                const [user, pass, email, expiry, info] = accountColumns(item.content);
                return [
                  sold ? "" : <input type="checkbox" aria-label={`Chọn ${user}`} checked={picked.has(item.id)} onChange={() => flip(item.id)} />,
                  <code title={item.content}>{user}</code>,
                  pass || "—",
                  email || "—",
                  expiry || "—",
                  info || "—",
                  item.added ? dateLabel(item.added) : "—",
                  sold ? dateLabel(item.created) : "—",
                  <span className={sold ? "gain" : "loss"}>
                    {itemState(item)}
                    {item.order && !item.hand && !item.market && (
                      <small>
                        <Link to={`/orders/${item.order}`}>{item.order}</Link>
                      </small>
                    )}
                  </span>,
                  sold ? (
                    ""
                  ) : (
                    <div className="visitor-row-actions">
                      <button className="outline-button" onClick={() => markSold([item.id])}>
                        Đánh dấu đã bán
                      </button>
                      <button className="outline-button" onClick={() => change(item)}>
                        Sửa
                      </button>
                      <button className="secondary danger" onClick={() => remove([item.id])}>
                        Xóa
                      </button>
                    </div>
                  ),
                ];
              })}
            />
          </>
        )}
      </div>
    </dialog>
  );
}

/** Paste more accounts into an own product's stock. */
function AddStockDialog({ product, close }: { product: Product; close: (text?: string) => void }) {
  const dialog = useModal();
  const { notice, run } = useNotice();
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (await run(() => post(`/products/${product.ref}/stock`, formValues(event.currentTarget)))) close("Đã nhập thêm tài khoản vào kho.");
  };
  return (
    <dialog ref={dialog} className="dialog" aria-labelledby="add-stock-title" onClose={() => close()}>
      <form className="config-form" onSubmit={submit}>
        <div className="dialog-head">
          <h2 id="add-stock-title">Thêm tài khoản</h2>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        <p>
          <BrandMark label={product.brand} /> <strong>{product.name}</strong>
        </p>
        <Notice notice={notice} />
        <label>
          Dữ liệu tài khoản
          <textarea name="items" rows={8} required autoFocus placeholder="user|pass|email|hạn dùng|ghi chú" />
          <small>
            Mỗi dòng một tài khoản, ví dụ <code>user|pass|email|expiry|note</code> hoặc <code>user pass</code>. Bot giao nguyên dòng cho khách; dòng
            trùng với tài khoản đã có được bỏ qua.
          </small>
        </label>
        <div className="dialog-actions">
          <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
            Hủy
          </button>
          <button>Thêm tài khoản</button>
        </div>
      </form>
    </dialog>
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
  const remove = async () => {
    if ((await ask("Xóa sản phẩm cùng mọi tài khoản chưa bán trong kho?", { title: "Xóa sản phẩm", confirm: "Xóa" })) !== null)
      run(() => del(`/products/${reference}`), undefined, () => navigate("/", { state: { notice: "Đã xóa sản phẩm." } }));
  };

  const fields: [string, ReactNode][] = [
    [
      "Nguồn",
      own ? (
        "Hàng của shop"
      ) : market ? (
        <>
          Chợ · <SellerName bot={market.bot} />
        </>
      ) : (
        "Nguồn hàng"
      ),
    ],
    ["Thương hiệu", data.brand],
  ];
  if (market) fields.push(["Giá chợ", vnd(market.price)], ["Giá tối thiểu treo", vnd(market.min_price)]);
  else if (!own) fields.push(["Giá nguồn", data.price_label]);
  fields.push(
    ["Giá bot", data.price !== null ? vnd(data.price) : "Chưa hỗ trợ giao tự động"],
    ["Giá bot Global", botUsdt(data.price, data.rate, data.usdt_price)],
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
        <form className="config-form" onSubmit={save} key={JSON.stringify([own, data.sale_price, data.ctv_price, data.usdt_price, data.stock_limit])}>
          {own ? (
            <>
              <label>
                Tên sản phẩm <input name="name" maxLength={200} required defaultValue={own.name} />
              </label>
              <CategoryInput value={own.category} />
              <label>
                Giá bán (VND) <input name="price" inputMode="numeric" maxLength={13} required defaultValue={own.price} />
              </label>
              <CtvInput value={data.ctv_price} />
              <UsdtInput value={data.usdt_price} price={data.price} rate={data.rate} />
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
                  readOnly={!!data.margin}
                  defaultValue={data.sale_price ?? ""}
                  placeholder={market ? `Từ ${vnd(market.min_price)}` : `Theo giá nguồn${data.source_price ? ` · ${vnd(data.source_price)}` : ""}`}
                />
                <small>
                  {data.margin
                    ? "Giá này đang tự theo giá chợ. Đổi mức lãi ở Chợ › Sản phẩm đang treo › Sửa."
                    : market
                    ? "Khách trả giá này; ví chợ của bạn trả giá chợ cho người bán. Không thấp hơn giá tối thiểu treo."
                    : "Khách trả giá này; cửa hàng vẫn mua ở nguồn theo giá nguồn. Để trống để bán theo giá nguồn."}
                </small>
              </label>
              <label>
                Giới hạn bán <input type="number" min={0} max={100000} name="limit" defaultValue={data.stock_limit ?? ""} placeholder="Theo kho" />
                <small>Để trống để bán theo tồn kho, nhập 0 để ẩn gói.</small>
              </label>
              <CtvInput value={data.ctv_price} />
              <UsdtInput value={data.usdt_price} price={data.price} rate={data.rate} locked={!!data.margin} />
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
      {own && own.kind === "account" && (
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
