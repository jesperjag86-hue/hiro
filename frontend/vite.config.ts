import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Dev server, like nginx does in Docker (frontend/nginx.conf):
//   /api/runs, /api/info -> the run service, `make dev-runs` (port 8011)
//   /api/*               -> the pipeline API, `make dev-api` (port 8010; 8000 is used by another app here)
// Keep in sync with the Makefile (API_DEV_PORT) and backend/service/settings.py (port).
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      // The more specific paths first.
      "/api/runs": { target: "http://localhost:8011" },
      "/api/info": { target: "http://localhost:8011" },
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
