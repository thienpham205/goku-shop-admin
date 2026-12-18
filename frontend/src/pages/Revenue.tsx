import type { FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { query, useApi } from "../api";
import { Metric, Metrics, PageHeading, Panel, Pending, Table } from "../components/ui";
import { formValues, vnd } from "../format";

type Point = { label: string; revenue: number; profit: number; orders: number; sold: number };
type Measure = "revenue" | "profit" | "sold";

const MODES = {
  day: "Theo ngày (trong tháng)",
  month: "Theo tháng",
  "product-day": "Theo sản phẩm (ngày)",
  "product-month": "Theo sản phẩm (tháng)",
};
const MEASURES: Record<Measure, string> = {
  revenue: "Doanh thu",
  profit: "Lợi nhuận",
  sold: "Số lượng bán",
};
const CHARTS = { line: "Biểu đồ đường", bar: "Biểu đồ cột", pie: "Biểu đồ tròn" };

const PIE_COLORS = ["#ffe600", "#e10600", "#1f3cff", "#0a7a2f", "#ff7a00", "#8a2be2", "#00a3a3", "#555"];

/** A pie of the biggest values, the rest as "Khác", with its legend. */
function Pie({ labels, values, money }: { labels: string[]; values: number[]; money: boolean }) {
  const format = money ? vnd : String;
  const pairs = labels.map((label, index) => [label, Math.max(0, values[index])] as const).filter(([, value]) => value > 0).sort((a, b) => b[1] - a[1]);
  const slices = pairs.length > 8 ? [...pairs.slice(0, 7), ["Khác", pairs.slice(7).reduce((sum, [, value]) => sum + value, 0)] as const] : pairs;
  const total = slices.reduce((sum, [, value]) => sum + value, 0);
  if (!total) return <p className="context">Chưa có dữ liệu để vẽ biểu đồ tròn.</p>;
  let angle = -Math.PI / 2;
  return (
    <div className="pie-chart">
      <svg viewBox="-110 -110 220 220" role="img" aria-label="Biểu đồ tròn">
        {slices.map(([label, value], index) => {
          const start = angle;
          angle += (value / total) * Math.PI * 2;
          const large = angle - start > Math.PI ? 1 : 0;
          const d =
            slices.length === 1
              ? "M 0 -100 A 100 100 0 1 1 -0.01 -100 Z"
              : `M 0 0 L ${100 * Math.cos(start)} ${100 * Math.sin(start)} A 100 100 0 ${large} 1 ${100 * Math.cos(angle)} ${100 * Math.sin(angle)} Z`;
          return (
            <path key={label} d={d} fill={PIE_COLORS[index % PIE_COLORS.length]} stroke="#000" strokeWidth={2}>
              <title>{`${label}: ${format(value)}`}</title>
            </path>
          );
        })}
      </svg>
      <ul>
        {slices.map(([label, value], index) => (
          <li key={label}>
            <span className="pie-swatch" style={{ background: PIE_COLORS[index % PIE_COLORS.length] }} /> {label} · {format(value)} ({((value * 100) / total).toFixed(1)}%)
          </li>
        ))}
      </ul>
    </div>
  );
}

export function Chart({ labels, values, kind, money }: { labels: string[]; values: number[]; kind: string; money: boolean }) {
  if (kind === "pie") return <Pie labels={labels} values={values} money={money} />;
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

export function Select({ name, options, value }: { name: string; options: Record<string, string>; value: string }) {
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
  const view = params.get("mode") && params.get("mode")! in MODES ? (params.get("mode") as keyof typeof MODES) : "day";
  const measure: Measure = params.get("metric") === "profit" || params.get("metric") === "sold" ? (params.get("metric") as Measure) : "revenue";
  const byProduct = view.startsWith("product");
  const chart = params.get("chart") && params.get("chart")! in CHARTS ? params.get("chart")! : "line";
  const { data, error, status, reload } = useApi<{
    month: string;
    period: string;
    points: Point[];
    products: (Point & { title: string })[];
    lifetime: number;
    market_profit: number;
  }>("/revenue" + query({ mode: view === "month" || view === "product-month" ? "month" : "day", month: params.get("month") }));
  if (!data) return <Pending error={error} status={status} />;

  const series = byProduct ? data.products.map((row) => ({ ...row, label: row.title })) : data.points;
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    navigate("/revenue" + query(formValues(event.currentTarget)));
  };
  const controls = (
    <button type="button" className="outline-button" onClick={reload}>
      Làm mới
    </button>
  );
  const money = measure !== "sold";
  return (
    <>
      <PageHeading title="Doanh thu">
        Tổng doanh thu: <strong>{vnd(data.lifetime)}</strong>
      </PageHeading>
      <Metrics label="Tổng quan doanh thu">
        <Metric label="Tổng doanh thu" value={vnd(data.lifetime)} icon="chart" tone="tone-green" />
        <Metric
          label="Lợi nhuận từ chợ"
          value={<>{vnd(data.market_profit)}<small className="metric-note">Chênh lệch mua/bán trên chợ trong kỳ ({data.period}).</small></>}
          icon="stock"
          tone="tone-blue"
        />
      </Metrics>
      <Panel title="Biểu đồ doanh thu" controls={controls}>
        <form className="filters chart-filters" onSubmit={submit} key={params.toString()}>
          <label>
            Chế độ xem <Select name="mode" options={MODES} value={view} />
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
        </form>
        <p className="context">
          {MEASURES[measure]} {byProduct ? "theo sản phẩm " : ""}
          {data.period} · tính trên đơn đã nhận tiền và chưa hoàn ví, theo thời điểm thanh toán (GMT+7).
        </p>
        <Chart labels={series.map((point) => point.label)} values={series.map((point) => point[measure])} kind={chart} money={money} />
        <h3>Chi tiết</h3>
        <Table
          columns={[byProduct ? "Sản phẩm" : "Thời gian", "Doanh thu", "Lợi nhuận", "Số lượng bán", "Số đơn"]}
          empty={`Chưa có đơn đã thu tiền trong ${data.period}.`}
          kind="revenue"
          rows={series
            .filter((point) => point.orders)
            .map((point) => [
              point.label,
              <span className="number">{vnd(point.revenue)}</span>,
              <span className="number">{vnd(point.profit)}</span>,
              point.sold,
              point.orders,
            ])}
        />
      </Panel>
    </>
  );
}
