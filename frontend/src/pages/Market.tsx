import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import qrcode from "qrcode-generator";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { del, post, put, query, useApi } from "../api";
import { CategoryInput, TextInputs, UsdtInput } from "./Products";
import { Chart, Select } from "./Revenue";
import { BrandChips } from "../components/BrandChips";
import { BrandMark } from "../components/BrandMark";
import { ask, Details, Icon, Metric, Metrics, Notice, PageHeading, Panel, Pending, SellerName, Status, Table, Tabs, useModal, useNotice } from "../components/ui";
import { botUsdt, dateLabel, formValues, searchText, sellerLabel, stock, vnd } from "../format";
import { useSession } from "../session";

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
  /** "Tài khoản không có sẵn": the seller hands each order over by hand. */
  kind: string;
  manual: boolean;
};

const KindTag = ({ listing }: { listing: Listing }) =>
  listing.kind === "slot" ? <span className="tag source-own">SLOT</span> : listing.kind === "manual" ? <span className="tag source-own">Tài khoản không có sẵn</span> : null;
/** What is left to sell: a listing handed over by hand has no stock count. */
const left = (listing: Listing) => (listing.manual || listing.kind === "manual" ? "Giao tay" : stock(listing.stock));

const TABS: [string, string][] = [
  ["", "Sản phẩm trên chợ"],
  ["mine", "Quản lý sản phẩm chợ"],
  ["waiting", "Đơn chờ giao"],
  ["reselling", "Sản phẩm đang treo"],
  ["hold", "Đơn đang hold"],
  ["wallet", "Lịch sử nạp/rút"],
  ["profit", "Lợi nhuận trên chợ"],
  ["ranking", "Bảng xếp hạng"],
];

/** Seller ranks by accounts sold through the market. */
const TIERS: [number, string, string][] = [
  [2000, "master", "Ông trùm phân phối"],
  [500, "diamond", "Đại lý uy tín"],
  [200, "platinum", "Resale cứng cựa"],
  [50, "gold", "Resale có số"],
  [0, "silver", "Resale mới nhú"],
];

const Seller = ({ bot, sold }: { bot: string; sold: number }) => {
  const [, tier, label] = TIERS.find(([least]) => sold >= least)!;
  return (
    <span className="seller-rank">
      <strong>{sellerLabel(bot)}</strong>
      <span className={`tag tier-${tier}`} title={`Đã bán ${sold} tài khoản qua chợ`}>
        {label}
      </span>
    </span>
  );
};

/** How the market works, for the Hướng dẫn button. */
const guide = () =>
  ask(
    <>
      <p>
        <strong>Bán hàng của bạn:</strong> ở Quản lý sản phẩm chợ, bấm Thêm lên chợ và đặt giá bán (seller khác trả bạn) cùng giá tối thiểu treo
        (giá thấp nhất họ được bán trong bot của họ). Tài khoản vẫn nằm trong kho của bạn tới khi bán.
      </p>
      <p>
        <strong>Bán hàng của người khác:</strong> ở Sản phẩm trên chợ, bấm Lấy xuống treo và đặt giá bot. Khi khách mua, ví chợ của bạn bị trừ giá
        bán và tài khoản được giao từ kho người bán.
      </p>
      <p>
        <strong>Tiền hold:</strong> mỗi đơn, một phần tiền được giữ để bảo hành rồi mới trả người bán. Ở Đơn đang hold, bạn có thể release sớm khi đã hài
        lòng.
      </p>
      <p>
        <strong>Ví chợ:</strong> nạp USDT qua BEP20 hoặc Binance Pay, rút về ví của bạn. Hạng seller tính theo số tài khoản đã bán qua chợ.
      </p>
    </>,
    { title: "Hướng dẫn chợ", confirm: "Đã hiểu" },
  );

export function Market() {
  const [params] = useSearchParams();
  const tab = TABS.some(([key]) => key === params.get("tab")) ? params.get("tab")! : "";
  const { notice, setNotice, run: show } = useNotice();
  const wallet = useApi<WalletData>("/market/wallet");
  const { session, refresh } = useSession();
  // Buying, selling and withdrawing all move the market balance shown above every tab; a hand-over, the waiting count.
  const run: Run = (action, success, done) => show(action, success, () => {
    done?.();
    wallet.reload();
    refresh();
  });
  return (
    <>
      <PageHeading title="Chợ">Gói tài khoản các seller trên web này đăng bán cho nhau.</PageHeading>
      {wallet.data && (
        <Balance
          wallet={wallet.data}
          reload={wallet.reload}
          done={(text) => {
            setNotice({ text });
            wallet.reload();
          }}
        />
      )}
      <Tabs
        label="Chợ"
        items={TABS.map(([key, label]) => ({
          to: "/market" + query({ tab: key }),
          label,
          current: key === tab,
          count: key === "waiting" ? session.attention.market : undefined,
        }))}
      />
      <div className="market-help">
        <Link className="outline-button" to="/market?tab=ranking">
          <Icon name="chart" /> Rank
        </Link>
        <button type="button" className="outline-button" onClick={guide}>
          Hướng dẫn
        </button>
      </div>
      <Notice notice={notice} />
      {tab === "" && <Browse run={run} />}
      {tab === "mine" && <Mine run={run} />}
      {tab === "waiting" && <Waiting run={run} />}
      {tab === "reselling" && <Reselling run={run} />}
      {tab === "hold" && <Holds run={run} />}
      {tab === "wallet" && <Wallet wallet={wallet} />}
      {tab === "profit" && <MarketProfit />}
      {tab === "ranking" && <Ranking />}
    </>
  );
}

export type Run = ReturnType<typeof useNotice>["run"];

/** Take a resold listing off this shop's bot, once the shop confirms. */
async function dropResale(listing: Listing & { display_name?: string }, run: Run, reload: () => void) {
  const answer = await ask(
    <>
      <p>
        <strong>{listing.display_name || listing.name}</strong>
      </p>
      <p>Bạn có chắc muốn gỡ sản phẩm này khỏi gian hàng của mình?</p>
      <div className="dialog-box">
        <span>
          Người bán: <strong><SellerName bot={listing.bot} /></strong>
        </span>
        <small>Sản phẩm sẽ được gỡ khỏi bot và trang Sản phẩm của bạn, không ảnh hưởng sản phẩm gốc trên chợ.</small>
      </div>
    </>,
    { confirm: "Gỡ" },
  );
  if (answer !== null) run(() => del(`/market/listings/${listing.id}/resell`), "Đã gỡ gói khỏi bot của bạn.", reload);
}

/** Take an own listing off the market, once the shop confirms. */
async function unlist(listing: Listing, resellers: string[], run: Run, reload: () => void) {
  const answer = await ask(
    <>
      <p>
        <strong>{listing.name}</strong>
      </p>
      <p>Gỡ sản phẩm này khỏi chợ?</p>
      <div className="dialog-box">
        {resellers.length
          ? `${resellers.length} seller đang treo (${resellers.map((bot) => "@" + bot).join(", ")}) sẽ mất gói này khỏi bot của họ.`
          : "Seller đang treo gói này sẽ mất gói khỏi bot của họ."}
        <small>Sản phẩm và tài khoản trong kho của bạn vẫn giữ nguyên; bạn có thể đăng lại lên chợ sau.</small>
      </div>
    </>,
    { title: "Xóa khỏi chợ", confirm: "Xóa" },
  );
  if (answer !== null) run(() => del(`/market/listings/${listing.id}`), "Đã gỡ gói khỏi chợ.", reload);
}

