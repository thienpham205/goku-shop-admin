import { type FormEvent, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { post, put, useApi } from "../api";
import { Customer, Notice, PageHeading, Panel, Pending, Table, Tabs, useNotice } from "../components/ui";
import { formValues, group, vnd } from "../format";
import { Security } from "./Security";

type Sales = {
  restock_notice: boolean;
  market_notice: boolean;
  bot_username: string;
  referrers: {
    buyer: number;
    name: string;
    username: string;
    invited: number;
    earned: number;
  }[];
};

const STOCK_NOTICES: ["restock_notice" | "market_notice", string, string][] = [
  ["restock_notice", "Thông báo khi thêm hàng mới", "Khi bật, bot gửi thông báo đến người mua khi bạn thêm hàng mới vào kho sản phẩm."],
  [
    "market_notice",
    "Thông báo thêm hàng từ chợ",
    "Khi bật, bot tự gửi thông báo đến người mua khi seller gốc trên chợ hoặc Nguồn hàng thêm hàng vào sản phẩm bạn đã lấy về. Mỗi gói của Nguồn hàng báo tối đa 30 phút một lần.",
  ],
];

/** Which new stock the bot tells buyers about; each switch saves at once. */
function StockNotices({ run }: { run: ReturnType<typeof useNotice>["run"] }) {
  const { data, error, status, reload } = useApi<Sales>("/settings/sales");
  const [saving, setSaving] = useState(false);
  if (!data) return <Pending error={error} status={status} />;
  return (
    <Panel title="Thông báo cho người mua">
      <div className="config-form">
        {STOCK_NOTICES.map(([key, label, help]) => (
          <label key={key} className="switch-row">
            <span>
              {label}
              <small>{help}</small>
            </span>
            <input
              type="checkbox"
              role="switch"
              checked={data[key]}
              disabled={saving}
              onChange={async (event) => {
                const on = event.target.checked;
                setSaving(true);
                await run(() => put("/settings/sales", { [key]: on }), on ? "Đã bật. Bot áp dụng ngay." : "Đã tắt. Bot áp dụng ngay.", reload);
                setSaving(false);
              }}
            />
          </label>
        ))}
      </div>
    </Panel>
  );
}

/** The customers who invited the most; promotions live on the Products page. */
function SalesSettings() {
  const { data, error, status } = useApi<Sales>("/settings/sales");
  if (!data) return <Pending error={error} status={status} />;
  return (
    <Panel title="Top người giới thiệu">
      <p className="context">
        Khuyến mãi ví và Affiliate (thưởng người giới thiệu) đặt ở trang <Link to="/">Sản phẩm</Link>.
      </p>
      <Table
        columns={["Khách hàng", "Đã mời", "Đã nhận thưởng"]}
        empty="Chưa có ai mời được khách."
        kind="referrers"
        rows={data.referrers.map((row) => [
          <Customer
            customer={{
              buyer: row.buyer,
              name: row.name,
              username: row.username,
              known: true,
            }}
          />,
          group(row.invited),
          vnd(row.earned),
        ])}
      />
    </Panel>
  );
}

export function Settings() {
  const [params] = useSearchParams();
  const tab = ["account", "sales"].includes(params.get("tab") ?? "") ? params.get("tab") : "";
  const { data, error, status, reload } = useApi<{
    username: string;
    available: boolean;
    error: string;
    switches: { key: string; label: string; help: string; on: boolean }[];
  }>("/settings");
  const { notice, run } = useNotice();
  if (!data) return <Pending error={error} status={status} />;

  const saveSwitches = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const values = Object.fromEntries(data.switches.map((item) => [item.key, form.has(item.key)]));
    run(() => put("/settings/notifications", { values }), "Đã lưu cài đặt. Bot đang chạy sẽ đọc cấu hình mới ở chu kỳ tiếp theo.", reload);
  };
  const changePassword = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    run(() => post("/settings/password", formValues(form)), "Đã đổi mật khẩu. Các phiên đăng nhập khác đã bị đăng xuất.", () => form.reset());
  };

  return (
    <>
      <PageHeading title="Cài đặt">Quản lý các tùy chọn chung cho tài khoản của bạn.</PageHeading>
      <Tabs
        label="Cài đặt"
        items={[
          { to: "/settings", label: "Cài đặt chung", current: tab === "" },
          {
            to: "/settings?tab=sales",
            label: "Bán hàng",
            current: tab === "sales",
          },
          {
            to: "/settings?tab=account",
            label: "Tài khoản",
            current: tab === "account",
          },
        ]}
      />
      <Notice notice={notice ?? (data.error ? { text: data.error, error: true } : null)} />
      {tab === "sales" ? (
        <SalesSettings />
      ) : tab === "account" ? (
        <>
          <Panel title="Đổi mật khẩu">
            <p className="context">
              Đăng nhập với tên <strong>{data.username}</strong>.
            </p>
            <form className="config-form" onSubmit={changePassword}>
              <label>
                Mật khẩu hiện tại <input type="password" name="current" autoComplete="current-password" maxLength={256} required />
              </label>
              <label>
                Mật khẩu mới <input type="password" name="password" autoComplete="new-password" minLength={8} maxLength={256} required />
              </label>
              <label>
                Nhập lại mật khẩu mới <input type="password" name="confirm" autoComplete="new-password" minLength={8} maxLength={256} required />
              </label>
              <div>
                <button>Đổi mật khẩu</button>
              </div>
            </form>
          </Panel>
          <Security />
        </>
      ) : (
        <>
          {!data.available ? (
            <Panel title="Thông báo">
              <p>Chưa tìm thấy tệp cấu hình bot.</p>
            </Panel>
          ) : (
            <Panel title="Thông báo cho quản trị viên">
              <p className="context">
                Chọn loại thông báo bot nhắn Telegram cho quản trị viên. Mặc định bật tất cả. Bot gửi tới các Telegram ID trong Cấu hình bot › Telegram › Tùy
                chọn nâng cao.
              </p>
              <form className="config-form" onSubmit={saveSwitches} key={JSON.stringify(data.switches)}>
                {data.switches.map((item) => (
                  <label key={item.key} className="config-checkbox">
                    <input type="checkbox" name={item.key} defaultChecked={item.on} />{" "}
                    <span>
                      <strong>{item.label}</strong>
                      <small>{item.help}</small>
                    </span>
                  </label>
                ))}
                <div>
                  <button>Lưu cài đặt</button>
                </div>
              </form>
            </Panel>
          )}
          <StockNotices run={run} />
        </>
      )}
    </>
  );
}
