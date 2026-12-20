import { type FormEvent, type ReactNode, useState } from "react";
import { Link } from "react-router-dom";

import { post, useApi } from "../api";
import { Details, Icon, Notice, PageHeading, Panel, Pending, SellerName, Status, Table, useModal, useNotice } from "../components/ui";
import { dateLabel, group } from "../format";

const BROADCAST_STATES: Record<string, [string, string]> = {
  sending: ["Đang gửi", "progress"],
  done: ["Đã gửi xong", "success"],
  unpinning: ["Đang bỏ ghim", "progress"],
  unpinned: ["Đã bỏ ghim", ""],
};

const SCOPES: [string, string, string][] = [
  ["all", "Thông báo chung", "Gửi tới tất cả bot bạn có quyền dùng: mỗi bot gửi cho khách đã chat với nó."],
  ["vn", "Telegram", "Chỉ bot Telegram (VN): khách đã chat với bot này."],
  ["global", "Binance", "Chỉ bot Global (Binance, USDT): khách đã chat với bot này."],
];
type Job = { id: number; text: string; photo: boolean; pin: boolean; state: string; sent: number; failed: number; created: number; bot: string };

export function Broadcast() {
  const { data, error, status, reload } = useApi<{
    audience: { vn: number; global: number };
    bots: { vn: string; global: string };
    jobs: Job[];
  }>("/broadcasts");
  const { notice, setNotice, run } = useNotice();
  const [scope, setScope] = useState("all");
  const [photo, setPhoto] = useState("");
  if (!data) return <Pending error={error} status={status} />;
  const hasGlobal = !!data.bots.global;
  const reach = { all: data.audience.vn + data.audience.global, vn: data.audience.vn, global: data.audience.global }[scope] ?? 0;
  const clear = (form: HTMLFormElement) => {
    form.reset();
    setPhoto("");
  };
  const send = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const body = new FormData(form);
    body.set("scope", scope);
    if (!(body.get("photo") as File | null)?.size) body.delete("photo");
    let translated = true;
    run(
      async () => {
        const result = await post<{ translated: boolean }>("/broadcasts", body);
        translated = !body.get("translate") || result.translated;
      },
      "Đã xếp lịch gửi. Mỗi bot gửi dần khoảng 20 khách mỗi giây.",
      () => {
        clear(form);
        reload();
      },
    ).then((sent) => {
      if (sent && !translated) setNotice({ text: "Đã xếp lịch gửi, nhưng chưa dịch được: khách chọn English sẽ nhận bản gốc.", error: true });
    });
  };
  const botName = (job: Job) => (job.bot === "global" ? "Binance" : "Telegram") + (data.bots[job.bot as "vn" | "global"] ? ` · @${data.bots[job.bot as "vn" | "global"]}` : "");
  const unpin = (job: Job) => run(() => post(`/broadcasts/${job.id}/unpin`), "Bot sẽ bỏ ghim tin nhắn này ở mọi chat.", reload);
  const pinned = data.jobs.filter((job) => job.pin && job.state === "done");
  return (
    <>
      <PageHeading title="Thông báo từ bot của bạn">Tin nhắn sẽ được gửi tới khách hàng đã chat với bot bạn chọn, trừ khách bị chặn.</PageHeading>
      <Notice notice={notice} />
      <Panel title="Soạn thông báo">
        <form className="config-form" onSubmit={send}>
          <div>
            <strong>Chọn phạm vi gửi</strong>
            <div className="related-tabs" role="radiogroup" aria-label="Phạm vi gửi">
              {SCOPES.map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  role="radio"
                  aria-checked={scope === key}
                  className={scope === key ? "" : "outline-button"}
                  disabled={key === "global" && !hasGlobal}
                  onClick={() => setScope(key)}
                >
                  {label}
                </button>
              ))}
            </div>
            <small>{SCOPES.find(([key]) => key === scope)![2]}</small>
          </div>
          <Details
            items={[
              ["Bot nhận thông báo", [scope !== "global" && `Telegram${data.bots.vn ? " · @" + data.bots.vn : ""}`, scope !== "vn" && hasGlobal && `Binance · @${data.bots.global}`].filter(Boolean).join(", ") || "—"],
              ["Số khách nhận", group(reach)],
            ]}
          />
          {!hasGlobal && <small>Cửa hàng chưa có bot Global (Binance): thông báo chung chỉ gửi qua bot Telegram.</small>}
          <label>
            Nội dung thông báo <textarea name="text" maxLength={4096} rows={6} required placeholder="Ví dụ: Bot vừa cập nhật sản phẩm mới, mời bạn ghé xem." />
            <small>Tối đa 4096 ký tự, hoặc 1024 ký tự khi kèm ảnh.</small>
          </label>
          <label>
            Ảnh thông báo (tuỳ chọn)
            <span className="outline-button file-pick">
              Chọn ảnh
              <input type="file" name="photo" accept="image/jpeg,image/png" hidden onChange={(event) => setPhoto(event.target.files?.[0]?.name ?? "")} />
            </span>
            <small>{photo || "Chưa chọn ảnh"} · JPG hoặc PNG, tối đa 5 MB.</small>
          </label>
          <label className="config-checkbox">
            <input type="checkbox" name="translate" value="1" defaultChecked /> Tự dịch sang tiếng Anh cho khách chọn English
          </label>
          <small>Nội dung được gửi qua Google Dịch một lần để dịch; khách chọn tiếng Việt nhận bản gốc.</small>
          <label className="config-checkbox">
            <input type="checkbox" name="pin" value="1" /> Ghim tin nhắn sau khi gửi
          </label>
          <small>Ghim tin nhắn sẽ gọi thêm lệnh pin cho từng khách nên thời gian gửi có thể lâu hơn bình thường.</small>
          <div className="adjustment-buttons">
            <button>{scope === "all" ? "Gửi thông báo chung" : `Gửi qua ${scope === "vn" ? "Telegram" : "Binance"}`}</button>
            <button type="button" className="outline-button" onClick={(event) => clear(event.currentTarget.form!)}>
              Xóa nội dung/ảnh
            </button>
          </div>
        </form>
      </Panel>
      <Panel
        title="Tin nhắn đã ghim"
        controls={
          <button type="button" className="outline-button" onClick={reload}>
            Làm mới
          </button>
        }
      >
        <Table
          columns={["Thời gian", "Bot", "Nội dung", "Đã gửi", "Thao tác"]}
          empty="Chưa có tin nhắn nào được ghim."
          kind="broadcasts"
          rows={pinned.map((job) => [
            dateLabel(job.created),
            botName(job),
            job.text.length > 160 ? job.text.slice(0, 160) + "…" : job.text,
            <span className="number">{job.sent}</span>,
            <button className="secondary" onClick={() => unpin(job)}>
              Bỏ ghim
            </button>,
          ])}
        />
      </Panel>
      <Panel title="Lịch sử gửi">
        <Table
          columns={["Thời gian", "Bot", "Nội dung", "Trạng thái", "Đã gửi", "Không gửi được"]}
          empty="Chưa gửi thông báo nào."
          kind="broadcasts"
          rows={data.jobs.map((job) => {
            const [label, tone] = BROADCAST_STATES[job.state] ?? [job.state, ""];
            return [
              dateLabel(job.created),
              botName(job),
              <>
                <p>{job.text.length > 160 ? job.text.slice(0, 160) + "…" : job.text}</p>
                <small>{[job.photo ? "Có ảnh" : "", job.pin ? "Ghim" : ""].filter(Boolean).join(" · ")}</small>
              </>,
              <Status text={label} tone={tone} />,
              <span className="number">{job.sent}</span>,
              <span className="number">{job.failed}</span>,
            ];
          })}
        />
      </Panel>
    </>
  );
}

