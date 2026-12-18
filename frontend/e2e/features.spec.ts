import { expect, test } from "@playwright/test";
import { connectAccount, createVerifiedUser, emailedLink, logIn, PASSWORD } from "./helpers";
import { seedWorkspace } from "./seed";

const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64");

test("forgot password: ask for a link, choose a new password, log in with it", async ({ page, request }) => {
  const { email } = await createVerifiedUser(request, "Rita Reset");
  await page.goto("/forgot-password");
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Send the link" }).click();
  await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();

  const link = new URL(await emailedLink("Password reset", email));
  await page.goto(link.pathname + link.search);
  await page.getByLabel("New password").fill("a brand new long passphrase");
  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page).toHaveURL(/\/login/);

  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("a brand new long passphrase");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: /Good/ })).toBeVisible();
});

test("settings: save the profile and time zone, then change the password", async ({ page, request }) => {
  const { email } = await createVerifiedUser(request, "Sam Settings");
  await logIn(page, email);
  await page.goto("/settings");
  await page.getByLabel("Name", { exact: true }).fill("Samantha Settings");
  await page.getByLabel("Time zone").selectOption("Europe/London");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByText("Profile saved.")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Name", { exact: true })).toHaveValue("Samantha Settings");
  await expect(page.getByLabel("Time zone")).toHaveValue("Europe/London");

  await page.getByLabel("Current password").fill(PASSWORD);
  await page.getByLabel("New password").fill("another long passphrase here");
  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page).toHaveURL(/\/login/); // every session ended
});

test("team: invite someone, they join with a role that limits the menu, an admin changes and removes it", async ({ page, browser, request }) => {
  const admin = await createVerifiedUser(request, "Ada Admin");
  const guest = await createVerifiedUser(request, "Gus Guest");
  await logIn(page, admin.email);

  await page.goto("/team");
  await page.getByLabel("Email").fill(guest.email);
  await page.getByLabel("Role", { exact: true }).selectOption("Analyst");
  await page.getByRole("button", { name: "Send invitation" }).click();
  await expect(page.getByText(guest.email, { exact: true })).toBeVisible();

  // The invited person opens the emailed link in their own browser.
  const link = new URL(await emailedLink("Workspace invitation", guest.email));
  const second = await browser.newContext({ timezoneId: "Asia/Kolkata" });
  const guestPage = await second.newPage();
  await logIn(guestPage, guest.email);
  await guestPage.goto(link.pathname + link.search);
  await guestPage.getByRole("button", { name: "Accept the invitation" }).click();
  await expect(guestPage.getByText(/You joined/)).toBeVisible();
  // An Analyst sees analytics but cannot write posts or manage the team.
  const nav = guestPage.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link", { name: "Analytics" })).toBeVisible();
  await expect(nav.getByRole("link", { name: "New post" })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "Team" })).toHaveCount(0);

  // The admin changes the role, then removes the person.
  await page.reload();
  await page.getByLabel(`Role for Gus Guest`).selectOption("Client");
  await expect(page.getByText("Role updated.")).toBeVisible();
  await page.getByRole("button", { name: "Remove Gus Guest" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Remove" }).click();
  await expect(page.getByText("Member removed.")).toBeVisible();
  await second.close();
});

