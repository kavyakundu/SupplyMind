import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// VITE_API_PROXY lets the e2e suite point the dev server at an isolated backend (default: local dev backend).
const api = process.env.VITE_API_PROXY ?? "http://127.0.0.1:8001";

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": api } },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.tsx"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: false,
    restoreMocks: true,
    testTimeout: 20_000,           // axe-core audits and the first load of the lazy canvas chunk are slow when files run in parallel
  },
});
