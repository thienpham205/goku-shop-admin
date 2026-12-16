import { type FormEvent, type ReactNode, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { post, query, useApi } from "../api";
import { Details, Icon, Metric, Metrics, Notice, PageHeading, Pager, Panel, Pending, Status, Table, Tabs, useNotice } from "../components/ui";
import { adjustmentReference, dateLabel, formValues, group, usdt, vnd } from "../format";

type Visitor = { buyer: number; name: string; username: string; balance: number; spent: number; blocked: boolean; ctv?: boolean };
type Preview = { amount: number; description: string; values: Record<string, string> };

const VIEWS: [string, string][] = [
  ["", "Tất cả"],
  ["top", "Top người mua"],
  ["blocked", "Danh sách chặn"],
];

/** Credit or debit a wallet; USDT and CNY amounts are converted first and need a confirmation. */
function WalletForm(props: { buyer?: number; picker?: ReactNode; rate: number | null; onDone: () => void; run: ReturnType<typeof useNotice>["run"] }) {
  const [reference, setReference] = useState(adjustmentReference);
  const [preview, setPreview] = useState<Preview | null>(null);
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
        done();
      }
    }, values.currency === "vnd" ? "Đã cập nhật số dư ví." : undefined);
  }

  if (preview) {
    const { values } = preview;
    const label = values.action === "credit" ? "Nạp ví" : "Trừ ví";
    const confirm = () =>
      props.run(
        () => post(`/visitors/${values.buyer}/wallet`, { action: values.action, amount: String(preview.amount), currency: "vnd", reference }),
        "Đã cập nhật số dư ví.",
        done,
      );
    return (
      <div className="edit adjustment-form">
        <Details
          items={[
            ["Người mua", values.buyer],
            ["Số tiền nhập", preview.description],
            [label, vnd(preview.amount)],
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
        Loại tiền{" "}
        <select name="currency" defaultValue="vnd">
          <option value="vnd">VND</option>
          <option value="usdt">USDT</option>
          <option value="cny">CNY → USDT</option>
        </select>
      </label>
      <label>
        Thao tác{" "}
        <select name="action" required defaultValue="">
          <option value="">Chọn thao tác</option>
          <option value="credit">Nạp vào ví</option>
          <option value="debit">Trừ khỏi ví</option>
        </select>
      </label>
      {props.picker}
      <label>
        Số tiền <input name="amount" inputMode="decimal" placeholder="Ví dụ: 100000 hoặc 12,5" maxLength={21} required />
      </label>
      <div className="conversion-rates">
        <p>Ví bot lưu số dư bằng VND, số USDT/CNY được quy đổi theo tỷ giá dưới đây.{props.rate ? " Mặc định lấy từ cấu hình Binance." : ""}</p>
        <label className="rate-cny">
          CNY cho 1 USDT <input name="cny_rate" inputMode="decimal" maxLength={21} />
        </label>
        <label>
          VND cho 1 USDT <input name="vnd_rate" inputMode="decimal" maxLength={21} defaultValue={props.rate ?? ""} />
        </label>
      </div>
      <div className="adjustment-buttons">
        <button>Lưu điều chỉnh</button>
      </div>
    </form>
  );
}

export function Visitors() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const view = VIEWS.some(([key]) => key === params.get("view")) ? params.get("view")! : "";
  const q = params.get("q") ?? "";
  const page = Math.max(1, Number(params.get("page")) || 1);
  const [buyer, setBuyer] = useState(params.get("buyer") ?? "");
  const { data, error, status, reload } = useApi<{
    rows: Visitor[];
    more: boolean;
    count: number;
    balance: number;
    rate: number | null;
    selected: { buyer: number; name: string; username: string; balance: number } | null;
  }>("/visitors" + query({ q, view, page, buyer: params.get("buyer") }));
  const { notice, setNotice, run } = useNotice();
  if (!data) return <Pending error={error} status={status} />;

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
            {row.username ? "@" + row.username : row.name} · {row.buyer} · {vnd(row.balance)}
          </option>
        ))}
      </select>
    </label>
  );
  const pick = (id: number) => {
    setBuyer(String(id));
    document.getElementById("adjust-wallet")?.scrollIntoView();
  };
  const search = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    navigate("/visitors" + query({ q: formValues(event.currentTarget).q, view }));
  };
  const controls = (
    <form className="filters" onSubmit={search} key={q}>
      <label className="search">
        <Icon name="search" />
        <input name="q" aria-label="Tìm người dùng" defaultValue={q} placeholder="Tìm tên, @username, Telegram ID, email, tài khoản hoặc mã đơn" />
      </label>
      <button>Tìm</button>
      <a className="outline-button" href={"/api/visitors/export" + query({ q, view })}>
        Xuất JSON
      </a>
      <label className="outline-button">
        Nhập JSON
        <input type="file" accept="application/json,.json" hidden onChange={(event) => importFile(event.target.files?.[0])} />
      </label>
      {q && (
        <Link className="quiet-link" to="/visitors">
          Bỏ lọc
        </Link>
      )}
    </form>
  );
  const rateNote = data.rate ? `Tỷ giá ${vnd(data.rate)}/USDT` : "Đặt tỷ giá trong Cấu hình bot › Binance";
  const empty = q ? "Không tìm thấy người dùng phù hợp." : view === "top" ? "Chưa có khách nào mua hàng." : view === "blocked" ? "Chưa chặn khách nào." : "Chưa có người dùng trên trang này.";
  return (
    <>
      <PageHeading title="Người truy cập bot" />
      <section className="panel visitor-adjustment" id="adjust-wallet">
        <h2>Điều chỉnh ví người mua</h2>
        <Notice notice={notice} />
        <WalletForm picker={picker} rate={data.rate} run={run} onDone={reload} />
      </section>
      <Panel
        title="Danh sách người truy cập"
        controls={controls}
        summary={
          <>
            <Tabs label="Nhóm khách" items={VIEWS.map(([key, label]) => ({ to: "/visitors" + query({ view: key }), label, current: key === view }))} />
            <Metrics label="Tổng quan ví">
              <Metric label="Tổng số dư VND" value={vnd(data.balance)} icon="deposit" tone="tone-green" />
              <Metric label={`Quy đổi USDT · ${rateNote}`} value={usdt(data.balance, data.rate)} icon="deposit" tone="tone-blue" />
              <Metric label="Người dùng đã tương tác" value={group(data.count)} icon="person" tone="tone-gold" />
            </Metrics>
          </>
        }
      >
        <Table
          columns={["Khách hàng", "Chat ID", "Số dư VND" + (view === "top" ? "" : " ↓"), "Số dư USDT", "Đã mua" + (view === "top" ? " ↓" : ""), "Thao tác"]}
          empty={empty}
          kind="visitors"
          rows={data.rows.map((row) => [
            <>
              <strong>{row.name || "Người dùng Telegram"}</strong>
              {row.username && <small>@{row.username}</small>}
              {row.ctv && <Status text="CTV" tone="success" />}
              {row.blocked && <Status text="Đã chặn" tone="attention" />}
            </>,
            <code>{row.buyer}</code>,
            <strong className="number">{vnd(row.balance)}</strong>,
            <span className="number">{usdt(row.balance, data.rate)}</span>,
            <span className="number">{vnd(row.spent)}</span>,
            <div className="visitor-row-actions">
              <button className="outline-button" onClick={() => pick(row.buyer)}>
                Chọn
              </button>
              <Link to={`/visitors/${row.buyer}`}>Lịch sử ví</Link>
              {view === "blocked" && (
                <button className="secondary" onClick={() => run(() => post(`/visitors/${row.buyer}/block`, { blocked: false }), "Đã bỏ chặn.", reload)}>
                  Bỏ chặn
                </button>
              )}
            </div>,
          ])}
        />
        <Pager page={page} more={data.more} to={(target) => "/visitors" + query({ q, view, page: target })} />
      </Panel>
    </>
  );
}

