import { Link } from "react-router-dom";

import { BrandMark } from "./BrandMark";
import { Icon } from "./ui";

/** Filter chips: "Tất cả", then each brand with its count, sorted by name. */
export function BrandChips({ brands, current, to }: { brands: string[]; current: string; to: (brand: string) => string }) {
  const counts = new Map<string, number>();
  for (const brand of brands) counts.set(brand, (counts.get(brand) ?? 0) + 1);
  const sorted = [...counts].sort(([a], [b]) => a.localeCompare(b, "vi", { sensitivity: "base" }));
  const chip = (label: string, value: string, count: number) => (
    <Link key={value || "all"} className="outline-button" to={to(value)} aria-current={value === current ? "true" : undefined}>
      {value ? <BrandMark label={label} /> : <Icon name="grid" />}
      {label}
      <span className="chip-count">{count}</span>
    </Link>
  );
  return (
    <nav className="related-tabs brand-chips" aria-label="Thương hiệu">
      {chip("Tất cả", "", brands.length)}
      {sorted.map(([label, count]) => chip(label, label, count))}
    </nav>
  );
}
