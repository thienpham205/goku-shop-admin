import { type FormEvent, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { get, post, put, useApi } from "../api";
import { Details, Metric, Metrics, Notice, PageHeading, Panel, Pending, Status, Table, useNotice } from "../components/ui";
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
};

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

const PasswordField = ({ label }: { label: string }) => (
  <label>
    {label} <input type="password" name="password" autoComplete="new-password" minLength={8} maxLength={256} required />
  </label>
);

export function Users() {
  const navigate = useNavigate();
  const { data, error, status } = useApi<Entry[]>("/users");
  const { notice, run } = useNotice();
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
      <Notice notice={notice} />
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
          columns={["Tài khoản", "Bot Telegram", "Trạng thái bot", "Khách", "Đơn đã thu", "Doanh thu", "Đăng nhập", ""]}
          empty="Chưa có tài khoản người dùng."
          kind="accounts"
          rows={data.map((entry) => [
            <>
              <strong>{entry.username}</strong>
              <small>Tạo {dateLabel(entry.created)}</small>
            </>,
            <BotLink bot={entry.bot} />,
            <Status text={entry.state} tone={entry.tone} />,
            entry.stats ? group(entry.stats.customers) : "—",
            entry.stats ? group(entry.stats.orders) : "—",
            <span className="number">{optionalVnd(entry.stats?.revenue)}</span>,
            <LoginState entry={entry} />,
            <Link className="outline-button" to={`/users/${encodeURIComponent(entry.username)}`}>
              Quản lý
            </Link>,
          ])}
        />
      </Panel>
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
    </>
  );
}

