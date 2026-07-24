import { defineConfig } from "vitest/config";

// The backend (engine.io.web) listens on 127.0.0.1:8000. Pin 127.0.0.1 in
// both places — on Windows `localhost` and `127.0.0.1` don't always resolve to
// the same interface, which silently breaks the dev proxy.
const BACKEND = "http://127.0.0.1:8000";

export default defineConfig({
  server: {
    proxy: {
      "/api": { target: BACKEND, changeOrigin: true },
      "/ws": { target: BACKEND, ws: true, changeOrigin: true },
    },
  },
  build: {
    // Served by FastAPI's StaticFiles mount at web/dist.
    outDir: "dist",
  },
  test: {
    environment: "node",
    include: ["tests/**/*.test.ts"],
  },
});
