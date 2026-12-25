import { type FormEvent, type ReactNode, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { get, post, query, useApi } from "../api";
import { ask, Details, Icon, Metric, Metrics, Notice, PageHeading, Pager, Panel, Pending, Status, Table, Tabs, useNotice } from "../components/ui";
import { adjustmentReference, cents, dateLabel, formValues, group, vnd } from "../format";

type Visitor = {
  buyer: number;
  name: string;
  username: string;
  balance: number;
  usdt: number;
  spent: number;
  blocked: boolean;
  ctv?: boolean;
  seen?: number | null;
  currency?: string;
  orders?: number;
  has_key?: boolean;
};
type Preview = { amount: number; description: string; values: Record<string, string> };
type Run = ReturnType<typeof useNotice>["run"];

/** The customer's partner API key: Xem makes it on first use, Đổi makes a new one and the old one stops working. */
async function showKey(run: Run, buyer: number, currency: string, renew: boolean, done: () => void) {
  if (renew && (await ask("Đổi API key? Key cũ ngừng hoạt động ngay, khách phải dùng key mới.", { title: "Đổi API key", confirm: "Đổi key" })) === null) return;
  await run(async () => {
    const { key, endpoint } = await post<{ key: string; endpoint: string }>(`/visitors/${buyer}/api-key`, { renew, currency });
    await ask(
      <>
        <p>Gửi key này cho khách. Khách mua bằng số dư ví của mình, bot giao hàng như đơn mua trong Telegram.</p>
        <div className="dialog-box">
          <code className="api-key">{key}</code>
          <button type="button" className="outline-button" onClick={() => navigator.clipboard?.writeText(key)}>
            Sao chép key
          </button>
        </div>
        <p>
          Địa chỉ API: <code className="api-key">{endpoint}</code>
        </p>
        <p>
          <a href="/api-docs" target="_blank" rel="noreferrer">
            Xem hướng dẫn API
          </a>
        </p>
        <small>Khách cũng tự lấy và đổi key được bằng lệnh /api trong bot.</small>
      </>,
      { title: "API key của khách", confirm: "Xong" },
    );
  }, renew ? "Đã đổi API key." : undefined, done);
}

const VIEWS: [string, string][] = [
  ["", "Tất cả"],
  ["ctv", "Cộng tác viên"],
  ["blocked", "Danh sách chặn"],
  ["top", "Top người mua"],
  ["referrers", "Top người giới thiệu"],
];
/** Card title, intro, list title and the search that adds a user, per list tab. */
const LISTS: Record<string, { title: string; intro: string; list: string; add?: string }> = {
  "": { title: "Người truy cập Bot", intro: "Quản lý người từng nhắn bot và số dư ví.", list: "Danh sách người truy cập Bot" },
  ctv: {
    title: "Cộng tác viên",
    intro: "Quản lý người dùng được hưởng chính sách cộng tác viên (trả giá CTV của các gói có giá CTV).",
    list: "Danh sách cộng tác viên",
    add: "Tìm user để thêm cộng tác viên",
  },
  blocked: {
    title: "Danh sách chặn",
    intro: "Quản lý người dùng bị chặn tương tác và mua hàng trên bot.",
    list: "Người dùng bị chặn",
    add: "Tìm user để thêm vào danh sách chặn",
  },
};
const TOP_LIMITS = [20, 50, 100, 200];
const handle = (row: { name: string; username: string; buyer: number }) => (row.username ? "@" + row.username : row.name || String(row.buyer));

/** Credit or debit the VND wallet, or the Global bot's USDT wallet; a CNY amount becomes USDT and needs a confirmation. */
function WalletForm(props: { buyer?: number; picker?: ReactNode; onDone: () => void; run: Run; extra?: ReactNode }) {
  const [reference, setReference] = useState(adjustmentReference);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [currency, setCurrency] = useState("vnd");
  const done = () => {
    setReference(adjustmentReference());
    setPreview(null);
    props.onDone();
  };

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values: Record<string, string> = { ...formValues(form), reference };
    const buyer = String(props.buyer ?? values.buyer ?? "");
    if (!buyer) return;
    await props.run(async () => {
      const result = await post<{ preview?: { amount: number; description: string } }>(`/visitors/${buyer}/wallet`, values);
      if (result.preview) setPreview({ ...result.preview, values: { ...values, buyer } });
      else {
        form.reset();
        setCurrency("vnd");
        done();
      }
    }, values.currency === "cny" ? undefined : "Đã cập nhật số dư ví.");
  }

  if (preview) {
    const { values } = preview;
    const label = values.action === "credit" ? "Nạp ví USDT" : "Trừ ví USDT";
    const confirm = () =>
      props.run(
        () => post(`/visitors/${values.buyer}/wallet`, { action: values.action, amount: (preview.amount / 100).toFixed(2), currency: "usdt", reference }),
        "Đã cập nhật số dư ví.",
        done,
      );
    return (
      <div className="edit adjustment-form">
        <Details
          items={[
            ["Người mua", values.buyer],
            ["Số tiền nhập", preview.description],
            [label, cents(preview.amount)],
          ]}
        />
        <div className="adjustment-buttons">
          <button onClick={confirm}>Xác nhận {label.toLowerCase()}</button>
          <button className="outline-button" onClick={() => setPreview(null)}>
            Quay lại
          </button>
        </div>
      </div>
    );
  }
  return (
    <form className={props.picker ? "visitor-adjustment-form" : "edit adjustment-form"} onSubmit={submit}>
      <label>
        Loại ví{" "}
        <select name="currency" value={currency} onChange={(event) => setCurrency(event.target.value)}>
          <option value="vnd">VND</option>
          <option value="usdt">USDT</option>
          <option value="cny">CNY → USDT</option>
        </select>
      </label>
      <label>
        Thao tác{" "}
        <select name="action" required defaultValue="credit">
          <option value="credit">Nạp vào ví</option>
          <option value="debit">Trừ tiền trong ví</option>
        </select>
      </label>
      {props.picker}
      <label>
        Số tiền ({currency.toUpperCase()}){" "}
        <input name="amount" inputMode="decimal" placeholder={currency === "vnd" ? "Ví dụ: 100000" : "Ví dụ: 12,5"} maxLength={21} required />
      </label>
      {currency === "cny" && (
        <label>
          CNY cho 1 USDT <input name="cny_rate" inputMode="decimal" maxLength={21} required />
          <small>Số CNY được đổi sang USDT rồi cộng vào ví USDT (bot Global).</small>
        </label>
      )}
      <div className="adjustment-buttons">
        <button>Lưu điều chỉnh</button>
        {props.extra}
      </div>
    </form>
  );
}

