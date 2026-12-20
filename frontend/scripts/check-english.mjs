/** Fails when a Vietnamese text of the pages has no English in src/i18n/en.json, or the two use different {0}, {1}…. */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { strings, VIETNAMESE } from "./strings.mjs";

const source = fileURLToPath(new URL("../src", import.meta.url));
const english = JSON.parse(readFileSync(source + "/i18n/en.json", "utf8"));
const places = (text) => (text.match(/\{\d+\}/g) ?? []).sort().join();
const problems = [
  ...[...strings(source)].filter(([key]) => VIETNAMESE.test(key) && !(key in english)).map(([key, file]) => `${file}: no English for ${JSON.stringify(key)}`),
  ...Object.entries(english).filter(([key, value]) => !value || places(key) !== places(value)).map(([key]) => `en.json: check the English of ${JSON.stringify(key)}`),
];
if (problems.length) {
  console.error(problems.join("\n"));
  process.exit(1);
}
