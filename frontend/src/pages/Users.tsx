import { type FormEvent, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { get, post, put, query, useApi } from "../api";
import { ask, Details, Icon, Metric, Metrics, Notice, PageHeading, Pager, Panel, Pending, Status, Table, Tabs, useModal, useNotice } from "../components/ui";
import { dateLabel, formValues, group, optionalVnd, vnd } from "../format";
import { type Deposit, Txid, type Withdrawal } from "./Market";

type Entry = {
  username: string;
  locked: boolean;
  created: number;
  bot: string;
  managed: boolean;
  enabled: boolean;
  state: string;
  tone: string;
  stats: { customers: number; orders: number; revenue: number } | null;
  fee: { paid_until: number; due: boolean } | null;
};
type ListEntry = Entry & { balance: number; source: boolean };

const BotLink = ({ bot }: { bot: string }) =>
  bot ? (
    <a href={`https://t.me/${bot}`} target="_blank" rel="noopener noreferrer">
      @{bot}
    </a>
  ) : (
    <>—</>
  );

const LoginState = ({ entry }: { entry: Entry }) =>
  entry.locked ? <Status text="Đã khóa" tone="attention" /> : <Status text="Hoạt động" tone="success" />;

const FeeState = ({ fee }: { fee: NonNullable<Entry["fee"]> }) => (
  <>
    {fee.due ? <Status text={fee.paid_until ? "Hết hạn" : "Chưa đóng"} tone="attention" /> : <Status text="Đã đóng" tone="success" />}{" "}
    {fee.paid_until > 0 && <small>Đến {dateLabel(fee.paid_until)}</small>}
  </>
);

const PasswordField = ({ label }: { label: string }) => (
  <label>
    {label} <input type="password" name="password" autoComplete="new-password" minLength={8} maxLength={256} required />
  </label>
);

/** Adds money to or takes it from a market wallet by hand; the account is told, with the reason. */
function WalletButtons({ username, balance, run, done }: { username: string; balance: number; run: ReturnType<typeof useNotice>["run"]; done: () => void }) {
  const change = async (action: "deposit" | "withdrawal") => {
    const [title, verb] = action === "deposit" ? ["Cộng tiền ví chợ", "cộng vào"] : ["Trừ tiền ví chợ", "trừ khỏi"];
    const amount = await ask(`Số tiền (VND) ${verb} ví chợ của ${username}. Số dư hiện tại: ${vnd(balance)}`, { title, input: "", confirm: "Tiếp" });
    if (amount === null) return;
    const example = action === "deposit" ? "TxID của lần nạp đã quá hạn" : "cộng nhầm ngày 16/12";
    const note = await ask(`Lý do (người dùng sẽ thấy trong thông báo), ví dụ ${example}:`, {
      title,
      input: "",
      confirm: `${action === "deposit" ? "Cộng" : "Trừ"} ${amount} đ`,
    });
    if (note === null) return;
    run(() => post(`/users/${encodeURIComponent(username)}/wallet`, { action, amount, note }), `Đã ${verb} ví chợ của ${username} ${amount} đ.`, done);
  };
  return (
    <>
      <button className="outline-button tone-add" onClick={() => change("deposit")}>
        Cộng tiền
      </button>
      <button className="outline-button tone-danger" onClick={() => change("withdrawal")}>
        Trừ tiền
      </button>
    </>
  );
}

type Wallet = { balance: number; history: { created: number; kind: string; delta: number; note: string }[] };

const WalletHistory = ({ rows }: { rows: Wallet["history"] }) => (
  <Table
    columns={["Thời gian", "Loại", "Số tiền", "Ghi chú"]}
    empty="Chưa có giao dịch."
    kind="market-ledger"
    rows={rows.map((row) => [
      dateLabel(row.created),
      row.kind,
      <span className="number">
        {row.delta > 0 ? "+" : ""}
        {vnd(row.delta)}
      </span>,
      row.note,
    ])}
  />
);

/** One account's latest wallet entries, read only when the dialog opens. */
function HistoryDialog({ username, close }: { username: string; close: () => void }) {
  const dialog = useModal();
  const { data, error, status } = useApi<{ wallet: Wallet }>(`/users/${encodeURIComponent(username)}`);
  return (
    <dialog ref={dialog} className="dialog dialog-wide" aria-labelledby="history-title" onClose={close}>
      <div className="dialog-body">
        <div className="dialog-head">
          <h2 id="history-title">Lịch sử ví chợ · {username}</h2>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        {data ? (
          <>
            <p>
              Số dư: <strong className="number">{vnd(data.wallet.balance)}</strong>
            </p>
            <WalletHistory rows={data.wallet.history} />
            <small>Hiện tối đa 200 giao dịch gần nhất.</small>
          </>
        ) : (
          <Pending error={error} status={status} />
        )}
      </div>
    </dialog>
  );
}

export function Users() {
  const navigate = useNavigate();
  const { data, error, status, reload } = useApi<ListEntry[]>("/users");
  const { notice, run } = useNotice();
  const [params] = useSearchParams();
  const creating = params.get("tab") === "create";
  if (!data) return <Pending error={error} status={status} />;

  const create = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const values = formValues(event.currentTarget);
    run(
      () => post("/users", values),
      undefined,
      () =>
        navigate(`/users/${encodeURIComponent(values.username.trim())}`, {
          state: {
            notice: "Đã tạo tài khoản. Gửi tên đăng nhập và mật khẩu cho người dùng.",
          },
        }),
    );
  };
  const stats = data.flatMap((entry) => (entry.stats ? [entry.stats] : []));

  return (
    <>
      <PageHeading title="Người dùng">Tài khoản của cộng tác viên điều khiển bot.</PageHeading>
      <Tabs
        label="Người dùng"
        items={[
          { to: "/", label: "Danh sách tài khoản", current: !creating, count: data.length },
          { to: "/?tab=create", label: "Tạo tài khoản", current: creating },
        ]}
      />
      <Notice notice={notice} />
      {!creating && (
        <Panel
          title="Danh sách tài khoản"
          summary={
            <Metrics label="Tổng quan hệ thống">
              <Metric label="Tài khoản" value={`${data.length} · ${data.filter((entry) => entry.locked).length} bị khóa`} icon="person" tone="tone-gold" />
              <Metric
                label="Bot đang chạy"
                value={`${data.filter((entry) => entry.tone === "success").length} / ${data.filter((entry) => entry.bot).length}`}
                icon="telegram"
                tone="tone-blue"
              />
              <Metric label="Khách của mọi bot" value={group(stats.reduce((total, row) => total + row.customers, 0))} icon="person" tone="tone-green" />
              <Metric label="Doanh thu mọi bot" value={vnd(stats.reduce((total, row) => total + row.revenue, 0))} icon="chart" tone="tone-green" />
            </Metrics>
          }
        >
          <Table
            columns={["Tài khoản", "Bot Telegram", "Khách", "Đơn đã thu", "Doanh thu", "Ví chợ", "Nguồn hàng", "Thu phí", ""]}
            empty="Chưa có tài khoản người dùng."
            kind="accounts"
            rows={data.map((entry) => [
              <>
                <strong>{entry.username}</strong>
                <small>Tạo {dateLabel(entry.created)}</small>
                <LoginState entry={entry} />
              </>,
              <>
                {entry.bot && <BotLink bot={entry.bot} />}
                <Status text={entry.state} tone={entry.tone} />
              </>,
              entry.stats ? group(entry.stats.customers) : "—",
              entry.stats ? group(entry.stats.orders) : "—",
              <span className="number">{optionalVnd(entry.stats?.revenue)}</span>,
              <span className="number">{vnd(entry.balance)}</span>,
              <input
                type="checkbox"
                role="switch"
                checked={entry.source}
                aria-label={`Hiển thị nguồn hàng cho ${entry.username}`}
                title={entry.source ? "Đang hiện nguồn hàng" : "Đang ẩn nguồn hàng"}
                onChange={() =>
                  run(
                    () => post(`/users/${encodeURIComponent(entry.username)}/source`, { shown: !entry.source }),
                    entry.source
                      ? `Đã ẩn nguồn hàng khỏi chợ và bot của ${entry.username}.`
                      : `Đã hiện lại nguồn hàng trên chợ và bot của ${entry.username}.`,
                    reload,
                  )
                }
              />,
              <>
                <input
                  type="checkbox"
                  role="switch"
                  checked={entry.fee !== null}
                  aria-label={`Thu phí sử dụng của ${entry.username}`}
                  title={entry.fee ? "Đang thu phí" : "Đang miễn phí"}
                  onChange={() =>
                    run(
                      () => post(`/users/${encodeURIComponent(entry.username)}/fee`, { charged: !entry.fee }),
                      entry.fee
                        ? `Đã tắt thu phí của ${entry.username}.`
                        : `Đã bật thu phí của ${entry.username}: chưa đóng thì web của họ chỉ hiện màn hình đóng phí.`,
                      reload,
                    )
                  }
                />
                {entry.fee && <FeeState fee={entry.fee} />}
              </>,
              <div className="visitor-row-actions">
                <WalletButtons username={entry.username} balance={entry.balance} run={run} done={reload} />
                <Link className="outline-button tone-view" to={`/users/${encodeURIComponent(entry.username)}`}>
                  Quản lý
                </Link>
              </div>,
            ])}
          />
        </Panel>
      )}
      {creating && (
        <Panel title="Tạo tài khoản">
          <p className="context">Người dùng đăng nhập cùng địa chỉ web, rồi tự kết nối bot của mình bằng token BotFather.</p>
          <form className="config-form" onSubmit={create}>
            <label>
              Tên đăng nhập <input name="username" maxLength={64} pattern="[A-Za-z0-9_.\-]+" autoComplete="off" required />
              <small>Chữ không dấu, số, dấu chấm, gạch dưới hoặc gạch ngang.</small>
            </label>
            <PasswordField label="Mật khẩu" />
            <div>
              <button>Tạo tài khoản</button>
            </div>
          </form>
        </Panel>
      )}
    </>
  );
}