type Event = {
  created: number;
  heading: string;
  title: string;
  text: string;
  seller: string;
  changes: [string, string | null, string | null][]; // what, before, after; null: the texts were not kept
  seen: boolean;
  ref: string | null;
  hidden: boolean | null;
};

export function Notifications() {
  const { data, error, status, reload } = useApi<{ events: Event[]; unseen: number }>("/notifications");
  const { notice, run } = useNotice();
  const [open, setOpen] = useState<Event | null>(null);
  if (!data) return <Pending error={error} status={status} />;
  const controls = (
    <div className="related-tabs">
      <button className="outline-button" onClick={reload}>
        Làm mới
      </button>
      <button className="secondary" disabled={!data.unseen} onClick={() => run(() => post("/notifications/seen"), undefined, reload)}>
        Đánh dấu đã đọc tất cả{data.unseen ? ` (${data.unseen})` : ""}
      </button>
    </div>
  );
  const toggle = (event: Event) =>
    event.hidden !== null && (
      <button
        className="secondary"
        onClick={() => {
          setOpen(null);
          run(() => post(`/products/${event.ref}/visibility`, { hidden: !event.hidden }), event.hidden ? "Đã treo lại gói." : "Đã gỡ treo gói khỏi bot.", reload);
        }}
      >
        {event.hidden ? "Treo lại" : "Gỡ treo"}
      </button>
    );
  return (
    <>
      <PageHeading title="Thông báo">Cập nhật về sản phẩm bạn đang treo từ chợ hoặc Nguồn hàng, và tiền cộng, trừ trong ví chợ của bạn.</PageHeading>
      <Notice notice={notice} />
      <Panel title="Thông báo" controls={controls}>
        <p className="context">
          Bot của bạn tự dùng tên, mô tả, hướng dẫn và giá mới của seller. Nếu giá tối thiểu treo tăng cao hơn giá bot của bạn, gói sẽ ẩn khỏi bot cho tới khi bạn
          sửa giá. Lưu trong 30 ngày.
        </p>
        {!data.events.length && <p className="context">Chưa có thông báo nào.</p>}
        <ul className="notice-list">
          {data.events.map((event, index) => (
            <li key={index} className={event.seen ? "notice-card" : "notice-card unseen"}>
              <Icon name="bell" />
              <div>
                <strong>{event.heading}</strong>
                <p>{event.text}</p>
                <div className="visitor-row-actions">
                  {event.changes.length ? (
                    <button className="secondary" onClick={() => setOpen(event)}>
                      Xem ngay thay đổi
                    </button>
                  ) : (
                    event.ref && (
                      <Link className="secondary" to={`/products/${event.ref}`}>
                        Xem sản phẩm
                      </Link>
                    )
                  )}
                  {toggle(event)}
                </div>
              </div>
              <small>{dateLabel(event.created)}</small>
            </li>
          ))}
        </ul>
      </Panel>
      {open && <ChangeDialog event={open} action={toggle(open)} close={() => setOpen(null)} />}
    </>
  );
}