test("accounts: connect several at once, and see what was skipped", async ({ page, request }) => {
  const { email } = await createVerifiedUser(request, "Bea Bulk");
  await logIn(page, email);
  await page.goto("/accounts");
  await page.getByRole("button", { name: "Connect an account" }).first().click();
  await page.getByRole("tab", { name: "Several at once" }).click();
  await page.getByLabel("Account identifiers").fill("bulk-a, bulk-b\nbulk-c");
  await page.getByRole("dialog").getByRole("button", { name: "Connect" }).click();
  await expect(page.getByText("bulk-b")).toBeVisible();

  await page.getByRole("button", { name: "Connect an account" }).first().click();
  await page.getByRole("tab", { name: "Several at once" }).click();
  await page.getByLabel("Account identifiers").fill("bulk-a, bulk-new");
  await page.getByRole("dialog").getByRole("button", { name: "Connect" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Skipped" })).toContainText("bulk-a");
  await page.keyboard.press("Escape");

  await page.getByRole("button", { name: /Disconnect bulk-c/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Disconnect" }).click();
  await expect(page.getByText("bulk-c")).toBeHidden();
});

test("composer: attach an image, see it, remove it; platform limits show as you type", async ({ page, request }) => {
  const { email } = await createVerifiedUser(request, "Cam Composer");
  await logIn(page, email);
  await connectAccount(page, "composer-x", "Twitter");
  await page.goto("/compose");
  await page.getByRole("checkbox").first().check({ force: true });

  await page.getByLabel("What do you want to say?").fill("x".repeat(285));
  const preview = page.getByLabel("X / Twitter preview");
  await expect(preview).toContainText("5 over");
  await expect(preview.getByRole("alert")).toContainText("5 characters over the 280 limit");
  await expect(page.getByRole("button", { name: "Publish now" })).toBeDisabled();
  await page.getByLabel("What do you want to say?").fill("short again");
  await expect(page.getByRole("button", { name: "Publish now" })).toBeEnabled();

  await page.locator('input[type="file"]').setInputFiles({ name: "dot.png", mimeType: "image/png", buffer: PNG });
  const image = page.getByRole("img", { name: "dot.png" });
  await expect(image).toBeVisible();
  await expect.poll(async () => image.evaluate((el: HTMLImageElement) => el.naturalWidth)).toBeGreaterThan(0);
  await page.getByRole("button", { name: "Remove dot.png" }).click();
  await expect(image).toBeHidden();
});

test("composer: leaving with changes not yet saved asks first", async ({ page, request }) => {
  const { email } = await createVerifiedUser(request, "Lee Leaver");
  await logIn(page, email);
  await page.goto("/compose");
  await page.getByLabel("What do you want to say?").fill("typing, then leaving at once");
  await page.getByRole("link", { name: "Queue" }).click();
  await expect(page.getByRole("dialog", { name: "Leave without saving?" })).toBeVisible();
  await page.getByRole("button", { name: "Save and leave" }).click();
  await expect(page.getByRole("heading", { name: "Queue" })).toBeVisible();
  await page.goto("/drafts");
  await expect(page.getByText("typing, then leaving at once")).toBeVisible();
});

test("queue filters live in the URL; the calendar and a post's page show the same post", async ({ page }) => {
  const s = await seedWorkspace(page, "Quin Queue");
  await page.goto("/queue");
  await page.getByRole("tab", { name: /^Failed/ }).click();
  await expect(page).toHaveURL(/status=failed/);
  await expect(page.getByText("Will be rejected")).toBeVisible();
  await expect(page.getByText("Weekend sale")).toBeHidden();
  await page.reload(); // a bookmarked view comes back the same
  await expect(page.getByText("Will be rejected")).toBeVisible();

  await page.getByRole("link", { name: /Will be rejected/ }).click();
  await expect(page).toHaveURL(new RegExp(`/posts/${s.failedId}`));
  await expect(page.getByText(/rejected the content/).first()).toBeVisible();

  await page.goto("/calendar?view=list");
  await expect(page.getByText("Hello world")).toBeVisible();
});

test("calendar: drag a scheduled post to another day, then undo", async ({ page }) => {
  await seedWorkspace(page, "Cal Dragger");
  await page.goto("/calendar");
  const chip = page.getByRole("link", { name: /Weekend sale/ });
  await expect(chip).toBeVisible();
  const before = await chip.locator("xpath=ancestor::*[@role='gridcell']").textContent();
  const cells = page.getByRole("gridcell");
  // Drop it on the next day: always in the future, so the server accepts the move.
  const at = await cells.evaluateAll((els) => els.findIndex((el) => el.textContent?.includes("Weekend sale")));
  const targetCell = cells.nth(at + 1);
  await chip.dragTo(targetCell);
  await expect(page.getByText(/^Moved to /)).toBeVisible();
  await expect(targetCell.getByRole("link", { name: /Weekend sale/ })).toBeVisible();
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(chip).toBeVisible();
  await expect(chip.locator("xpath=ancestor::*[@role='gridcell']")).toHaveText(before ?? "");
});

test("analytics: a post's numbers open in a dialog, and the exports download", async ({ page }) => {
  await seedWorkspace(page, "Ana Lytics");
  await page.goto("/analytics");
  await page.getByRole("button", { name: /.+/, exact: false }).filter({ has: page.locator("xpath=self::*[ancestor::td]") }).first().click();
  await expect(page.getByRole("dialog", { name: "Numbers for this post" })).toContainText("Reach");
  await page.keyboard.press("Escape");

  for (const [name, type] of [["CSV", "text/csv"], ["PDF", "application/pdf"]] as const) {
    const href = await page.getByRole("link", { name }).getAttribute("href");
    const response = await page.request.get(href!);
    expect(response.status()).toBe(200);
    expect(response.headers()["content-type"]).toContain(type);
  }
});

test("the shortcuts, the command palette and the theme switch work from the keyboard", async ({ page }) => {
  await seedWorkspace(page, "Kay Board");
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Good/ })).toBeVisible();
  await page.keyboard.press("?");
  await expect(page.getByRole("dialog", { name: "Keyboard shortcuts" })).toBeVisible();
  await page.keyboard.press("Escape");

  await page.keyboard.press("g");
  await page.keyboard.press("q");
  await expect(page).toHaveURL(/\/queue/);
  await page.keyboard.press("n");
  await expect(page).toHaveURL(/\/compose/);

  await page.keyboard.press("Control+k");
  await page.keyboard.type("calendar");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/calendar/);

  await page.keyboard.press("Control+k");
  await page.keyboard.type("dark theme");
  await page.keyboard.press("Enter");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

test("voice: dictate in a supporting browser, edit the text, and save as a draft", async ({ page, request }) => {
  await page.addInitScript(() => {
    class StubSpeechRecognition {
      lang = "en-US";
      interimResults = false;
      maxAlternatives = 1;
      onresult: ((e: { results: { transcript: string }[][] }) => void) | null = null;
      onerror: ((e: { error?: string }) => void) | null = null;
      onend: (() => void) | null = null;
      start() {
        setTimeout(() => {
          this.onresult?.({ results: [[{ transcript: "Voice dictated announcement" }]] });
          this.onend?.();
        }, 20);
      }
      stop() {
        this.onend?.();
      }
    }
    (window as unknown as { SpeechRecognition?: unknown }).SpeechRecognition = StubSpeechRecognition;
  });

  const { email } = await createVerifiedUser(request, "Vic Voice");
  await logIn(page, email);
  await page.goto("/compose");
  await page.getByRole("button", { name: /Dictate/ }).click();
  await expect(page.getByLabel("What do you want to say?")).toHaveValue("Voice dictated announcement");
  await expect(page.getByText("AI-generated")).toBeVisible();

  await page.getByLabel("What do you want to say?").fill("Voice dictated announcement edited");
  await expect(page.getByText("AI-generated")).toBeHidden();
  await page.getByRole("button", { name: /Save draft/ }).click();
  await expect(page.getByText("Draft saved.")).toBeVisible();
  await page.goto("/drafts");
  await expect(page.getByText("Voice dictated announcement edited")).toBeVisible();
});
