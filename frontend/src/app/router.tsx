import type { QueryClient } from "@tanstack/react-query";
import { createRootRouteWithContext, createRoute, createRouter, lazyRouteComponent, Outlet, redirect } from "@tanstack/react-router";
import { sessionQuery } from "@/api/queries";
import { Shell } from "@/app/shell";
import { AuthLayout } from "@/pages/auth-layout";
import { ForgotPasswordPage, LoginPage, RegisterPage, ResetPasswordPage, VerifyEmailPage } from "@/pages/auth";
import { NotFoundPage } from "@/pages/not-found";

interface RouterContext {
  queryClient: QueryClient;
}

const root = createRootRouteWithContext<RouterContext>()({
  component: () => <Outlet />,
  notFoundComponent: NotFoundPage,
});

// ---- public pages: a centred card, no navigation -----------------------------------
const publicLayout = createRoute({
  getParentRoute: () => root,
  id: "public",
  component: AuthLayout,
  beforeLoad: async ({ context }) => {
    // Someone who is already logged in has no business on the login page.
    const session = await context.queryClient.ensureQueryData(sessionQuery);
    if (session) throw redirect({ to: "/" });
  },
});

const str = (v: unknown) => (typeof v === "string" ? v : undefined);

const login = createRoute({
  getParentRoute: () => publicLayout,
  path: "login",
  validateSearch: (s: Record<string, unknown>) => ({ next: str(s.next), verified: s.verified === "1" || s.verified === 1 || s.verified === true ? true : undefined }),
  component: LoginPage,
});
const register = createRoute({ getParentRoute: () => publicLayout, path: "register", component: RegisterPage });
const forgot = createRoute({ getParentRoute: () => publicLayout, path: "forgot-password", component: ForgotPasswordPage });
const reset = createRoute({
  getParentRoute: () => publicLayout,
  path: "reset-password",
  validateSearch: (s: Record<string, unknown>) => ({ token: str(s.token) }),
  component: ResetPasswordPage,
});

// Open to anyone: the link in an email is followed whether or not the browser has a session.
const verify = createRoute({
  getParentRoute: () => root,
  path: "verify-email",
  validateSearch: (s: Record<string, unknown>) => ({ token: str(s.token) }),
  component: () => (
    <AuthLayout>
      <VerifyEmailPage />
    </AuthLayout>
  ),
});

// ---- the app: sidebar, top bar, command palette --------------------------------------
const app = createRoute({
  getParentRoute: () => root,
  id: "app",
  component: Shell,
  beforeLoad: async ({ context, location }) => {
    const session = await context.queryClient.ensureQueryData(sessionQuery);
    if (!session) throw redirect({ to: "/login", search: { next: location.href, verified: undefined } });
  },
});

const dashboard = createRoute({ getParentRoute: () => app, path: "/", component: lazyRouteComponent(() => import("@/pages/dashboard"), "DashboardPage") });
const accounts = createRoute({ getParentRoute: () => app, path: "accounts", component: lazyRouteComponent(() => import("@/pages/accounts"), "AccountsPage") });
const compose = createRoute({
  getParentRoute: () => app,
  path: "compose",
  validateSearch: (s: Record<string, unknown>) => ({ draft: str(s.draft) }),
  component: lazyRouteComponent(() => import("@/pages/compose"), "ComposePage"),
});
const drafts = createRoute({ getParentRoute: () => app, path: "drafts", component: lazyRouteComponent(() => import("@/pages/drafts"), "DraftsPage") });

export const QUEUE_FILTERS = ["all", "scheduled", "queued", "published", "failed", "needs_review"] as const;
const queue = createRoute({
  getParentRoute: () => app,
  path: "queue",
  validateSearch: (s: Record<string, unknown>) => ({
    status: (QUEUE_FILTERS as readonly string[]).includes(String(s.status)) ? (s.status as (typeof QUEUE_FILTERS)[number]) : ("all" as const),
    account: str(s.account),
    from: str(s.from),
    to: str(s.to),
  }),
  component: lazyRouteComponent(() => import("@/pages/queue"), "QueuePage"),
});
const calendar = createRoute({
  getParentRoute: () => app,
  path: "calendar",
  validateSearch: (s: Record<string, unknown>) => ({
    view: s.view === "week" || s.view === "list" ? (s.view as "week" | "list") : ("month" as const),
    date: str(s.date),
  }),
  component: lazyRouteComponent(() => import("@/pages/calendar"), "CalendarPage"),
});
const post = createRoute({ getParentRoute: () => app, path: "posts/$postId", component: lazyRouteComponent(() => import("@/pages/post-detail"), "PostDetailPage") });
const analytics = createRoute({ getParentRoute: () => app, path: "analytics", component: lazyRouteComponent(() => import("@/pages/analytics"), "AnalyticsPage") });
const team = createRoute({ getParentRoute: () => app, path: "team", component: lazyRouteComponent(() => import("@/pages/team"), "TeamPage") });
const settings = createRoute({ getParentRoute: () => app, path: "settings", component: lazyRouteComponent(() => import("@/pages/settings"), "SettingsPage") });
const invite = createRoute({
  getParentRoute: () => app,
  path: "accept-invitation",
  validateSearch: (s: Record<string, unknown>) => ({ token: str(s.token) }),
  component: lazyRouteComponent(() => import("@/pages/invite"), "InvitePage"),
});

const routeTree = root.addChildren([
  publicLayout.addChildren([login, register, forgot, reset]),
  verify,
  app.addChildren([dashboard, accounts, compose, drafts, queue, calendar, post, analytics, team, settings, invite]),
]);

export function makeRouter(queryClient: QueryClient) {
  return createRouter({ routeTree, context: { queryClient }, defaultPreload: "intent", scrollRestoration: true });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof makeRouter>;
  }
}
