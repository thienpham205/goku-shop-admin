import type { FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { query, useApi } from "../api";
import { Metric, Metrics, PageHeading, Panel, Pending, Table } from "../components/ui";
import { formValues, vnd } from "../format";

type Point = { label: string; revenue: number; profit: number; orders: number };
type Measure = "revenue" | "profit" | "orders";

const MODES = {
  day: "Theo ngày (trong tháng)",
  month: "Theo tháng (trong năm)",
};
const MEASURES: Record<Measure, string> = {
  revenue: "Doanh thu",
  profit: "Lợi nhuận",
  orders: "Số đơn",
};
const CHARTS = { line: "Biểu đồ đường", bar: "Biểu đồ cột" };

function Chart({ labels, values, kind, money }: { labels: string[]; values: number[]; kind: string; money: boolean }) {
  const [width, height, left, right, top, bottom] = [960, 340, 118, 24, 22, 44];
  const plotW = width - left - right;
  const plotH = height - top - bottom;
  const peak = Math.max(...values, 0) || 1;
  const step = kind === "line" ? plotW / Math.max(values.length - 1, 1) : plotW / values.length;
  const format = money ? vnd : String;
  const every = Math.max(1, Math.ceil(labels.length / 10));
  const points = values.map((value, index) => ({
    x: left + (kind === "line" ? index * step : index * step + step / 2),
    y: top + plotH - (plotH * value) / peak,
    tip: `${labels[index]}: ${format(value)}`,
  }));
  return (
    <svg className="chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Biểu đồ">
      {[0, 1, 2, 3, 4].map((index) => {
        const y = top + plotH - (plotH * index) / 4;
        return (
          <g key={index}>
            <line className="chart-grid" x1={left} x2={width - right} y1={y} y2={y} />
            <text className="chart-axis" x={left - 12} y={y + 5} textAnchor="end">
              {format(Math.round((peak * index) / 4))}
            </text>
          </g>
        );
      })}
      {kind === "bar" &&
        points.map((point, index) => (
          <rect key={index} className="chart-bar" x={point.x - step * 0.32} y={point.y} width={step * 0.64} height={top + plotH - point.y}>
            <title>{point.tip}</title>
          </rect>
        ))}
      {kind === "line" && (
        <>
          <polyline className="chart-line" points={points.map((point) => `${point.x},${point.y}`).join(" ")} />
          {points.map((point, index) => (
            <circle key={index} className="chart-dot" cx={point.x} cy={point.y} r={6}>
              <title>{point.tip}</title>
            </circle>
          ))}
        </>
      )}
      {points.map(
        (point, index) =>
          (index % every === 0 || index === labels.length - 1) && (
            <text key={`label-${index}`} className="chart-axis" x={point.x} y={height - 14} textAnchor="middle">
              {labels[index]}
            </text>
          ),
      )}
    </svg>
  );
}

function Select({ name, options, value }: { name: string; options: Record<string, string>; value: string }) {
  return (
    <select name={name} defaultValue={value}>
      {Object.entries(options).map(([key, label]) => (
        <option key={key} value={key}>
          {label}
        </option>
      ))}
    </select>
  );
}

export function Revenue() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const mode = params.get("mode") === "month" ? "month" : "day";
  const measure: Measure = params.get("metric") === "profit" || params.get("metric") === "orders" ? (params.get("metric") as Measure) : "revenue";
  const chart = params.get("chart") === "bar" ? "bar" : "line";
  const { data, error, status, reload } = useApi<{
    mode: string;
    month: string;
    period: string;
    points: Point[];
    lifetime: number;
    revenue: number;
    profit: number;
    orders: number;
    products: {
      title: string;
      revenue: number;
      profit: number;
      orders: number;
    }[];
  }>("/revenue" + query({ mode, month: params.get("month") }));
  if (!data) return <Pending error={error} status={status} />;

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    navigate("/revenue" + query(formValues(event.currentTarget)));
  };
  const controls = (
    <form className="filters chart-filters" onSubmit={submit} key={params.toString()}>
      <label>
        Chế độ xem <Select name="mode" options={MODES} value={mode} />
      </label>
      <label>
        Chỉ số <Select name="metric" options={MEASURES} value={measure} />
      </label>
      <label>
        Chọn tháng <input type="month" name="month" defaultValue={data.month} />
      </label>
      <label>
        Kiểu biểu đồ <Select name="chart" options={CHARTS} value={chart} />
      </label>
      <button>Xem</button>
      <button type="button" className="outline-button" onClick={reload}>
        Làm mới
      </button>
    </form>
  );
  return (
    <>
      <PageHeading title="Doanh thu">
        Tổng doanh thu: <strong>{vnd(data.lifetime)}</strong>
      </PageHeading>
      <Metrics label="Tổng quan doanh thu">
        <Metric label="Tổng doanh thu (mọi thời điểm)" value={vnd(data.lifetime)} icon="chart" tone="tone-green" />
        <Metric label={`Doanh thu ${data.period}`} value={vnd(data.revenue)} icon="receipt" tone="tone-blue" />
        <Metric label={`Lợi nhuận ${data.period}`} value={vnd(data.profit)} icon="stock" tone="tone-gold" />
        <Metric label={`Số đơn ${data.period}`} value={data.orders} icon="receipt" tone="tone-green" />
      </Metrics>
      <Panel title="Biểu đồ doanh thu" controls={controls}>
        <p className="context">
          {MEASURES[measure]} {data.period} · tính trên đơn đã nhận tiền và chưa hoàn ví, theo thời điểm thanh toán (GMT+7).
        </p>
        <Chart labels={data.points.map((point) => point.label)} values={data.points.map((point) => point[measure])} kind={chart} money={measure !== "orders"} />
        <Table
          columns={["Thời gian", "Doanh thu", "Lợi nhuận", "Số đơn"]}
          empty={`Chưa có đơn đã thu tiền trong ${data.period}.`}
          kind="revenue"
          rows={data.points
            .filter((point) => point.orders)
            .map((point) => [point.label, <span className="number">{vnd(point.revenue)}</span>, <span className="number">{vnd(point.profit)}</span>, point.orders])}
        />
      </Panel>
      <Panel title={`Doanh thu theo sản phẩm ${data.period}`}>
        <Table
          columns={["Sản phẩm", "Doanh thu", "Lợi nhuận", "Số đơn"]}
          empty={`Chưa có đơn đã thu tiền trong ${data.period}.`}
          kind="revenue"
          rows={data.products.map((row) => [
            row.title,
            <span className="number">{vnd(row.revenue)}</span>,
            <span className="number">{vnd(row.profit)}</span>,
            row.orders,
          ])}
        />
      </Panel>
    </>
  );
}
