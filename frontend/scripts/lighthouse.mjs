// Runs Lighthouse (mobile settings, the default) on the main screens of the production
// build served by the API, as a logged-in person, and prints the scores.
//
//   pnpm build   (once, in frontend/)
//   start the stack with SMMS_ENV=development and SMMS_RATE_LIMIT_ENABLED=false
//   pnpm lighthouse
//
// Thresholds: accessibility 95, performance 90, best practices 95.
import { chromium } from "@playwright/test";
import lighthouse from "lighthouse";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

const BASE = process.env.LH_BASE_URL ?? "http://127.0.0.1:8000";
const API_LOG = process.env.SMMS_API_LOG ?? path.resolve(import.meta.dirname, "../../var/api.log");
const PASSWORD = "correct horse battery staple";
const THRESHOLDS = { performance: 90, accessibility: 95, "best-practices": 95 };
const PORT = 9333;

async function post(url, data, headers = {}) {
  const r = await fetch(BASE + url, { method: "POST", headers: { "content-type": "application/json", ...headers }, body: JSON.stringify(data) });
  return r;
}

async function createUser() {
  const email = `lh-${Date.now()}@example.com`;
  await post("/api/v1/auth/register", { name: "Lighthouse Tester", email, password: PASSWORD });
  await new Promise((r) => setTimeout(r, 1500));
  const log = readFileSync(API_LOG, "utf8").split(/\r?\n/);
  const line = log.reverse().find((l) => l.includes(`Email verification link for ${email}`));
  const token = new URL(line.split(": ").pop().trim()).searchParams.get("token");
  const v = await post("/api/v1/auth/verify-email", { token });
  if (!v.ok) throw new Error("could not verify the test user");
  return email;
}

const email = await createUser();
const userDataDir = mkdtempSync(path.join(tmpdir(), "smms-lh-"));
const context = await chromium.launchPersistentContext(userDataDir, { args: [`--remote-debugging-port=${PORT}`], headless: true });
const rows = [];
let failed = false;

const RUNS = Number(process.env.LH_RUNS ?? 3); // timings on a shared machine are noisy: take the median
const median = (xs) => [...xs].sort((x, y) => x - y)[Math.floor(xs.length / 2)];

async function audit(screen) {
  const runs = [];
  for (let i = 0; i < RUNS; i++) {
    const result = await lighthouse(BASE + screen, { port: PORT, output: "json", logLevel: "error", onlyCategories: Object.keys(THRESHOLDS), disableStorageReset: true });
    runs.push(Object.fromEntries(Object.entries(result.lhr.categories).map(([k, v]) => [k, Math.round(v.score * 100)])));
  }
  const scores = Object.fromEntries(Object.keys(THRESHOLDS).map((k) => [k, median(runs.map((r) => r[k]))]));
  const bad = Object.entries(THRESHOLDS).filter(([k, min]) => scores[k] < min);
  if (bad.length) failed = true;
  rows.push({ screen, ...scores, runs, ok: bad.length === 0 });
  console.log(`${bad.length ? "FAIL" : "PASS"}  ${screen.padEnd(11)} performance ${scores.performance}  accessibility ${scores.accessibility}  best-practices ${scores["best-practices"]}  (median of ${RUNS}; performance runs: ${runs.map((r) => r.performance).join(", ")})`);
}

await audit("/login"); // before logging in: a logged-in browser is redirected away from it

const page = await context.newPage();
await page.goto(`${BASE}/login`);
await page.getByLabel("Email").fill(email);
await page.getByLabel("Password").fill(PASSWORD);
await page.getByRole("button", { name: "Log in" }).click();
await page.getByRole("heading", { name: /Good/ }).waitFor();

const only = process.env.LH_SCREENS?.split(",");
for (const screen of ["/", "/compose", "/queue", "/calendar", "/accounts", "/analytics"]) if (!only || only.includes(screen)) await audit(screen);
await context.close();
writeFileSync(path.resolve(import.meta.dirname, "../lighthouse-report.json"), JSON.stringify({ at: new Date().toISOString(), base: BASE, thresholds: THRESHOLDS, rows }, null, 2));
console.log(failed ? "Some screens are below the thresholds." : "All screens meet the thresholds.");
process.exit(failed ? 1 : 0);