export function UserDetail() {
  const { username = "" } = useParams();
  const path = `/users/${encodeURIComponent(username)}`;
  const { data, error, status, reload } = useApi<
    Entry & {
      wallet: Wallet;
    }
  >(path);
  const { notice, run } = useNotice();
  if (!data) return <Pending error={error} status={status} />;

  const action = (endpoint: string, body: unknown, success: string) => run(() => post(`${path}/${endpoint}`, body), success, reload);
  const resetPassword = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    run(() => post(`${path}/password`, formValues(form)), "Đã đặt mật khẩu mới. Các phiên đăng nhập cũ của tài khoản này đã bị đăng xuất.", () => form.reset());
  };

  return (
    <>
      <Link className="back-link" to="/">
        ← Người dùng
      </Link>
      <PageHeading title={<>Tài khoản {data.username}</>} />
      <Notice notice={notice} />
      <section className="panel">
        <Details
          items={[
            ["Tên đăng nhập", data.username],
            ["Ngày tạo", dateLabel(data.created)],
            ["Đăng nhập", <LoginState entry={data} />],
            ["Bot Telegram", <BotLink bot={data.bot} />],
            ["Trạng thái bot", <Status text={data.state} tone={data.tone} />],
            ["Khách", data.stats ? group(data.stats.customers) : "—"],
            ["Đơn đã thu tiền", data.stats ? group(data.stats.orders) : "—"],
            ["Doanh thu", optionalVnd(data.stats?.revenue)],
          ]}
        />
      </section>
      {data.fee && (
        <Panel title="Phí sử dụng">
          <p>
            <FeeState fee={data.fee} />
          </p>
          <p>Người dùng tự đóng bằng USDT BEP20 và được mở khi giao dịch khớp. Chỉ bấm nút dưới khi bạn đã nhận tiền theo cách khác.</p>
          <button
            onClick={async () => {
              if ((await ask(`Ghi nhận ${data.username} đã đóng phí và cộng thêm 30 ngày?`, { title: "Phí sử dụng", confirm: "Đã nhận tiền" })) !== null)
                action("fee/paid", {}, "Đã cộng thêm 30 ngày.");
            }}
          >
            Ghi nhận đã đóng
          </button>
        </Panel>
      )}
      <Panel title="Đặt lại mật khẩu">
        <form className="config-form" onSubmit={resetPassword}>
          <PasswordField label="Mật khẩu mới" />
          <div>
            <button>Đặt mật khẩu mới</button>
          </div>
        </form>
      </Panel>
      <Panel title="Khóa đăng nhập">
        {data.locked ? (
          <>
            <p>Tài khoản đang bị khóa và không đăng nhập được.</p>
            <button onClick={() => action("lock", { locked: false }, "Đã mở khóa tài khoản.")}>Mở khóa</button>
          </>
        ) : (
          <>
            <p>Khóa sẽ đăng xuất người dùng và chặn đăng nhập web. Bot của họ vẫn chạy cho tới khi bạn dừng bot.</p>
            <button onClick={() => action("lock", { locked: true }, "Đã khóa tài khoản và đăng xuất các phiên đang mở.")}>Khóa tài khoản</button>
          </>
        )}
      </Panel>
      <Panel title="Bot Telegram">
        {data.managed ? (
          <>
            <p>{data.enabled ? "Bot đang được bật." : "Bot đang tắt."}</p>
            <button onClick={() => action("bot", { enabled: !data.enabled }, data.enabled ? "Đã yêu cầu dừng bot." : "Đã yêu cầu chạy bot.")}>
              {data.enabled ? "Dừng bot" : "Chạy bot"}
            </button>
          </>
        ) : data.bot ? (
          <p>Bot chính của hệ thống chạy bằng dịch vụ trên máy chủ nên không bật tắt ở đây.</p>
        ) : (
          <p>Người dùng chưa kết nối bot. Họ tự nhập token BotFather sau khi đăng nhập.</p>
        )}
      </Panel>
      <Panel title="Ví chợ">
        <p>
          Số dư: <strong className="number">{vnd(data.wallet.balance)}</strong>. Tiền nạp BEP20 hoặc Binance ID được tự duyệt ở trang{" "}
          <Link to="/wallets">Ví chợ</Link>. Cộng tiền tay khi người dùng đã chuyển nhưng yêu cầu nạp quá hạn. Người dùng được báo mỗi lần cộng
          hoặc trừ, kèm lý do bạn ghi.
        </p>
        <div className="visitor-row-actions">
          <WalletButtons username={data.username} balance={data.wallet.balance} run={run} done={reload} />
        </div>
        <WalletHistory rows={data.wallet.history} />
      </Panel>
    </>
  );
}

