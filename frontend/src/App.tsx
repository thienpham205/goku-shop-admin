import { useCallback, useEffect, useState } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import { get, post } from "./api";
import { Layout } from "./components/Layout";
import { NotFound } from "./components/ui";
import { BotConfig } from "./pages/BotConfig";
import { Login } from "./pages/Login";
import { Market } from "./pages/Market";
import { Broadcast, Notifications } from "./pages/Messages";
import { OrderDetail, Orders, Warranty } from "./pages/Orders";
import { NewProduct, ProductDetail, Products } from "./pages/Products";
import { Revenue } from "./pages/Revenue";
import { SecurityPage } from "./pages/Security";
import { Settings } from "./pages/Settings";
import { Tools } from "./pages/Tools";
import { UserDetail, Users, Wallets } from "./pages/Users";
import { VisitorDetail, Visitors } from "./pages/Visitors";
import { type Session, SessionContext } from "./session";

export function App() {
  // undefined while the first check runs, null when signed out
  const [session, setSession] = useState<Session | null | undefined>(undefined);
  const refresh = useCallback(() => {
    get<Session>("/session").then(setSession, () => setSession(null));
  }, []);
  const signOut = useCallback(() => {
    post("/logout").finally(() => setSession(null));
  }, []);

  useEffect(() => {
    refresh();
    const expired = () => setSession(null);
    window.addEventListener("session-expired", expired);
    return () => window.removeEventListener("session-expired", expired);
  }, [refresh]);

  if (session === undefined) return null;
  if (session === null) return <Login onLogin={setSession} />;
  return (
    <SessionContext.Provider value={{ session, refresh, signOut }}>
      <Layout>{session.is_admin ? <OperatorRoutes /> : session.has_shop ? <ShopRoutes /> : <SetupRoutes />}</Layout>
    </SessionContext.Provider>
  );
}

function ShopRoutes() {
  return (
    <Routes>
      <Route path="/" element={<Products />} />
      <Route path="/products/new" element={<NewProduct />} />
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
      <Route path="/security" element={<SecurityPage />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}
