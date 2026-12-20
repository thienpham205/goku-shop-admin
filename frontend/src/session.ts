import { createContext, useContext } from "react";

export type Session = {
  username: string;
  is_admin: boolean;
  has_shop: boolean;
  shop_name: string;
  bot_username: string;
  fee_due?: boolean; // the account owes the fee for the web, and can only pay it
  attention: { orders?: number; notifications?: number; deposits?: number; market?: number };
};

export const SessionContext = createContext<{ session: Session; refresh: () => void; signOut: () => void }>(null!);

export const useSession = () => useContext(SessionContext);
