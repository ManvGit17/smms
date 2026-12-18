import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type Problem = Schemas["ProblemDetails"];

const CSRF_HEADER = "X-CSRF-Token";
const SAFE = new Set(["GET", "HEAD", "OPTIONS"]);

let csrfToken = "";
let onSessionLost: () => void = () => {};

export function setCsrfToken(token: string): void {
  csrfToken = token;
}

export function getCsrfToken(): string {
  return csrfToken;
}

/** Called when the session cannot be renewed (the person must log in again). */
export function setSessionLostHandler(handler: () => void): void {
  onSessionLost = handler;
}

// The auth endpoints answer 401 for ordinary reasons (a wrong password), so they are never
// retried after a refresh.
function isAuthRequest(url: string): boolean {
  return new URL(url).pathname.startsWith("/api/v1/auth/");
}

let refreshing: Promise<boolean> | null = null;

/** Replace the session tokens. One refresh at a time: several requests that all got a 401
 *  share the same attempt, because using a refresh token twice would end the whole login. */
export function refreshSession(): Promise<boolean> {
  refreshing ??= (async () => {
    try {
      const res = await fetch("/api/v1/auth/refresh", { method: "POST", credentials: "same-origin" });
      if (!res.ok) return false;
      const body = (await res.json()) as Schemas["SessionOut"];
      csrfToken = body.csrf_token;
      return true;
    } catch {
      return false;
    } finally {
      setTimeout(() => (refreshing = null), 0);
    }
  })();
  return refreshing;
}

async function smmsFetch(request: Request): Promise<Response> {
  const retry = request.clone();
  if (!SAFE.has(request.method) && csrfToken) request.headers.set(CSRF_HEADER, csrfToken);
  const response = await fetch(request, { credentials: "same-origin" });
  if (response.status !== 401 || isAuthRequest(request.url)) return response;

  if (await refreshSession()) {
    if (!SAFE.has(retry.method)) retry.headers.set(CSRF_HEADER, csrfToken);
    return fetch(retry, { credentials: "same-origin" });
  }
  onSessionLost();
  return response;
}

export const api = createClient<paths>({ baseUrl: "", fetch: smmsFetch });

/** An error from the API, with the plain-language message it sent. */
export class ApiError extends Error {
  readonly status: number;
  readonly problem: Problem | undefined;
  readonly retryAfter: number | undefined;

  constructor(status: number, problem: Problem | undefined, retryAfter?: number) {
    super(problem?.detail ?? problem?.title ?? "Something went wrong. Please try again.");
    this.status = status;
    this.problem = problem;
    this.retryAfter = retryAfter;
  }

  /** The message for one form field, if the server named it. */
  fieldMessage(field: string): string | undefined {
    return this.problem?.errors?.find((e) => e.field === field)?.message;
  }
}

/** Unwrap an openapi-fetch result: return the data, or throw an `ApiError`. */
export async function unwrap<T>(
  result: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  let out;
  try {
    out = await result;
  } catch {
    throw new ApiError(0, {
      type: "urn:smms:problem:network",
      title: "No connection",
      status: 0,
      detail: "We could not reach the server. Check your connection and try again.",
      instance: "",
    });
  }
  if (out.error !== undefined || !out.response.ok) {
    const retry = Number(out.response.headers.get("Retry-After"));
    throw new ApiError(
      out.response.status,
      out.error as Problem | undefined,
      Number.isFinite(retry) && retry > 0 ? retry : undefined,
    );
  }
  return out.data as T;
}
