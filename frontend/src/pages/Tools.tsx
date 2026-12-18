import type { FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { query, useApi } from "../api";
import { Customer, Metric, Metrics, PageHeading, Panel, Pending, Table, Tabs } from "../components/ui";
import { dateLabel, formValues, optionalVnd, usdt, vnd } from "../format";

export function Tools() {
  const [params] = useSearchParams();
  const tab = params.get("tab") === "refunds" ? "refunds" : "";
  return (
    <>
      <PageHeading title="Tool">Công cụ tra cứu tài sản và hoàn tiền của cửa hàng.</PageHeading>
      <Tabs
        label="Tool"
        items={[
          { to: "/tools", label: "Tổng tài sản", current: tab === "" },
          {
            to: "/tools?tab=refunds",
            label: "Refund Finder",
            current: tab === "refunds",
          },
        ]}
      />
      {tab === "refunds" ? <Refunds /> : <Assets />}
    </>
  );
}

function Assets() {
  const { data, error, status, reload } = useApi<{
    market: number;
    wallets: number;
    owed: number;
    owed_count: number;
    net: number;
    rate: number | null;
    revenue_day: number;
    revenue_month: number;
    profit_month: number;
    history: {
      day: string;
      market: number;
      wallets: number;
      owed: number;
      net: number | null;
    }[];
  }>("/tools/assets");
  if (!data) return <Pending error={error} status={status} />;
  return (
    <Panel
      title="Tổng tài sản"
      controls={
        <button className="outline-button" onClick={reload}>
          Làm mới dữ liệu
        </button>
      }
      summary={
        <>
          <Metrics label="Tài sản cửa hàng">
            <Metric label="Số dư ví chợ" value={vnd(data.market)} icon="deposit" tone="tone-green" />
            <Metric label="Tiền trong ví khách" value={vnd(data.wallets)} icon="person" tone="tone-gold" />
            <Metric label={`Giá vốn ${data.owed_count} đơn chưa giao`} value={vnd(data.owed)} icon="clock" tone="tone-blue" />
            <Metric label="Tài sản ròng" value={vnd(data.net)} icon="chart" tone="tone-green" />
            <Metric
              label={data.rate ? `Quy đổi tham khảo · ${vnd(data.rate)}/USDT` : "Quy đổi USDT · chưa đặt tỷ giá"}
              value={usdt(data.net, data.rate)}
              icon="deposit"
              tone="tone-blue"
            />
          </Metrics>
          <Metrics label="Doanh thu">
            <Metric label="Doanh thu hôm nay" value={vnd(data.revenue_day)} icon="receipt" tone="tone-blue" />
            <Metric label="Doanh thu tháng này" value={vnd(data.revenue_month)} icon="chart" tone="tone-green" />
            <Metric label="Lợi nhuận tháng này" value={vnd(data.profit_month)} icon="stock" tone="tone-gold" />
          </Metrics>
        </>
      }
    >
      <p className="context">
        Tài sản ròng = số dư ví chợ − tiền khách đang giữ trong ví − giá vốn các đơn đã thu tiền nhưng chưa giao. Số âm nghĩa là cần nạp thêm ví chợ.
      </p>
      <h3>Lịch sử theo ngày</h3>
      <p className="context">Mỗi ngày giữ số liệu của lần mở trang này gần nhất; ngày không ai mở trang sẽ không có dòng.</p>
      <Table
        columns={["Ngày", "Số dư nhập hàng", "Ví khách", "Giá vốn chưa giao", "Tài sản ròng"]}
        empty="Chưa có số liệu ngày nào."
        kind="assets"
        rows={data.history.map((row) => [
          row.day.split("-").reverse().join("/"),
          vnd(row.market),
          vnd(row.wallets),
          vnd(row.owed),
          <strong className="number">{optionalVnd(row.net)}</strong>,
        ])}
      />
    </Panel>
  );
}

function Refunds() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const q = params.get("q") ?? "";
  const { data, error, status } = useApi<
    {
      created: number;
      order: string;
      title: string;
      amount: number;
      label: string;
      customer: {
        buyer: number;
        name: string;
        username: string;
        known: boolean;
      };
    }[]
  >("/tools/refunds" + query({ q }));
  if (!data) return <Pending error={error} status={status} />;
  const search = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    navigate("/tools" + query({ tab: "refunds", q: formValues(event.currentTarget).q }));
  };
  return (
    <Panel
      title="Refund Finder"
      controls={
        <form className="filters" onSubmit={search} key={q}>
          <label className="search">
            <input name="q" aria-label="Tìm hoàn tiền" defaultValue={q} placeholder="Mã đơn, sản phẩm, khách hoặc Telegram ID" />
          </label>
          <button>Tìm</button>
        </form>
      }
      summary={
        <Metrics label="Hoàn tiền">
          <Metric label="Lượt hoàn hiển thị" value={data.length} icon="receipt" tone="tone-blue" />
          <Metric label="Tổng tiền đã hoàn vào ví" value={vnd(data.reduce((total, row) => total + row.amount, 0))} icon="deposit" tone="tone-gold" />
        </Metrics>
      }
    >
      <p className="context">
        Mọi khoản bot hoàn vào ví khách: đơn bị hủy, nguồn hàng từ chối, chuyển khoản sai số tiền hoặc trễ hạn. Hiện tối đa 200 khoản gần nhất.
      </p>
      <Table
        columns={["Thời gian", "Đơn hàng", "Khách hàng", "Đã hoàn"]}
        empty="Không có khoản hoàn tiền phù hợp."
        kind="refunds"
        rows={data.map((row) => [
          dateLabel(row.created),
          <>
            <Link className="record-link" to={`/orders/${row.order}`}>
              <code>{row.order}</code>
            </Link>
            <small>{row.title}</small>
          </>,
          <Customer customer={row.customer} />,
          <strong className="number">{row.label}</strong>,
        ])}
      />
    </Panel>
  );
}
