import { type FormEvent, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { get, post, put, query, useApi } from "../api";
import { BrandMark } from "../components/BrandMark";
import { Icon, Notice, PageHeading, Panel, Pending, Status, Tabs, useNotice } from "../components/ui";
import { formValues, searchText } from "../format";
import { useSession } from "../session";

type BotInfo = {
  connected: boolean;
  runtime: { username: string; enabled: boolean; status: string } | null;
  tabs: Record<string, string>;
  bot_username: string;
};

const USERNAME = /^[A-Za-z0-9_]{5,32}$/;

export function BotConfig() {
  const [params] = useSearchParams();
  const { data, error, status, reload } = useApi<BotInfo>("/bot");
  if (!data) return <Pending error={error} status={status} />;
  if (!data.connected) return <Setup />;
  const asked = params.get("tab") ?? "";
  const tab = asked in data.tabs ? asked : "telegram";
  return (
    <>
      <PageHeading title="Cấu hình bot" />
      <Tabs
        label="Cấu hình"
        items={Object.entries(data.tabs).map(([key, label]) => ({
          to: `/bot-config?tab=${key}`,
          label,
          current: key === tab,
        }))}
      />
      {tab === "guide" ? <Guide /> : tab === "featured" ? <Featured /> : <BotSettings key={tab} tab={tab} info={data} reloadInfo={reload} />}
    </>
  );
}

function Setup() {
  const { refresh } = useSession();
  const { notice, run } = useNotice();
  const connect = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    run(() => post("/bot/connect", formValues(event.currentTarget)), undefined, refresh);
  };
  return (
    <>
      <PageHeading title="Cấu hình bot riêng" />
      <Notice notice={notice} />
      <Panel title="Kết nối bot Telegram">
        <p className="context">
          Tạo bot tại{" "}
          <a href="https://t.me/BotFather" target="_blank" rel="noopener noreferrer">
            BotFather
          </a>{" "}
          bằng lệnh <code>/newbot</code>, rồi nhập token để chạy bot GoKu Shop.
        </p>
        <form className="config-form" onSubmit={connect}>
          <label>
            Token bot từ BotFather <input type="password" name="token" autoComplete="new-password" maxLength={128} required />
          </label>
          <div>
            <button>Kết nối và chạy bot</button>
          </div>
        </form>
      </Panel>
    </>
  );
}

type Field = {
  key: string;
  label: string;
  kind: string;
  limit: number;
  help: string;
  advanced: boolean;
  value: string | boolean;
  stored: boolean;
};