/** Up to three sellers, the rest behind "+N khác". */
function Resellers({ bots }: { bots: string[] }) {
  const [all, setAll] = useState(false);
  if (!bots.length) return <>—</>;
  const shown = all ? bots : bots.slice(0, 3);
  return (
    <span className="reseller-pills">
      {shown.map((bot) => (
        <span key={bot} className="tag">
          @{bot}
        </span>
      ))}
      {bots.length > 3 && (
        <button type="button" className="tag" onClick={() => setAll(!all)}>
          {all ? "Thu gọn" : `+${bots.length - 3} khác`}
        </button>
      )}
    </span>
  );
}

/** Profit in green when it earns, red when it loses. */
const Profit = ({ amount }: { amount: number }) => (
  <span className={`number ${amount > 0 ? "gain" : amount < 0 ? "loss" : ""}`}>{(amount > 0 ? "+" : "") + vnd(amount)}</span>
);

/** A checkbox drawn as an on/off switch, with its label and help beside it. */
function Switch({ name, label, help, checked, onChange }: { name: string; label: string; help?: ReactNode; checked?: boolean; onChange?: (on: boolean) => void }) {
  return (
    <label className="switch-row">
      <span>
        {label}
        {help && <small>{help}</small>}
      </span>
      <input type="checkbox" role="switch" name={name} checked={checked} onChange={(event) => onChange?.(event.target.checked)} />
    </label>
  );
}

/** Whether this browser lists what is sold out on the market. */
const SOLD_OUT_KEY = "goku-market-sold-out";

function Browse({ run }: { run: Run }) {
  const { data, error, status, reload } = useApi<(Listing & { resold: boolean; mine: boolean; seller_sold: number; source: boolean })[]>("/market/listings");
  const [picked, setPicked] = useState<Listing | null>(null);
  const [ascending, setAscending] = useState(true);
  const [soldOut, setSoldOut] = useState(localStorage.getItem(SOLD_OUT_KEY) !== "off");
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const brand = params.get("brand") ?? "";
  if (!data) return <Pending error={error} status={status} />;
  const term = searchText(q);
  const shown = soldOut ? data : data.filter((listing) => listing.stock !== 0);
  const rows = shown
    .filter((listing) => (!brand || listing.brand === brand) && (!term || searchText(`${listing.name} ${listing.brand}`).includes(term)))
    .sort((a, b) => (ascending ? a.price - b.price : b.price - a.price));
  const search = (
    <form className="filters" onSubmit={(event) => event.preventDefault()}>
      <label className="search">
        <Icon name="search" />
        <input
          aria-label="Tìm kiếm theo tên sản phẩm"
          value={q}
          placeholder="Nhập tên sản phẩm..."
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
    <Panel title="Chợ" controls={search}>
      <BrandChips brands={shown.map((listing) => listing.brand)} current={brand} to={(value) => "/market" + query({ q, brand: value })} />
      <p className="context">
        Lấy xuống treo và đặt giá để bán gói trong bot của bạn, giá bot từ giá tối thiểu treo trở lên. Khi khách mua, ví chợ của bạn bị trừ giá chợ;
        gói của seller khác giao từ kho người bán, gói Nguồn hàng được mua tự động ở nguồn.
      </p>
      <div className="market-tools">
        <button type="button" className="outline-button" onClick={() => setAscending(!ascending)}>
          Giá bán {ascending ? "▲ thấp → cao" : "▼ cao → thấp"}
        </button>
        <Switch
          name="sold_out"
          label="Hiện hàng đã hết"
          checked={soldOut}
          onChange={(on) => {
            localStorage.setItem(SOLD_OUT_KEY, on ? "on" : "off");
            setSoldOut(on);
          }}
        />
      </div>
      <Table
        columns={["#", "Người bán", "Tên sản phẩm", "Giá bán", "Giá tối thiểu treo", "Chưa bán", "Hành động"]}
        empty={soldOut ? "Chợ chưa có gói nào." : "Không có gói nào còn hàng. Bật Hiện hàng đã hết để xem thêm."}
        kind="market"
        rows={rows.map((listing, index) => [
          index + 1,
          listing.source ? <strong><SellerName bot={listing.bot} /></strong> : <Seller bot={listing.bot} sold={listing.seller_sold} />,
          <>
            <KindTag listing={listing} /> <BrandMark label={listing.brand} /> <strong>{listing.name}</strong>
            {listing.description && <small>{listing.description.slice(0, 300)}</small>}
          </>,
          <span className="number">{vnd(listing.price)}</span>,
          <span className="number">{vnd(listing.min_price)}</span>,
          <span className="number">{left(listing)}</span>,
          listing.mine ? (
            <button className="secondary danger" onClick={() => unlist(listing, [], run, reload)}>
              Gỡ khỏi chợ
            </button>
          ) : listing.resold ? (
            <button className="secondary" onClick={() => dropResale(listing, run, reload)}>
              Gỡ
            </button>
          ) : (
            <button onClick={() => setPicked(listing)}>Lấy xuống treo</button>
          ),
        ])}
      />
      {picked && (
        <ResellDialog
          listing={picked}
          close={(saved) => {
            setPicked(null);
            if (saved) run(async () => reload(), "Đã lấy gói về treo trong bot.");
          }}
        />
      )}
    </Panel>
  );
}

/** The margin a bot price follows the market price at, as the API stores it: "percent:1000" is 10% over it, "amount:30000" 30.000 đ. */
function marginParts(margin: string) {
  const [kind, value] = margin.split(":");
  return { percent: kind === "percent", value: Number(value) };
}

/** The bot price a margin gives now, as margin_price() in the bot computes it. */
function marginPrice(margin: string, listing: Listing) {
  const { percent, value } = marginParts(margin);
  return Math.max(listing.min_price, listing.price + (percent ? Math.ceil((listing.price * value) / 10_000) : value));
}

export function marginLabel(margin: string) {
  const { percent, value } = marginParts(margin);
  return percent ? `+${value / 100}%` : `+${vnd(value)}`;
}

/** The margin fields a resale form sends. */
function marginValues(margin: string | null) {
  if (!margin) return {};
  const { percent, value } = marginParts(margin);
  return percent ? { margin_kind: "percent", margin: String(value / 100) } : { margin_kind: "amount", margin: String(value) };
}

/** A typed margin ("10", "12,5" or "30.000", "30k") as the API stores it, null when it is not one. */
function readMargin(kind: "percent" | "amount", typed: string) {
  const text = typed.trim();
  if (kind === "percent") {
    const value = Number(text.replace(/\s*%$/, "").replace(",", "."));
    return /^\d{1,4}([.,]\d{1,2})?\s*%?$/.test(text) && value <= 1000 ? `percent:${Math.round(value * 100)}` : null;
  }
  const digits = text.replace(/\./g, "").replace(/k$/i, "000");
  return /^\d{1,9}$/.test(digits) ? `amount:${Number(digits)}` : null;
}

