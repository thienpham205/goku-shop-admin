/** 1234567 → "1.234.567" */
export const group = (value: number) => String(Math.abs(value)).replace(/\B(?=(\d{3})+(?!\d))/g, ".");

export const vnd = (value: number) => `${value < 0 ? "-" : ""}${group(value)} ₫`;

export const optionalVnd = (value: number | null | undefined) => (value === null || value === undefined ? "—" : vnd(value));

/** A stock count; null is a source without a limit. */
export const stock = (value: number | null) => (value === null ? "∞" : String(value));

/** "16/12/2026 13:46" in Vietnam time (GMT+7) for a Unix time in seconds. */
/** Who a market listing comes from: the seller's bot, or the admin's source when it has none. */
export const sellerLabel = (bot: string) => (bot ? `@${bot}` : "Nguồn hàng");

export function dateLabel(stamp: number | null | undefined) {
  if (stamp === null || stamp === undefined) return "—";
  const date = new Date((stamp + 7 * 3600) * 1000);
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${pad(date.getUTCDate())}/${pad(date.getUTCMonth() + 1)}/${date.getUTCFullYear()} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}`;
}

export function usdt(amount: number | null | undefined, rate: number | null | undefined) {
  if (amount === null || amount === undefined || !rate) return "—";
  return (
    (amount / rate).toLocaleString("en-US", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }) + " USDT"
  );
}

/** USDT cents, as the Global bot shows them: 250 → "2.50 USDT". */
export function cents(amount: number) {
  return (amount / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " USDT";
}

/** What the Global bot charges: the shop's own USDT price, else the VND price at the rate rounded up to the cent. */
export function botUsdt(price: number | null, rate: number | null | undefined, own?: number | null) {
  if (own) return cents(own);
  return price === null || !rate ? "—" : cents(Math.ceil((price * 100) / rate));
}

/** Lowercase words without Vietnamese accents, as the backend's search_text: "Gói GPT" → "goi gpt". */
export function searchText(value: string) {
  const plain = value.toLowerCase().normalize("NFKD").replace(/đ/g, "d").replace(/[̀-ͯ]/g, "");
  return (plain.match(/[a-z0-9]+/g) ?? []).join(" ");
}

/** A one-time key for a wallet form, so a repeated submit changes the balance once. */
export function adjustmentReference() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return "ADMIN-" + Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

/** Text fields of a submitted form. */
export function formValues(form: HTMLFormElement) {
  const values: Record<string, string> = {};
  new FormData(form).forEach((value, key) => {
    if (typeof value === "string") values[key] = value;
  });
  return values;
}
