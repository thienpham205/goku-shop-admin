import { type FormEvent, useState } from "react";

import { post, request, useApi } from "../api";
import { Notice, PageHeading, Panel, Pending, Status, Table, useNotice } from "../components/ui";
import { dateLabel, formValues } from "../format";

type Device = {
  id: string;
  current: boolean;
  created: number;
  seen: number;
  agent: string;
};

const BROWSERS: [RegExp, string][] = [
  [/Edg\//, "Edge"],
  [/OPR\//, "Opera"],
  [/Chrome\//, "Chrome"],
  [/Firefox\//, "Firefox"],
  [/Safari\//, "Safari"],
];
const SYSTEMS: [RegExp, string][] = [
  [/Android/, "Android"],
  [/iPhone|iPad/, "iOS"],
  [/Windows/, "Windows"],
  [/Mac OS/, "macOS"],
  [/Linux/, "Linux"],
];

function deviceName(agent: string) {
  const browser = BROWSERS.find(([pattern]) => pattern.test(agent))?.[1] ?? "Trình duyệt khác";
  const system = SYSTEMS.find(([pattern]) => pattern.test(agent))?.[1];
  return system ? `${browser} · ${system}` : browser;
}

const CODE_INPUT = {
  name: "code",
  inputMode: "numeric",
  autoComplete: "one-time-code",
  pattern: "[0-9]{6}",
  maxLength: 6,
  required: true,
} as const;

/** The operator account's own page; shop accounts reach the same panels in Cài đặt › Tài khoản. */
export function SecurityPage() {
  return (
    <>
      <PageHeading title="Bảo mật">Xác thực 2 bước và các thiết bị đang đăng nhập tài khoản này.</PageHeading>
      <Security />
    </>
  );
}

/** Two-step sign-in with an authenticator app, and the devices signed in to this account. */
export function Security() {
  const { data, error, status, reload } = useApi<{
    totp: boolean;
    sessions: Device[];
  }>("/security");
  const { notice, run } = useNotice();
  const [setup, setSetup] = useState<{ secret: string; uri: string } | null>(null);
  if (!data) return <Pending error={error} status={status} />;

  const start = () => run(async () => setSetup(await post<{ secret: string; uri: string }>("/security/totp/start")));
  const enable = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const { code } = formValues(event.currentTarget);
    run(
      () => post("/security/totp", { secret: setup?.secret, code }),
      "Đã bật xác thực 2 bước. Lần đăng nhập sau sẽ hỏi mã 6 số.",
      () => {
        setSetup(null);
        reload();
      },
    );
  };
  const disable = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    run(() => request("DELETE", "/security/totp", formValues(event.currentTarget)), "Đã tắt xác thực 2 bước.", reload);
  };
  const others = data.sessions.filter((device) => !device.current).length;

  return (
    <>
      <Notice notice={notice} />
      <Panel title="Xác thực 2 bước">
        {data.totp ? (
          <>
            <p className="context">
              <Status text="Đang bật" tone="success" /> Mỗi lần đăng nhập cần thêm mã 6 số trong ứng dụng xác thực.
            </p>
            <form className="config-form" onSubmit={disable}>
              <label>
                Mã 6 số hiện tại để tắt <input {...CODE_INPUT} />
              </label>
              <div>
                <button className="secondary">Tắt xác thực 2 bước</button>
              </div>
            </form>
          </>
        ) : setup ? (
          <form className="config-form" onSubmit={enable}>
            <p className="context">
              Mở Google Authenticator, Microsoft Authenticator hoặc ứng dụng tương tự, chọn thêm tài khoản bằng khóa thiết lập rồi nhập khóa dưới đây.
              Trên điện thoại có thể bấm <a href={setup.uri}>mở trong ứng dụng xác thực</a>.
            </p>
            <p>
              Khóa thiết lập: <code>{setup.secret.match(/.{4}/g)?.join(" ")}</code>
            </p>
            <label>
              Mã 6 số ứng dụng hiện ra <input {...CODE_INPUT} />
            </label>
            <div>
              <button>Bật xác thực 2 bước</button>{" "}
              <button type="button" className="secondary" onClick={() => setSetup(null)}>
                Hủy
              </button>
            </div>
          </form>
        ) : (
          <>
            <p className="context">Thêm mã 6 số từ điện thoại khi đăng nhập, để lộ mật khẩu cũng không vào được tài khoản.</p>
            <button onClick={start}>Thiết lập xác thực 2 bước</button>
          </>
        )}
      </Panel>
      <Panel
        title="Thiết bị đang đăng nhập"
        controls={
          others > 0 && (
            <button className="outline-button" onClick={() => run(() => post("/security/logout-others"), "Đã đăng xuất các thiết bị khác.", reload)}>
              Đăng xuất {others} thiết bị khác
            </button>
          )
        }
      >
        <Table
          columns={["Thiết bị", "Đăng nhập lúc", "Hoạt động gần nhất"]}
          empty="Không có phiên đăng nhập nào."
          kind="sessions"
          rows={data.sessions.map((device) => [
            <>
              <strong>{deviceName(device.agent)}</strong> {device.current && <Status text="Thiết bị này" tone="success" />}
              <small>{device.agent || "Không rõ trình duyệt"}</small>
            </>,
            dateLabel(device.created),
            dateLabel(device.seen),
          ])}
        />
      </Panel>
    </>
  );
}
