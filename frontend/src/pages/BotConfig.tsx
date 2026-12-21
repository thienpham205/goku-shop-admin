import { type DragEvent, type FormEvent, Fragment, type KeyboardEvent, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { get, post, put, useApi } from "../api";
import { BrandMark } from "../components/BrandMark";
import { Icon, Notice, PageHeading, Panel, Pending, Status, Tabs, ask, useNotice } from "../components/ui";
import { formValues, searchText } from "../format";
import { useSession } from "../session";

type BotInfo = {
  connected: boolean;
  runtime: { username: string; enabled: boolean; status: string } | null;
  tabs: Record<string, string>;
  bot_username: string;
  global: { username: string; enabled: boolean; status: string } | null;
  usdt_rate: number | null;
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
      {tab === "guide" ? <Guide /> : tab === "featured" ? <FolderDesign /> : tab === "qr" ? <QrDesign /> : <BotSettings key={tab} tab={tab} info={data} reloadInfo={reload} />}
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
    endpoints: Record<string, string>;
  }>(`/bot/config/${tab}`);
  const { notice, run } = useNotice();
  const [provider, setProvider] = useState(""); // Loại API key being picked: only its own key is shown and saved
  const [check, setCheck] = useState<{
    username: string;
    webhook: boolean;
  } | null>(null);
  const runtime = info.runtime;

  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const sent = new FormData(form);
    // the other payment provider's fields are not on the form and keep what is saved
    const shown = data!.fields.filter((field) => field.kind === "checkbox" || form.elements.namedItem(field.key));
    const values = Object.fromEntries(shown.map((field) => [field.key, field.kind === "checkbox" ? sent.has(field.key) : String(sent.get(field.key) ?? "")]));
    run(() => put(`/bot/config/${tab}`, { values }), "Đã lưu cấu hình. Bot đang chạy sẽ đọc cấu hình mới ở chu kỳ tiếp theo.", () => {
      form.reset(); // drops typed secrets; the reload brings the saved values
      reload();
      reloadInfo();
    });
  };
  const verify = () => run(async () => setCheck(await get("/bot/verify")));
  // Shows a secret field's key, saved or just typed.
  const [shown, setShown] = useState(new Set<string>());
  const toggle = (key: string) => setShown((keys) => (keys.has(key) ? new Set([...keys].filter((k) => k !== key)) : new Set(keys).add(key)));
  const username = check?.username || info.bot_username;

  const chosen = provider || String(data?.fields.find((item) => item.key === "PAYMENT_PROVIDER")?.value || "sepay");
  const field = (item: Field) => item.key === "ADMIN_IDS" && data?.endpoints ? (
    <Fragment key={item.key}>
      {input(item)}
      <label>
        Endpoint nhận thông tin chuyển khoản
        <span className="secret-input">
          <input readOnly value={data.endpoints[chosen] ?? ""} onFocus={(event) => event.currentTarget.select()} />
          <button type="button" className="outline-button" onClick={() => navigator.clipboard?.writeText(data.endpoints[chosen] ?? "")}>
            Sao chép
          </button>
        </span>
        <small>
          {chosen === "pay2s"
            ? "Dán vào ô Endpoint khi tạo webhook trên Pay2S, chọn Tiền vào."
            : "Dán vào ô Gọi đến URL khi tạo webhook SePay, chứng thực bằng API Key."}
        </small>
      </label>
    </Fragment>
  ) : (
    input(item)
  );
  const input = (item: Field) => {
    if ((chosen === "pay2s" && item.key.startsWith("SEPAY_") && item.key !== "SEPAY_QR_BANK" && item.key !== "SEPAY_QR_ACCOUNT" && item.key !== "SEPAY_QR_PREFIX") ||
        (chosen !== "pay2s" && item.key === "PAY2S_TOKEN"))
      return null;
    if (item.key === "PAYMENT_PROVIDER") {
      return (
        <label key={item.key}>
          {item.label}
          <select name={item.key} value={chosen} onChange={(event) => setProvider(event.target.value)}>
            <option value="sepay">SePay</option>
            <option value="pay2s">Pay2S</option>
          </select>
          {item.help && <small>{item.help}</small>}
        </label>
      );
    }
    if (item.kind === "checkbox") {
      return (
        <label key={item.key} className="config-checkbox">
          <input type="checkbox" name={item.key} defaultChecked={item.value === true} /> {item.label}
        </label>
      );
    }
    const value = String(item.value);
    return (
      <label key={item.key}>
        {item.label}
        {item.kind === "password" ? (
          <span className="secret-input">
            <input
              type={shown.has(item.key) ? "text" : "password"}
              name={item.key}
              autoComplete="new-password"
              maxLength={item.limit}
              defaultValue={value}
              placeholder="Chưa thiết lập"
            />
            <button type="button" className="outline-button" aria-label={shown.has(item.key) ? "Ẩn" : "Hiện"} onClick={() => toggle(item.key)}>
              <Icon name={shown.has(item.key) ? "eye-off" : "eye"} />
            </button>
          </span>
        ) : item.kind === "textarea" ? (
          <textarea name={item.key} maxLength={item.limit} rows={5} defaultValue={value} />
        ) : item.key === "SEPAY_QR_BANK" ? (
          <select name={item.key} defaultValue={value}>
            <option value="">Chọn ngân hàng</option>
            {(value && !data!.banks.includes(value) ? [value, ...data!.banks] : data!.banks).map((bank) => (
              <option key={bank}>{bank}</option>
            ))}
          </select>
        ) : (
          <input name={item.key} maxLength={item.limit} defaultValue={value} />
        )}
        {item.help && <small>{item.help}</small>}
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
      {tab === "binance" && (
        <section className="panel">
          <h2>Bot Global (USDT)</h2>
          <p className="context">
            Bot thứ hai của cửa hàng cho khách nước ngoài: cùng sản phẩm, kho và đơn hàng, giá và ví tính bằng USDT, khách nạp qua Binance ID, BEP20
            hoặc TRC20, mặc định tiếng Anh. Bot Global dùng tên shop và hỗ trợ của bot Tele; lời chào và admin có thể đặt riêng bên dưới.
          </p>
          {info.global ? (
            <>
              <p>
                <strong>@{info.global.username}</strong> · {info.global.status}
              </p>
              <div className="related-tabs">
                <button onClick={() => run(() => post("/bot/global/runtime", { enabled: !info.global!.enabled }), undefined, reloadInfo)}>
                  {info.global.enabled ? "Dừng bot Global" : "Chạy bot Global"}
                </button>
                <button className="outline-button" onClick={reloadInfo}>
                  Làm mới trạng thái
                </button>
              </div>
            </>
          ) : (
            <form
              className="config-form"
              onSubmit={(event) => {
                event.preventDefault();
                run(() => post("/bot/global/connect", formValues(event.currentTarget)), "Đã kết nối bot Global. Bot sẽ chạy trong giây lát.", reloadInfo);
              }}
            >
              <label>
                Telegram Bot Token (Dành riêng cho Binance)
                <input name="token" type="password" autoComplete="off" maxLength={128} required placeholder="123456789:AA…" />
                <small>Tạo một bot mới ở @BotFather, không dùng token của bot đang chạy nơi khác.</small>
              </label>
              <div>
                <button>Kết nối bot Global</button>
              </div>
            </form>
          )}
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
                <summary>Tùy chọn nâng cao</summary>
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

type QrLook = {
  template: string;
  templates: Record<string, string>;
  show_account: boolean;
  note: string;
  bank: string;
  account: string;
  prefix: string;
};

/** Tùy chỉnh QR: the look of the payment QR the bot sends and the lines under it, with a sample to check. */
function QrDesign() {
  const { data, error, status, reload } = useApi<QrLook>("/bot/qr");
  const { notice, run } = useNotice();
  const [template, setTemplate] = useState("");
  const [showAccount, setShowAccount] = useState<boolean | null>(null);
  const [note, setNote] = useState<string | null>(null);
  if (!data) return <Pending error={error} status={status} />;
  const look = { template: template || data.template, show_account: showAccount ?? data.show_account, note: note ?? data.note };
  const save = (event: FormEvent) => {
    event.preventDefault();
    run(() => put("/bot/qr", look), "Đã lưu. Bot dùng kiểu QR mới cho đơn tiếp theo.", reload);
  };
  const memo = [data.prefix, "TMSDEMO"].filter(Boolean).join(" ");
  return (
    <>
      <Notice notice={notice} />
      <div className="qr-design">
        <Panel title="Tùy chỉnh QR">
          <p className="context">Chọn cách bot gửi QR chuyển khoản cho khách khi thanh toán đơn hoặc nạp ví bằng ngân hàng.</p>
          <form className="config-form" onSubmit={save}>
            <fieldset className="choice-list">
              <legend>Kiểu QR</legend>
              {Object.entries(data.templates).map(([key, label]) => (
                <label key={key} className="config-checkbox">
                  <input type="radio" name="template" checked={look.template === key} onChange={() => setTemplate(key)} /> {label}
                </label>
              ))}
            </fieldset>
            <label className="config-checkbox">
              <input type="checkbox" checked={look.show_account} onChange={(event) => setShowAccount(event.target.checked)} /> Ghi ngân hàng và số tài khoản dưới
              ảnh
            </label>
            <label>
              Lời nhắn thêm dưới QR
              <textarea maxLength={300} rows={3} value={look.note} placeholder="Ví dụ: Chuyển đúng nội dung để được giao hàng tự động." onChange={(event) => setNote(event.target.value)} />
              <small>Tối đa 300 ký tự. Để trống nếu không cần.</small>
            </label>
            <div className="adjustment-buttons">
              <button type="submit">Lưu cấu hình QR</button>
            </div>
          </form>
        </Panel>
        <Panel title="Xem trước">
          {data.bank && data.account ? (
            <figure className="qr-preview">
              <img src={`/api/bot/qr/preview?template=${look.template}`} alt="QR mẫu cho đơn 100.000đ" width={260} height={260} />
              <figcaption>
                Số tiền <b>100.000đ</b>
                <br />
                Nội dung <code>{memo}</code>
                {look.show_account && (
                  <>
                    <br />
                    {data.bank} · <code>{data.account}</code>
                  </>
                )}
                {look.note.trim() && (
                  <>
                    <br />
                    <br />
                    {look.note.trim()}
                  </>
                )}
              </figcaption>
            </figure>
          ) : (
            <p className="context">
              Nhập ngân hàng và số tài khoản ở <Link to="/bot-config?tab=telegram">Cấu hình bot Tele</Link> để xem QR mẫu.
            </p>
          )}
        </Panel>
      </div>
    </>
  );
}

type Folder = { key: string; label: string; brand: string; icon: string; count: number; custom: boolean };
type FolderData = {
  welcome: string;
  max_row: number;
  names: Record<string, string>;
  rows: Folder[][];
  folders: { key: string; label: string }[];
  products: { ref: string; name: string; brand: string; folder: string; moved: boolean; featured: boolean }[];
  brands: { key: string; label: string }[];
  icons: Record<string, string>;
  order: Record<string, string[]>;
};
const FIRE = "🔥";
type FeaturedData = {
  featured: { ref: string; name: string; brand: string; status: string }[];
  preview: { picks: { brand: string; text: string }[] };
};

const MAX_CHOICES = 60;

/** Thiết kế folder: the bot's main menu laid out in rows, folder names, which folder each product sits in, and featured picks. */
function FolderDesign() {
  const design = useApi<FolderData>("/bot/folders");
  const featured = useApi<FeaturedData>("/bot/featured");
  const { notice, run } = useNotice();
  const [q, setQ] = useState("");
  const [moving, setMoving] = useState("");
  const [dragged, setDragged] = useState("");
  const [carried, setCarried] = useState(""); // a product being dragged, to the featured list or onto a folder
  const [open, setOpen] = useState(""); // the folder being edited on the right, instead of the featured list
  const [adding, setAdding] = useState(false);
  const [inside, setInside] = useState(""); // a product being dragged inside the open folder
  const data = design.data;
  const picks = featured.data;
  if (!data || !picks) return <Pending error={design.error ?? featured.error} status={design.status} />;

  const reload = () => {
    design.reload();
    featured.reload();
  };
  const rows = data.rows.map((row) => row.map((folder) => folder.key));
  const save = (next: string[][], names = data.names, icons = data.icons) =>
    run(() => put("/bot/folders", { rows: next.filter((row) => row.length), names, icons }), "Đã tự động lưu.", reload);
  /** Moves a folder into row `target` before position `at` (its end when left out), or into a new row at `target`. */
  const place = (key: string, target: number, at?: number, newRow = false) => {
    if (!key) return;
    const next = rows.map((row) => row.filter((other) => other !== key)); // empty rows keep the indexes until saving
    if (newRow || next[target].length >= data.max_row) next.splice(newRow ? target : target + 1, 0, [key]);
    else next[target].splice(at ?? next[target].length, 0, key);
    save(next);
  };
  /** Moves a folder one step: "ArrowLeft", "ArrowRight", "ArrowUp" or "ArrowDown"; false for any other key. */
  const shift = (key: string, direction: string) => {
    const r = rows.findIndex((row) => row.includes(key));
    if (r < 0) return false;
    const c = rows[r].indexOf(key);
    const alone = rows[r].length === 1;
    if (direction === "ArrowLeft") place(key, r, Math.max(c - 1, 0));
    else if (direction === "ArrowRight") place(key, r, c + 1);
    else if (direction === "ArrowUp") (r > 0 ? place(key, r - 1) : !alone && place(key, 0, undefined, true));
    else if (direction === "ArrowDown") (r < rows.length - 1 ? place(key, r + 1) : !alone && place(key, rows.length, undefined, true));
    else return false;
    return true;
  };
  const keyboard = (event: KeyboardEvent, key: string) => {
    if (event.altKey && shift(key, event.key)) event.preventDefault();
  };
  const drop = (action: (key: string) => void) => ({
    onDragOver: (event: DragEvent) => event.preventDefault(),
    onDrop: (event: DragEvent) => {
      event.preventDefault();
      action(dragged);
      setDragged("");
    },
  });
  const rename = (folder: Folder, name: string) => {
    if ((folder.custom && !name.trim()) || name.trim() === folder.label) return;
    save(rows, { ...data.names, [folder.key]: name.trim() });
  };
  const remove = async (folder: Folder) => {
    if ((await ask(`Xóa folder ${folder.label}? Sản phẩm trong folder quay về folder thương hiệu của chúng.`, { confirm: "Xóa" })) === null) return;
    const names = { ...data.names };
    delete names[folder.key];
    save(
      rows.map((row) => row.filter((key) => key !== folder.key)),
      names,
    );
    setOpen("");
  };
  const addFolder = async () => {
    const name = await ask("Tên folder mới trên bot, có thể kèm emoji.", { title: "Thêm folder", input: "", confirm: "Thêm" });
    if (!name?.trim()) return;
    const used = Object.keys(data.names).map((key) => Number(key.slice(1)) || 0);
    const key = `f${Math.max(0, ...used) + 1}`;
    save([...rows, [key]], { ...data.names, [key]: name.trim() });
  };
  const sortAZ = () => {
    const keys = data.rows.flat().sort((a, b) => a.label.localeCompare(b.label, "vi"));
    save(Array.from({ length: Math.ceil(keys.length / 3) }, (_, index) => keys.slice(index * 3, index * 3 + 3).map((folder) => folder.key)));
  };
  const reset = async () => {
    if ((await ask("Khôi phục menu theo icon thương hiệu? Tên folder, folder tự tạo và các sản phẩm đã chuyển folder sẽ bị bỏ.", { confirm: "Khôi phục" })) !== null)
      run(() => post("/bot/folders/reset", {}), "Đã khôi phục menu theo icon.", reload);
  };
  const change = (action: string, product: string, position = 0) => run(() => post("/bot/featured", { action, product, position }), undefined, reload);
  const carry = (ref: string) => ({
    draggable: true,
    onDragStart: (event: DragEvent) => {
      event.dataTransfer.setData("text/plain", ref);
      setCarried(ref);
    },
    onDragEnd: () => setCarried(""),
  });
  /** Where a dragged product may land: on a featured row (to take its place) or a folder chip. */
  const take = (action: (ref: string) => void) => ({
    onDragOver: (event: DragEvent) => event.preventDefault(),
    onDrop: (event: DragEvent) => {
      event.preventDefault();
      event.stopPropagation();
      if (carried) action(carried);
      setCarried("");
    },
  });
  const pick = (ref: string, position: number) =>
    picks.featured.some((item) => item.ref === ref) ? change("move", ref, position) : change("add", ref);
  const moveProduct = (product: string, folder: string) =>
    run(() => post("/bot/folders/assign", { product, folder }), "Đã tự động lưu.", () => {
      setMoving("");
      reload();
    });

  const labels = Object.fromEntries(data.folders.map((folder) => [folder.key, folder.label]));
  const chosen = data.rows.flat().find((folder) => folder.key === open);
  const term = searchText(q);
  const products = data.products.filter((item) => !term || searchText(`${item.name} ${labels[item.folder]}`).includes(term));
  const list = picks.featured;
  return (
    <>
      <Notice notice={notice} />
      <p className="context">Sắp xếp menu giống cách bot hiển thị, sau đó chuyển sản phẩm vào folder bạn muốn.</p>
      <div className="related-tabs folder-tools">
        <button className="outline-button" onClick={sortAZ}>
          Sắp xếp A–Z
        </button>
        <button className="outline-button" onClick={reload}>
          Làm mới
        </button>
        <button className="outline-button" onClick={reset}>
          Khôi phục theo icon
        </button>
        <button onClick={addFolder}>Thêm folder</button>
      </div>
      <div className="featured-layout">
        <section className="panel bot-preview">
          <h2>Menu chính</h2>
          <p className="context">
            Kéo folder vào khe giữa các hàng để tạo hàng riêng, hoặc thả vào cuối hàng để thêm vào hàng đó. Bàn phím: giữ Alt và dùng phím mũi tên. Bấm vào
            folder để đổi tên, chọn icon động và sắp xếp sản phẩm bên trong.
          </p>
          <div className="bot-keyboard">
            {data.welcome && <p className="bot-welcome">{data.welcome}</p>}
            {!data.rows.length && <p className="bot-welcome">Bot chưa có sản phẩm còn hàng.</p>}
            <div className="folder-rows">
              {data.rows.map((row, r) => (
                <Fragment key={row.map((folder) => folder.key).join()}>
                  <div className={`folder-gap${dragged ? " active" : ""}`} {...drop((key) => place(key, r, undefined, true))} />
                  <div className="folder-row">
                    {row.map((folder, c) => (
                      <span
                        key={folder.key}
                        className={`folder-chip${folder.count ? "" : " empty"}`}
                        draggable
                        onDragStart={() => setDragged(folder.key)}
                        onDragEnd={() => setDragged("")}
                        {...(carried ? take((ref) => moveProduct(ref, folder.key)) : drop((key) => key !== folder.key && place(key, r, c)))}
                      >
                        <button
                          type="button"
                          className={open === folder.key ? "chosen" : undefined}
                          title="Kéo để sắp xếp hoặc giữ Alt và dùng phím mũi tên. Bấm để chỉnh folder."
                          onKeyDown={(event) => keyboard(event, folder.key)}
                          onClick={() => {
                            setOpen(folder.key);
                            setAdding(false);
                          }}
                        >
                          {folder.brand && <BrandMark label={folder.brand} />}
                          <b>{folder.label}</b>
                          <small>{folder.count}</small>
                        </button>
                        {folder.custom && (
                          <button type="button" className="folder-remove" aria-label={`Xóa folder ${folder.label}`} onClick={() => remove(folder)}>
                            ×
                          </button>
                        )}
                      </span>
                    ))}
                    {row.length < data.max_row && <span className={`folder-end${dragged ? " active" : ""}`} {...drop((key) => place(key, r))} />}
                  </div>
                </Fragment>
              ))}
              {data.rows.length > 0 && <div className={`folder-gap${dragged ? " active" : ""}`} {...drop((key) => place(key, data.rows.length, undefined, true))} />}
            </div>
            <div className="bot-picks">
              {picks.preview.picks.map((pick, index) => (
                <span key={index}>
                  <BrandMark label={pick.brand} />
                  <b>{pick.text}</b>
                </span>
              ))}
            </div>
          </div>
        </section>
        {chosen ? (
          <FolderEditor
            folder={chosen}
            data={data}
            adding={adding}
            setAdding={setAdding}
            inside={inside}
            setInside={setInside}
            close={() => setOpen("")}
            shift={(direction) => shift(chosen.key, direction)}
            rename={(name) => rename(chosen, name)}
            setIcon={(brand) => save(rows, data.names, { ...data.icons, [chosen.key]: brand })}
            remove={() => remove(chosen)}
            moveProduct={moveProduct}
            order={(refs) => run(() => post("/bot/folders/order", { folder: chosen.key, products: refs }), "Đã tự động lưu.", reload)}
          />
        ) : (
        <div className="featured-side">
          <Panel title="Sản phẩm nổi bật">
            <p className="context">
              Hiện ngay dưới các folder. Kéo để đổi thứ tự (hoặc bấm ↑ ↓), kéo sản phẩm ở danh sách bên dưới vào đây để thêm; gói hết hàng hoặc đang ẩn tạm thời
              không hiện trên bot.
            </p>
            {list.length ? (
              <ol className={`pick-list${carried ? " dropping" : ""}`} {...take((ref) => pick(ref, list.length))}>
                {list.map((item, index) => (
                  <li key={item.ref} {...carry(item.ref)} {...take((ref) => ref !== item.ref && pick(ref, index + 1))} title="Kéo để sắp xếp">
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
                      {index < list.length - 1 && (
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
              <p className={`pick-empty${carried ? " dropping" : ""}`} {...take((ref) => change("add", ref))}>
                Chưa có sản phẩm nổi bật. Kéo sản phẩm vào đây hoặc bấm Thêm ở danh sách bên dưới.
              </p>
            )}
          </Panel>
          <Panel title={`Sản phẩm · ${data.products.length}`}>
            <div className="filters">
              <label className="search">
                <Icon name="search" />
                <input aria-label="Tìm sản phẩm" value={q} onChange={(event) => setQ(event.target.value)} placeholder="Tìm sản phẩm hoặc folder…" />
              </label>
            </div>
            <p className="context">Kéo sản phẩm vào danh sách nổi bật hoặc thả lên một folder ở menu chính để chuyển folder.</p>
            {products.length > MAX_CHOICES && (
              <p className="context">
                Hiện {MAX_CHOICES}/{products.length} sản phẩm, tìm theo tên để thu hẹp.
              </p>
            )}
            {products.length ? (
              <ol className="pick-list">
                {products.slice(0, MAX_CHOICES).map((item) => (
                  <li key={item.ref} {...carry(item.ref)} title="Kéo vào danh sách nổi bật hoặc vào một folder">
                    <BrandMark label={item.brand} />
                    <span>
                      {item.name}
                      {moving === item.ref ? (
                        <select
                          aria-label={`Chuyển ${item.name} vào folder`}
                          defaultValue={item.moved ? item.folder : ""}
                          onChange={(event) => moveProduct(item.ref, event.target.value)}
                        >
                          <option value="">Theo thương hiệu (tự động)</option>
                          {data.folders.map((folder) => (
                            <option key={folder.key} value={folder.key}>
                              {folder.label}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <small>
                          Trong folder {labels[item.folder] ?? item.folder}
                          {item.moved ? " · đã chuyển" : ""}
                        </small>
                      )}
                    </span>
                    <div className="pick-actions">
                      <button className="secondary" onClick={() => setMoving(moving === item.ref ? "" : item.ref)}>
                        {moving === item.ref ? "Đóng" : "Chuyển folder"}
                      </button>
                      {item.featured ? (
                        <button className="secondary" disabled>
                          Đã thêm
                        </button>
                      ) : (
                        <button onClick={() => change("add", item.ref)}>Thêm</button>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
            ) : (
              <p>Không có sản phẩm phù hợp.</p>
            )}
            {data.products.length > 0 && <p className="context">Tất cả sản phẩm đã được gán folder.</p>}
          </Panel>
        </div>
        )}
      </div>
    </>
  );
}

type EditorProps = {
  folder: Folder;
  data: FolderData;
  adding: boolean;
  setAdding: (value: boolean) => void;
  inside: string;
  setInside: (value: string) => void;
  close: () => void;
  shift: (direction: string) => void;
  rename: (name: string) => void;
  setIcon: (brand: string) => void;
  remove: () => void;
  moveProduct: (product: string, folder: string) => void;
  order: (refs: string[]) => void;
};

/** One folder of the menu: its name (with or without fire), animated icon, place, and the products inside in their order. */
function FolderEditor({ folder, data, adding, setAdding, inside, setInside, close, shift, rename, setIcon, remove, moveProduct, order }: EditorProps) {
  const [q, setQ] = useState("");
  const saved = data.order[folder.key] ?? [];
  const position = (ref: string) => (saved.includes(ref) ? saved.indexOf(ref) : saved.length);
  const products = data.products.filter((item) => item.folder === folder.key).sort((a, b) => position(a.ref) - position(b.ref));
  const refs = products.map((item) => item.ref);
  /** Puts a product at an index of the folder's list and saves the whole order. */
  const put = (ref: string, index: number) => {
    const next = refs.filter((other) => other !== ref);
    next.splice(index, 0, ref);
    order(next);
  };
  const name = folder.label;
  const fiery = name.startsWith(FIRE) && name.endsWith(FIRE) && name.length > FIRE.length * 2;
  const fire = () => rename(fiery ? name.slice(FIRE.length, -FIRE.length).trim() : `${FIRE}${name}${FIRE}`.slice(0, 40));
  const term = searchText(q);
  const others = data.products.filter((item) => item.folder !== folder.key && (!term || searchText(item.name).includes(term)));
  return (
    <div className="featured-side">
      <div className="related-tabs">
        <button className={adding ? "outline-button" : undefined} onClick={() => setAdding(false)}>
          {name}
        </button>
        <button className={adding ? undefined : "outline-button"} onClick={() => setAdding(true)}>
          Thêm sản phẩm
        </button>
        <button className="outline-button" onClick={close}>
          Sản phẩm nổi bật
        </button>
      </div>
      {adding ? (
        <Panel title={`Thêm sản phẩm vào ${name}`}>
          <div className="filters">
            <label className="search">
              <Icon name="search" />
              <input aria-label="Tìm sản phẩm" value={q} onChange={(event) => setQ(event.target.value)} placeholder="Tìm sản phẩm…" />
            </label>
          </div>
          {others.length ? (
            <ol className="pick-list">
              {others.slice(0, MAX_CHOICES).map((item) => (
                <li key={item.ref}>
                  <BrandMark label={item.brand} />
                  <span>{item.name}</span>
                  <div className="pick-actions">
                    <button onClick={() => moveProduct(item.ref, folder.key)}>Thêm vào folder</button>
                  </div>
                </li>
              ))}
            </ol>
          ) : (
            <p>Không có sản phẩm phù hợp.</p>
          )}
        </Panel>
      ) : (
        <Panel
          title={name}
          controls={
            <div className="pick-actions">
              {[
                ["ArrowLeft", "←", "Sang trái"],
                ["ArrowRight", "→", "Sang phải"],
                ["ArrowUp", "↑", "Lên hàng trên"],
                ["ArrowDown", "↓", "Xuống hàng dưới"],
              ].map(([key, arrow, label]) => (
                <button key={key} className="secondary" aria-label={label} title={label} onClick={() => shift(key)}>
                  {arrow}
                </button>
              ))}
              {folder.custom && (
                <button className="secondary" onClick={remove}>
                  Xóa folder
                </button>
              )}
            </div>
          }
        >
          <form
            className="config-form"
            key={name}
            onSubmit={(event) => {
              event.preventDefault();
              rename(formValues(event.currentTarget).name ?? "");
            }}
          >
            <label>
              Tên folder
              <span className="secret-input">
                <input name="name" maxLength={40} defaultValue={name} onBlur={(event) => rename(event.currentTarget.value)} />
                <button type="button" className="outline-button" aria-pressed={fiery} title="Thêm hoặc bỏ 🔥 hai bên tên" onClick={fire}>
                  {fiery ? "Bỏ 🔥" : "Thêm 🔥"}
                </button>
              </span>
              <small>{folder.custom ? "Có thể kèm emoji, ví dụ 🔥 Hàng hot 🔥." : "Để trống để dùng lại tên thương hiệu."}</small>
            </label>
            <label>
              Icon động của folder
              <span className="secret-input">
                {folder.brand && <BrandMark label={folder.brand} />}
                <select value={folder.icon} onChange={(event) => setIcon(event.target.value)}>
                  <option value="">{folder.custom ? "Không có icon" : "Theo thương hiệu"}</option>
                  {data.brands.map((brand) => (
                    <option key={brand.key} value={brand.key}>
                      {brand.label}
                    </option>
                  ))}
                </select>
              </span>
              <small>Bot hiện icon động của thương hiệu này trên nút folder.</small>
            </label>
          </form>
          <h3>
            Sản phẩm trong folder · {products.length}
          </h3>
          <p className="context">Kéo để đổi thứ tự bot hiện (hoặc bấm ↑ ↓). Bấm Thêm sản phẩm để chọn thêm.</p>
          {products.length ? (
            <ol className="pick-list">
              {products.map((item, index) => (
                <li
                  key={item.ref}
                  draggable
                  title="Kéo để sắp xếp"
                  onDragStart={() => setInside(item.ref)}
                  onDragEnd={() => setInside("")}
                  onDragOver={(event) => event.preventDefault()}
                  onDrop={(event) => {
                    event.preventDefault();
                    if (inside && inside !== item.ref) put(inside, index);
                    setInside("");
                  }}
                >
                  <span className="pick-index">{index + 1}</span>
                  <BrandMark label={item.brand} />
                  <span>{item.name}</span>
                  <div className="pick-actions">
                    {index > 0 && (
                      <button className="secondary" aria-label={`Đưa ${item.name} lên`} onClick={() => put(item.ref, index - 1)}>
                        ↑
                      </button>
                    )}
                    {index < products.length - 1 && (
                      <button className="secondary" aria-label={`Đưa ${item.name} xuống`} onClick={() => put(item.ref, index + 1)}>
                        ↓
                      </button>
                    )}
                    {item.moved && (
                      <button className="secondary" title="Đưa về folder thương hiệu của sản phẩm" onClick={() => moveProduct(item.ref, "")}>
                        Bỏ ra
                      </button>
                    )}
                  </div>
                </li>
              ))}
            </ol>
          ) : (
            <p>Folder chưa có sản phẩm. Bấm Thêm sản phẩm để chọn.</p>
          )}
        </Panel>
      )}
    </div>
  );
}

const external = { target: "_blank", rel: "noopener noreferrer" };

function Guide() {
  return (
    <>
      <p className="context">Làm theo từng bước dưới đây để lấy đúng khóa cần dán vào web.</p>
      <Panel title="Tạo bot với BotFather">
        <p className="context">Tạo bot Telegram, lấy token do BotFather cấp và dán đúng vào tab cấu hình bot tương ứng.</p>
        <div className="related-tabs">
          <a className="outline-button" href="https://t.me/BotFather" {...external}>
            Mở @BotFather
          </a>
          <a className="outline-button" href="https://core.telegram.org/bots/features#botfather" {...external}>
            Xem hướng dẫn tạo bot
          </a>
        </div>
        <p className="dialog-warning">
          <strong>Lưu ý bảo mật.</strong> Token do BotFather cấp là khóa điều khiển bot. Không gửi token này cho người khác hoặc đăng trong group.
        </p>
        <ol className="guide">
          <li>Mở Telegram và nhắn cho @BotFather.</li>
          <li>
            Gõ <code>/newbot</code>.
          </li>
          <li>Nhập tên bot hiển thị, ví dụ <code>GoKu Shop</code>.</li>
          <li>
            Nhập username bot, phải kết thúc bằng <code>bot</code>, ví dụ <code>goku_shop_bot</code>.
          </li>
          <li>
            BotFather trả về một chuỗi token dạng <code>123456789:AA…</code>. Sao chép token này.
          </li>
          <li>
            <strong>Bot Tele chính:</strong> dán vào tab <Link to="/bot-config?tab=telegram">Cấu hình bot Tele</Link>, ô Token bot (Lấy từ BotFather), rồi
            bấm Lưu và Kiểm tra Telegram.
          </li>
          <li>
            <strong>Bot Binance (Global):</strong> tạo thêm một bot mới, dán token vào tab <Link to="/bot-config?tab=binance">Cấu hình bot Binance</Link>, ô
            Telegram Bot Token (Dành riêng cho Binance).
          </li>
          <li>
            Nhắn <code>/id</code> cho bot để lấy Telegram ID của bạn, điền vào ô Admin Telegram để nhận thông báo đơn, bảo hành và hết hàng.
          </li>
        </ol>
      </Panel>
      <Panel title="SePay">
        <p className="context">Đăng ký SePay, liên kết ngân hàng, tạo webhook và dùng đúng giá trị cho ô API KEY Sepay trên web.</p>
        <div className="related-tabs">
          <a className="outline-button" href="https://my.sepay.vn" {...external}>
            Mở SePay
          </a>
          <a className="outline-button" href="https://developer.sepay.vn/vi/sepay-webhooks/tich-hop-webhook" {...external}>
            Tài liệu webhook SePay
          </a>
        </div>
        <p className="dialog-warning">
          <strong>Điền trên web.</strong> Ô API KEY Sepay phải là đúng chuỗi bí mật bạn tự đặt ở bước chọn chứng thực API Key của webhook SePay. SePay gửi
          sang theo dạng <code>Authorization: Apikey &lt;chuỗi bạn tự đặt&gt;</code>.
        </p>
        <ol className="guide">
          <li>Đăng ký hoặc đăng nhập tại my.sepay.vn.</li>
          <li>Vào menu Ngân hàng → Kết nối tài khoản để liên kết ngân hàng.</li>
          <li>Vào menu WebHooks → + Thêm webhooks, chọn sự kiện nhận tiền vào và đúng tài khoản ngân hàng cần theo dõi.</li>
          <li>
            Dán địa chỉ ở ô Endpoint nhận thông tin chuyển khoản (tab <Link to="/bot-config?tab=telegram">Cấu hình bot Tele</Link>) vào ô Gọi đến URL.
          </li>
          <li>Ở phần chứng thực, chọn API Key, tự đặt một chuỗi bí mật và nhập lại đúng chuỗi đó vào ô API KEY Sepay trên web này.</li>
          <li>Lưu webhook và chuyển thử một giao dịch nhỏ để kiểm tra log webhook trong SePay.</li>
        </ol>
      </Panel>
      <Panel title="Pay2S">
        <p className="context">Pay2S báo từng khoản tiền vào cho web qua webhook. Dùng thay cho SePay khi chọn Loại API key là Pay2S.</p>
        <div className="related-tabs">
          <a className="outline-button" href="https://pay2s.vn" {...external}>
            Mở Pay2S
          </a>
          <a className="outline-button" href="https://docs.pay2s.vn/webhook/khai-niem.html" {...external}>
            Tài liệu webhook Pay2S
          </a>
        </div>
        <ol className="guide">
          <li>
            Ở tab <Link to="/bot-config?tab=telegram">Cấu hình bot Tele</Link>, chọn Loại API key là Pay2S và sao chép ô Endpoint nhận thông tin chuyển
            khoản.
          </li>
          <li>Đăng nhập Pay2S, mở phần cấu hình webhook và dán địa chỉ đó vào ô Endpoint, sau đó chọn Tiền vào.</li>
          <li>Lưu cấu hình webhook và lấy token từ Pay2S.</li>
          <li>Dán token vào ô API KEY Pay2s trên web này, chọn Ngân hàng, nhập Số tài khoản rồi bấm Lưu cấu hình.</li>
          <li>Chuyển thử một khoản nhỏ: đơn có mã trong nội dung chuyển khoản sẽ tự được xác nhận.</li>
        </ol>
      </Panel>
      <Panel title="Binance API Key">
        <p className="context">Lấy Binance API Key và Secret Key để bot Global xác nhận khách nạp USDT qua Binance ID, BEP20 hoặc TRC20.</p>
        <div className="related-tabs">
          <a className="outline-button" href="https://www.binance.com/en/my/settings/api-management" {...external}>
            Mở API Management
          </a>
          <a className="outline-button" href="https://www.binance.com/en/support/faq/how-to-create-api-keys-on-binance-360002502072" {...external}>
            Hướng dẫn chính thức
          </a>
        </div>
        <p className="dialog-warning">
          <strong>Quyền API.</strong> Bot chỉ đọc lịch sử nạp và số dư, nên bật Enable reading là đủ. Không bật Enable withdrawals.
        </p>
        <ol className="guide">
          <li>Đăng nhập Binance và vào Profile → API Management.</li>
          <li>Chọn Create API rồi chọn kiểu System generated.</li>
          <li>Hoàn tất bước xác minh bảo mật của Binance.</li>
          <li>Chỉ bật quyền Enable reading.</li>
          <li>
            Sao chép API Key và Secret Key, dán vào tab <Link to="/bot-config?tab=binance">Cấu hình bot Binance</Link>, bật Nhận nạp USDT BEP20 hoặc TRC20 rồi
            bấm Lưu cấu hình. Địa chỉ nhận được lấy tự động từ tài khoản Binance này.
          </li>
        </ol>
      </Panel>
      <Panel title="Sau khi kết nối">
        <ol className="guide">
          <li>
            <strong>Nhập hàng từ chợ.</strong> Nạp USDT vào ví chợ bằng nút Nạp tiền ở <Link to="/market">Chợ</Link>, rồi bấm Lấy xuống treo và đặt giá
            bán.
          </li>
          <li>
            <strong>Bày bán.</strong> Vào <Link to="/">Sản phẩm</Link> để đặt giá bot, hoặc <Link to="/?add=1">Thêm sản phẩm</Link> và Thêm TK để bán tài
            khoản bạn tự nhập kho. Sắp xếp menu bot ở tab <Link to="/bot-config?tab=featured">Thiết kế folder</Link>.
          </li>
          <li>
            <strong>Mời khách.</strong> Gửi liên kết <code>https://t.me/&lt;username bot&gt;</code> ở tab Cấu hình bot Tele cho khách bấm Start.
          </li>
        </ol>
      </Panel>
    </>
  );
}
