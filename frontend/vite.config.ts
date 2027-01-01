import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: { "/api": { target: "http://localhost:8000", changeOrigin: false } },
  },
  // ~175 kB gzipped, almost all React, React Router and TanStack; revisit when feature screens land.
  // No inlining: the content security policy allows fonts only as files from this origin, not as data: URLs.
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 700, assetsInlineLimit: 0 },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: false,
  },
});
