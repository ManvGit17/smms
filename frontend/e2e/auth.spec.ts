import { expect, test } from "@playwright/test";
import { emailedLink, logIn, PASSWORD, uniqueEmail } from "./helpers";

test("sign up, verify the email, log in and log out", async ({ page }) => {
  const email = uniqueEmail("signup");

  await page.goto("/register");
  await page.getByLabel("Your name").fill("Asha Rao");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("too short");
  // Live validation: the message appears next to the field while typing.
  await expect(page.getByText(/Use at least 15 characters/)).toBeVisible();
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();

  // Logging in before verifying is refused with a plain explanation.
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("alert").filter({ hasText: /verify/i })).toBeVisible();

  // The link from the email.
  const link = new URL(await emailedLink("Email verification", email));
  await page.goto(link.pathname + link.search);
  await expect(page.getByRole("heading", { name: "Email verified" })).toBeVisible();

  await page.getByRole("link", { name: "Log in" }).click();
  await expect(page.getByText("Your email is verified")).toBeVisible();
  await logIn(page, email);
  await expect(page.getByRole("heading", { name: /Asha/ })).toBeVisible();

  await page.getByRole("button", { name: /Account menu/ }).click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login/);
});

test("a wrong password gives one clear message and keeps the email", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill("nobody@example.com");
  await page.getByLabel("Password").fill("not the password at all");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page.getByLabel("Email")).toHaveValue("nobody@example.com");
});

test("pages that need a login send you to the login page and back", async ({ page, request }) => {
  const { createVerifiedUser } = await import("./helpers");
  const { email } = await createVerifiedUser(request);
  await page.goto("/queue");
  await expect(page).toHaveURL(/\/login\?next=/);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: "Queue" })).toBeVisible();
});
