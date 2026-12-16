import type { FormEvent } from "react";
import { Link } from "react-router-dom";

import { post, query, useApi } from "../api";
import { Notice, PageHeading, Panel, Pending, Status, Table, useNotice } from "../components/ui";
import { dateLabel, group } from "../format";

const BROADCAST_STATES: Record<string, [string, string]> = {
  sending: ["Đang gửi", "progress"],
  done: ["Đã gửi xong", "success"],
  unpinning: ["Đang bỏ ghim", "progress"],
  unpinned: ["Đã bỏ ghim", ""],
};

export function Broadcast() {
  const { data, error, status, reload } = useApi<{
    audience: number;
    jobs: { id: number; text: string; photo: boolean; pin: boolean; state: string; sent: number; failed: number; created: number }[];
  }>("/broadcasts");
  const { notice, run } = useNotice();
  if (!data) return <Pending error={error} status={status} />;
  const send = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const body = new FormData(form);
    if (!(body.get("photo") as File | null)?.size) body.delete("photo");
    run(() => post("/broadcasts", body), "Đã xếp lịch gửi. Bot gửi dần khoảng 20 khách mỗi giây.", () => {
      form.reset();
      reload();
    });
  };
  return (
    <>
      <PageHeading title="Gửi thông báo">Gửi tin nhắn tới mọi khách đã mở bot, trừ khách bị chặn.</PageHeading>
      <Notice notice={notice} />
      <Panel title="Soạn thông báo">
        <form className="config-form" onSubmit={send}>
          <label>
            Nội dung <textarea name="text" maxLength={4096} rows={6} required />
            <small>Tối đa 4096 ký tự, hoặc 1024 ký tự khi kèm ảnh.</small>
          </label>
          <label>
            Ảnh kèm theo (không bắt buộc) <input type="file" name="photo" accept="image/jpeg,image/png" />
            <small>JPG hoặc PNG, tối đa 5 MB.</small>
          </label>
          <label className="config-checkbox">
            <input type="checkbox" name="pin" value="1" /> Ghim tin nhắn trong chat của khách
          </label>
          <div>
            <button>Gửi cho {group(data.audience)} khách</button>
          </div>
        </form>
      </Panel>
      <Panel title="Lịch sử gửi">
        <Table
          columns={["Thời gian", "Nội dung", "Trạng thái", "Đã gửi", "Không gửi được", "Thao tác"]}
          empty="Chưa gửi thông báo nào."
          kind="broadcasts"
          rows={data.jobs.map((job) => {
            const [label, tone] = BROADCAST_STATES[job.state] ?? [job.state, ""];
            return [
              dateLabel(job.created),
              <>
                <p>{job.text.length > 160 ? job.text.slice(0, 160) + "…" : job.text}</p>
                <small>{[job.photo ? "Có ảnh" : "", job.pin ? "Ghim" : ""].filter(Boolean).join(" · ")}</small>
              </>,
              <Status text={label} tone={tone} />,
              <span className="number">{job.sent}</span>,
              <span className="number">{job.failed}</span>,
              job.state === "done" && job.pin ? (
                <button className="secondary" onClick={() => run(() => post(`/broadcasts/${job.id}/unpin`), "Bot sẽ bỏ ghim tin nhắn này ở mọi chat.", reload)}>
                  Bỏ ghim
                </button>
              ) : (
                "—"
              ),
            ];
          })}
        />
      </Panel>
    </>
  );
}

export function Notifications() {
  const { data, error, status, reload } = useApi<{
    events: { created: number; kind: string; title: string; detail: string; seen: boolean; ref: string | null; hidden: boolean | null }[];
    unseen: number;
  }>("/notifications");
  const { notice, run } = useNotice();
  if (!data) return <Pending error={error} status={status} />;
  const controls = (
    <div className="related-tabs">
      <button className="outline-button" onClick={reload}>
        Làm mới
      </button>
      {data.unseen > 0 && (
        <button className="secondary" onClick={() => run(() => post("/notifications/seen"), undefined, reload)}>
          Đánh dấu đã đọc tất cả ({data.unseen})
        </button>
      )}
    </div>
  );
  return (
    <>
      <PageHeading title="Thông báo">Cập nhật hệ thống liên quan đến sản phẩm bạn đang bán.</PageHeading>
      <Notice notice={notice} />
      <Panel title="Thông báo" controls={controls}>
        <p className="context">
          Các cập nhật của Nguồn hàng trên chợ: gói mới, đổi tên, đổi giá, hết hàng, có hàng lại hoặc ngừng bán. Với gói bạn đã lấy xuống treo, Gỡ
          treo để ẩn gói khỏi bot, Treo lại để bán tiếp. Lưu trong 30 ngày.
        </p>
        <Table
          columns={["Thời gian", "Loại", "Sản phẩm", "Hành động"]}
          empty="Chưa có thông báo nào kể từ lần đồng bộ đầu tiên."
          kind="events"
          rows={data.events.map((event) => [
            dateLabel(event.created),
            <Status text={event.kind} tone={event.seen ? "" : "attention"} />,
            <>
              <strong>{event.title}</strong>
              <small>{event.detail}</small>
            </>,
            <div className="visitor-row-actions">
              {event.ref ? (
                <>
                  <Link className="outline-button" to={`/products/${event.ref}`}>
                    Xem ngay thay đổi
                  </Link>
                  {event.hidden !== null && (
                    <button
                      className="secondary"
                      onClick={() =>
                        run(() => post(`/products/${event.ref}/visibility`, { hidden: !event.hidden }), event.hidden ? "Đã treo lại gói." : "Đã gỡ treo gói khỏi bot.", reload)
                      }
                    >
                      {event.hidden ? "Treo lại" : "Gỡ treo"}
                    </button>
                  )}
                </>
              ) : (
                <Link className="outline-button" to={"/" + query({ q: event.title })}>
                  Tìm sản phẩm
                </Link>
              )}
            </div>,
          ])}
        />
      </Panel>
    </>
  );
}