export function Visitors() {
  const [params] = useSearchParams();
  const view = VIEWS.some(([key]) => key === params.get("view")) ? params.get("view")! : "";
  return (
    <>
      <PageHeading title="Người truy cập bot" />
      <Tabs label="Nhóm khách" items={VIEWS.map(([key, label]) => ({ to: "/visitors" + query({ view: key }), label, current: key === view }))} />
      {view === "top" ? <TopBuyers /> : view === "referrers" ? <TopReferrers /> : <VisitorList view={view} key={view} />}
    </>
  );
}

/** A column header that sorts the list by that column; a second click flips the order. */
function SortHeader({ label, column, sort, order, to }: { label: string; column: string; sort: string; order: string; to: (sort: string, order: string) => string }) {
  const active = sort === column;
  return (
    <Link className="sort-header" to={to(column, active && order === "desc" ? "asc" : "desc")}>
      {label} {active ? (order === "asc" ? "↑" : "↓") : "↕"}
    </Link>
  );
}

/** Find a customer by name, @username or chat ID, then add them to the CTV or block list. */
function AddUser({ label, action, run, done }: { label: string; action: (buyer: number) => Promise<unknown>; run: Run; done: () => void }) {
  const [found, setFound] = useState<Visitor[] | null>(null);
  const find = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const term = formValues(event.currentTarget).term?.trim();
    if (term) await run(async () => setFound((await get<{ rows: Visitor[] }>("/visitors" + query({ q: term }))).rows.slice(0, 8)));
  };
  return (
    <div className="dialog-box">
      <form className="filters" onSubmit={find}>
        <label className="search">
          <Icon name="search" />
          <input name="term" aria-label={label} placeholder="Nhập tên, username hoặc chat ID" />
        </label>
        <button>{label}</button>
      </form>
      {found && !found.length && <small>Không tìm thấy người dùng.</small>}
      {found?.map((row) => (
        <p key={row.buyer} className="visitor-row-actions">
          <strong>{handle(row)}</strong> <code>{row.buyer}</code>{" "}
          <button className="outline-button" onClick={() => run(() => action(row.buyer), "Đã thêm.", () => (setFound(null), done()))}>
            Thêm
          </button>
        </p>
      ))}
    </div>
  );
}

