import { expect, test } from "@playwright/test";
import { createVerifiedUser, logIn } from "./helpers";

const LIST_SCREENS: {
  path: string;
  apiPattern: string;
  emptyText: RegExp;
  readyText: RegExp;
}[] = [
  { path: "/accounts", apiPattern: "**/api/v1/accounts*", emptyText: /No accounts yet/, readyText: /No accounts yet/ },
  { path: "/drafts", apiPattern: "**/api/v1/posts*", emptyText: /No drafts/, readyText: /No drafts/ },
  { path: "/queue", apiPattern: "**/api/v1/posts*", emptyText: /Nothing here yet/, readyText: /Nothing here yet/ },
  { path: "/calendar?view=list", apiPattern: "**/api/v1/posts*", emptyText: /Nothing this month/, readyText: /Nothing this month/ },
  { path: "/analytics", apiPattern: "**/api/v1/analytics/posts*", emptyText: /No published posts in this range/, readyText: /No published posts in this range/ },
  { path: "/team", apiPattern: "**/api/v1/workspaces/current/members*", emptyText: /No open invitations/, readyText: /State Checker/ },
];

test("every list screen renders loading, empty, and error states with retry", async ({ page, request }) => {
  const { email } = await createVerifiedUser(request, "State Checker");
  await logIn(page, email);

  for (const screen of LIST_SCREENS) {
    // 1. Hold API response -> loading skeleton is visible -> release -> empty state appears.
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route(screen.apiPattern, async (route) => {
      await gate;
      await route.continue();
    });
    try {
      await page.goto(screen.path);
      await expect(page.getByRole("main")).toBeVisible();
      await expect(page.locator(".animate-shimmer").first()).toBeVisible();
    } finally {
      release();
    }
    await expect(page.getByText(screen.emptyText).first()).toBeVisible();
    await page.unroute(screen.apiPattern);

    // 2. Server 500 -> ErrorState with Retry button; unroute + Retry recovers cleanly.
    let fail = true;
    await page.route(screen.apiPattern, async (route) => {
      if (fail) {
        await route.fulfill({
          status: 500,
          contentType: "application/problem+json",
          body: JSON.stringify({
            type: "urn:smms:problem:internal-error",
            title: "Internal server error",
            status: 500,
            detail: "Simulated server failure for list error-state check.",
            instance: screen.path,
          }),
        });
      } else {
        await route.continue();
      }
    });

    await page.goto(screen.path);
    const alert = page.getByRole("alert").filter({ hasText: /Simulated server failure|Something went wrong/ }).first();
    await expect(alert).toBeVisible();
    const retry = alert.getByRole("button", { name: "Try again" });
    await expect(retry).toBeVisible();

    fail = false;
    await retry.click();
    await expect(page.getByText(screen.readyText).first()).toBeVisible();
    await page.unroute(screen.apiPattern);
  }
});
