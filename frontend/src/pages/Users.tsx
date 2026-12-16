import type { FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { post, put, useApi } from "../api";
import { Details, Metric, Metrics, Notice, PageHeading, Panel, Pending, Status, Table, useNotice } from "../components/ui";
import { dateLabel, formValues, group, optionalVnd, vnd } from "../format";
import { type Deposit, Txid } from "./Market";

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
    run(() => post("/users", values), undefined, () =>
      navigate(`/users/${encodeURIComponent(values.username.trim())}`, {
        state: { notice: "Đã tạo tài khoản. Gửi tên đăng nhập và mật khẩu cho người dùng." },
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
  const { data, error, status, reload } = useApi<Entry & { wallet: { balance: number; history: { created: number; kind: string; delta: number; note: string }[] } }>(
    path,
  );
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
  deposits: Deposit[];
  balances: { username: string; balance: number }[];
};

/** The operator's side of the market wallet: USDT deposits to check, every balance, and where sellers send USDT. */
export function Wallets() {
  const { data, error, status, reload } = useApi<Wallets>("/wallets");
  const { notice, run } = useNotice();
  if (!data) return <Pending error={error} status={status} />;

  const waiting = data.deposits.filter((row) => row.state === "pending");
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
    run(() => put("/wallets/settings", formValues(event.currentTarget)), "Đã lưu cấu hình nạp ví chợ.", reload);
  };

  return (
    <>
      <PageHeading title="Ví chợ">Duyệt tiền nạp ví chợ của người dùng và cấu hình nơi nhận USDT.</PageHeading>
      <Notice notice={notice} />
      <Panel
        title="Yêu cầu nạp"
        summary={
          <Metrics label="Ví chợ">
            <Metric label="Chờ duyệt" value={`${waiting.length} · ${vnd(waiting.reduce((total, row) => total + row.amount, 0))}`} icon="clock" tone="tone-gold" />
            <Metric label="Tiền trong mọi ví chợ" value={vnd(data.balances.reduce((total, row) => total + row.balance, 0))} icon="safe" tone="tone-green" />
            <Metric label="Tài khoản có số dư" value={data.balances.filter((row) => row.balance).length} icon="person" tone="tone-blue" />
          </Metrics>
        }
      >
        <p className="context">
          Mở TxID BEP20 trên BscScan, hoặc tìm mã giao dịch trong lịch sử Binance Pay, để chắc tiền đã về đúng ví và đúng số USDT trước khi duyệt. Mỗi
          TxID chỉ dùng được một lần.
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
            </>,
            row.state === "pending" ? (
              <div className="adjustment-buttons">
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
      <Panel title="Số dư ví chợ">
        <Table
          columns={["Tài khoản", "Số dư"]}
          empty="Chưa có tài khoản người dùng."
          kind="balances"
          rows={data.balances.map((row) => [
            <Link to={`/users/${encodeURIComponent(row.username)}`}>{row.username}</Link>,
            <strong className="number">{vnd(row.balance)}</strong>,
          ])}
        />
      </Panel>
      <Panel title="Cấu hình nạp ví chợ">
        <p className="context">Người dùng chỉ nạp được qua phương thức đã điền. Để trống một ô để tắt phương thức đó.</p>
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
          <div>
            <button>Lưu cấu hình</button>
          </div>
        </form>
      </Panel>
    </>
  );
}