function VisitorList({ view }: { view: string }) {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const q = params.get("q") ?? "";
  const sort = params.get("sort") ?? "";
  const order = params.get("order") === "asc" ? "asc" : "desc";
  const page = Math.max(1, Number(params.get("page")) || 1);
  const [buyer, setBuyer] = useState(params.get("buyer") ?? "");
  const { data, error, status, reload } = useApi<{
    rows: Visitor[];
    more: boolean;
    counts: { vn: number; global: number };
    balance: number;
    usdt: number;
    selected: { buyer: number; name: string; username: string; balance: number; usdt: number } | null;
  }>("/visitors" + query({ q, view, page, sort, order: sort ? order : "", buyer: params.get("buyer") }));
  const { notice, setNotice, run } = useNotice();
  if (!data) return <Pending error={error} status={status} />;
  const info = LISTS[view];

  const importFile = async (file: File | undefined) => {
    if (!file) return;
    await run(async () => {
      let rows: unknown;
      try {
        rows = JSON.parse(await file.text());
      } catch {
        throw new Error("Tệp không phải JSON hợp lệ.");
      }
      const { added } = await post<{ added: number }>("/visitors/import", rows);
      setNotice({ text: `Đã thêm ${group(added)} người dùng mới; người đã có giữ nguyên.` });
    });
    reload();
  };
  const options = [...data.rows];
  if (data.selected && !options.some((row) => row.buyer === data.selected!.buyer)) options.unshift({ ...data.selected, spent: 0, blocked: false });
  const picker = (
    <label>
      Người mua{" "}
      <select name="buyer" required value={buyer} onChange={(event) => setBuyer(event.target.value)}>
        <option value="">Chọn người mua</option>
        {options.map((row) => (
          <option key={row.buyer} value={row.buyer}>
            {handle(row)} · {row.buyer} · {vnd(row.balance)} · {cents(row.usdt)}
          </option>
        ))}
      </select>
    </label>
  );
  const pick = (id: number) => {
    setBuyer(String(id));
    document.getElementById("adjust-wallet")?.scrollIntoView();
  };
  const to = (next: Record<string, string | number | null>) => "/visitors" + query({ q, view, sort, order: sort ? order : "", ...next });
  const search = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    navigate(to({ q: formValues(event.currentTarget).q, page: null }));
  };
  const controls = (
    <form className="filters" onSubmit={search} key={q}>
      <label className="search">
        <Icon name="search" />
        <input name="q" type="search" aria-label="Tìm người dùng" defaultValue={q} placeholder="Tìm theo tên hoặc chat ID, email, tài khoản, mã đơn" />
      </label>
      <button>Tìm</button>
      {view === "" && (
        <>
          <a className="outline-button" href={"/api/visitors/export" + query({ q, view })}>
            Xuất JSON
          </a>
          <label className="outline-button">
            Nhập JSON
            <input type="file" accept="application/json,.json" hidden onChange={(event) => importFile(event.target.files?.[0])} />
          </label>
        </>
      )}
      {q && (
        <Link className="quiet-link" to={"/visitors" + query({ view })}>
          Bỏ lọc
        </Link>
      )}
    </form>
  );
  const header = (label: string, column: string) => (
    <SortHeader label={label} column={column} sort={sort} order={order} to={(next, direction) => to({ sort: next, order: direction, page: null })} />
  );
  const empty = q ? "Không tìm thấy người dùng phù hợp." : view === "blocked" ? "Chưa chặn khách nào." : view === "ctv" ? "Chưa có cộng tác viên nào." : "Chưa có dữ liệu.";
  return (
    <>
      <section className="panel visitor-adjustment" id="adjust-wallet">
        <h2>{info.title}</h2>
        <p className="context">{info.intro}</p>
        <Notice notice={notice} />
        {view === "" && (
          <>
            <h3>Điều chỉnh ví người mua</h3>
            <WalletForm
              picker={picker}
              run={run}
              onDone={reload}
              extra={
                <button type="button" className="outline-button" onClick={reload}>
                  Làm mới danh sách
                </button>
              }
            />
          </>
        )}
        {info.add && (
          <AddUser
            label={info.add}
            run={run}
            done={reload}
            action={(id) => (view === "ctv" ? post(`/visitors/${id}/ctv`, { ctv: true }) : post(`/visitors/${id}/block`, { blocked: true }))}
          />
        )}
      </section>
      <Panel
        title={info.list}
        controls={controls}
        summary={
          view === "" && (
            <Metrics label="Tổng quan ví">
              <Metric label="Tổng số dư VND" value={<>{vnd(data.balance)}<small className="metric-note">{group(data.counts.vn)} khách bot Việt Nam</small></>} icon="deposit" tone="tone-green" />
              <Metric label="Tổng số dư USDT" value={<>{cents(data.usdt)}<small className="metric-note">{group(data.counts.global)} khách bot Global</small></>} icon="deposit" tone="tone-blue" />
            </Metrics>
          )
        }
      >
        <Table
          columns={[
            "#",
            header("Khách hàng", "name"),
            header("Chat ID", "buyer"),
            header("Thời gian chat", "seen"),
            "API key",
            header("Số dư VND", "balance"),
            header("Số dư USDT", "usdt"),
            header("Tiền mặc định", "currency"),
            "Hành động",
          ]}
          empty={empty}
          kind="visitors"
          rows={data.rows.map((row, index) => [
            (page - 1) * 40 + index + 1,
            <>
              <strong>{row.name || "Người dùng Telegram"}</strong>
              {row.username && <small>@{row.username}</small>}
              {view !== "ctv" && row.ctv && <Status text="CTV" tone="success" />}
              {view !== "blocked" && row.blocked && <Status text="Đã chặn" tone="attention" />}
            </>,
            <code>{row.buyer}</code>,
            dateLabel(row.seen ?? null),
            <div className="visitor-row-actions">
              <button className="outline-button" title="Xem API key" onClick={() => showKey(run, row.buyer, row.currency ?? "vnd", false, reload)}>
                Xem
              </button>
              {row.has_key && (
                <button className="secondary" title="Đổi API key" onClick={() => showKey(run, row.buyer, row.currency ?? "vnd", true, reload)}>
                  Đổi
                </button>
              )}
            </div>,
            <strong className="number">{vnd(row.balance)}</strong>,
            <span className="number">{cents(row.usdt)}</span>,
            (row.currency ?? "vnd").toUpperCase(),
            <div className="visitor-row-actions">
              {view === "" && (
                <button className="outline-button" onClick={() => pick(row.buyer)}>
                  Chọn
                </button>
              )}
              {view === "ctv" && (
                <button className="secondary" onClick={() => run(() => post(`/visitors/${row.buyer}/ctv`, { ctv: false }), "Đã gỡ cộng tác viên.", reload)}>
                  Gỡ cộng tác viên
                </button>
              )}
              {view === "blocked" && (
                <button className="secondary" onClick={() => run(() => post(`/visitors/${row.buyer}/block`, { blocked: false }), "Đã bỏ chặn.", reload)}>
                  Bỏ chặn
                </button>
              )}
              <Link to={`/visitors/${row.buyer}`}>Lịch sử ví</Link>
            </div>,
          ])}
        />
        <Pager page={page} more={data.more} to={(target) => to({ page: target })} />
      </Panel>
    </>
  );
}