type Wallets = {
  settings: { bep20: string; binance_pay: string; rate: number };
  binance_key: boolean;
  deposits: Deposit[];
  withdrawals: Withdrawal[];
  balances: {
    username: string;
    balance: number;
    held: number;
    trusted: boolean;
  }[];
  hold: { percent: number; days: number };
  holds: {
    reference: string;
    seller: string;
    amount: number;
    release_at: number;
    state: string;
    name: string;
    reseller: string;
    code: string;
  }[];
};

const HOLD_LABELS: Record<string, [string, string]> = {
  held: ["Đang giữ", "progress"],
  released: ["Đã trả người bán", "success"],
  refunded: ["Đã hoàn người nhập", "attention"],
};

type Check = { tone: string; message: string; facts: [string, string][] };
const CHECK_LABELS: Record<string, string> = {
  success: "Khớp",
  attention: "Không khớp",
  progress: "Chưa xác nhận",
};

type Trade = {
  code: string;
  name: string;
  quantity: number;
  cost: number;
  state: string;
  state_label: string;
  created: number;
  reseller: string;
  reseller_bot: string;
  seller: string;
  seller_bot: string;
  supplier: string;
  source_cost: number | null;
  estimated: boolean;
  sale: number | null;
};

const TradeAccount = ({ username, bot }: { username: string; bot: string }) => (
  <>
    <Link to={`/users/${encodeURIComponent(username)}`}>{username}</Link>
    {bot && (
      <small>
        <BotLink bot={bot} />
      </small>
    )}
  </>
);