function BotSettings({ tab, info, reloadInfo }: { tab: string; info: BotInfo; reloadInfo: () => void }) {
  const { data, error, status, reload } = useApi<{
    label: string;
    note: string;
    fields: Field[];
    banks: string[];
  }>(`/bot/config/${tab}`);
  const { notice, run } = useNotice();
  const [check, setCheck] = useState<{
    username: string;
    webhook: boolean;
  } | null>(null);
  const runtime = info.runtime;

  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const sent = new FormData(form);
    const values = Object.fromEntries(data!.fields.map((field) => [field.key, field.kind === "checkbox" ? sent.has(field.key) : String(sent.get(field.key) ?? "")]));
    run(() => put(`/bot/config/${tab}`, { values }), "Đã lưu cấu hình. Bot đang chạy sẽ đọc cấu hình mới ở chu kỳ tiếp theo.", () => {
      form.reset(); // drops typed secrets; the reload brings the saved values
      reload();
      reloadInfo();
    });
  };
  const verify = () => run(async () => setCheck(await get("/bot/verify")));
  const username = check?.username || info.bot_username;

  const field = (item: Field) => {
    if (item.kind === "checkbox") {
      return (
        <label key={item.key} className="config-checkbox">
          <input type="checkbox" name={item.key} defaultChecked={item.value === true} /> {item.label}
        </label>
      );
    }
    const value = String(item.value);
    const support = item.key === "SUPPORT_USERNAME" && /^@?[A-Za-z0-9_]{5,32}$/.test(value) ? value.replace(/^@/, "") : "";
    return (
      <label key={item.key}>
        {item.label}
        {item.kind === "password" ? (
          <input
            type="password"
            name={item.key}
            autoComplete="new-password"
            maxLength={item.limit}
            placeholder={item.stored ? "Đã lưu · để trống để giữ nguyên" : "Chưa thiết lập"}
          />
        ) : item.kind === "textarea" ? (
          <textarea name={item.key} maxLength={item.limit} rows={5} defaultValue={value} />
        ) : item.key === "SEPAY_QR_BANK" ? (
          <>
            <input name={item.key} maxLength={item.limit} defaultValue={value} list="bank-codes" placeholder="MBBank" />
            <datalist id="bank-codes">
              {data!.banks.map((bank) => (
                <option key={bank} value={bank} />
              ))}
            </datalist>
          </>
        ) : (
          <input name={item.key} maxLength={item.limit} defaultValue={value} />
        )}
        {item.help && <small>{item.help}</small>}
        {support && (
          <a className="config-contact" href={`https://t.me/${support}`} target="_blank" rel="noopener noreferrer">
            Thử mở chat @{support}
          </a>
        )}
      </label>
    );
  };

  const advanced = data?.fields.filter((item) => item.advanced) ?? [];
  return (
    <>
      <Notice notice={notice} />
      {runtime && (
        <section className="panel customer-scope">
          <p>
            <strong>@{runtime.username}</strong> · {runtime.status}
          </p>
          <div className="related-tabs">
            <button onClick={() => run(() => post("/bot/runtime", { enabled: !runtime.enabled }), undefined, reloadInfo)}>
              {runtime.enabled ? "Dừng bot" : "Chạy bot"}
            </button>
            <button className="outline-button" onClick={reloadInfo}>
              Làm mới trạng thái
            </button>
          </div>
        </section>
      )}
      {tab === "telegram" && USERNAME.test(username) && (
        <div className="panel config-share">
          <h2>Liên kết cho khách</h2>
          <p>Gửi liên kết này để khách mở bot và bấm Start.</p>
          <a href={`https://t.me/${username}`} target="_blank" rel="noopener noreferrer">
            https://t.me/{username}
          </a>
        </div>
      )}
      {tab === "telegram" && check && (
        <Notice
          notice={{
            text: check.webhook
              ? "Telegram đã xác thực bot. Webhook đang bật, nên bot polling không nhận được cập nhật."
              : "Telegram đã xác thực bot và không có webhook đang bật.",
          }}
        />
      )}
      {!data ? (
        <Pending error={error} status={status} />
      ) : (
        <Panel title={data.label}>
          <p className="context">{data.note}</p>
          <form className="config-form" onSubmit={save} key={JSON.stringify(data)}>
            {data.fields.filter((item) => !item.advanced).map(field)}
            {advanced.length > 0 && (
              <details className="config-advanced">
                <summary>Tùy chọn Telegram nâng cao</summary>
                {advanced.map(field)}
              </details>
            )}
            <div className="adjustment-buttons">
              <button>Lưu cấu hình</button>
              {tab === "telegram" && (
                <button type="button" className="outline-button" onClick={verify}>
                  Kiểm tra Telegram
                </button>
              )}
              <button type="reset" className="outline-button" onClick={reload}>
                Tải lại
              </button>
            </div>
          </form>
        </Panel>
      )}
    </>
  );
}

type FeaturedData = {
  featured: { ref: string; name: string; brand: string; status: string }[];
  preview: {
    brands: { key: string; label: string }[];
    picks: { brand: string; text: string }[];
  };
  choices: { ref: string; name: string; brand: string; price_label: string }[];
};

const MAX_CHOICES = 60;

