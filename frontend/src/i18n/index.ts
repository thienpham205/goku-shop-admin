/** The English version: React's JSX runtime (jsx-runtime.ts) passes every text through tr(), so pages stay written in Vietnamese. */
import { Link } from "react-router-dom";

const KEY = "language";
// The bots link here in their customer's language.
const asked = new URLSearchParams(location.search).get("lang");
if (asked === "vi" || asked === "en") {
  localStorage.setItem(KEY, asked);
  history.replaceState(null, "", location.pathname);
}
export const language = localStorage.getItem(KEY) === "en" ? "en" : "vi";
document.documentElement.lang = language;

export function setLanguage(value: "vi" | "en") {
  localStorage.setItem(KEY, value);
  location.reload();
}

/** Vietnamese text → English; {0}, {1}… stand for the values put into the text. */
const words: Record<string, string> = language === "en" ? (await import("./en.json")).default : {};
const literal = (key: string) => key.replace(/\{\d+\}/g, "");
// The template with the most fixed text wins, so a short one never takes a longer sentence apart.
const templates = Object.keys(words)
  .filter((key) => /\{\d+\}/.test(key) && literal(key) !== "")
  .sort((a, b) => literal(b).length - literal(a).length)
  .map((key) => ({
    pattern: new RegExp("^" + key.split(/\{\d+\}/).map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("(.*?)") + "$", "s"),
    places: [...key.matchAll(/\{(\d+)\}/g)].map((match) => match[1]),
    english: words[key],
  }));
const known = new Map<string, string>();

function translate(text: string): string {
  if (Object.hasOwn(words, text)) return words[text];
  // Long texts are what people wrote (descriptions, guides), not the app's own sentences.
  if (text.length > 400 || !/[à-ỹđ]/i.test(text)) return text;
  for (const { pattern, places, english } of templates) {
    const match = pattern.exec(text);
    if (match) return english.replace(/\{(\d+)\}/g, (_, place) => tr(match[places.indexOf(place) + 1]));
  }
  return text.includes(" · ") ? text.split(" · ").map(tr).join(" · ") : text;
}

/** The text in the chosen language; text the dictionary does not know (names, descriptions) stays as it is. */
export function tr(text: string): string {
  if (language === "vi") return text;
  let result = known.get(text);
  if (result === undefined) {
    const [, before, body, after] = /^(\s*)(.*?)(\s*)$/s.exec(text)!;
    result = before + translate(body) + after;
    if (known.size > 5000) known.clear();
    known.set(text, result);
  }
  return result;
}

const ATTRIBUTES = ["placeholder", "title", "aria-label", "alt", "label"];
const children = (value: unknown): unknown => (typeof value === "string" ? tr(value) : Array.isArray(value) ? value.map(children) : value);

/** The props of a browser element, fragment or Link with the text translated. Other components pass theirs on to one of these. */
export function translated<P>(type: unknown, props: P): P {
  if (language === "vi" || (type !== Link && typeof type !== "string" && typeof type !== "symbol")) return props;
  const source = props as Record<string, unknown>;
  if (source.translate === "no") return props;
  const result: Record<string, unknown> = { ...source };
  if ("children" in source && type !== "pre") result.children = children(source.children);
  for (const name of ATTRIBUTES) if (typeof source[name] === "string") result[name] = tr(source[name]);
  // An option without a value submits its text: keep submitting the original.
  if (type === "option" && source.value === undefined) result.value = source.children;
  return result as P;
}
