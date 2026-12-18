import { expect, type APIRequestContext, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import path from "node:path";

export const PASSWORD = "correct horse battery staple";
const API_LOG = process.env.SMMS_API_LOG ?? path.resolve(import.meta.dirname, "../../var/api.log");

export function uniqueEmail(prefix = "e2e"): string {
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}@example.com`;
}

/** The link the server "emailed" (in development it writes it to its log). */
export async function emailedLink(kind: "Email verification" | "Password reset" | "Workspace invitation", email: string): Promise<string> {
  const pattern = new RegExp(`${kind} link for ${email.replace(/[.+]/g, "\\$&")}: (\\S+[?&]token=[\\w-]+\\.[\\w-]+\\.[\\w-]{43})(?:\\s|$)`);
  let link: string | undefined;
  await expect
    .poll(
      () => {
        // The server may be half-way through writing the last line: only whole lines count.
        const text = readFileSync(API_LOG, "utf8");
        const whole = text.endsWith("\n") ? text : text.slice(0, text.lastIndexOf("\n") + 1);
        const matches = whole.split(/\r?\n/).map((l) => l.match(pattern)?.[1]).filter(Boolean);
        link = matches.at(-1);
        return link;
      },
      { message: `waiting for the ${kind} link for ${email} in ${API_LOG}`, timeout: 20_000 },
    )
    .toBeTruthy();
  return link as string;
}

/** Sign up and verify through the API (fast), for tests whose subject is something else. */
export async function createVerifiedUser(request: APIRequestContext, name = "Test Person"): Promise<{ email: string }> {
  const email = uniqueEmail();
  const reg = await request.post("/api/v1/auth/register", { data: { name, email, password: PASSWORD } });
  expect(reg.status()).toBe(202);
  const link = new URL(await emailedLink("Email verification", email));
  const verified = await request.post("/api/v1/auth/verify-email", { data: { token: link.searchParams.get("token") } });
  expect(verified.ok()).toBeTruthy();
  return { email };
}

export async function logIn(page: Page, email: string): Promise<void> {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: /Good (morning|afternoon|evening)/ })).toBeVisible();
  // New accounts are in UTC; accept the offer to use this device's zone, as a person would.
  const useDevice = page.getByRole("region", { name: "Time zone" }).getByRole("button", { name: /^Use / });
  if (await useDevice.isVisible()) {
    await useDevice.click();
    await expect(page.getByRole("region", { name: "Time zone" })).toBeHidden();
  }
}

export async function connectAccount(page: Page, identifier: string, platform = "Facebook"): Promise<void> {
  await page.goto("/accounts");
  await page.getByRole("button", { name: "Connect an account" }).first().click();
  await page.getByLabel("Platform").selectOption({ value: platform });
  await page.getByLabel("Account identifier").fill(identifier);
  await page.getByRole("dialog").getByRole("button", { name: "Connect" }).click();
  await expect(page.getByText(identifier)).toBeVisible();
}
