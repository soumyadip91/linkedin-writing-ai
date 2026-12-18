import { defineConfig, devices } from "@playwright/test";

// Browser end-to-end tests for workflows A–H (docs/DEVELOPMENT.md). Both servers start here:
// - the real API, with deterministic provider doubles and an in-process job loop (backend/tests/e2e/server.py),
//   against its own database `writing_ai_e2e`;
// - the production build of this app, proxying /api to that API.
// Set E2E_SKIP_BUILD=1 to reuse an existing build made with API_ORIGIN=http://127.0.0.1:8100.

const API_PORT = 8100;
const WEB_PORT = 3100;
const apiOrigin = `http://127.0.0.1:${API_PORT}`;
const webCommand = process.env.E2E_SKIP_BUILD
  ? `pnpm exec next start -p ${WEB_PORT}`
  : `pnpm build && pnpm exec next start -p ${WEB_PORT}`;

export default defineConfig({
  testDir: "./e2e",
  timeout: 90_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: `http://localhost:${WEB_PORT}`,
    trace: "off",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: "uv run alembic upgrade head && uv run python -m tests.e2e.server",
      cwd: "../backend",
      url: `${apiOrigin}/api/v1/health/live`,
      timeout: 120_000,
      reuseExistingServer: !process.env.CI,
      env: {
        DATABASE_URL:
          process.env.E2E_DATABASE_URL ?? "postgresql+asyncpg://writing_ai:writing_ai@127.0.0.1:5432/writing_ai_e2e",
        REDIS_URL: process.env.E2E_REDIS_URL ?? "redis://127.0.0.1:6379/14",
        FRONTEND_URL: `http://localhost:${WEB_PORT}`,
        CORS_ORIGINS: `http://localhost:${WEB_PORT}`,
        APP_ENV: "test",
        EMAIL_BACKEND: "memory",
      },
    },
    {
      command: webCommand,
      url: `http://localhost:${WEB_PORT}/login`,
      timeout: 300_000,
      reuseExistingServer: !process.env.CI,
      env: { API_ORIGIN: apiOrigin, NEXT_TELEMETRY_DISABLED: "1" },
    },
  ],
});