/** Choose how a followed product's bot price is made: a percentage or an amount over the market price, or the shop's own fixed price. */
function MarginDialog({ listing, value, close }: { listing: Listing; value: string | null; close: (margin?: string | null) => void }) {
  const dialog = useModal();
  const now = value ? marginParts(value) : null;
  const [kind, setKind] = useState<"percent" | "amount" | "fixed">(now && !now.percent ? "amount" : "percent");
  const [percent, setPercent] = useState(now?.percent ? String(now.value / 100) : "10");
  const [amount, setAmount] = useState(now && !now.percent ? String(now.value) : "30000");
  const margin = kind === "fixed" ? null : readMargin(kind, kind === "percent" ? percent : amount);
  const price = margin && marginPrice(margin, listing);
  // a portal, as a form cannot hold another; React still passes submit and close on to the dialog behind, so both stop here
  return createPortal(
    <dialog ref={dialog} className="dialog" aria-labelledby="margin-title" onClose={(event) => (event.stopPropagation(), close())}>
      <form
        className="config-form"
        onSubmit={(event) => {
          event.preventDefault();
          event.stopPropagation();
          if (kind === "fixed" || margin) close(margin);
        }}
      >
        <div className="dialog-head">
          <h2 id="margin-title">Lãi tự động theo giá chợ</h2>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        <p className="context">Khi người bán đổi giá chợ, giá bot của bạn tự đổi theo. Tên và mô tả vẫn tự cập nhật.</p>
        <label className="config-checkbox">
          <input type="radio" name="margin-kind" checked={kind === "percent"} onChange={() => setKind("percent")} /> Lãi theo phần trăm (%)
        </label>
        {kind === "percent" && (
          <input aria-label="Phần trăm lãi" inputMode="decimal" maxLength={8} required autoFocus value={percent} onChange={(event) => setPercent(event.target.value)} />
        )}
        <label className="config-checkbox">
          <input type="radio" name="margin-kind" checked={kind === "amount"} onChange={() => setKind("amount")} /> Cộng thêm số tiền (VND)
        </label>
        {kind === "amount" && (
          <input aria-label="Số tiền cộng thêm" maxLength={13} required autoFocus value={amount} placeholder="Ví dụ: 30.000 hoặc 30k" onChange={(event) => setAmount(event.target.value)} />
        )}
        <label className="config-checkbox">
          <input type="radio" name="margin-kind" checked={kind === "fixed"} onChange={() => setKind("fixed")} /> Giữ giá cố định tôi tự đặt
        </label>
        <div className="dialog-box" aria-live="polite">
          {price ? (
            <>
              <span>
                Giá chợ: <strong>{vnd(listing.price)}</strong> → Giá bot: <strong>{vnd(price)}</strong>
              </span>
              <span>
                Lãi mỗi đơn: <Profit amount={price - listing.price} />
              </span>
              <small>Giá bot không bao giờ thấp hơn giá tối thiểu treo của người bán. Giá USDT tự quy đổi theo tỷ giá.</small>
            </>
          ) : kind === "fixed" ? (
            <span>Giá bot không đổi khi người bán đổi giá chợ. Nếu giá tối thiểu treo cao hơn giá bot, gói sẽ ẩn khỏi bot.</span>
          ) : (
            <span className="loss">{kind === "percent" ? "Nhập phần trăm từ 0 đến 1000, ví dụ 10 hoặc 12,5." : "Nhập số tiền VND, ví dụ 30.000 hoặc 30k."}</span>
          )}
        </div>
        <div className="dialog-actions">
          <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
            Hủy
          </button>
          <button disabled={kind !== "fixed" && !margin}>Áp dụng</button>
        </div>
      </form>
    </dialog>,
    document.body,
  );
}

/** The switch that lets a taken product follow the market; turning it on asks how the bot price follows. */
function FollowSwitch({ listing, off, auto, margin, change }: {
  listing: Listing;
  off: string;
  auto: boolean;
  margin: string | null;
  change: (auto: boolean, margin: string | null) => void;
}) {
  const [choosing, setChoosing] = useState(false);
  return (
    <div className="dialog-box">
      <Switch
        name="auto"
        label="Tự động cập nhật sản phẩm chợ"
        help={auto ? "Bot dùng tên và mô tả người bán đang đặt, kể cả khi họ sửa sau này." : off}
        checked={auto}
        onChange={(on) => (on ? setChoosing(true) : change(false, null))}
      />
      {auto && (
        <div className="switch-row">
          <span>{margin ? `Giá bot = giá chợ ${marginLabel(margin)}, tự đổi theo người bán` : "Giá bot đang cố định, không theo giá chợ"}</span>
          <button type="button" className="outline-button" onClick={() => setChoosing(true)}>
            {margin ? "Đổi mức lãi" : "Đặt lãi tự động"}
          </button>
        </div>
      )}
      {choosing && (
        <MarginDialog
          listing={listing}
          value={margin}
          close={(chosen) => {
            setChoosing(false);
            if (chosen !== undefined) change(true, chosen);
          }}
        />
      )}
    </div>
  );
}

/** Take a market listing into this shop's bot at a price from the listing's minimum up. */
function ResellDialog({ listing, close }: { listing: Listing; close: (saved: boolean) => void }) {
  const dialog = useModal();
  const { notice, run } = useNotice();
  const bot = useApi<{ usdt_rate: number | null }>("/bot");
  const [fixed, setPrice] = useState(String(listing.min_price));
  const [auto, setAuto] = useState(false);
  const [margin, setMargin] = useState<string | null>(null);
  const price = margin ? String(marginPrice(margin, listing)) : fixed;
  const amount = Number(price.replace(/\D/g, ""));
  const rate = bot.data?.usdt_rate;
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const values = { ...formValues(event.currentTarget), auto_update: String(auto), ...marginValues(margin) };
    if (await run(() => post(`/market/listings/${listing.id}/resell`, values))) close(true);
  };
  return (
    <dialog ref={dialog} className="dialog" aria-labelledby="resell-title" onClose={() => close(false)}>
      <form className="config-form" onSubmit={submit}>
        <div className="dialog-head">
          <h2 id="resell-title">Thiết lập giá treo trên bot</h2>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        <p>
          <BrandMark label={listing.brand} /> <strong>{listing.name}</strong>
        </p>
        <p className="context">Nhập giá muốn treo trên bot của bạn sau khi lấy sản phẩm này xuống treo.</p>
        <div className="dialog-box">
          <span>
            Người bán: <strong><SellerName bot={listing.bot} /></strong>
          </span>
          <span>
            Giá chợ (ví chợ trả): <strong>{vnd(listing.price)}</strong> · Giá tối thiểu treo: <strong>{vnd(listing.min_price)}</strong>
          </span>
        </div>
        <Notice notice={notice} />
        <label>
          Tên sản phẩm
          <input name="name" maxLength={200} required={!auto} disabled={auto} defaultValue={listing.name} key={`name-${auto}`} />
        </label>
        <label>
          Mô tả sản phẩm
          <textarea name="description" rows={4} disabled={auto} defaultValue={listing.description} key={`description-${auto}`} />
        </label>
        <Switch name="featured" label="Thêm vào sản phẩm nổi bật" />
        <div className="dialog-grid">
          <label>
            Giá bot (VND)
            <input name="price" inputMode="numeric" maxLength={13} required autoFocus readOnly={!!margin} value={price} onChange={(event) => setPrice(event.target.value)} />
            <small>
              Không thấp hơn giá tối thiểu · Lãi mỗi đơn: {amount ? <Profit amount={amount - listing.price} /> : "—"}
            </small>
          </label>
          <label>
            Giá bot (USDT) · tùy chọn
            <input key={String(!!margin)} name="usdt_price" inputMode="decimal" maxLength={12} disabled={!!margin} placeholder={botUsdt(amount || null, rate)} />
            <small>{rate ? `Để trống: tự quy đổi (${vnd(rate)}/USDT)` : "Đặt tỷ giá trong Cấu hình bot › Binance"}</small>
          </label>
        </div>
        <div className="dialog-box dialog-trust">
          <Switch
            name="trust"
            label="Tin tưởng người bán"
            help="Bật nếu bạn tin seller gốc. Các đơn phát sinh từ sản phẩm này sẽ trả 100% tiền cho seller gốc ngay, không giữ tiền bảo hành."
          />
        </div>
        <FollowSwitch
          listing={listing}
          off="Bot giữ phần bạn sửa ở trên; phần để nguyên vẫn theo người bán."
          auto={auto}
          margin={margin}
          change={(on, chosen) => {
            setPrice(price); // a price that stops following stays as it is now
            setAuto(on);
            setMargin(chosen);
          }}
        />
        <div className="dialog-actions">
          <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
            Hủy
          </button>
          <button>Lấy xuống treo</button>
        </div>
      </form>
    </dialog>
  );
}