/** Every order the sellers bought through the market, and the supplier its goods came from. */
export function Trades() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const filters = { q: params.get("q") ?? "", state: params.get("state") ?? "" };
  const page = Math.max(1, Number(params.get("page")) || 1);
  const { data, error, status, reload } = useApi<{
    rows: Trade[];
    more: boolean;
    states: Record<string, string>;
    totals: Record<"taking" | "done" | "failed", { count: number; cost: number }>;
  }>("/wallets/trades" + query({ ...filters, page }));
  if (!data) return <Pending error={error} status={status} />;

  const filtered = filters.q || filters.state;
  const total = ({ count, cost }: { count: number; cost: number }) => `${count} · ${vnd(cost)}`;
  return (
    <>
      <PageHeading title="Đơn hàng">Đơn các seller mua qua chợ để giao cho khách trong bot của họ. Số tiền tính cho cả đơn.</PageHeading>
      <Panel
        title="Đơn hàng chợ"
        controls={
          <form
            className="filters"
            key={filters.q + "|" + filters.state}
            onSubmit={(event) => {
              event.preventDefault();
              navigate("/orders" + query(formValues(event.currentTarget)));
            }}
          >
            <label className="search">
              <Icon name="search" />
              <input name="q" type="search" aria-label="Tìm kiếm đơn hàng" defaultValue={filters.q} placeholder="Mã đơn, sản phẩm, người mua, nguồn hàng..." />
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
            <button>Lọc</button>
            <button type="button" className="outline-button" onClick={reload}>
              Làm mới
            </button>
            {filtered && (
              <Link className="quiet-link" to="/orders">
                Bỏ lọc
              </Link>
            )}
          </form>
        }
        summary={
          <Metrics label="Tổng quan theo bộ lọc">
            <Metric label="Hoàn tất" value={total(data.totals.done)} icon="receipt" tone="tone-green" />
            <Metric label="Chờ người bán giao" value={total(data.totals.taking)} icon="clock" tone="tone-gold" />
            <Metric label="Thất bại · đã hoàn" value={total(data.totals.failed)} icon="receipt" tone="tone-blue" />
          </Metrics>
        }
      >
        <Table
          columns={["Thời gian", "Mã đơn", "Người mua", "Người bán", "Nguồn hàng", "Sản phẩm", "SL", "Mua từ nguồn", "Bán cho seller", "Seller đã bán", "Trạng thái"]}
          empty={filtered ? "Không có đơn hàng phù hợp." : "Chưa có đơn hàng chợ nào."}
          kind="operator-trades"
          rows={data.rows.map((row) => [
            dateLabel(row.created),
            <code>{row.code}</code>,
            <TradeAccount username={row.reseller} bot={row.reseller_bot} />,
            <TradeAccount username={row.seller} bot={row.seller_bot} />,
            <span className="tag">{row.supplier}</span>,
            row.name,
            row.quantity,
            <>
              <span className="number">{optionalVnd(row.source_cost)}</span>
              {row.estimated && <small title="Đơn cũ chưa lưu giá mua: tính theo giá nguồn hiện tại">Ước tính</small>}
            </>,
            <span className="number">{vnd(row.cost)}</span>,
            <span className="number">{optionalVnd(row.sale)}</span>,
            <Status text={row.state_label} tone={row.state === "done" ? "success" : row.state === "failed" ? "" : "attention"} />,
          ])}
        />
        <Pager page={page} more={data.more} to={(target) => "/orders" + query({ ...filters, page: target })} />
      </Panel>
    </>
  );
}

