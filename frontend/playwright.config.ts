import { defineConfig } from "@playwright/test";

const port = Number(process.env.SQP_E2E_PORT ?? 8123);

export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    trace: "off",
    screenshot: "off",
    // Otherwise axe can measure contrast while a dialog is still fading in.
    contextOptions: { reducedMotion: "reduce" },
  },
  webServer: {
    command: "bash e2e/start-server.sh",
    url: `http://127.0.0.1:${port}/api/health`,
    reuseExistingServer: false,
    timeout: 120_000,
    stdout: "ignore",
    stderr: "pipe",
  },
});