function PriceInputs({ price, minPrice }: { price?: number; minPrice?: number }) {
  return (
    <>
      <label>
        Giá bán <input name="price" inputMode="numeric" maxLength={13} required defaultValue={price} />
      </label>
      <label>
        Giá tối thiểu treo <input name="min_price" inputMode="numeric" maxLength={13} required defaultValue={minPrice} />
      </label>
    </>
  );
}

/** Edit an own product listed on the market: what resellers' bots show and what the market charges them. */
function ListingDialog({ listing, close }: { listing: MyListing; close: (saved: boolean) => void }) {
  const dialog = useModal();
  const { notice, run } = useNotice();
  const own = listing.own!;
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (await run(() => put(`/market/listings/${listing.id}`, formValues(event.currentTarget)))) close(true);
  };
  return (
    <dialog ref={dialog} className="dialog dialog-wide" aria-labelledby="listing-title" onClose={() => close(false)}>
      <form className="config-form" onSubmit={submit}>
        <div className="dialog-head">
          <h2 id="listing-title">Sửa sản phẩm trên chợ</h2>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        <label>
          Tên sản phẩm
          <input name="name" maxLength={200} required defaultValue={own.name} />
          <small>Tên hiện trong bot của bạn và trên chợ. Nên ghi đủ: tên gói, thời hạn, bảo hành (ví dụ: ChatGPT Plus 1 tháng BH 1 tháng).</small>
        </label>
        {!!listing.resellers.length && (
          <div className="dialog-warning">
            <strong>Seller đang treo sẽ không bị gỡ</strong>
            <p>
              Gói này đang có {listing.resellers.length} seller treo. Bot của họ dùng tên và giá mới ngay; nếu giá tối thiểu treo mới cao hơn giá bot của
              ai, gói sẽ ẩn khỏi bot người đó cho tới khi họ sửa giá.
            </p>
            <small>Danh sách seller đang treo: {listing.resellers.map((bot) => "@" + bot).join(", ")}</small>
          </div>
        )}
        <Details
          items={[
            ["Giá bot Tele", vnd(own.price)],
            ["Chưa bán", left(listing)],
            ["Seller đang treo", listing.resellers.length],
          ]}
        />
        <Notice notice={notice} />
        <div className="dialog-grid">
          <PriceInputs price={listing.price} minPrice={listing.min_price} />
        </div>
        <label>
          Tài khoản có sẵn?
          <select name="kind" defaultValue={own.kind}>
            <option value="account">Đúng: giao tài khoản trong kho ngay</option>
            <option value="manual">Sai: bạn giao tay từng đơn ở tab Đơn chờ giao</option>
            <option value="slot">Slot: khách để lại email, bạn xử lý ở tab Đơn chờ giao</option>
          </select>
        </label>
        <TextInputs description={own.description} guide={own.guide} />
        <div className="dialog-actions">
          <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
            Hủy
          </button>
          <button>Lưu lên chợ</button>
        </div>
      </form>
    </dialog>
  );
}

type MyListing = Listing & {
  resellers: string[];
  own: { name: string; price: number; kind: string; description: string; guide: string } | null;
};

function Mine({ run }: { run: Run }) {
  const { data, error, status, reload } = useApi<{ listings: MyListing[]; choices: { sku: string; name: string; price: number }[] }>("/market/mine");
  const [editing, setEditing] = useState<MyListing | null>(null);
  const [adding, setAdding] = useState(false);
  if (!data) return <Pending error={error} status={status} />;
  const controls = (
    <div className="filters">
      <button type="button" className="outline-button" onClick={reload}>
        Làm mới
      </button>
      <button type="button" onClick={() => setAdding(true)}>
        Thêm lên chợ
      </button>
    </div>
  );
  return (
    <>
      <Panel title="Quản lý sản phẩm chợ" controls={controls}>
        <p className="context">
          Quản lý các sản phẩm bạn đã đăng lên chợ và seller đang treo chúng. Giá bán là giá seller khác trả bạn cho mỗi tài khoản, cộng vào ví chợ
          của bạn khi bot của họ giao hàng.
        </p>
        <Table
          columns={["#", "Tên sản phẩm", "Giá bán", "Giá tối thiểu treo", "Chưa bán", "Seller đang treo", "Cập nhật lần cuối", "Hành động"]}
          empty="Bạn chưa đăng gói nào lên chợ."
          kind="market-mine"
          rows={data.listings.map((listing, index) => [
            index + 1,
            <>
              <KindTag listing={listing} /> <BrandMark label={listing.brand} /> <strong>{listing.name}</strong>
            </>,
            <span className="number">{vnd(listing.price)}</span>,
            <span className="number">{vnd(listing.min_price)}</span>,
            <span className="number">{left(listing)}</span>,
            <Resellers bots={listing.resellers} />,
            dateLabel(listing.updated),
            <div className="visitor-row-actions">
              {listing.own && (
                <button className="outline-button" onClick={() => setEditing(listing)}>
                  Sửa
                </button>
              )}
              <button className="secondary danger" onClick={() => unlist(listing, listing.resellers, run, reload)}>
                Xóa
              </button>
            </div>,
          ])}
        />
      </Panel>
      {editing && (
        <ListingDialog
          listing={editing}
          close={(saved) => {
            setEditing(null);
            if (saved) run(async () => {}, "Đã lưu gói trên chợ. Seller đang treo thấy tên và giá mới ngay.", reload);
          }}
        />
      )}
      {adding && (
        <AddListingDialog
          choices={data.choices}
          close={(saved) => {
            setAdding(false);
            if (saved) run(async () => {}, "Đã lưu gói trên chợ.", reload);
          }}
        />
      )}
    </>
  );
}

/** Put one of the shop's own products on the market. */
function AddListingDialog({ choices, close }: { choices: { sku: string; name: string; price: number }[]; close: (saved: boolean) => void }) {
  const dialog = useModal();
  const { notice, run } = useNotice();
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (await run(() => post("/market/listings", formValues(event.currentTarget)))) close(true);
  };
  return (
    <dialog ref={dialog} className="dialog" aria-labelledby="add-listing-title" onClose={() => close(false)}>
      <form className="config-form" onSubmit={submit}>
        <div className="dialog-head">
          <h2 id="add-listing-title">Thêm lên chợ</h2>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        <Notice notice={notice} />
        {choices.length ? (
          <>
            <label>
              Sản phẩm của bạn{" "}
              <select name="sku" required>
                {choices.map((choice) => (
                  <option key={choice.sku} value={choice.sku}>
                    {choice.name} · {vnd(choice.price)}
                  </option>
                ))}
              </select>
              <small>Seller khác thấy tên, mô tả và danh mục bạn đặt; tài khoản vẫn nằm trong kho của bạn tới khi bán.</small>
            </label>
            <div className="dialog-grid">
              <PriceInputs />
            </div>
            <div className="dialog-actions">
              <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
                Hủy
              </button>
              <button>Thêm lên chợ</button>
            </div>
          </>
        ) : (
          <p>
            Mọi sản phẩm tự nhập của bạn đã ở trên chợ. <Link to="/?add=1">Thêm sản phẩm</Link> để có thêm gói.
          </p>
        )}
      </form>
    </dialog>
  );
}

type Resale = Listing & {
  ref: string;
  sale_price: number | null;
  usdt_price: number | null;
  /** The bot price follows the market price at this margin, see marginParts; null: a fixed price. */
  margin: string | null;
  orders: number;
  revenue: number;
  kind: string;
  display_name: string;
  trust: boolean;
  own: { name: string; category: string; description: string; guide: string };
};

