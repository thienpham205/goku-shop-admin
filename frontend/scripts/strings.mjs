/** Every Vietnamese text the pages can show, as dictionary keys: a template's values become {0}, {1}, … */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { parseSync } from "vite";

export const VIETNAMESE = /[àáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]/i;

/** JSX text as React gets it: lines trimmed and joined with one space. */
const jsxText = (value) =>
  value
    .split("\n")
    .map((line, index, lines) => (index ? line.trimStart() : line).replace(index < lines.length - 1 ? /\s+$/ : /$^/, ""))
    .filter(Boolean)
    .join(" ")
    .replace(/&(lt|gt|amp|quot|nbsp);/g, (_, name) => ({ lt: "<", gt: ">", amp: "&", quot: '"', nbsp: "\u00a0" })[name]);

export function strings(folder) {
  const found = new Map();
  const add = (text, file) => {
    const key = text.trim();
    if (/\p{L}/u.test(key.replace(/\{\d+\}/g, "")) && !found.has(key)) found.set(key, file);
  };
  for (const name of readdirSync(folder, { recursive: true })) {
    if (!/\.tsx?$/.test(name) || /i18n/.test(name)) continue;
    const file = join(folder, name);
    const visit = (node) => {
      if (!node || typeof node !== "object") return;
      if (Array.isArray(node)) return node.forEach(visit);
      if (node.type === "JSXText") add(jsxText(node.value), name);
      else if (node.type === "Literal" && typeof node.value === "string") add(node.value, name);
      else if (node.type === "TemplateLiteral")
        add(node.quasis.map((part, index) => part.value.cooked + (index < node.expressions.length ? `{${index}}` : "")).join(""), name);
      for (const value of Object.values(node)) visit(value);
    };
    visit(parseSync(file, readFileSync(file, "utf8")).program);
  }
  return found;
}
