import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the API runs on the backend's loopback port; it accepts writes only from its own origin.
const backend = "http://127.0.0.1:4194";

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": { target: backend, changeOrigin: true, headers: { Origin: backend } } } },
});