function TopBuyers() {
  const [limit, setLimit] = useState(TOP_LIMITS[0]);
  const { data, error, status, reload } = useApi<{ rows: Visitor[]; revenue: number }>("/visitors" + query({ view: "top", limit }));
  if (!data) return <Pending error={error} status={status} />;
  const controls = (
    <div className="filters">
      <span>
        Tổng doanh thu: <strong className="number">{vnd(data.revenue)}</strong>
      </span>
      <label className="page-limit">
        Giới hạn{" "}
        <select value={limit} onChange={(event) => setLimit(Number(event.target.value))}>
          {TOP_LIMITS.map((size) => (
            <option key={size}>{size}</option>
          ))}
        </select>
      </label>
      <button type="button" className="outline-button" onClick={reload}>
        ↻ Làm mới
      </button>
    </div>
  );
  return (
    <Panel title="Top người mua" controls={controls}>
      <Table
        columns={["#", "Khách hàng", "Số đơn", "Tổng đã mua", "Số dư ví"]}
        empty="Chưa có khách nào mua hàng."
        kind="visitors-top"
        rows={data.rows.map((row, index) => [
          index + 1,
          <Link to={`/visitors/${row.buyer}`}>{handle(row)}</Link>,
          row.orders ?? 0,
          <strong className="number">{vnd(row.spent)}</strong>,
          <span className="number">{vnd(row.balance)}</span>,
        ])}
      />
    </Panel>
  );
}

