import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the API runs on the backend's loopback port; it accepts writes only from its own origin.
const backend = "http://127.0.0.1:4194";

export default defineConfig({
  // Every JSX text goes through src/i18n, which shows it in the chosen language.
  plugins: [react({ jsxImportSource: "@i18n" })],
  resolve: { alias: { "@i18n": "/src/i18n" } },
  optimizeDeps: { exclude: ["@i18n/jsx-runtime", "@i18n/jsx-dev-runtime"] }, // ours, not a package: no stale copy in the dev cache
  server: { proxy: { "/api": { target: backend, changeOrigin: true, headers: { Origin: backend } } } },
});
