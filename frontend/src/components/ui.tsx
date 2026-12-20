import { type ReactNode, useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";

import { language } from "../i18n";

export type NoticeState = { text: string; error?: boolean } | null;

/** Who a market listing comes from; the admin's source comes with the Telegram account to write to about a problem. */
export const SellerName = ({ bot }: { bot: string }) =>
  bot ? (
    <>@{bot}</>
  ) : (
    <>
      Nguồn hàng ·{" "}
      <a className="seller-contact" href="https://t.me/Yumiko337" target="_blank" rel="noopener noreferrer">
        @Yumiko337
      </a>
    </>
  );

export const Icon = ({ name }: { name: string }) => <span className={`icon icon-${name}`} aria-hidden="true" />;

export function PageHeading({ title, children }: { title: ReactNode; children?: ReactNode }) {
  return (
    <header className="page-heading">
      <h1>{title}</h1>
      {children && <p>{children}</p>}
    </header>
  );
}

export function Panel(props: { title: ReactNode; controls?: ReactNode; summary?: ReactNode; children?: ReactNode; id?: string }) {
  return (
    <section className="panel management-panel" id={props.id}>
      <div className="management-heading">
        <h2>{props.title}</h2>
        {props.controls}
      </div>
      {props.summary}
      {props.children}
    </section>
  );
}

export const Metrics = ({ label, children }: { label: string; children: ReactNode }) => (
  <div className="metric-strip" aria-label={label}>
    {children}
  </div>
);

export function Metric({ label, value, icon, tone }: { label: ReactNode; value: ReactNode; icon: string; tone: string }) {
  return (
    <div className="metric">
      <div className={`metric-icon ${tone}`}>
        <Icon name={icon} />
      </div>
      <div>
        <span>{label}</span>
        <strong>{value}</strong>
      </div>
    </div>
  );
}

export function Notice({ notice }: { notice: NoticeState }) {
  if (!notice) return null;
  return (
    <p className={notice.error ? "notice notice-error" : "notice"} role={notice.error ? "alert" : "status"}>
      {notice.text}
    </p>
  );
}

export const Status = ({ text, tone = "" }: { text: string; tone?: string }) => <span className={`status ${tone}`}>{text}</span>;

/** A table that turns into labelled cards on narrow screens (the cell labels are drawn by the stylesheet). */
export function Table({ columns, rows, empty, kind }: { columns: ReactNode[]; rows: ReactNode[][]; empty: string; kind: string }) {
  if (!rows.length) {
    return (
      <div className="empty-state">
        <Icon name="receipt" />
        <p>{empty}</p>
      </div>
    );
  }
  return (
    <div className={`table table-${kind}`}>
      <table role="table">
        <thead role="rowgroup">
          <tr role="row">
            {columns.map((column, index) => (
              <th key={index} scope="col" role="columnheader">
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody role="rowgroup">
          {rows.map((cells, row) => (
            <tr key={row} role="row">
              {cells.map((cell, index) => (
                <td key={index} role="cell" className={typeof cell === "number" ? "number" : undefined}>
                  <span className="cell-label" aria-hidden="true">
                    {columns[index]}
                  </span>
                  <div className="cell-value">{cell}</div>
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Details({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="details">
      {items.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export type Tab = { to: string; label: ReactNode; current: boolean; count?: number };

export function Tabs({ label, items, className = "related-tabs order-shortcuts" }: { label: string; items: Tab[]; className?: string }) {
  return (
    <nav className={className} aria-label={label}>
      {items.map((item) => (
        <Link key={item.to} className="outline-button" to={item.to} aria-current={item.current ? "page" : undefined}>
          {item.label}
          {!!item.count && <span className="chip-count">{item.count}</span>}
        </Link>
      ))}
    </nav>
  );
}

export function Pager({ page, more, to }: { page: number; more: boolean; to: (page: number) => string }) {
  if (page <= 1 && !more) return null;
  return (
    <div className="pager">
      {page > 1 && <Link to={to(page - 1)}>Trang trước</Link>} {more && <Link to={to(page + 1)}>Trang sau</Link>}
      <span className="muted">
        {/* Not a dictionary entry: Trang is also a common first name. */}
        {language === "en" ? "Page" : "Trang"} {page}
      </span>
    </div>
  );
}

/** What a page shows while its data loads, or why it could not. */
export function Pending({ error, status }: { error?: string; status?: number }) {
  if (status === 404) return <NotFound text={error} />;
  return error ? <Notice notice={{ text: error, error: true }} /> : <p className="muted">Đang tải…</p>;
}

export function NotFound({ text }: { text?: string }) {
  return (
    <>
      <PageHeading title="Không tìm thấy" />
      <p>
        {text ?? "Trang này không tồn tại."} <Link to="/">Về trang chính</Link>
      </p>
    </>
  );
}

/** A notice for the page, starting with one a previous page passed along when it navigated here. */
export function useNotice() {
  const location = useLocation();
  const [notice, setNotice] = useState<NoticeState>((location.state as { notice?: string } | null)?.notice ? { text: (location.state as { notice: string }).notice } : null);
  /** Runs an API call; shows its error, or the success text and then calls done. */
  async function run(action: () => Promise<unknown>, success?: string, done?: () => void) {
    try {
      await action();
      setNotice(success ? { text: success } : null);
      done?.();
      return true;
    } catch (error) {
      setNotice({ text: (error as Error).message, error: true });
      return false;
    }
  }
  return { notice, setNotice, run };
}

export function Customer({ customer }: { customer: { buyer: number; name: string; username: string; known: boolean } }) {
  const username = customer.username ? `@${customer.username}` : "";
  const label = customer.name || username || String(customer.buyer);
  const sub = [customer.name ? username : "", customer.name || username ? String(customer.buyer) : ""].filter(Boolean).join(" · ");
  return (
    <>
      <Link className="customer-name" to={customer.known ? `/visitors/${customer.buyer}` : `/orders?buyer=${customer.buyer}`}>
        {label}
      </Link>
      {sub && <small>{sub}</small>}
    </>
  );
}

type Question = { title: string; message: ReactNode; input?: string; confirm: string; resolve: (answer: string | null) => void };
let showQuestion: ((question: Question) => void) | null = null;

/** The app's styled confirm() and prompt(): resolves with the typed text ("" without an input), or null when cancelled. */
export function ask(message: ReactNode, { title = "Xác nhận", input, confirm = "Đồng ý" }: { title?: string; input?: string; confirm?: string } = {}) {
  return new Promise<string | null>((resolve) => {
    if (showQuestion) showQuestion({ title, message, input, confirm, resolve });
    else resolve(null);
  });
}

/** Shows what ask() asks; mounted once at the app root. */
export function AskHost() {
  const [question, setQuestion] = useState<Question | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    showQuestion = setQuestion;
    return () => {
      showQuestion = null;
    };
  }, []);
  useEffect(() => {
    if (question && !dialog.current?.open) dialog.current?.showModal();
  }, [question]);
  if (!question) return null;
  const answer = (value: string | null) => {
    setQuestion(null);
    question.resolve(value);
  };
  return (
    <dialog ref={dialog} className="dialog" aria-labelledby="ask-title" aria-describedby="ask-message" onClose={() => answer(null)}>
      <form
        className="config-form"
        onSubmit={(event) => {
          event.preventDefault();
          answer(question.input === undefined ? "" : String(new FormData(event.currentTarget).get("answer") ?? ""));
        }}
      >
        <h2 id="ask-title">{question.title}</h2>
        <div id="ask-message">{question.message}</div>
        {question.input !== undefined && <input name="answer" aria-labelledby="ask-message" defaultValue={question.input} autoFocus />}
        <div className="dialog-actions">
          <button type="button" className="secondary" onClick={() => answer(null)}>
            Đóng
          </button>
          <button autoFocus={question.input === undefined}>{question.confirm}</button>
        </div>
      </form>
    </dialog>
  );
}

/** Opens itself as a modal and closes through the browser's own Esc and the buttons. */
export function useModal() {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!dialog.current?.open) dialog.current?.showModal();
  }, []);
  return dialog;
}
