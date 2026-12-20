import { type FormEvent, useEffect } from "react";

import { post, useApi } from "../api";
import { Details, Notice, Pending, Status, useNotice } from "../components/ui";
import { dateLabel, formValues, vnd } from "../format";
import { LanguageSwitch } from "../i18n/LanguageSwitch";
import { useSession } from "../session";
import { type Deposit, Qr, Txid } from "./Market";

type FeeData = { amount: number; days: number; usdt: string; bep20: string; paid_until: number; payments: Deposit[] };

/** All an account that owes the fee for the web gets to see: what to send, where, and what became of its transfers. */
export function Fee() {
  const { session, refresh, signOut } = useSession();
  const { data, error, status, reload } = useApi<FeeData>("/fee");
  const { notice, run } = useNotice();
  useEffect(() => {
    // the transfer is checked every half minute: the web opens by itself once it is found
    const timer = setInterval(() => {
      if (document.visibilityState !== "visible") return;
      reload();
      refresh();
    }, 10_000);
    return () => clearInterval(timer);
  }, [reload, refresh]);

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    run(() => post("/fee", formValues(form)), undefined, () => {
      form.reset();
      reload();
    });
  };

  return (
    <main className="login-screen">
      <section className="panel login-panel fee-panel">
        <p>GoKu Shop</p>
        <h1>Đóng phí sử dụng</h1>
        {!data ? (
          <Pending error={error} status={status} />
        ) : (
          <>
            <Notice
              notice={{
                text: data.paid_until
                  ? `Tài khoản ${session.username} đã hết hạn lúc ${dateLabel(data.paid_until)}. Đóng phí để dùng tiếp.`
                  : `Tài khoản ${session.username} cần đóng phí trước khi sử dụng.`,
                error: true,
              }}
            />
            <Details
              items={[
                ["Phí sử dụng", <strong>{`${vnd(data.amount)} / ${data.days} ngày`}</strong>],
                ["Số tiền cần chuyển", data.usdt ? <strong>{data.usdt}</strong> : "—"],
              ]}
            />
            {data.bep20 && data.usdt ? (
              <>
                <div className="deposit-target">
                  <p>
                    Mạng: <strong>BEP20 (BSC)</strong>
                  </p>
                  <p>
                    Địa chỉ USDT: <code>{data.bep20}</code>
                  </p>
                  <button type="button" className="outline-button" onClick={() => navigator.clipboard?.writeText(data.bep20)}>
                    Sao chép địa chỉ
                  </button>
                  <Qr text={data.bep20} />
                  <small>Ví nhận phải nhận đủ số USDT trên. Sàn trừ phí rút thì chuyển dư thêm phần phí đó.</small>
                </div>
                <Notice notice={notice} />
                <form className="config-form" onSubmit={submit}>
                  <label>
                    Transaction Hash (TxID)
                    <input name="txid" maxLength={200} autoComplete="off" required placeholder="0xabc123…" />
                    <small>Gửi TxID trong vòng 24 giờ sau khi chuyển.</small>
                  </label>
                  <button>Xác nhận đã chuyển</button>
                </form>
              </>
            ) : (
              <p>Quản trị viên chưa cấu hình địa chỉ nhận BEP20. Liên hệ quản trị viên để đóng phí.</p>
            )}
            {data.payments.length > 0 && (
              <ul className="fee-payments" aria-label="Giao dịch đã gửi">
                {data.payments.map((row) => (
                  <li key={row.id}>
                    <span>
                      <Txid deposit={row} /> <Status text={row.state_label} tone={row.tone} />
                    </span>
                    <small>{dateLabel(row.created)}</small>
                    {row.state === "pending" && <small>Trang tự mở khi giao dịch khớp, thường trong vài phút.</small>}
                    {row.note && <small>{row.note}</small>}
                  </li>
                ))}
              </ul>
            )}
            {data.payments.some((row) => row.state === "rejected") && <p>Đã chuyển tiền mà bị từ chối? Liên hệ quản trị viên, kèm TxID.</p>}
          </>
        )}
        <LanguageSwitch />
        <div className="logout">
          <button onClick={signOut}>Đăng xuất</button>
        </div>
      </section>
    </main>
  );
}
