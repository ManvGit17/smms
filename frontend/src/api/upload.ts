import { ApiError, getCsrfToken, refreshSession, type Problem, type Schemas } from "./client";

/** Upload files to a post with real progress (fetch cannot report upload progress, so this
 *  uses XMLHttpRequest). One automatic retry after renewing an expired session. */
export function uploadMedia(
  postId: string,
  files: File[],
  onProgress: (fraction: number) => void,
): Promise<Schemas["PostOut"]> {
  const attempt = () =>
    new Promise<Schemas["PostOut"]>((resolve, reject) => {
      const form = new FormData();
      for (const f of files) form.append("files", f, f.name);
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `/api/v1/posts/${postId}/media`);
      xhr.setRequestHeader("X-CSRF-Token", getCsrfToken());
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
      xhr.onerror = () =>
        reject(new ApiError(0, { type: "urn:smms:problem:network", title: "No connection", status: 0, detail: "The upload was interrupted. Check your connection and try again.", instance: "" }));
      xhr.onload = () => {
        let body: unknown;
        try {
          body = JSON.parse(xhr.responseText);
        } catch {
          body = undefined;
        }
        if (xhr.status >= 200 && xhr.status < 300) resolve(body as Schemas["PostOut"]);
        else reject(new ApiError(xhr.status, body as Problem | undefined));
      };
      xhr.send(form);
    });

  return attempt().catch(async (e: unknown) => {
    if (e instanceof ApiError && e.status === 401 && (await refreshSession())) return attempt();
    throw e;
  });
}
