import { useCallback, useEffect, useState } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import { type ApiError, get, post } from "./api";
import { Layout } from "./components/Layout";
import { AskHost, NotFound } from "./components/ui";
import { BotConfig } from "./pages/BotConfig";
import { Fee } from "./pages/Fee";
import { Login } from "./pages/Login";
import { Market } from "./pages/Market";
import { Broadcast, Notifications } from "./pages/Messages";
import { OrderDetail, Orders, Warranty } from "./pages/Orders";
import { ProductDetail, Products } from "./pages/Products";
import { Revenue } from "./pages/Revenue";
import { SecurityPage } from "./pages/Security";
import { Settings } from "./pages/Settings";
import { Tools } from "./pages/Tools";
import { Trades, UserDetail, Users, Wallets } from "./pages/Users";
import { Sources } from "./pages/Sources";
import { VisitorDetail, Visitors } from "./pages/Visitors";
import { type Session, SessionContext } from "./session";

export function App() {
  // undefined while the first check runs, null when signed out
  const [session, setSession] = useState<Session | null | undefined>(undefined);
  const refresh = useCallback(() => {
    // Only a refused session signs out; a lost connection or a restarting server keeps the page as it is.
    get<Session>("/session").then(setSession, (error: ApiError) => setSession((old) => (error.status === 401 ? null : old ?? null)));
  }, []);
  const signOut = useCallback(() => {
    post("/logout").finally(() => setSession(null));
  }, []);

  useEffect(() => {
    refresh();
    const expired = () => setSession(null);
    // Signing in elsewhere in this browser swaps the one session cookie: on coming back, show who this tab now is.
    const recheck = () => {
      if (document.visibilityState === "visible") refresh();
    };
    window.addEventListener("session-expired", expired);
    window.addEventListener("fee-due", refresh);
    document.addEventListener("visibilitychange", recheck);
    window.addEventListener("focus", recheck);
    const timer = setInterval(recheck, 30_000); // new orders show on the badges without a page change
    return () => {
      window.removeEventListener("session-expired", expired);
      window.removeEventListener("fee-due", refresh);
      document.removeEventListener("visibilitychange", recheck);
      window.removeEventListener("focus", recheck);
      clearInterval(timer);
    };
  }, [refresh]);

  if (session === undefined) return null;
  if (session === null) return <Login onLogin={setSession} />;
  return (
    <SessionContext.Provider value={{ session, refresh, signOut }}>
      {session.fee_due ? (
        <Fee />
      ) : (
        <Layout>{session.is_admin ? <OperatorRoutes /> : session.has_shop ? <ShopRoutes /> : <SetupRoutes />}</Layout>
      )}
      <AskHost />
    </SessionContext.Provider>
  );
}

function ShopRoutes() {
  return (
    <Routes>
      <Route path="/" element={<Products />} />
      <Route path="/products/new" element={<Navigate to="/?add=1" replace />} />
      <Route path="/products/:reference" element={<ProductDetail />} />
      <Route path="/market" element={<Market />} />
      <Route path="/orders" element={<Orders />} />
      <Route path="/orders/:code" element={<OrderDetail />} />
      <Route path="/warranty" element={<Warranty />} />
      <Route path="/visitors" element={<Visitors />} />
      <Route path="/visitors/:buyer" element={<VisitorDetail />} />
      <Route path="/revenue" element={<Revenue />} />
      <Route path="/broadcast" element={<Broadcast />} />
      <Route path="/notifications" element={<Notifications />} />
      <Route path="/tools" element={<Tools />} />
      <Route path="/settings" element={<Settings />} />
      <Route path="/bot-config" element={<BotConfig />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}

/** An account without a bot only sees how to connect one. */
function SetupRoutes() {
  return (
    <Routes>
      <Route path="/bot-config" element={<BotConfig />} />
      <Route path="*" element={<Navigate to="/bot-config" replace />} />
    </Routes>
  );
}

function OperatorRoutes() {
  return (
    <Routes>
      <Route path="/" element={<Users />} />
      <Route path="/users/:username" element={<UserDetail />} />
      <Route path="/wallets" element={<Wallets />} />
      <Route path="/orders" element={<Trades />} />
      <Route path="/sources" element={<Sources />} />
      <Route path="/security" element={<SecurityPage />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}