/** How this shop shows a listing it resells; empty fields keep what the seller wrote, so the seller's edits still reach the bot. */
function ResaleDialog({ listing, close }: { listing: Resale; close: (saved: boolean) => void }) {
  const dialog = useModal();
  const { notice, run } = useNotice();
  const bot = useApi<{ usdt_rate: number | null }>("/bot");
  const [fixed, setPrice] = useState(String(listing.sale_price || listing.min_price));
  const [margin, setMargin] = useState(listing.margin);
  const price = margin ? String(marginPrice(margin, listing)) : fixed;
  const [auto, setAuto] = useState(!listing.own.name && !listing.own.description);
  const [trust, setTrust] = useState(listing.trust);
  const amount = Number(price.replace(/\D/g, ""));
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const values = { ...formValues(event.currentTarget), ...marginValues(margin) };
    // following the seller stores nothing of this shop's, so the seller's later edits still show
    if (auto) Object.assign(values, { name: "", description: "" });
    if (await run(() => put(`/market/listings/${listing.id}/resell`, values))) close(true);
  };
  return (
    <dialog ref={dialog} className="dialog dialog-wide" aria-labelledby="resale-title" onClose={() => close(false)}>
      <form className="config-form" onSubmit={submit}>
        <div className="dialog-head">
          <div>
            <h2 id="resale-title">Chỉnh sửa sản phẩm treo</h2>
            <small>
              Nguồn: <SellerName bot={listing.bot} /> · {listing.name}
            </small>
          </div>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        <Notice notice={notice} />
        <CategoryInput value={listing.own.category} />
        <FollowSwitch
          listing={listing}
          off="Bot giữ phần bạn sửa ở dưới; phần để nguyên vẫn theo người bán."
          auto={auto}
          margin={margin}
          change={(on, chosen) => {
            setPrice(price);
            setAuto(on);
            setMargin(chosen);
          }}
        />
        <label>
          Tên hiển thị
          <input name="name" maxLength={200} required={!auto} disabled={auto} defaultValue={auto ? listing.name : listing.display_name} key={`name-${auto}`} />
        </label>
        <label>
          Giá bán (VND)
          <input name="price" inputMode="numeric" maxLength={13} required readOnly={!!margin} value={price} onChange={(event) => setPrice(event.target.value)} />
          <small>
            Giá nhập: {vnd(listing.price)} · Tối thiểu: {vnd(listing.min_price)} · Lợi nhuận ≈ {amount ? <Profit amount={amount - listing.price} /> : "—"}
          </small>
        </label>
        <UsdtInput value={listing.usdt_price} price={amount || null} rate={bot.data?.usdt_rate ?? null} locked={!!margin} key={`usdt-${!!margin}`} />
        <TextInputs description={listing.own.description || listing.description} guide={listing.own.guide} lockDescription={auto} key={`text-${auto}`} />
        <div className="dialog-box dialog-trust">
          <Switch
            name="trust"
            label="Tin tưởng người bán"
            help="Bật nếu bạn tin seller gốc. Các đơn phát sinh từ sản phẩm này sẽ trả 100% tiền cho seller gốc ngay, không giữ tiền bảo hành."
            checked={trust}
            onChange={setTrust}
          />
        </div>
        <Details
          items={[["Loại sản phẩm", listing.kind === "slot" ? "Slot (khách để lại email, người bán xử lý tay)" : listing.kind === "manual" ? "Tài khoản không có sẵn (người bán giao tay)" : "Tài khoản cấp sẵn"]]}
        />
        <small>Loại sản phẩm theo người bán, không đổi được cho gói lấy từ chợ. Để trống hướng dẫn để bot gửi hướng dẫn của người bán.</small>
        <div className="dialog-actions">
          <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
            Hủy
          </button>
          <button>Lưu thay đổi</button>
        </div>
      </form>
    </dialog>
  );
}
const RESALE_SORTS: Record<string, [string, (a: Resale, b: Resale) => number]> = {
  "": ["Sắp xếp: Mới nhất", (a, b) => b.id - a.id],
  profit: ["Sắp xếp: Lợi nhuận/đơn cao nhất", (a, b) => margin(b) - margin(a)],
  percent: ["Sắp xếp: % Lợi nhuận cao nhất", (a, b) => margin(b) / b.price - margin(a) / a.price],
  revenue: ["Sắp xếp: Doanh thu thực tế cao nhất", (a, b) => b.revenue - a.revenue],
  name: ["Sắp xếp: Tên A-Z", (a, b) => a.display_name.localeCompare(b.display_name, "vi")],
};
const margin = (listing: Resale) => (listing.sale_price || listing.price) - listing.price;

