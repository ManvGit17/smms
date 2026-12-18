import { queryOptions } from "@tanstack/react-query";
import { api, ApiError, setCsrfToken, unwrap, type Schemas } from "./client";

export type Post = Schemas["PostOut"];
export type Target = Schemas["TargetOut"];
export type PostStatus = Post["status"];
export type Account = Schemas["AccountOut"];
export type Session = Schemas["SessionOut"];

export const keys = {
  session: ["session"] as const,
  accounts: ["accounts"] as const,
  posts: ["posts"] as const,
  post: (id: string) => ["posts", "one", id] as const,
  summary: ["summary"] as const,
  members: ["members"] as const,
  invitations: ["invitations"] as const,
  workspaces: ["workspaces"] as const,
  analytics: ["analytics"] as const,
};

/** Who is logged in. `null` means nobody (not an error). */
export const sessionQuery = queryOptions({
  queryKey: keys.session,
  staleTime: 5 * 60_000,
  retry: false,
  queryFn: async (): Promise<Session | null> => {
    try {
      const session = await unwrap(api.GET("/api/v1/auth/session"));
      setCsrfToken(session.csrf_token);
      return session;
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return null;
      throw e;
    }
  },
});

export const accountsQuery = queryOptions({
  queryKey: keys.accounts,
  queryFn: () => unwrap(api.GET("/api/v1/accounts", { params: { query: { limit: 100 } } })),
});

export interface PostFilters {
  status?: PostStatus[];
  sort?: "created_desc" | "scheduled_asc";
}

export const postsQuery = (filters: PostFilters = {}) =>
  queryOptions({
    queryKey: [...keys.posts, "list", filters] as const,
    queryFn: async () => {
      const items: Post[] = [];
      let cursor: string | null | undefined;
      // The queue and calendar need everything that matches, so follow the cursor.
      for (let page = 0; page < 20; page++) {
        const data = await unwrap(
          api.GET("/api/v1/posts", {
            params: { query: { ...(filters.status ? { status: filters.status } : {}), ...(filters.sort ? { sort: filters.sort } : {}), ...(cursor ? { cursor } : {}), limit: 100 } },
          }),
        );
        items.push(...data.items);
        cursor = data.next_cursor;
        if (!cursor) break;
      }
      return items;
    },
  });

export const postQuery = (id: string) =>
  queryOptions({
    queryKey: keys.post(id),
    queryFn: () => unwrap(api.GET("/api/v1/posts/{post_id}", { params: { path: { post_id: id } } })),
  });

export const summaryQuery = queryOptions({
  queryKey: keys.summary,
  queryFn: () => unwrap(api.GET("/api/v1/workspaces/current/summary")),
});

export const workspacesQuery = queryOptions({
  queryKey: keys.workspaces,
  queryFn: () => unwrap(api.GET("/api/v1/workspaces")),
});

export const membersQuery = queryOptions({
  queryKey: keys.members,
  queryFn: () => unwrap(api.GET("/api/v1/workspaces/current/members")),
});

export const invitationsQuery = queryOptions({
  queryKey: keys.invitations,
  queryFn: () => unwrap(api.GET("/api/v1/workspaces/current/invitations")),
});

export type AnalyticsFilters = {
  platform?: "Facebook" | "Twitter" | "Instagram" | "LinkedIn" | "Mastodon" | "Bluesky";
  since?: string;
  until?: string;
};

export const analyticsSummaryQuery = (filters: AnalyticsFilters = {}) =>
  queryOptions({
    queryKey: [...keys.analytics, "summary", filters] as const,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/analytics/summary", {
          params: {
            query: {
              ...(filters.platform ? { platform: filters.platform } : {}),
              ...(filters.since ? { since: filters.since } : {}),
              ...(filters.until ? { until: filters.until } : {}),
            },
          },
        }),
      ),
  });

export const analyticsPostsQuery = (filters: AnalyticsFilters = {}) =>
  queryOptions({
    queryKey: [...keys.analytics, "posts", filters] as const,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/analytics/posts", {
          params: {
            query: {
              ...(filters.platform ? { platform: filters.platform } : {}),
              ...(filters.since ? { since: filters.since } : {}),
              ...(filters.until ? { until: filters.until } : {}),
            },
          },
        }),
      ),
  });

export const analyticsPlatformsQuery = queryOptions({
  queryKey: [...keys.analytics, "platforms"],
  queryFn: () => unwrap(api.GET("/api/v1/analytics/platforms")),
});

export const trendingQuery = queryOptions({
  queryKey: [...keys.analytics, "trending"],
  queryFn: () => unwrap(api.GET("/api/v1/analytics/trending", { params: { query: { limit: 5 } } })),
});

export const analyticsPostQuery = (identifier: string) =>
  queryOptions({
    queryKey: [...keys.analytics, "post", identifier],
    queryFn: () => unwrap(api.GET("/api/v1/analytics/posts/{post_identifier}", { params: { path: { post_identifier: identifier } } })),
  });

export const transcriptionConfigQuery = queryOptions({
  queryKey: ["transcription", "config"] as const,
  staleTime: 60_000,
  queryFn: () => unwrap(api.GET("/api/v1/transcription/config")),
});
