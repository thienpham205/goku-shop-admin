import { type ReactNode, useEffect } from "react";
import { Link, useLocation } from "react-router-dom";

import { tr } from "../i18n";
import { LanguageSwitch } from "../i18n/LanguageSwitch";
import { useSession } from "../session";
import { Icon } from "./ui";

export const SHOP_NAVIGATION: [string, string, string][] = [
  ["/bot-config", "Cấu hình bot", "telegram"],
  ["/", "Sản phẩm", "grid"],
  ["/market", "Chợ", "stock"],
  ["/orders", "Đơn hàng", "receipt"],
  ["/visitors", "Người truy cập bot", "person"],
  ["/revenue", "Doanh thu", "chart"],
  ["/broadcast", "Thông báo bot", "send"],
  ["/notifications", "Thông báo", "bell"],
  ["/tools", "Tool", "safe"],
  ["/settings", "Cài đặt", "settings"],
];
const ADMIN_NAVIGATION: [string, string, string][] = [
  ["/", "Người dùng", "person"],
  ["/wallets", "Ví chợ", "safe"],
  ["/orders", "Đơn hàng", "receipt"],
  ["/sources", "Nguồn hàng", "stock"],
  ["/security", "Bảo mật", "shield"],
];
// Pages reached from a tab of another page light up that page in the sidebar.
const PARENTS: Record<string, string> = { "/warranty": "/orders", "/products": "/", "/users": "/" };
const BADGES: Record<string, [keyof ReturnType<typeof useSession>["session"]["attention"], string]> = {
  "/orders": ["orders", "đơn hoặc yêu cầu bảo hành cần xử lý"],
  "/market": ["market", "đơn chợ chờ bạn giao"],
  "/notifications": ["notifications", "thông báo chưa xem"],
  "/wallets": ["deposits", "yêu cầu nạp/rút chờ xử lý"],
};

export function Layout({ children }: { children: ReactNode }) {
  const { session, refresh, signOut } = useSession();
  const location = useLocation();
  const section = "/" + location.pathname.split("/")[1];
  const active = PARENTS[section] ?? section;
  const navigation = session.is_admin ? ADMIN_NAVIGATION : session.has_shop ? SHOP_NAVIGATION : SHOP_NAVIGATION.slice(0, 1);
  const title = navigation.find(([path]) => path === active)?.[1] ?? "Quản trị";

  useEffect(() => {
    document.title = `${tr(title)} · ${session.shop_name}`;
  }, [title, session.shop_name]);
  // Badge counts change as orders come in; read them again on every page change.
  useEffect(refresh, [location.pathname, refresh]);

  const bot = /^[A-Za-z0-9_]{5,32}$/.test(session.bot_username) ? session.bot_username : "";
  return (
    <>
      <a className="skip-link" href="#content">
        Đến nội dung
      </a>
      <div className="workspace">
        <aside className="sidebar">
          <Link className="brand" to="/">
            <span className="brand-mark" aria-hidden="true">
              {session.shop_name.slice(0, 1).toUpperCase()}
            </span>
            <span>
              <strong>{session.shop_name}</strong>
              <small>{session.is_admin ? "Quản trị hệ thống" : "Quản trị cửa hàng"}</small>
            </span>
          </Link>
          <nav aria-label="Quản trị">
            {navigation.map(([path, label, icon]) => {
              const badge = BADGES[path];
              const count = badge ? session.attention[badge[0]] ?? 0 : 0;
              return (
                <Link key={path} to={path} aria-current={path === active ? "page" : undefined}>
                  <Icon name={icon} />
                  {label}
                  {count > 0 && (
                    <b className="nav-badge" aria-label={`${count} ${tr(badge[1])}`}>
                      {count}
                    </b>
                  )}
                </Link>
              );
            })}
          </nav>
          <div className="sidebar-actions">
            {bot && (
              <a className="bot-link" href={`https://t.me/${bot}`} target="_blank" rel="noopener noreferrer">
                <Icon name="telegram" />
                <span>
                  Mở bot Telegram<small>@{bot}</small>
                </span>
                <b aria-hidden="true">↗</b>
              </a>
            )}
            <LanguageSwitch />
            <div className="logout">
              <button onClick={signOut}>Đăng xuất</button>
            </div>
          </div>
        </aside>
        <main id="content" className="content">
          {children}
        </main>
      </div>
    </>
  );
}