function Reselling({ run }: { run: Run }) {
  const { data, error, status, reload } = useApi<Resale[]>("/market/reselling");
  const [sort, setSort] = useState("");
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<Resale | null>(null);
  if (!data) return <Pending error={error} status={status} />;
  const term = searchText(q);
  const rows = data.filter((listing) => !term || searchText(`${listing.display_name} ${listing.name} ${listing.bot}`).includes(term)).sort(RESALE_SORTS[sort][1]);
  const sorter = (
    <div className="filters">
      <label className="search">
        <Icon name="search" />
        <input aria-label="Tìm sản phẩm đang treo" value={q} placeholder="Tìm theo tên sản phẩm hoặc nguồn seller..." onChange={(event) => setQ(event.target.value)} />
      </label>
      <select aria-label="Sắp xếp" value={sort} onChange={(event) => setSort(event.target.value)}>
        {Object.entries(RESALE_SORTS).map(([key, [label]]) => (
          <option key={key} value={key}>
            {label}
          </option>
        ))}
      </select>
      <button type="button" className="outline-button" onClick={reload}>
        ↻ Làm mới
      </button>
    </div>
  );
  return (
    <>
      <Panel title="Sản phẩm đang treo" controls={sorter}>
        <p className="context">
          Gói bạn lấy từ chợ hiện trong bot như gói thường. Sửa để đổi tên, emoji, mô tả, hướng dẫn và giá bot; ẩn hoặc giới hạn số bán ở trang{" "}
          <Link to="/">Sản phẩm</Link>. <strong>{rows.length} sản phẩm</strong>
        </p>
        <Table
          columns={["#", "Sản phẩm", "Nguồn (Seller A)", "Giá nhập → Bán", "Lợi nhuận/đơn", "Doanh thu thực tế", "Tồn kho", "Thao tác"]}
          empty="Bạn chưa lấy gói nào từ chợ. Mở Sản phẩm trên chợ để chọn."
          kind="market-resale"
          rows={rows.map((listing, index) => {
            const sale = listing.sale_price || listing.price;
            const profit = sale - listing.price;
            return [
              index + 1,
              <>
                <KindTag listing={listing} /> <BrandMark label={listing.brand} /> <strong>{listing.display_name}</strong>
                {listing.display_name !== listing.name && <small>Tên người bán: {listing.name}</small>}
              </>,
              <span className="tag"><SellerName bot={listing.bot} /></span>,
              <>
                <span className="number">{vnd(listing.price)}</span>
                <small>↓ {vnd(sale)}</small>
                {listing.margin && <small className="gain">Theo giá chợ {marginLabel(listing.margin)}</small>}
              </>,
              <>
                <Profit amount={profit} />
                <small className={profit > 0 ? "gain" : profit < 0 ? "loss" : ""}>
                  ({profit > 0 ? "+" : ""}
                  {((profit * 100) / listing.price).toFixed(1)}%)
                </small>
              </>,
              listing.orders ? (
                <>
                  <span className="number">{vnd(listing.revenue)}</span>
                  <small>{listing.orders} đơn</small>
                </>
              ) : (
                "Chưa có đơn"
              ),
              <span className="number">{left(listing)}</span>,
              <div className="visitor-row-actions">
                <button className="outline-button" onClick={() => setEditing(listing)}>
                  Sửa
                </button>
                <button
                  className="secondary"
                  onClick={() => dropResale(listing, run, reload)}
                >
                  Gỡ
                </button>
              </div>,
            ];
          })}
        />
      </Panel>
      {editing && (
        <ResaleDialog
          listing={editing}
          close={(saved) => {
            setEditing(null);
            if (saved) run(async () => {}, "Đã lưu gói treo. Bot của bạn dùng nội dung mới ngay.", reload);
          }}
        />
      )}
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
  fee?: boolean; // paid for using the web, not into the wallet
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

type WalletData = {
  balance: number;
  sales: number;
  purchases: number;
  history: { created: number; kind: string; delta: number; note: string }[];
  deposit: { bep20: string; binance_pay: string; rate: number };
  deposits: Deposit[];
  withdrawals: Withdrawal[];
  payout: string;
  withdrawing: number;
  held: number;
  hold: { percent: number; days: number };
  trusted: boolean;
};

function Balance({ wallet, reload, done }: { wallet: WalletData; reload: () => void; done: (text: string) => void }) {
  const [open, setOpen] = useState<"deposit" | "withdraw" | null>(null);
  const close = (text?: string) => {
    setOpen(null);
    if (text) done(text);
  };
  return (
    <section className="market-balance" aria-label="Số dư chợ">
      <div className="market-balance-card">
        <span>Số dư chợ</span>
        <strong className="number">{vnd(wallet.balance)}</strong>
        <small>Đang chờ rút: {vnd(wallet.withdrawing)}</small>
        <small className="held">Đang hold: {vnd(wallet.held)}</small>
        <small>Khả dụng để rút: {vnd(Math.max(0, wallet.balance))}</small>
      </div>
      <button type="button" className="outline-button" onClick={() => setOpen("deposit")}>
        <Icon name="deposit" /> Nạp tiền
      </button>
      <button type="button" className="outline-button" onClick={() => setOpen("withdraw")}>
        <Icon name="withdraw" /> Rút tiền
      </button>
      <button type="button" className="outline-button" onClick={reload}>
        Làm mới
      </button>
      {open === "deposit" && <DepositDialog wallet={wallet} close={close} />}
      {open === "withdraw" && <WithdrawDialog wallet={wallet} close={close} />}
    </section>
  );
}

/** A QR code drawn as SVG squares, so the address never leaves this page. */
export function Qr({ text }: { text: string }) {
  const code = qrcode(0, "M");
  code.addData(text);
  code.make();
  const size = code.getModuleCount();
  const cells = [];
  for (let row = 0; row < size; row++) for (let col = 0; col < size; col++) if (code.isDark(row, col)) cells.push(`M${col} ${row}h1v1h-1z`);
  return (
    <svg className="qr" viewBox={`-2 -2 ${size + 4} ${size + 4}`} role="img" aria-label="Mã QR địa chỉ nhận">
      <rect x={-2} y={-2} width={size + 4} height={size + 4} fill="#fff" />
      <path d={cells.join("")} fill="#000" />
    </svg>
  );
}

const DEPOSIT_MINUTES = 10;

/** The seller sends USDT, then gives the TxID; the operator credits the wallet after checking it. */
function DepositDialog({ wallet, close }: { wallet: WalletData; close: (text?: string) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const { notice, run } = useNotice();
  const { bep20, binance_pay, rate } = wallet.deposit;
  const methods: [string, string][] = [];
  if (bep20) methods.push(["bep20", "USDT BEP20 (BSC)"]);
  if (binance_pay) methods.push(["binance_pay", "Binance ID"]);
  const [method, setMethod] = useState(methods[0]?.[0] ?? "");
  // shortcut: the 10-minute limit lives only in this dialog; the operator still accepts a TxID sent later.
  const [expires] = useState(() => Date.now() + DEPOSIT_MINUTES * 60_000);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!dialog.current?.open) dialog.current?.showModal();
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const left = Math.max(0, Math.ceil((expires - now) / 1000));
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (await run(() => post("/market/deposits", formValues(event.currentTarget)))) close("Đã gửi TxID. Ví chợ được cộng tự động khi giao dịch khớp.");
  };
  return (
    <dialog ref={dialog} className="dialog" aria-labelledby="deposit-title" onClose={() => close()}>
      <form className="config-form" onSubmit={submit}>
        <div className="dialog-head">
          <h2 id="deposit-title">Nạp tiền vào chợ</h2>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        {methods.length && rate ? (
          <>
            <p className="context">
              Gửi bất kỳ số USDT nào đến địa chỉ bên dưới, rồi nhập TxID để xác nhận. Hệ thống tự đối chiếu giao dịch và cộng ví chợ theo tỷ giá
              1 USDT = {vnd(rate)}, thường trong vài phút.
            </p>
            {methods.length > 1 && (
              <label>
                Phương thức
                <select name="method" value={method} onChange={(event) => setMethod(event.target.value)}>
                  {methods.map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {methods.length === 1 && <input type="hidden" name="method" value={method} />}
            <div className="deposit-target">
              {method === "bep20" ? (
                <>
                  <p>
                    Mạng: <strong>BEP20 (BSC)</strong>
                  </p>
                  <p>
                    Địa chỉ USDT: <code>{bep20}</code>
                  </p>
                  <Qr text={bep20} />
                </>
              ) : (
                <p>
                  Binance ID: <code>{binance_pay}</code>
                </p>
              )}
              <small>Sau khi chuyển, nhập Transaction Hash (TxID) hoặc mã giao dịch Binance để xác nhận.</small>
            </div>
            {left ? (
              <p className="deposit-timer">
                ⏳ Đơn nạp sẽ tự hủy sau: {String(Math.floor(left / 60)).padStart(2, "0")}:{String(left % 60).padStart(2, "0")}
                <small>Hết hạn lúc: {dateLabel(Math.floor(expires / 1000))}</small>
              </p>
            ) : (
              <p className="deposit-timer">Đơn nạp đã hết hạn. Đóng và bấm Nạp tiền để tạo đơn mới.</p>
            )}
            <Notice notice={notice} />
            <label>
              Số USDT đã chuyển <input name="amount" inputMode="decimal" maxLength={20} required placeholder="Ví dụ: 50" />
            </label>
            <label>
              Transaction Hash (TxID)
              <input name="txid" maxLength={200} autoComplete="off" required placeholder={method === "bep20" ? "0xabc123…" : "Mã trong lịch sử Binance Pay"} />
            </label>
            <div className="dialog-actions">
              <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
                Hủy đơn
              </button>
              <button disabled={!left}>Xác nhận đã thanh toán</button>
            </div>
          </>
        ) : (
          <p>Quản trị viên chưa mở nạp ví chợ.</p>
        )}
      </form>
    </dialog>
  );
}

/** Money leaves the wallet when the request is made and comes back if the operator rejects it. */
function WithdrawDialog({ wallet, close }: { wallet: WalletData; close: (text?: string) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const { notice, run } = useNotice();
  const last = wallet.withdrawals[0];
  useEffect(() => {
    if (!dialog.current?.open) dialog.current?.showModal();
  }, []);
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (await run(() => post("/market/withdrawals", formValues(event.currentTarget))))
      close("Đã gửi lệnh rút. Tiền đã trừ khỏi ví chợ và sẽ hoàn lại nếu lệnh bị từ chối.");
  };
  return (
    <dialog ref={dialog} className="dialog" aria-labelledby="withdraw-title" onClose={() => close()}>
      <form className="config-form" onSubmit={submit}>
        <div className="dialog-head">
          <h2 id="withdraw-title">Rút tiền từ chợ</h2>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        <Details
          items={[
            ["Số dư chợ", vnd(wallet.balance)],
            ["Đang chờ rút", vnd(wallet.withdrawing)],
            ["Đang hold", vnd(wallet.held)],
            ["Khả dụng để rút", vnd(Math.max(0, wallet.balance))],
          ]}
        />
        {wallet.deposit.rate ? (
          <>
            <Notice notice={notice} />
            <label>
              Phương thức rút tiền
              <select name="method" defaultValue={wallet.payout ? "bep20" : (last?.method ?? "bep20")}>
                <option value="bep20">USDT - BEP20</option>
                <option value="binance_pay">Binance ID</option>
              </select>
            </label>
            <label>
              Địa chỉ BEP20 hoặc Binance ID nhận tiền
              <input name="address" defaultValue={wallet.payout || (last?.address ?? "")} maxLength={42} autoComplete="off" required placeholder="0x… hoặc dãy số Binance ID" />
            </label>
            <label>
              Số USDT rút
              <input name="amount" inputMode="decimal" maxLength={20} required autoFocus placeholder="10" />
              <small>Tỷ giá 1 USDT = {vnd(wallet.deposit.rate)}.</small>
            </label>
            <div className="dialog-actions">
              <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
                Hủy
              </button>
              <button>Tạo yêu cầu rút tiền</button>
            </div>
          </>
        ) : (
          <p>Quản trị viên chưa mở rút ví chợ.</p>
        )}
      </form>
    </dialog>
  );
}

function Wallet({ wallet }: { wallet: ReturnType<typeof useApi<WalletData>> }) {
  const { data, error, status, reload } = wallet;
  if (!data) return <Pending error={error} status={status} />;
  const rows = [
    ...data.deposits.map((row) => ({ ...row, kind: row.fee ? "Phí sử dụng" : "Nạp", address: "" })),
    ...data.withdrawals.map((row) => ({ ...row, kind: "Rút" })),
  ].sort((a, b) => b.created - a.created);
  const controls = (
    <button type="button" className="outline-button" onClick={reload}>
      Làm mới
    </button>
  );
  return (
    <>
      <Panel title="Lịch sử nạp/rút ví chợ" controls={controls}>
        <Table
          columns={["#", "Loại", "Số tiền", "Phương thức", "Lý do", "Trạng thái", "Ngày tạo"]}
          empty="Chưa có lịch sử nạp/rút."
          kind="market-wallet-history"
          rows={rows.map((row, index) => [
            index + 1,
            <strong>{row.kind}</strong>,
            <>
              <strong className="number">{row.usdt}</strong>
              <small>{vnd(row.amount)}</small>
            </>,
            <>
              {row.method_label}
              {row.address && <small>{row.address}</small>}
              {row.txid && (
                <small>
                  <Txid deposit={row} />
                </small>
              )}
            </>,
            row.note || "-",
            <Status text={row.state_label} tone={row.tone} />,
            dateLabel(row.created),
          ])}
        />
      </Panel>
      <Panel title="Giao dịch ví chợ">
        <p className="context">
          Ví chợ trả tiền nhập gói từ chợ và nhận tiền khi seller khác bán gói của bạn. Đã bán qua chợ {vnd(data.sales)}, đã nhập hàng chợ{" "}
          {vnd(data.purchases)}.{" "}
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

type Hold = {
  code: string;
  name: string;
  seller: string;
  bot: string;
  buyer_bot: string;
  quantity: number;
  cost: number;
  paid: number;
  amount: number;
  released: number;
  left: number;
  refunded: number;
  months: number;
  done: number;
  release_at: number;
  settled: number | null;
  state: "held" | "released" | "refunded";
  state_label: string;
  created: number;
};

const HOLD_FILTERS = { held: "Đang hold", released: "Đã release", refunded: "Đã refund", all: "Tất cả" };

/** Orders this shop bought from other sellers with part of the payment held for the warranty; the shop may release it early. */
/** Held money on what this shop bought from other sellers; sold: on its own sales, which only the buyer releases. */
export function Holds({ run, sold = false }: { run: Run; sold?: boolean }) {
  const { data, error, status, reload } = useApi<Hold[]>(sold ? "/market/holds?side=sold" : "/market/holds");
  const [q, setQ] = useState("");
  const [state, setState] = useState("held");
  if (!data) return <Pending error={error} status={status} />;
  const term = searchText(q);
  const rows = data.filter((row) => (state === "all" || row.state === state) && (!term || searchText(`${row.code} ${row.name} ${row.bot} ${row.buyer_bot}`).includes(term)));
  const held = data.filter((row) => row.state === "held");
  const release = async (row: Hold, group: boolean) => {
    const count = group ? held.filter((other) => other.seller === row.seller).length : 1;
    const answer = await ask(
      <>
        <p>
          {group ? (
            <>
              Release {count} đơn đang hold của <strong><SellerName bot={row.bot} /></strong>?
            </>
          ) : (
            <>
              Release đơn <strong>{row.code}</strong> · {row.name}?
            </>
          )}
        </p>
        <div className="dialog-box">
          Tiền hold được trả ngay cho người bán và không hoàn lại được nếu sau đó cần bảo hành.
          <small>Chỉ release khi tài khoản đã dùng ổn định.</small>
        </div>
      </>,
      { title: "Release tiền hold", confirm: "Release" },
    );
    if (answer !== null) run(() => post("/market/holds/release", group ? { seller: row.seller } : { code: row.code }), "Đã release tiền hold cho người bán.", reload);
  };
  const controls = (
    <div className="filters">
      <label className="search">
        <Icon name="search" />
        <input aria-label="Tìm kiếm đơn hold" value={q} placeholder="Mã đơn, sản phẩm, seller..." onChange={(event) => setQ(event.target.value)} />
      </label>
      <label>
        Trạng thái hold
        <select value={state} onChange={(event) => setState(event.target.value)}>
          {Object.entries(HOLD_FILTERS).map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <button type="button" className="outline-button" onClick={reload}>
        Làm mới
      </button>
    </div>
  );
  return (
    <Panel
      title={sold ? "Đơn hàng đang hold tiền" : "Đơn đang hold"}
      controls={controls}
      summary={
        <Metrics label="Tiền hold">
          <Metric label="Số đơn đang hold" value={held.length} icon="receipt" tone="tone-green" />
          <Metric label="Tổng tiền đang hold" value={vnd(held.reduce((sum, row) => sum + row.left, 0))} icon="clock" tone="tone-gold" />
          <Metric label="Tiền đã trả ngay" value={vnd(held.reduce((sum, row) => sum + row.paid, 0))} icon="chart" tone="tone-blue" />
        </Metrics>
      }
    >
      <p className="context">
        {sold
          ? "Theo dõi tiền hold còn lại và lịch giải ngân của từng đơn. Seller A là bạn (người bán), Seller B là seller đã bán gói của bạn trong bot của họ."
          : "Theo dõi các đơn bạn đã mua từ người bán trên chợ và chủ động release tiền hold khi muốn."}
      </p>
      <Table
        columns={[
          "#",
          "Mã đơn",
          "Sản phẩm",
          ...(sold ? ["Seller A", "Seller B"] : ["Người bán"]),
          "SL",
          "Tổng nhận",
          "Trả ngay",
          "Đang hold",
          "Ngày release tiếp theo",
          "Trạng thái hold",
          "Tạo lúc",
          ...(sold ? [] : ["Hành động"]),
        ]}
        empty="Không có đơn nào."
        kind="market-holds"
        rows={rows.map((row, index) => [
          index + 1,
          <code>{row.code}</code>,
          row.name,
          <SellerName bot={row.bot} />,
          ...(sold ? [sellerLabel(row.buyer_bot)] : []),
          row.quantity,
          <span className="number">{vnd(row.cost)}</span>,
          <span className="number">{vnd(row.paid)}</span>,
          <div className="hold-cell">
            <span className="number">{vnd(row.left)}</span>
            <small>Hold ban đầu: {vnd(row.amount)}</small>
            <small>Đã giải ngân: {vnd(row.released)}</small>
            <small>Đã hoàn từ hold: {vnd(row.refunded)}</small>
            {row.months > 1 && (
              <small>
                Kỳ tháng đã xử lý: {row.done}/{row.months}
              </small>
            )}
          </div>,
          row.state === "held" ? dateLabel(row.release_at) : row.settled ? dateLabel(row.settled) : "—",
          <Status text={row.state_label} tone={row.state === "held" ? "attention" : row.state === "released" ? "success" : ""} />,
          dateLabel(row.created),
          ...(sold ? [] : [row.state === "held" ? (
            <div className="visitor-row-actions">
              <button className="outline-button" onClick={() => release(row, false)}>
                Release
              </button>
              <button className="outline-button" onClick={() => release(row, true)}>
                Release nhóm
              </button>
            </div>
          ) : (
            "—"
          )]),
        ])}
      />
    </Panel>
  );
}

type WaitingOrder = { reseller: string; bot: string; code: string; name: string; quantity: number; cost: number; email: string; created: number };

/** Resellers' orders of this shop's "Tài khoản không có sẵn" and slot products: hand each over by hand, or cancel to refund it. */
function Waiting({ run }: { run: Run }) {
  const { data, error, status, reload } = useApi<WaitingOrder[]>("/market/waiting");
  const [open, setOpen] = useState<WaitingOrder | null>(null);
  if (!data) return <Pending error={error} status={status} />;
  const cancel = async (order: WaitingOrder) => {
    if ((await ask(`Hủy đơn ${order.code}? Ví chợ của ${sellerLabel(order.bot)} được hoàn ${vnd(order.cost)} và bot của họ hoàn tiền cho khách.`, { confirm: "Hủy đơn" })) === null) return;
    run(() => post("/market/waiting", { reseller: order.reseller, code: order.code, cancel: true }), "Đã hủy đơn và hoàn tiền.", reload);
  };
  const controls = (
    <button type="button" className="outline-button" onClick={reload}>
      Làm mới
    </button>
  );
  return (
    <Panel title="Đơn chờ giao" controls={controls}>
      <p className="context">
        Seller khác bán gói "Tài khoản không có sẵn" hoặc gói slot của bạn: khách đã trả tiền và đang chờ. Giao ở đây, bot của seller gửi cho khách trong
        khoảng một phút và ví chợ của bạn được cộng tiền như đơn thường.
      </p>
      <Table
        columns={["#", "Mã đơn", "Sản phẩm", "Seller bán", "SL", "Bạn nhận", "Đặt lúc", "Hành động"]}
        empty="Không có đơn nào chờ giao."
        kind="market-waiting"
        rows={data.map((order, index) => [
          index + 1,
          <code>{order.code}</code>,
          <>
            {order.name}
            {order.email && <small>Email slot: {order.email}</small>}
          </>,
          sellerLabel(order.bot),
          order.quantity,
          <span className="number">{vnd(order.cost)}</span>,
          dateLabel(order.created),
          <div className="visitor-row-actions">
            <button onClick={() => setOpen(order)}>Giao hàng</button>
            <button className="secondary danger" onClick={() => cancel(order)}>
              Hủy
            </button>
          </div>,
        ])}
      />
      {open && (
        <HandOverDialog
          order={open}
          close={(saved) => {
            setOpen(null);
            if (saved) run(async () => {}, "Đã giao. Bot của seller sẽ gửi cho khách.", reload);
          }}
        />
      )}
    </Panel>
  );
}

function HandOverDialog({ order, close }: { order: WaitingOrder; close: (saved: boolean) => void }) {
  const dialog = useModal();
  const { notice, run } = useNotice();
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (await run(() => post("/market/waiting", { reseller: order.reseller, code: order.code, ...formValues(event.currentTarget) }))) close(true);
  };
  return (
    <dialog ref={dialog} className="dialog" aria-labelledby="hand-over-title" onClose={() => close(false)}>
      <form className="config-form" onSubmit={submit}>
        <h2 id="hand-over-title">Giao đơn {order.code}</h2>
        <Details
          items={[
            ["Sản phẩm", order.name],
            ...(order.email ? [["Email slot", order.email] as [string, string]] : []),
            ["Số lượng", order.quantity],
            ["Seller bán", sellerLabel(order.bot)],
          ]}
        />
        <Notice notice={notice} />
        <label>
          {order.email ? "Kết quả gửi khách" : "Tài khoản giao cho khách"}
          <textarea
            name="delivery"
            rows={4}
            maxLength={20000}
            required
            placeholder={order.email ? "Ví dụ: Đã thêm email vào gói, kiểm tra hộp thư để chấp nhận lời mời." : "Tài khoản / mã: …\nMật khẩu: …"}
          />
          {!order.email && <small>Mỗi tài khoản một dòng nếu đơn có nhiều tài khoản.</small>}
        </label>
        <div className="dialog-actions">
          <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
            Hủy
          </button>
          <button>Giao hàng</button>
        </div>
      </form>
    </dialog>
  );
}

const PROFIT_VIEWS = {
  day: "Theo ngày (trong tháng)",
  month: "Theo tháng",
  "product-day": "Theo sản phẩm (ngày)",
  "product-month": "Theo sản phẩm (tháng)",
  pie: "Biểu đồ tròn",
};
const PROFIT_CHARTS = { line: "Biểu đồ đường", bar: "Biểu đồ cột", pie: "Biểu đồ tròn" };

/** Margin on what the shop resold from the market: its bot price less the market price, by day, month or product. */
function MarketProfit() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const view = params.get("view") ?? "day";
  const chart = params.get("chart") ?? (view === "pie" ? "pie" : "line");
  const mode = view === "month" || view === "product-month" ? "month" : "day";
  const { data, error, status, reload } = useApi<{
    month: string;
    period: string;
    points: { label: string; profit: number }[];
    lifetime_profit: number;
    profit: number;
    products: { title: string; profit: number }[];
  }>("/revenue" + query({ mode, month: params.get("month"), source: "market" }));
  if (!data) return <Pending error={error} status={status} />;
  const byProduct = view.startsWith("product") || view === "pie";
  const series = byProduct ? data.products.map((row) => ({ label: row.title, profit: row.profit })) : data.points;
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    navigate("/market" + query({ tab: "profit", ...formValues(event.currentTarget) }));
  };
  const controls = (
    <button type="button" className="outline-button" onClick={reload}>
      Làm mới
    </button>
  );
  return (
    <Panel title="Lợi nhuận trên chợ" controls={controls}>
      <p className="context">
        Tổng lợi nhuận: <strong className={data.lifetime_profit >= 0 ? "gain" : "loss"}>{vnd(data.lifetime_profit)}</strong> · giá bot trừ giá chợ của
        các gói bạn treo, tính trên đơn đã nhận tiền và chưa hoàn (GMT+7). Lợi nhuận {data.period}: {vnd(data.profit)}.
      </p>
      <form className="filters chart-filters" onSubmit={submit} key={params.toString()}>
        <label>
          Chế độ xem <Select name="view" options={PROFIT_VIEWS} value={view} />
        </label>
        <label>
          Chọn tháng <input type="month" name="month" defaultValue={data.month} />
        </label>
        <label>
          Kiểu biểu đồ <Select name="chart" options={PROFIT_CHARTS} value={chart} />
        </label>
        <button>Xem</button>
      </form>
      <Chart labels={series.map((point) => point.label)} values={series.map((point) => point.profit)} kind={chart} money />
      <h3>Chi tiết</h3>
      <Table
        columns={[byProduct ? "Sản phẩm" : "Thời gian", "Lợi nhuận"]}
        empty={`Chưa có đơn hàng chợ trong ${data.period}.`}
        kind="market-profit"
        rows={series.filter((point) => point.profit).map((point) => [point.label, <Profit amount={point.profit} />])}
      />
    </Panel>
  );
}
