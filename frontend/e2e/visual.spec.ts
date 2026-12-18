import { expect, test } from "@playwright/test";
import { createVerifiedUser, logIn } from "./helpers";

// Screenshots of screens whose content does not depend on the clock or on random ids, in light
// and dark, at phone and desktop widths (the two Playwright projects). A change in how a
// screen looks fails the test; after an intended change run `pnpm e2e --update-snapshots`.
// Baselines are per operating system (Playwright adds the platform to the file name).

const PUBLIC = ["login", "register", "forgot-password"];
const APP = ["", "accounts", "compose", "drafts", "queue", "calendar?view=list", "settings"];

for (const scheme of ["light", "dark"] as const) {
  test.describe(`${scheme}`, () => {
    test.use({ colorScheme: scheme });

    for (const path of PUBLIC) {
      test(`${path} page`, async ({ page }) => {
        await page.goto(`/${path}`);
        await expect(page.getByRole("heading").first()).toBeVisible();
        await expect(page).toHaveScreenshot(`${path}-${scheme}.png`);
      });
    }

    test("the app screens", async ({ page, request }) => {
      await page.clock.setFixedTime(new Date("2026-12-01T09:00:00Z"));
      const { email } = await createVerifiedUser(request, "Visual Tester");
      await logIn(page, email);
      for (const path of APP) {
        await page.goto(`/${path}`);
        await expect(page.getByRole("main")).toBeVisible();
        await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
        await expect(page).toHaveScreenshot(`app-${path.replace(/[^a-z]+/g, "-") || "dashboard"}-${scheme}.png`, {
          mask: [page.getByRole("status")],
        });
      }
    });
  });
}