function TopReferrers() {
  const [month, setMonth] = useState("");
  const { data, error, status, reload } = useApi<{
    month: string;
    total: number;
    rows: { buyer: number; name: string; username: string; invited: number; earned: number }[];
  }>("/visitors/referrers" + query({ month }));
  if (!data) return <Pending error={error} status={status} />;
  const controls = (
    <div className="filters">
      <span>
        Tổng lượt giới thiệu trong tháng: <strong className="number">{group(data.total)}</strong>
      </span>
      <label className="page-limit">
        Tháng <input type="month" value={month || data.month} onChange={(event) => setMonth(event.target.value)} />
      </label>
      <button type="button" className="outline-button" onClick={reload}>
        ↻ Làm mới
      </button>
    </div>
  );
  return (
    <Panel title="Top người giới thiệu" controls={controls}>
      <Table
        columns={["#", "Người giới thiệu", "Số lượng", "Tiền thưởng"]}
        empty="Chưa có lượt giới thiệu nào trong tháng này."
        kind="visitors-referrers"
        rows={data.rows.map((row, index) => [
          index + 1,
          <Link to={`/visitors/${row.buyer}`}>{handle(row)}</Link>,
          group(row.invited),
          <span className="number">{vnd(row.earned)}</span>,
        ])}
      />
    </Panel>
  );
}

