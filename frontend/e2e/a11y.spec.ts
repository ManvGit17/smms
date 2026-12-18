import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { seedWorkspace } from "./seed";

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

async function scan(page: Page, label: string): Promise<void> {
  const results = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  const bad = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  const report = bad.map((v) => `${v.id} (${v.impact}): ${v.help}\n   ${v.nodes.slice(0, 3).map((n) => n.target.join(" ")).join("\n   ")}`).join("\n");
  expect(bad, `${label} has serious or critical accessibility problems:\n${report}`).toEqual([]);
}

const PUBLIC = ["/login", "/register", "/forgot-password", "/reset-password?token=x"];

for (const scheme of ["light", "dark"] as const) {
  test.describe(`${scheme} theme`, () => {
    test.use({ colorScheme: scheme });

    test("logged-out pages have no serious accessibility problems", async ({ page }) => {
      for (const path of PUBLIC) {
        await page.goto(path);
        await expect(page.getByRole("heading").first()).toBeVisible();
        await scan(page, `${path} (${scheme})`);
      }
    });

    test("every screen of the app has no serious accessibility problems", async ({ page }) => {
      const s = await seedWorkspace(page, `Axe ${scheme}`);
      const screens: [string, () => Promise<void>][] = [
        ["/", async () => void (await expect(page.getByRole("heading", { name: /Good/ })).toBeVisible())],
        ["/accounts", async () => void (await expect(page.getByText("Acme Page")).toBeVisible())],
        ["/compose", async () => void (await expect(page.getByLabel("What do you want to say?")).toBeVisible())],
        [`/compose?draft=${s.draftId}`, async () => void (await expect(page.getByLabel("What do you want to say?")).toHaveValue(/polishing/))],
        ["/drafts", async () => void (await expect(page.getByText("Spring launch")).toBeVisible())],
        ["/queue", async () => void (await expect(page.getByText("Weekend sale")).toBeVisible())],
        ["/queue?status=failed", async () => void (await expect(page.getByText("Will be rejected")).toBeVisible())],
        ["/calendar", async () => void (await expect(page.getByRole("grid")).toBeVisible())],
        ["/calendar?view=list", async () => void (await expect(page.getByRole("tab", { name: "list" })).toBeVisible())],
        [`/posts/${s.failedId}`, async () => void (await expect(page.getByText("Will be rejected").first()).toBeVisible())],
        ["/analytics", async () => void (await expect(page.getByRole("heading", { name: "Analytics" })).toBeVisible())],
        ["/team", async () => void (await expect(page.getByRole("heading", { name: "Members" })).toBeVisible())],
        ["/settings", async () => void (await expect(page.getByRole("heading", { name: "Profile" })).toBeVisible())],
      ];
      for (const [path, ready] of screens) {
        await page.goto(path);
        await ready();
        await scan(page, `${path} (${scheme})`);
      }
    });

    test("the open menus and dialogs have no serious accessibility problems", async ({ page }) => {
      await seedWorkspace(page, `Axe overlay ${scheme}`);
      await page.goto("/");
      await expect(page.getByRole("heading", { name: /Good/ })).toBeVisible();
      await page.keyboard.press("Control+k");
      await expect(page.getByRole("dialog", { name: "Command palette" })).toBeVisible();
      await scan(page, `command palette (${scheme})`);
      await page.keyboard.press("Escape");
      await page.keyboard.press("?");
      await expect(page.getByRole("dialog", { name: "Keyboard shortcuts" })).toBeVisible();
      await scan(page, `shortcuts (${scheme})`);
    });
  });
}