export function UserDetail() {
  const { username = "" } = useParams();
  const path = `/users/${encodeURIComponent(username)}`;
  const { data, error, status, reload } = useApi<
    Entry & {
      wallet: {
        balance: number;
        history: {
          created: number;
          kind: string;
          delta: number;
          note: string;
        }[];
      };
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
  const withdraw = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    run(() => post(`${path}/wallet`, { ...formValues(form), action: "withdrawal" }), "Đã ghi nhận rút ví chợ.", () => {
      form.reset();
      reload();
    });
  };

  return (
    <>
      <Link className="back-link" to="/">
        ← Người dùng
      </Link>
      <PageHeading title={`Tài khoản ${data.username}`} />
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
          Số dư: <strong className="number">{vnd(data.wallet.balance)}</strong>. Ví chợ chỉ nhận tiền qua yêu cầu nạp BEP20 hoặc Binance ID mà bạn
          duyệt ở trang <Link to="/wallets">Ví chợ</Link>. Ghi nhận rút khi bạn đã chuyển tiền cho người dùng.
        </p>
        <form className="config-form" onSubmit={withdraw}>
          <label>
            Số tiền (VND) <input name="amount" inputMode="numeric" maxLength={13} required placeholder="Ví dụ: 500000" />
          </label>
          <label>
            Ghi chú <input name="note" maxLength={200} placeholder="Ví dụ: Chuyển khoản Vietcombank 16/12" />
          </label>
          <div>
            <button>Ghi nhận rút</button>
          </div>
        </form>
        <Table
          columns={["Thời gian", "Loại", "Số tiền", "Ghi chú"]}
          empty="Chưa có giao dịch."
          kind="market-ledger"
          rows={data.wallet.history.map((row) => [
            dateLabel(row.created),
            row.kind,
            <span className="number">
              {row.delta > 0 ? "+" : ""}
              {vnd(row.delta)}
            </span>,
            row.note,
          ])}
        />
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

/** The operator's side of the market wallet: USDT deposits to check, withdrawals to send, every balance, and where sellers send USDT. */
type Source = {
  key: boolean;
  seller: string;
  synced: number | null;
  listed: number;
  balance: number | null;
  error: string;
  earned: number;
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
        Mọi gói của nguồn hàng hiện trên chợ dưới tên Nguồn hàng, giá chợ bằng giá nguồn. Seller lấy gói xuống treo và tự đặt giá bán. Khi khách mua,
        hệ thống mua ở nguồn bằng khóa này (trừ số dư tại nguồn) rồi trừ giá chợ ở ví chợ của seller. Tự đồng bộ 5 phút một lần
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
    </Panel>
  );
}

export function Wallets() {
  const { data, error, status, reload } = useApi<Wallets>("/wallets");
  const { notice, run } = useNotice();
  const [checks, setChecks] = useState<Record<number, Check>>({});
  if (!data) return <Pending error={error} status={status} />;

  const check = (row: Deposit) => {
    const show = (result: Check) => setChecks((all) => ({ ...all, [row.id]: result }));
    show({ tone: "progress", message: "Đang kiểm tra…", facts: [] });
    get<Check>(`/wallets/deposits/${row.id}/check`).then(show, (failure: Error) => show({ tone: "attention", message: failure.message, facts: [] }));
  };
  const paid = (row: Withdrawal) => {
    const txid = prompt(`Đã chuyển ${row.usdt} tới ${row.address} cho ${row.account}? Dán TxID / mã giao dịch nếu có (có thể để trống):`, "");
    if (txid === null) return;
    run(() => post(`/wallets/withdrawals/${row.id}`, { paid: true, txid }), `Đã ghi nhận chuyển ${row.usdt} cho ${row.account}.`, reload);
  };
  const refuse = (row: Withdrawal) => {
    const note = prompt(`Lý do từ chối lệnh rút ${row.usdt} của ${row.account} (người dùng sẽ thấy, tiền được hoàn lại ví chợ):`, "Sai địa chỉ nhận");
    if (note === null) return;
    run(() => post(`/wallets/withdrawals/${row.id}`, { paid: false, note }), "Đã từ chối và hoàn tiền vào ví chợ.", reload);
  };
  const waiting = data.deposits.filter((row) => row.state === "pending");
  const sending = data.withdrawals.filter((row) => row.state === "pending");
  const approve = (row: Deposit) => {
    if (!confirm(`Cộng ${vnd(row.amount)} (${row.usdt}) vào ví chợ của ${row.account}? Chỉ duyệt khi đã thấy tiền về.`)) return;
    run(() => post(`/wallets/deposits/${row.id}`, { approve: true }), `Đã cộng ${vnd(row.amount)} vào ví chợ của ${row.account}.`, reload);
  };
  const reject = (row: Deposit) => {
    const note = prompt(`Lý do từ chối yêu cầu nạp ${row.usdt} của ${row.account} (người dùng sẽ thấy):`, "Không tìm thấy giao dịch");
    if (note === null) return;
    run(() => post(`/wallets/deposits/${row.id}`, { approve: false, note }), "Đã từ chối yêu cầu nạp.", reload);
  };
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
      <Panel
        title="Yêu cầu nạp"
        summary={
          <Metrics label="Ví chợ">
            <Metric
              label="Chờ duyệt"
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
          Bấm Kiểm tra để đối chiếu TxID BEP20 trên BNB Smart Chain, hoặc mã Binance Pay trong lịch sử Binance của bạn (cần khóa API chỉ đọc), rồi mới
          duyệt. Mỗi TxID chỉ dùng được một lần.
        </p>
        <Table
          columns={["Thời gian", "Tài khoản", "Phương thức", "TxID", "Số tiền", "Trạng thái", ""]}
          empty="Chưa có yêu cầu nạp."
          kind="deposits"
          rows={data.deposits.map((row) => [
            dateLabel(row.created),
            <Link to={`/users/${encodeURIComponent(row.account)}`}>{row.account}</Link>,
            row.method_label,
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
                <button onClick={() => approve(row)}>Duyệt</button>
                <button className="secondary" onClick={() => reject(row)}>
                  Từ chối
                </button>
              </div>
            ) : (
              ""
            ),
          ])}
        />
      </Panel>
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
      <Panel title="Số dư ví chợ">
        <Table
          columns={["Tài khoản", "Số dư", "Đang giữ bảo hành", "Người bán"]}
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
          ])}
        />
      </Panel>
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
      <SourcePanel run={run} />
      <Panel title="Cấu hình nạp ví chợ">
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
    </>
  );
}