export function VisitorDetail() {
  const { buyer = "" } = useParams();
  const { data, error, status, reload } = useApi<{
    buyer: number;
    name: string;
    username: string;
    balance: number;
    usdt: number;
    rate: number | null;
    blocked: boolean;
    ctv: boolean;
    promo: boolean;
    referrer: number | null;
    referrer_name: string;
    invited: number;
    history: { reference: string; delta: number; created: number; currency: string }[];
  }>(`/visitors/${buyer}`);
  const { notice, run } = useNotice();
  if (!data) return <Pending error={error} status={status} />;
  const ctv = () =>
    run(() => post(`/visitors/${buyer}/ctv`, { ctv: !data.ctv }), data.ctv ? "Đã bỏ CTV." : "Đã đánh dấu CTV: khách trả giá CTV.", reload);
  const promo = () =>
    run(
      () => post(`/visitors/${buyer}/promo`, { promo: !data.promo }),
      data.promo ? "Đã tắt: khách trả giá chưa khuyến mãi." : "Đã bật: khách hưởng giá khuyến mãi.",
      reload,
    );
  const block = () =>
    run(() => post(`/visitors/${buyer}/block`, { blocked: !data.blocked }), data.blocked ? "Đã bỏ chặn." : "Đã chặn khách khỏi bot.", reload);
  return (
    <>
      <Link className="back-link" to="/visitors">
        ← Người truy cập bot
      </Link>
      <PageHeading title="Điều chỉnh ví" />
      <Notice notice={notice} />
      <section className="panel">
        <Details
          items={[
            [
              "Người dùng Telegram",
              <>
                <strong>{data.name || (data.username ? "@" + data.username : data.buyer)}</strong>
                <small>{[data.name && data.username ? "@" + data.username : "", data.buyer].filter(Boolean).join(" · ")}</small>
              </>,
            ],
            ["Số dư hiện tại", vnd(data.balance)],
            [
              "Cộng tác viên",
              <>
                {data.ctv ? "CTV · trả giá CTV của các gói có giá CTV" : "Khách thường"}{" "}
                <button className="secondary" onClick={ctv}>
                  {data.ctv ? "Bỏ CTV" : "Đánh dấu CTV"}
                </button>
              </>,
            ],
            [
              "Hưởng giá khuyến mãi",
              <>
                {data.promo ? "Có · giảm giá và tặng thêm theo khuyến mãi của từng gói" : "Không · trả giá chưa khuyến mãi"}{" "}
                <button className="secondary" onClick={promo}>
                  {data.promo ? "Tắt" : "Bật"}
                </button>
              </>,
            ],
            [
              "Giới thiệu",
              <>
                {data.referrer ? <Link to={`/visitors/${data.referrer}`}>Được mời bởi {data.referrer_name || data.referrer}</Link> : "Tự vào bot"}
                <small>Đã mời {group(data.invited)} người</small>
              </>,
            ],
            ["Ví USDT · bot Global", cents(data.usdt)],
            [
              "Truy cập bot",
              <>
                {data.blocked ? "Đã chặn · bot bỏ qua mọi tin nhắn của khách này" : "Bình thường"}{" "}
                <button className="secondary" onClick={block}>
                  {data.blocked ? "Bỏ chặn" : "Chặn khỏi bot"}
                </button>
              </>,
            ],
          ]}
        />
        <nav className="related-tabs" aria-label="Hoạt động khách hàng">
          <Link className="outline-button" to={`/orders?buyer=${data.buyer}`}>
            Đơn hàng
          </Link>
        </nav>
      </section>
      <section className="panel">
        <h2>Cộng hoặc trừ tiền</h2>
        <WalletForm buyer={data.buyer} run={run} onDone={reload} />
      </section>
      <section>
        <h2 className="history-heading">Điều chỉnh gần đây</h2>
        <Table
          columns={["Thời gian", "Mã điều chỉnh", "Thay đổi số dư"]}
          empty="Chưa có điều chỉnh thủ công."
          kind="visitors"
          rows={data.history.map((entry) => [
            dateLabel(entry.created),
            <code>{entry.reference}</code>,
            (entry.delta > 0 ? "+" : "−") + (entry.currency === "usdt" ? cents(Math.abs(entry.delta)) : vnd(Math.abs(entry.delta))),
          ])}
        />
      </section>
    </>
  );
}
