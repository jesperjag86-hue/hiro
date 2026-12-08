import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Dev server: /api/* is forwarded to the API started with
// `make dev-api` (port 8010; 8000 is used by another app here), like nginx does in Docker.
// Keep in sync with API_DEV_PORT in the Makefile.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": {
        target: "http://localhost:8010",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test-setup.ts"],
  },
});