function Featured() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const view = params.get("view") === "add" ? "add" : "";
  const q = params.get("q") ?? "";
  const { data, error, status, reload } = useApi<FeaturedData>("/bot/featured");
  const { notice, run } = useNotice();
  if (!data) return <Pending error={error} status={status} />;

  const change = (action: string, product: string) => run(() => post("/bot/featured", { action, product }), undefined, reload);
  const brands = data.preview.brands;
  const move = (index: number, other: number) => {
    const order = brands.map((brand) => brand.key);
    [order[index], order[other]] = [order[other], order[index]];
    run(() => put("/bot/folders", { order }), "Đã đổi thứ tự thư mục.", reload);
  };
  const search = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    navigate(
      "/bot-config" +
        query({
          tab: "featured",
          view: "add",
          q: formValues(event.currentTarget).q,
        }),
    );
  };
  const term = searchText(q);
  const choices = data.choices.filter((item) => !term || searchText(`${item.name} ${item.brand}`).includes(term));
  const count = data.featured.length;

  return (
    <>
      <Notice notice={notice} />
      <div className="featured-layout">
        <section className="panel bot-preview">
          <h2>Menu danh mục trên bot</h2>
          <p className="context">Bot hiện các thương hiệu còn hàng, rồi tới từng sản phẩm nổi bật còn hàng.</p>
          {!brands.length && <p>Bot chưa có sản phẩm còn hàng.</p>}
          <div className="bot-keyboard">
            <div className="bot-brands">
              {brands.map((brand) => (
                <span key={brand.key}>
                  <BrandMark label={brand.label} />
                  <b>{brand.label}</b>
                </span>
              ))}
            </div>
            <div className="bot-picks">
              {data.preview.picks.map((pick, index) => (
                <span key={index}>
                  <BrandMark label={pick.brand} />
                  <b>{pick.text}</b>
                </span>
              ))}
            </div>
          </div>
          {brands.length > 1 && (
            <>
              <h2>Thứ tự thư mục</h2>
              <p className="context">Bấm ↑ ↓ để đổi thứ tự nút thương hiệu khách thấy trên bot.</p>
              <ol className="pick-list">
                {brands.map((brand, index) => (
                  <li key={brand.key}>
                    <span className="pick-index">{index + 1}</span>
                    <BrandMark label={brand.label} />
                    <span>{brand.label}</span>
                    <div className="pick-actions">
                      {index > 0 && (
                        <button className="secondary" aria-label={`Đưa ${brand.label} lên`} onClick={() => move(index, index - 1)}>
                          ↑
                        </button>
                      )}
                      {index < brands.length - 1 && (
                        <button className="secondary" aria-label={`Đưa ${brand.label} xuống`} onClick={() => move(index, index + 1)}>
                          ↓
                        </button>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
            </>
          )}
        </section>
        <div>
          <Tabs
            label="Sản phẩm nổi bật"
            items={[
              {
                to: "/bot-config?tab=featured",
                label: "Sản phẩm nổi bật",
                current: view === "",
                count: count || undefined,
              },
              {
                to: "/bot-config?tab=featured&view=add",
                label: "Thêm sản phẩm",
                current: view === "add",
              },
            ]}
          />
          {view === "add" ? (
            <Panel title="Thêm sản phẩm nổi bật">
              <form className="filters" onSubmit={search} key={q}>
                <label className="search">
                  <Icon name="search" />
                  <input name="q" aria-label="Tìm sản phẩm" defaultValue={q} placeholder="Tìm sản phẩm còn hàng…" />
                </label>
                <button>Tìm</button>
              </form>
              {choices.length > MAX_CHOICES && (
                <p className="context">
                  Hiện {MAX_CHOICES}/{choices.length} sản phẩm, tìm theo tên để thu hẹp.
                </p>
              )}
              {choices.length ? (
                <ol className="pick-list">
                  {choices.slice(0, MAX_CHOICES).map((item) => (
                    <li key={item.ref}>
                      <BrandMark label={item.brand} />
                      <span>
                        {item.name}
                        <small>{item.price_label}</small>
                      </span>
                      <button onClick={() => change("add", item.ref)}>Thêm</button>
                    </li>
                  ))}
                </ol>
              ) : (
                <p>Không có sản phẩm phù hợp.</p>
              )}
            </Panel>
          ) : (
            <Panel title="Danh sách sản phẩm nổi bật">
              <p className="context">Bấm ↑ ↓ để đổi thứ tự; gói hết hàng hoặc đang ẩn tạm thời không hiện trên bot.</p>
              {count ? (
                <ol className="pick-list">
                  {data.featured.map((item, index) => (
                    <li key={item.ref}>
                      <span className="pick-index">{index + 1}</span>
                      {item.brand && <BrandMark label={item.brand} />}
                      <span>
                        {item.name}
                        {item.status && <Status text={item.status} tone="attention" />}
                      </span>
                      <div className="pick-actions">
                        {index > 0 && (
                          <button className="secondary" aria-label={`Đưa ${item.name} lên`} onClick={() => change("up", item.ref)}>
                            ↑
                          </button>
                        )}
                        {index < count - 1 && (
                          <button className="secondary" aria-label={`Đưa ${item.name} xuống`} onClick={() => change("down", item.ref)}>
                            ↓
                          </button>
                        )}
                        <button className="secondary" onClick={() => change("remove", item.ref)}>
                          Bỏ ra
                        </button>
                      </div>
                    </li>
                  ))}
                </ol>
              ) : (
                <p>
                  Chưa có sản phẩm nổi bật. Mở <Link to="/bot-config?tab=featured&view=add">Thêm sản phẩm</Link> để chọn.
                </p>
              )}
            </Panel>
          )}
        </div>
      </div>
    </>
  );
}

function Guide() {
  return (
    <Panel title="Hướng dẫn nhanh">
      <ol className="guide">
        <li>
          <strong>Tạo bot Telegram.</strong> Mở{" "}
          <a href="https://t.me/BotFather" target="_blank" rel="noopener noreferrer">
            @BotFather
          </a>
          , gửi <code>/newbot</code>, đặt tên và username kết thúc bằng <code>bot</code>. Sao chép token BotFather gửi lại, dán vào{" "}
          <Link to="/bot-config?tab=telegram">Cấu hình Telegram</Link> › Token rồi bấm Lưu và Kiểm tra Telegram.
        </li>
        <li>
          <strong>Cấp quyền quản trị.</strong> Nhắn <code>/id</code> cho bot để lấy Telegram ID, điền vào Tùy chọn Telegram nâng cao › Telegram ID của
          quản trị viên. ID này nhận thông báo đơn, bảo hành và hết hàng.
        </li>
        <li>
          <strong>Nhận tiền qua SePay.</strong> Liên kết tài khoản ngân hàng trong SePay, tạo API token và lấy UUID tài khoản nhận. Nhập cùng mã ngân hàng
          và số tài khoản ở tab <Link to="/bot-config?tab=sepay">SePay và mã QR</Link>. Bot tự tạo QR và xác nhận chuyển khoản theo mã đơn, đơn chưa trả
          sau 5 phút sẽ tự hủy.
        </li>
        <li>
          <strong>Nhập hàng từ chợ.</strong> Nạp USDT vào ví chợ ở <Link to="/market?tab=wallet">Chợ › Ví chợ</Link>, rồi ở tab Sản phẩm trên chợ bấm
          Lấy xuống treo và đặt giá bán. Gói Nguồn hàng được mua tự động khi khách thanh toán, ví chợ bị trừ giá nguồn.
        </li>
        <li>
          <strong>Nạp USDT (tùy chọn).</strong> Ở tab <Link to="/bot-config?tab=binance">Binance</Link>, dùng API key chỉ đọc, Binance Pay ID và tỷ giá VND
          cho 1 USDT.
        </li>
        <li>
          <strong>Bày bán.</strong> Vào <Link to="/">Sản phẩm</Link> để đặt giá bot, ẩn gói, hoặc <Link to="/products/new">Thêm sản phẩm</Link> và Thêm
          TK để bán tài khoản bạn tự nhập kho. Treo hàng cho seller khác bán lại ở <Link to="/market">Chợ</Link>. Chọn gói hiện ngay dưới các thương hiệu
          ở tab <Link to="/bot-config?tab=featured">Sản phẩm nổi bật</Link>.
        </li>
        <li>
          <strong>Mời khách.</strong> Gửi liên kết <code>https://t.me/&lt;username bot&gt;</code> ở tab Cấu hình Telegram cho khách bấm Start.
        </li>
      </ol>
    </Panel>
  );
}
