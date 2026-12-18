import { expect, test } from "@playwright/test";
import { connectAccount, createVerifiedUser, logIn } from "./helpers";

/** The local time (as a datetime-local value) a minute or two from now. */
function soon(minutes: number): string {
  const d = new Date(Date.now() + minutes * 60_000);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}

test("connect a fake account, write a post, schedule it and watch it publish", async ({ page, request }) => {
  const { email } = await createVerifiedUser(request, "Maya Scheduler");
  await logIn(page, email);
  await connectAccount(page, `e2e-page-${Date.now()}`);

  await page.goto("/compose");
  await page.getByRole("checkbox").first().check({ force: true });
  await page.getByLabel("What do you want to say?").fill("Hello from the end-to-end test");
  await expect(page.getByRole("region", { name: "Facebook preview" }).or(page.getByLabel("Facebook preview"))).toContainText("Hello from the end-to-end test");

  // It is saved as a draft by itself, without pressing anything.
  await expect(page.getByText(/Saved \d/)).toBeVisible({ timeout: 15_000 });

  await page.getByRole("button", { name: "Schedule…" }).click();
  await page.getByLabel("Date and time").fill(soon(2));
  await page.getByRole("dialog").getByRole("button", { name: "Schedule" }).click();

  // The post page. It flips to published on its own, without a refresh.
  await expect(page.getByText("Scheduled", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("Published", { exact: true }).first()).toBeVisible({ timeout: 200_000 });
  await expect(page.getByText("Hello from the end-to-end test")).toBeVisible();
});

test("publish now: a failing account shows its error and can be retried", async ({ page, request }) => {
  const { email } = await createVerifiedUser(request, "Omar Publisher");
  await logIn(page, email);
  await connectAccount(page, "fake-always-perm");

  await page.goto("/compose");
  await page.getByRole("checkbox").first().check({ force: true });
  await page.getByLabel("What do you want to say?").fill("This one is rejected");
  await page.getByRole("button", { name: "Publish now" }).click();

  await expect(page.getByText("Failed", { exact: true }).first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/rejected the content/).first()).toBeVisible();

  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("Attempts: 2")).toBeVisible({ timeout: 60_000 });
});

test("deleting a draft offers Undo and never uses a browser dialog", async ({ page, request }) => {
  const { email } = await createVerifiedUser(request, "Dee Drafts");
  await logIn(page, email);
  page.on("dialog", () => {
    throw new Error("a browser dialog opened");
  });
  await page.goto("/compose");
  await page.getByLabel("What do you want to say?").fill("A draft to delete");
  await expect(page.getByText(/Saved \d/)).toBeVisible({ timeout: 15_000 });

  await page.goto("/drafts");
  await expect(page.getByText("A draft to delete")).toBeVisible();
  await page.getByRole("button", { name: "Delete draft" }).click();
  await expect(page.getByText("A draft to delete")).toBeHidden();
  await page.getByRole("button", { name: "Undo" }).click();
  await page.reload();
  await expect(page.getByText("A draft to delete")).toBeVisible();
});
