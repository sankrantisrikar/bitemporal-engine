import { existsSync } from "node:fs";
import { defineConfig } from "@playwright/test";

// Two servers: the real engine on its own scratch data, and the static replay build.
const API = 8131;
const REPLAY = 8132;
// A server with nothing to serve would only time out. The replay tests check for the build.
const hasReplay = existsSync("dist-replay/index.html");
const python = process.env.TM_PYTHON ?? "../.venv/bin/python";

export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  workers: 4,
  timeout: 40_000,
  expect: { timeout: 15_000 },
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { viewport: { width: 1360, height: 900 }, trace: "retain-on-failure", actionTimeout: 10_000 },
  projects: [
    { name: "live", testIgnore: /replay/, use: { baseURL: `http://127.0.0.1:${API}` } },
    { name: "replay", testMatch: /replay/, use: { baseURL: `http://127.0.0.1:${REPLAY}` } },
  ],
  webServer: [
    {
      command: `node scripts/serve-fresh.mjs ${python} ${API}`,
      url: `http://127.0.0.1:${API}/api/datasets`,
      timeout: 120_000,
    },
    ...(hasReplay
      ? [
          {
            command: `npx vite preview --outDir dist-replay --host 127.0.0.1 --port ${REPLAY} --strictPort`,
            url: `http://127.0.0.1:${REPLAY}/`,
            timeout: 15_000,
          },
        ]
      : []),
  ],
});
