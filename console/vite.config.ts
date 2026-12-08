import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In development the API runs on 127.0.0.1:8000 (make api) and Vite proxies /v1 to it.
// In production FastAPI serves dist/ itself: one origin, no CORS (ADR 0011).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/v1": "http://127.0.0.1:8000",
      "/health": "http://127.0.0.1:8000",
    },
  },
  build: { outDir: "dist", emptyOutDir: true, sourcemap: false },
  test: { environment: "jsdom", include: ["src/**/*.test.tsx", "src/**/*.test.ts"] },
});
