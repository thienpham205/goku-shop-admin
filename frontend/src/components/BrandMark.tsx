import icons from "../brand-icons.json";
import { searchText } from "../format";

// Logos by brand key (Lobe Icons, Simple Icons, theSVG, SVG Logos, MDI): static markup shipped with the app.
const ICONS = icons as Record<string, string>;

/** The bot's brand key for a brand label, as app.bot.navigation builds BRANDS. */
export const brandKey = (label: string) => (label === "Khác" ? "other" : searchText(label).replace(/ /g, "_"));

/** The brand's logo, or its first letter on a colour picked from the brand key. */
export function BrandMark({ label }: { label: string }) {
  const key = brandKey(label);
  if (ICONS[key]) return <span className="brand-svg" aria-hidden="true" dangerouslySetInnerHTML={{ __html: ICONS[key] }} />;
  let hash = 0;
  for (const char of key) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return (
    <span className="brand-letter" style={{ background: `hsl(${hash % 360} 60% 40%)` }} aria-hidden="true">
      {label.slice(0, 1).toUpperCase()}
    </span>
  );
}
