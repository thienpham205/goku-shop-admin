import { type FormEvent, useState } from "react";

import { ApiError, post } from "../api";
import { Notice, type NoticeState } from "../components/ui";
import { formValues } from "../format";
import { LanguageSwitch } from "../i18n/LanguageSwitch";
import type { Session } from "../session";

export function Login({ onLogin }: { onLogin: (session: Session) => void }) {
  const [notice, setNotice] = useState<NoticeState>(null);
  const [busy, setBusy] = useState(false);
  const [twoStep, setTwoStep] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    try {
      onLogin(await post<Session>("/login", formValues(event.currentTarget)));
    } catch (error) {
      if (error instanceof ApiError && (error.status === 428 || error.status === 412)) setTwoStep(true);
      setNotice({ text: (error as Error).message, error: true });
      setBusy(false);
    }
  }

  return (
    <main className="login-screen">
      <section className="panel login-panel">
        <p>GoKu Shop</p>
        <h1>Đăng nhập</h1>
        <Notice notice={notice} />
        <form className="config-form" onSubmit={submit}>
          <label>
            Tên đăng nhập <input name="username" autoComplete="username" maxLength={64} required />
          </label>
          <label>
            Mật khẩu <input type="password" name="password" autoComplete="current-password" maxLength={256} required />
          </label>
          {twoStep && (
            <label>
              Mã xác thực 6 số{" "}
              <input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required autoFocus />
            </label>
          )}
          <button disabled={busy}>Đăng nhập</button>
        </form>
        <LanguageSwitch />
      </section>
    </main>
  );
}
