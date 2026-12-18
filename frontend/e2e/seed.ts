import { expect, type Page } from "@playwright/test";
import { createVerifiedUser, PASSWORD } from "./helpers";

interface Seeded {
  email: string;
  api: ReturnType<typeof apiFor>;
  accountIds: string[];
  draftId: string;
  scheduledId: string;
  failedId: string;
  publishedId: string;
}

function apiFor(page: Page, csrf: string) {
  const headers = { "X-CSRF-Token": csrf };
  return {
    async post<T = Record<string, unknown>>(url: string, data?: unknown): Promise<T> {
      const r = await page.request.post(url, { data, headers });
      expect(r.ok(), `${url}: ${await r.text()}`).toBeTruthy();
      return (r.status() === 204 ? {} : await r.json()) as T;
    },
    async get<T = Record<string, unknown>>(url: string): Promise<T> {
      const r = await page.request.get(url);
      expect(r.ok(), `${url}: ${await r.text()}`).toBeTruthy();
      return (await r.json()) as T;
    },
  };
}

/** A workspace with two accounts and one post in each state, created through the API.
 *  The browser is left logged in as that person. */
export async function seedWorkspace(page: Page, name = "Priya Seed"): Promise<Seeded> {
  const { email } = await createVerifiedUser(page.request, name);
  const login = await page.request.post("/api/v1/auth/login", { data: { email, password: PASSWORD } });
  expect(login.ok()).toBeTruthy();
  const api = apiFor(page, ((await login.json()) as { csrf_token: string }).csrf_token);

  const fb = await api.post<{ id: string }>("/api/v1/accounts", { platform: "Facebook", account_id: "acme-page", display_name: "Acme Page" });
  const tw = await api.post<{ id: string }>("/api/v1/accounts", { platform: "Twitter", account_id: "acme_handle", display_name: "Acme on X" });
  const bad = await api.post<{ id: string }>("/api/v1/accounts", { platform: "LinkedIn", account_id: "fake-always-perm", display_name: "Rejects everything" });

  const draft = await api.post<{ id: string }>("/api/v1/posts", { title: "Spring launch", content: "A draft we are still polishing.", account_ids: [fb.id] });

  const scheduled = await api.post<{ id: string }>("/api/v1/posts", { title: "Weekend sale", content: "Our weekend sale starts Saturday.", account_ids: [fb.id, tw.id] });
  await api.post(`/api/v1/posts/${scheduled.id}/schedule`, { scheduled_at: new Date(Date.now() + 3 * 86400_000).toISOString() });

  const published = await api.post<{ id: string }>("/api/v1/posts", { title: "Hello world", content: "We are live!", account_ids: [fb.id] });
  await api.post(`/api/v1/posts/${published.id}/publish`);

  const failed = await api.post<{ id: string }>("/api/v1/posts", { title: "Will be rejected", content: "This post is rejected by the platform.", account_ids: [bad.id] });
  await api.post(`/api/v1/posts/${failed.id}/publish`);

  for (const [id, status] of [[published.id, "published"], [failed.id, "failed"]] as const) {
    await expect
      .poll(async () => (await api.get<{ status: string }>(`/api/v1/posts/${id}`)).status, { timeout: 60_000, message: `post ${id} should become ${status}` })
      .toBe(status);
  }
  return { email, api, accountIds: [fb.id, tw.id, bad.id], draftId: draft.id, scheduledId: scheduled.id, failedId: failed.id, publishedId: published.id };
}
