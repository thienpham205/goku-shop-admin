import * as react from "react/jsx-runtime";

import { translated } from ".";

export const Fragment = react.Fragment;
export const jsx: typeof react.jsx = (type, props, key) => react.jsx(type, translated(type, props), key);
export const jsxs: typeof react.jsxs = (type, props, key) => react.jsxs(type, translated(type, props), key);
