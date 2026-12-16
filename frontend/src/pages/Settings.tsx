import type { FormEvent } from "react";
import { useSearchParams } from "react-router-dom";

import { post, put, useApi } from "../api";
import { Notice, PageHeading, Panel, Pending, Tabs, useNotice } from "../components/ui";
import { formValues } from "../format";

export function Settings() {
  const [params] = useSearchParams();
  const tab = params.get("tab") === "account" ? "account" : "";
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
          { to: "/settings?tab=account", label: "Tài khoản", current: tab === "account" },
        ]}
      />
      <Notice notice={notice ?? (data.error ? { text: data.error, error: true } : null)} />
      {tab === "account" ? (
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
