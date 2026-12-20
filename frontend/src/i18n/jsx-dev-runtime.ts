import * as react from "react/jsx-dev-runtime";

import { translated } from ".";

export const Fragment = react.Fragment;
export const jsxDEV: typeof react.jsxDEV = (type, props, ...rest) => react.jsxDEV(type, translated(type, props), ...rest);