/** The operator's side of the market wallet: USDT deposits to check, withdrawals to send, every balance, and where sellers send USDT. */
const WALLET_TABS = [
  ["", "Nạp ví chợ"],
  ["withdrawals", "Yêu cầu rút"],
  ["balances", "Số dư ví chợ"],
  ["holds", "Giữ tiền bảo hành"],
  ["settings", "Cấu hình nạp"],
] as const;

export function Wallets() {
  const { data, error, status, reload } = useApi<Wallets>("/wallets");
  const { notice, run } = useNotice();
  const [checks, setChecks] = useState<Record<number, Check>>({});
  const [history, setHistory] = useState("");
  const [params] = useSearchParams();
  const tab = WALLET_TABS.some(([key]) => key === params.get("tab")) ? params.get("tab")! : "";
  if (!data) return <Pending error={error} status={status} />;

  const check = (row: Deposit) => {
    const show = (result: Check) => setChecks((all) => ({ ...all, [row.id]: result }));
    show({ tone: "progress", message: "Đang kiểm tra…", facts: [] });
    get<Check>(`/wallets/deposits/${row.id}/check`).then(show, (failure: Error) => show({ tone: "attention", message: failure.message, facts: [] }));
  };
  const paid = async (row: Withdrawal) => {
    const txid = await ask(`Đã chuyển ${row.usdt} tới ${row.address} cho ${row.account}? Dán TxID / mã giao dịch nếu có (có thể để trống).`, {
      title: "Đánh dấu đã chuyển",
      input: "",
      confirm: "Đã chuyển",
    });
    if (txid === null) return;
    run(() => post(`/wallets/withdrawals/${row.id}`, { paid: true, txid }), `Đã ghi nhận chuyển ${row.usdt} cho ${row.account}.`, reload);
  };
  const refuse = async (row: Withdrawal) => {
    const note = await ask(`Lý do từ chối lệnh rút ${row.usdt} của ${row.account} (người dùng sẽ thấy, tiền được hoàn lại ví chợ):`, {
      title: "Từ chối lệnh rút",
      input: "Sai địa chỉ nhận",
      confirm: "Từ chối",
    });
    if (note === null) return;
    run(() => post(`/wallets/withdrawals/${row.id}`, { paid: false, note }), "Đã từ chối và hoàn tiền vào ví chợ.", reload);
  };
  const waiting = data.deposits.filter((row) => row.state === "pending");
  const sending = data.withdrawals.filter((row) => row.state === "pending");
  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const values = formValues(event.currentTarget);
    run(
      () =>
        put("/wallets/settings", {
          ...values,
          forget_binance: values.forget_binance === "on",
        }),
      "Đã lưu cấu hình nạp ví chợ.",
      reload,
    );
  };

  return (
    <>
      <PageHeading title="Ví chợ">Duyệt tiền nạp, chuyển tiền rút ví chợ của người dùng và cấu hình nơi nhận USDT.</PageHeading>
      <Notice notice={notice} />
      <Tabs
        label="Ví chợ"
        items={WALLET_TABS.map(([key, label]) => ({
          to: "/wallets" + query({ tab: key }),
          label,
          current: key === tab,
          count: key === "" ? waiting.length : key === "withdrawals" ? sending.length : 0,
        }))}
      />
      {tab === "settings" && (
      <Panel title="Cấu hình nạp ví chợ (BEP20 · Binance)">
        <p className="context">
          Người dùng chỉ nạp được qua phương thức đã điền. Để trống một ô để tắt phương thức đó. Tỷ giá dùng cho cả nạp và rút.
        </p>
        <form className="config-form" onSubmit={save} key={JSON.stringify(data.settings)}>
          <label>
            Địa chỉ ví USDT BEP20 (BNB Smart Chain)
            <input name="bep20" defaultValue={data.settings.bep20} maxLength={42} autoComplete="off" placeholder="0x…" />
          </label>
          <label>
            Binance ID nhận tiền
            <input name="binance_pay" defaultValue={data.settings.binance_pay} maxLength={32} inputMode="numeric" autoComplete="off" />
          </label>
          <label>
            Tỷ giá VND cho 1 USDT
            <input name="rate" defaultValue={data.settings.rate || ""} maxLength={9} inputMode="numeric" required placeholder="Ví dụ: 26000" />
          </label>
          <label>
            Binance API key chỉ đọc (để kiểm tra mã Binance Pay)
            <input name="binance_key" maxLength={128} autoComplete="off" placeholder={data.binance_key ? "Đã lưu · để trống để giữ" : "Chưa có"} />
          </label>
          <label>
            Binance API secret
            <input
              name="binance_secret"
              type="password"
              maxLength={128}
              autoComplete="new-password"
              placeholder={data.binance_key ? "Đã lưu · để trống để giữ" : "Chưa có"}
            />
          </label>
          {data.binance_key && (
            <label className="config-checkbox">
              <input type="checkbox" name="forget_binance" /> Xóa khóa Binance đã lưu
            </label>
          )}
          <div>
            <button>Lưu cấu hình</button>
          </div>
        </form>
      </Panel>
      )}
      {tab === "" && (
      <Panel
        title="Nạp ví chợ"
        summary={
          <Metrics label="Ví chợ">
            <Metric
              label="Đang đối chiếu"
              value={`${waiting.length} · ${vnd(waiting.reduce((total, row) => total + row.amount, 0))}`}
              icon="clock"
              tone="tone-gold"
            />
            <Metric
              label="Chờ chuyển rút"
              value={`${sending.length} · ${vnd(sending.reduce((total, row) => total + row.amount, 0))}`}
              icon="clock"
              tone="tone-gold"
            />
            <Metric
              label="Tiền trong mọi ví chợ"
              value={vnd(data.balances.reduce((total, row) => total + row.balance, 0))}
              icon="safe"
              tone="tone-green"
            />
            <Metric label="Tài khoản có số dư" value={data.balances.filter((row) => row.balance).length} icon="person" tone="tone-blue" />
          </Metrics>
        }
      >
        <p className="context">
          Không cần duyệt tay: hệ thống đối chiếu mỗi 30 giây (TxID BEP20 trên BNB Smart Chain, mã Binance Pay qua khóa API chỉ đọc), tự cộng
          tiền khi khớp đủ, tự từ chối khi giao dịch sai, và đóng yêu cầu không tìm thấy sau 30 phút. Người dùng đã chuyển nhưng bị đóng thì cộng
          tay bằng nút Cộng tiền ở trang Người dùng. Mỗi TxID chỉ dùng được một lần.
        </p>
        <Table
          columns={["Thời gian", "Tài khoản", "Phương thức", "TxID", "Số tiền", "Trạng thái", ""]}
          empty="Chưa có yêu cầu nạp."
          kind="deposits"
          rows={data.deposits.map((row) => [
            dateLabel(row.created),
            <Link to={`/users/${encodeURIComponent(row.account)}`}>{row.account}</Link>,
            <>
              {row.method_label}
              {row.fee && <Status text="Phí sử dụng" tone="progress" />}
            </>,
            <Txid deposit={row} />,
            <>
              <strong className="number">{row.usdt}</strong>
              <small>{vnd(row.amount)}</small>
            </>,
            <>
              <Status text={row.state_label} tone={row.tone} />
              {row.note && <small>{row.note}</small>}
              {checks[row.id] && (
                <>
                  <Status text={CHECK_LABELS[checks[row.id].tone]} tone={checks[row.id].tone} />
                  <small>{checks[row.id].message}</small>
                  {checks[row.id].facts.map(([label, value]) => (
                    <small key={label}>
                      {label}: {value}
                    </small>
                  ))}
                </>
              )}
            </>,
            row.state === "pending" ? (
              <div className="adjustment-buttons">
                <button className="secondary" onClick={() => check(row)}>
                  Kiểm tra
                </button>
              </div>
            ) : (
              ""
            ),
          ])}
        />
      </Panel>
      )}
      {tab === "withdrawals" && (
      <Panel title="Yêu cầu rút">
        <p className="context">
          Tiền đã được trừ khỏi ví chợ khi người dùng gửi lệnh. Chuyển USDT xong thì bấm Đã chuyển; từ chối sẽ hoàn tiền lại ví chợ.
        </p>
        <Table
          columns={["Thời gian", "Tài khoản", "Nhận qua", "Số tiền", "Trạng thái", ""]}
          empty="Chưa có yêu cầu rút."
          kind="withdrawals"
          rows={data.withdrawals.map((row) => [
            dateLabel(row.created),
            <Link to={`/users/${encodeURIComponent(row.account)}`}>{row.account}</Link>,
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
            row.state === "pending" ? (
              <div className="adjustment-buttons">
                <button onClick={() => paid(row)}>Đã chuyển</button>
                <button className="secondary" onClick={() => refuse(row)}>
                  Từ chối
                </button>
              </div>
            ) : (
              ""
            ),
          ])}
        />
      </Panel>
      )}
      {tab === "balances" && (
      <Panel title="Số dư ví chợ">
        <Table
          columns={["Tài khoản", "Số dư", "Đang giữ bảo hành", "Người bán", ""]}
          empty="Chưa có tài khoản người dùng."
          kind="balances"
          rows={data.balances.map((row) => [
            <Link to={`/users/${encodeURIComponent(row.username)}`}>{row.username}</Link>,
            <strong className="number">{vnd(row.balance)}</strong>,
            <>
              <span className="number">{vnd(row.held)}</span>
              {row.held > 0 && (
                <button
                  className="secondary"
                  onClick={() =>
                    run(
                      () =>
                        post("/wallets/holds/release", {
                          seller: row.username,
                        }),
                      `Đã trả tiền giữ cho ${row.username}.`,
                      reload,
                    )
                  }
                >
                  Trả hết
                </button>
              )}
            </>,
            <>
              {row.trusted && <Status text="✓ Được tin tưởng" tone="success" />}
              <button
                className="secondary"
                onClick={() =>
                  run(() => post(`/wallets/trusted/${encodeURIComponent(row.username)}`, { trusted: !row.trusted }), "Đã cập nhật.", reload)
                }
              >
                {row.trusted ? "Bỏ tin tưởng" : "Tin tưởng"}
              </button>
            </>,
            <div className="visitor-row-actions">
              <WalletButtons username={row.username} balance={row.balance} run={run} done={reload} />
              <button className="outline-button tone-view" onClick={() => setHistory(row.username)}>
                Lịch sử
              </button>
            </div>,
          ])}
        />
        {history && <HistoryDialog username={history} close={() => setHistory("")} />}
      </Panel>
      )}
      {tab === "holds" && (
      <Panel title="Giữ tiền bảo hành">
        <p className="context">
          Mỗi lần bán qua chợ, một phần tiền được giữ lại rồi tự trả cho người bán khi hết số ngày bảo hành. Shop nhập hàng hoàn tiền bảo hành thì
          phần đang giữ của đơn đó quay về ví chợ shop nhập. Người bán được tin tưởng nhận đủ ngay.
        </p>
        <form
          className="config-form"
          key={JSON.stringify(data.hold)}
          onSubmit={(event) => {
            event.preventDefault();
            run(() => put("/wallets/holds", formValues(event.currentTarget)), "Đã lưu cách giữ tiền. Áp dụng cho các đơn bán sau.", reload);
          }}
        >
          <label>
            Phần trăm giữ lại (%) <input name="percent" inputMode="numeric" maxLength={3} defaultValue={data.hold.percent} />
          </label>
          <label>
            Số ngày giữ <input name="days" inputMode="numeric" maxLength={3} defaultValue={data.hold.days} />
          </label>
          <div>
            <button>Lưu</button>
          </div>
        </form>
        <Table
          columns={["Trả lúc", "Người bán", "Đơn", "Số tiền", "Trạng thái", ""]}
          empty="Chưa có khoản giữ nào."
          kind="holds"
          rows={data.holds.map((row) => [
            dateLabel(row.release_at),
            row.seller,
            <>
              {row.name}
              <small>
                {row.reseller} · <code>{row.code}</code>
              </small>
            </>,
            <span className="number">{vnd(row.amount)}</span>,
            <Status text={HOLD_LABELS[row.state][0]} tone={HOLD_LABELS[row.state][1]} />,
            row.state === "held" ? (
              <button
                className="secondary"
                onClick={() =>
                  run(
                    () =>
                      post("/wallets/holds/release", {
                        reference: row.reference,
                      }),
                    "Đã trả cho người bán.",
                    reload,
                  )
                }
              >
                Trả ngay
              </button>
            ) : (
              ""
            ),
          ])}
        />
      </Panel>
      )}
    </>
  );
}
