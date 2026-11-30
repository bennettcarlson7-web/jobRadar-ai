/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    host: "127.0.0.1",
    proxy: {
      // SSE streams through: no buffering, long timeout.
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: false, timeout: 0, proxyTimeout: 0 },
    },
  },
  // Run on older phones and browsers too (Safari 14 / iOS 14, Chrome 87), not only the newest ones.
  build: { outDir: "dist", emptyOutDir: true, sourcemap: false, target: ["es2020", "chrome87", "edge88", "firefox78", "safari14"] },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./tests/setup.ts"],
    include: ["tests/**/*.test.{ts,tsx}"],
  },
});