function ChangeDialog({ event, action, close }: { event: Event; action: ReactNode; close: () => void }) {
  const dialog = useModal();
  return (
    <dialog ref={dialog} className="dialog dialog-wide" aria-labelledby="change-title" onClose={close}>
      <div className="dialog-body">
        <div className="dialog-head">
          <h2 id="change-title">Chi tiết thay đổi</h2>
          <button type="button" className="secondary" aria-label="Đóng" onClick={() => dialog.current?.close()}>
            ×
          </button>
        </div>
        <div className="dialog-box">
          <strong>{event.title}</strong>
          <small>
            Seller gốc: <SellerName bot={event.seller} />
          </small>
        </div>
        <Table
          columns={["Nội dung", "Trước", "Sau"]}
          empty=""
          kind="change-detail"
          rows={event.changes.map(([what, before, after]) =>
            after === null
              ? [<strong>{what}</strong>, "Không lưu (thay đổi cũ)", "Mô tả mới đang hiện trong sản phẩm"]
              : [<strong>{what}</strong>, before || "Trống", after || "Trống"],
          )}
        />
        <div className="dialog-actions">
          <button type="button" className="outline-button" onClick={() => dialog.current?.close()}>
            Đóng
          </button>
          {event.ref && (
            <Link className="outline-button" to={`/products/${event.ref}`}>
              Mở sản phẩm
            </Link>
          )}
          {action}
        </div>
      </div>
    </dialog>
  );
}
