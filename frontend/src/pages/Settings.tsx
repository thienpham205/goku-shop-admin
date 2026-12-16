import type { FormEvent } from "react";
import { useSearchParams } from "react-router-dom";

import { post, put, useApi } from "../api";
import { Customer, Notice, PageHeading, Panel, Pending, Table, Tabs, useNotice } from "../components/ui";
import { formValues, group, vnd } from "../format";
import { Security } from "./Security";

type Sales = {
  topup_bonus_percent: string;
  topup_bonus_min: string;
  topup_bonus_until: string;
  referral_percent: string;
  restock_notice: boolean;
  bot_username: string;
  referrers: {
    buyer: number;
    name: string;
    username: string;
    invited: number;
    earned: number;
  }[];
};

/** Wallet top-up promotion, referral reward and new-stock alerts, which the bot reads as it goes. */
function SalesSettings({ run }: { run: ReturnType<typeof useNotice>["run"] }) {
  const { data, error, status, reload } = useApi<Sales>("/settings/sales");
  if (!data) return <Pending error={error} status={status} />;
  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const values = formValues(event.currentTarget);
    run(
      () =>
        put("/settings/sales", {
          ...values,
          restock_notice: values.restock_notice === "on",
        }),
      "Đã lưu. Bot áp dụng ngay.",
      reload,
    );
  };
  return (
    <>
      <Panel title="Khuyến mãi và giới thiệu">
        <form className="config-form" onSubmit={save} key={JSON.stringify(data)}>
          <label>
            Tặng thêm khi nạp ví (%){" "}
            <input name="topup_bonus_percent" inputMode="numeric" maxLength={3} defaultValue={data.topup_bonus_percent} placeholder="0 = tắt" />
            <small>Khách nạp từ mức tối thiểu trở lên được cộng thêm phần trăm này vào ví, ghi là Thưởng.</small>
          </label>
          <label>
            Mức nạp tối thiểu (VND){" "}
            <input name="topup_bonus_min" inputMode="numeric" maxLength={13} defaultValue={data.topup_bonus_min} placeholder="Ví dụ: 200000" />
          </label>
          <label>
            Khuyến mãi đến hết ngày <input type="date" name="topup_bonus_until" defaultValue={data.topup_bonus_until} />
            <small>Để trống để không hết hạn.</small>
          </label>
          <label>
            Thưởng người giới thiệu (% đơn đầu tiên){" "}
            <input name="referral_percent" inputMode="numeric" maxLength={3} defaultValue={data.referral_percent} placeholder="0 = tắt" />
            <small>
              Khách lấy link giới thiệu ở Hồ sơ trong bot
              {data.bot_username ? ` (dạng t.me/${data.bot_username}?start=ref<ID>)` : ""}. Khi người được mời có đơn đầu tiên giao xong, người mời
              được cộng phần trăm giá trị đơn vào ví, một lần.
            </small>
          </label>
          <label className="config-checkbox">
            <input type="checkbox" name="restock_notice" defaultChecked={data.restock_notice} />{" "}
            <span>
              <strong>Báo khách khi có hàng mới</strong>
              <small>Khi gói tự nhập hoặc gói lấy từ chợ có hàng trở lại, bot gửi một tin cho mọi khách (trừ khách bị chặn).</small>
            </span>
          </label>
          <div>
            <button>Lưu</button>
          </div>
        </form>
      </Panel>
      <Panel title="Top người giới thiệu">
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
    </>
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
        <SalesSettings run={run} />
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
      ) : !data.available ? (
        <Panel title="Thông báo">
          <p>Chưa tìm thấy tệp cấu hình bot.</p>
        </Panel>
      ) : (
        <Panel title="Thông báo">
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
    </>
  );
}
