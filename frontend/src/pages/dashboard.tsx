import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { PenSquare, Plug } from "lucide-react";
import { analyticsSummaryQuery, postsQuery, summaryQuery, trendingQuery } from "@/api/queries";
import { PostStatusBadge } from "@/components/post-status";
import { buttonStyles } from "@/components/ui/button";
import { Card, EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui/feedback";
import { useMe } from "@/lib/auth";
import { formatDateTime } from "@/lib/format";
import { rulesFor } from "@/lib/platforms";

const ROLE_TIPS: Record<string, string> = {
  Admin: "You can do everything here: write and publish posts, connect accounts, see analytics and manage your team.",
  Creator: "You can write, schedule and publish posts, connect accounts and see analytics.",
  Analyst: "You can see accounts, posts and analytics. Ask an Admin if you need to change something.",
  Client: "You can see accounts and posts. Ask an Admin if you need to change something.",
};

function Stat({ label, value, to, search }: { label: string; value: number | undefined; to: "/accounts" | "/drafts" | "/queue"; search?: { status: "scheduled" | "published" | "failed" } }) {
  return (
    <Link to={to} {...(search ? { search: { ...search, account: undefined, from: undefined, to: undefined } } : {})} className="group block rounded-lg border border-line bg-surface p-4 shadow-card transition-colors hover:border-primary">
      <p className="text-sm text-muted">{label}</p>
      <p className="mt-1 text-3xl font-semibold tabular-nums">{value === undefined ? <Skeleton className="h-9 w-12" /> : value}</p>
    </Link>
  );
}

export function DashboardPage() {
  const me = useMe();
  const summary = useQuery(summaryQuery);
  const upcoming = useQuery(postsQuery({ status: ["scheduled"], sort: "scheduled_asc" }));
  const canSeeAnalytics = me.can("view_analytics");
  const trending = useQuery({ ...trendingQuery, enabled: canSeeAnalytics });
  const totals = useQuery({ ...analyticsSummaryQuery(), enabled: canSeeAnalytics });
  const hour = new Date().getHours();
  const greeting = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";

  return (
    <>
      <PageHeader
        title={`${greeting}, ${me.user.name.split(" ")[0]}`}
        description={ROLE_TIPS[me.workspace.role]}
        actions={
          me.can("edit_posts") && (
            <Link to="/compose" search={{ draft: undefined }} className={buttonStyles()}>
              <PenSquare aria-hidden /> New post
            </Link>
          )
        }
      />

      {summary.isError ? (
        <ErrorState message="We could not load your numbers." onRetry={() => void summary.refetch()} />
      ) : (
        <section aria-label="At a glance" className="grid grid-cols-2 gap-3 md:grid-cols-5">
          <Stat label="Connected accounts" value={summary.data?.accounts} to="/accounts" />
          <Stat label="Drafts" value={summary.data?.drafts} to="/drafts" />
          <Stat label="Scheduled" value={summary.data?.scheduled} to="/queue" search={{ status: "scheduled" }} />
          <Stat label="Published" value={summary.data?.published} to="/queue" search={{ status: "published" }} />
          <Stat label="Failed" value={summary.data?.failed} to="/queue" search={{ status: "failed" }} />
        </section>
      )}

      {summary.data && summary.data.accounts === 0 && me.can("manage_accounts") && (
        <div className="mt-6">
          <EmptyState
            title="Connect your first account"
            icon={<Plug className="size-8" />}
            action={
              <Link to="/accounts" className={buttonStyles()}>
                Connect an account
              </Link>
            }
          >
            Posts are sent to your social accounts, so start by connecting one.
          </EmptyState>
        </div>
      )}

      <div className="mt-8 grid gap-6 lg:grid-cols-2">
        <Card className="p-5">
          <h2 className="mb-3 text-base font-semibold">Coming up</h2>
          {upcoming.isPending ? (
            <div className="grid gap-2">
              <Skeleton className="h-12" />
              <Skeleton className="h-12" />
            </div>
          ) : upcoming.isError ? (
            <ErrorState message="We could not load scheduled posts." onRetry={() => void upcoming.refetch()} />
          ) : upcoming.data.length === 0 ? (
            <p className="text-sm text-muted">Nothing is scheduled. Write a post and pick a time, and it will show up here.</p>
          ) : (
            <ul className="divide-y divide-line">
              {upcoming.data.slice(0, 5).map((p) => (
                <li key={p.id} className="flex items-center justify-between gap-3 py-2.5">
                  <Link to="/posts/$postId" params={{ postId: p.id }} className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium">{p.title || p.content || "Untitled post"}</p>
                    <p className="text-xs text-muted">{formatDateTime(p.scheduled_at, me.zone)}</p>
                  </Link>
                  <PostStatusBadge status={p.status} />
                </li>
              ))}
            </ul>
          )}
        </Card>

        {canSeeAnalytics && (
          <Card className="p-5">
            <h2 className="mb-1 text-base font-semibold">Top posts</h2>
            <p className="mb-3 text-xs text-muted">Engagement over the last 30 days.</p>
            {trending.isPending ? (
              <Skeleton className="h-24" />
            ) : trending.isError ? (
              <ErrorState message="We could not load analytics." onRetry={() => void trending.refetch()} />
            ) : (
              <>
                {totals.data && (
                  <p className="mb-3 text-sm text-muted">
                    {totals.data.total_posts} posts · {totals.data.total_likes} likes · {totals.data.total_comments} comments
                  </p>
                )}
                <ol className="divide-y divide-line">
                  {trending.data.items.map((t) => (
                    <li key={t.post_identifier} className="flex items-center justify-between gap-3 py-2 text-sm">
                      <span className="min-w-0">
                        <span className="block truncate">{t.content_summary || "Untitled post"}</span>
                        <span className="text-xs text-muted">{rulesFor(t.platform).name}</span>
                      </span>
                      <span className="tabular-nums text-muted">{t.engagement_rate}% engagement</span>
                    </li>
                  ))}
                </ol>
              </>
            )}
          </Card>
        )}
      </div>
    </>
  );
}