export function VisitorDetail() {
  const { buyer = "" } = useParams();
  const { data, error, status, reload } = useApi<{
    buyer: number;
    name: string;
    username: string;
    balance: number;
    rate: number | null;
    blocked: boolean;
    ctv: boolean;
    referrer: number | null;
    referrer_name: string;
    invited: number;
    history: { reference: string; delta: number; created: number }[];
  }>(`/visitors/${buyer}`);
  const { notice, run } = useNotice();
  if (!data) return <Pending error={error} status={status} />;
  const ctv = () =>
    run(() => post(`/visitors/${buyer}/ctv`, { ctv: !data.ctv }), data.ctv ? "Đã bỏ CTV." : "Đã đánh dấu CTV: khách trả giá CTV.", reload);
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
              "Giới thiệu",
              <>
                {data.referrer ? <Link to={`/visitors/${data.referrer}`}>Được mời bởi {data.referrer_name || data.referrer}</Link> : "Tự vào bot"}
                <small>Đã mời {group(data.invited)} người</small>
              </>,
            ],
            ["Quy đổi USDT", usdt(data.balance, data.rate)],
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
        <WalletForm buyer={data.buyer} rate={data.rate} run={run} onDone={reload} />
      </section>
      <section>
        <h2 className="history-heading">Điều chỉnh gần đây</h2>
        <Table
          columns={["Thời gian", "Mã điều chỉnh", "Thay đổi số dư"]}
          empty="Chưa có điều chỉnh thủ công."
          kind="visitors"
          rows={data.history.map((entry) => [dateLabel(entry.created), <code>{entry.reference}</code>, (entry.delta > 0 ? "+" : "−") + vnd(Math.abs(entry.delta))])}
        />
      </section>
    </>
  );
}
