import { defineConfig, devices } from "@playwright/test";

// The tests drive the real stack: PostgreSQL, Kafka, Redis, the API, the workers and the
// page. Start them first (see the README, "Running the web interface"). The API must run with
// SMMS_ENV=development and write its log to var/api.log, because that is where the emailed
// links appear.
export default defineConfig({
  testDir: "./e2e",
  timeout: 240_000,
  expect: { timeout: 10_000, toHaveScreenshot: { maxDiffPixelRatio: 0.02, animations: "disabled" } },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:5173",
    timezoneId: "Asia/Kolkata", // fixed, so the time-zone behaviour is the same on every machine
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 800 } } },
    { name: "phone", use: { ...devices["Pixel 5"], viewport: { width: 375, height: 760 } }, testMatch: /(visual|a11y)\.spec\.ts/ },
  ],
});
