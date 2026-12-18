import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";
import {
  type AnalyticsFilters,
  analyticsPlatformsQuery,
  analyticsPostQuery,
  analyticsPostsQuery,
  analyticsSummaryQuery,
  trendingQuery,
} from "@/api/queries";
import { buttonStyles } from "@/components/ui/button";
import { Card, EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui/feedback";
import { Field, Input, Select } from "@/components/ui/form";
import { Dialog } from "@/components/ui/overlay";
import { useMe } from "@/lib/auth";
import { formatDate } from "@/lib/format";
import { rulesFor } from "@/lib/platforms";

type PlatformName = NonNullable<AnalyticsFilters["platform"]>;

function Stat({ label, value }: { label: string; value: number | undefined }) {
  return (
    <Card className="p-4">
      <p className="text-sm text-muted">{label}</p>
      <p className="mt-1 text-3xl font-semibold tabular-nums">{value === undefined ? <Skeleton className="h-9 w-16" /> : value.toLocaleString()}</p>
    </Card>
  );
}

function PostMetricsDialog({ identifier, onClose }: { identifier: string | undefined; onClose: () => void }) {
  const details = useQuery({ ...analyticsPostQuery(identifier ?? ""), enabled: !!identifier });
  return (
    <Dialog open={!!identifier} onOpenChange={(o) => !o && onClose()} title="Numbers for this post" description="Collected from the platform.">
      {details.isPending ? (
        <Skeleton className="h-32" />
      ) : details.isError ? (
        <ErrorState message={details.error.message} onRetry={() => void details.refetch()} />
      ) : (
        <div className="grid gap-3 text-sm">
          <p>{details.data.summary}</p>
          <dl className="grid grid-cols-2 gap-2">
            {(
              [
                ["Reach", details.data.metrics.reach],
                ["Likes", details.data.metrics.likes],
                ["Comments", details.data.metrics.comments],
                ["Shares", details.data.metrics.shares],
                ["Engagement", `${details.data.metrics.engagement_rate}%`],
              ] as const
            ).map(([label, value]) => (
              <div key={label} className="rounded-md bg-surface-2 p-3">
                <dt className="text-xs text-muted">{label}</dt>
                <dd className="text-lg font-semibold tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
    </Dialog>
  );
}

function exportHref(kind: "csv" | "pdf", filters: AnalyticsFilters) {
  const params = new URLSearchParams();
  if (filters.platform) params.set("platform", filters.platform);
  if (filters.since) params.set("since", filters.since);
  if (filters.until) params.set("until", filters.until);
  const qs = params.toString();
  return `/api/v1/analytics/export.${kind}${qs ? `?${qs}` : ""}`;
}

export function AnalyticsPage() {
  const me = useMe();
  const [platform, setPlatform] = useState<PlatformName>();
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [openPost, setOpenPost] = useState<string>();

  const filters: AnalyticsFilters = {
    ...(platform ? { platform } : {}),
    ...(since ? { since } : {}),
    ...(until ? { until } : {}),
  };

  const summary = useQuery(analyticsSummaryQuery(filters));
  const platforms = useQuery(analyticsPlatformsQuery);
  const posts = useQuery(analyticsPostsQuery(filters));
  const trending = useQuery(trendingQuery);

  if (!me.can("view_analytics")) return <EmptyState title="Your role cannot see analytics">Ask an Admin if you need access.</EmptyState>;

  return (
    <>
      <PageHeader
        title="Analytics"
        description="How your published posts are doing."
        actions={
          <>
            <a href={exportHref("csv", filters)} download className={buttonStyles({ variant: "secondary" })}>
              <Download aria-hidden /> CSV
            </a>
            <a href={exportHref("pdf", filters)} download className={buttonStyles({ variant: "secondary" })}>
              <Download aria-hidden /> PDF
            </a>
          </>
        }
      />

      {summary.isError ? (
        <ErrorState message={summary.error.message} onRetry={() => void summary.refetch()} />
      ) : (
        <section aria-label="Totals" className="grid gap-3 sm:grid-cols-3">
          <Stat label="Posts" value={summary.data?.total_posts} />
          <Stat label="Likes" value={summary.data?.total_likes} />
          <Stat label="Comments" value={summary.data?.total_comments} />
        </section>
      )}

      <div className="mt-8 grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Card className="p-5">
          <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
            <h2 className="text-base font-semibold">Posts</h2>
            <div className="flex flex-wrap items-end gap-3">
              <Field label="From" className="w-40">
                {(p) => <Input {...p} type="date" value={since} onChange={(e) => setSince(e.target.value)} />}
              </Field>
              <Field label="To" className="w-40">
                {(p) => <Input {...p} type="date" value={until} onChange={(e) => setUntil(e.target.value)} />}
              </Field>
              <Field label="Platform" className="w-44">
                {(p) => (
                  <Select {...p} value={platform ?? ""} onChange={(e) => setPlatform((e.target.value || undefined) as PlatformName | undefined)}>
                    <option value="">All platforms</option>
                    {platforms.data?.items.map((pl) => (
                      <option key={pl.platform_name} value={pl.platform_name}>
                        {pl.platform_name}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            </div>
          </div>
          {posts.isPending ? (
            <Skeleton className="h-40" />
          ) : posts.isError ? (
            <ErrorState message={posts.error.message} onRetry={() => void posts.refetch()} />
          ) : posts.data.items.length === 0 ? (
            <EmptyState title="No published posts in this range">Publish a post or clear the filters to see numbers here.</EmptyState>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <caption className="sr-only">Likes and comments per post</caption>
                <thead>
                  <tr className="border-b border-line text-left text-xs text-muted">
                    <th scope="col" className="py-2 pr-3 font-medium">Post</th>
                    <th scope="col" className="py-2 pr-3 font-medium">Platform</th>
                    <th scope="col" className="py-2 pr-3 font-medium">Date</th>
                    <th scope="col" className="py-2 pr-3 text-right font-medium">Likes</th>
                    <th scope="col" className="py-2 text-right font-medium">Comments</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {posts.data.items.map((p) => (
                    <tr key={p.post_identifier}>
                      <td className="max-w-56 truncate py-2 pr-3">
                        <button type="button" className="max-w-full truncate rounded text-left font-medium text-primary underline underline-offset-2" onClick={() => setOpenPost(p.post_identifier)}>
                          {p.content_summary}
                        </button>
                      </td>
                      <td className="py-2 pr-3">{rulesFor(p.platform_name).name}</td>
                      <td className="py-2 pr-3 text-muted">{formatDate(p.post_date, me.zone)}</td>
                      <td className="py-2 pr-3 text-right tabular-nums">{p.likes_count}</td>
                      <td className="py-2 text-right tabular-nums">{p.comments_count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card className="p-5">
          <h2 className="mb-3 text-base font-semibold">Highest engagement</h2>
          {trending.isPending ? (
            <Skeleton className="h-40" />
          ) : trending.isError ? (
            <ErrorState message={trending.error.message} onRetry={() => void trending.refetch()} />
          ) : trending.data.items.length === 0 ? (
            <p className="text-sm text-muted">No published posts in the last 30 days yet.</p>
          ) : (
            <ol className="divide-y divide-line">
              {trending.data.items.map((t, i) => (
                <li key={t.post_identifier} className="flex items-center gap-3 py-2.5 text-sm">
                  <span className="grid size-6 place-items-center rounded-full bg-primary-soft text-xs font-semibold text-primary">{i + 1}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate">{t.content_summary || "Untitled post"}</span>
                    <span className="text-xs text-muted">{rulesFor(t.platform).name}</span>
                  </span>
                  <span className="tabular-nums">{t.engagement_rate}%</span>
                </li>
              ))}
            </ol>
          )}
        </Card>
      </div>
      <PostMetricsDialog identifier={openPost} onClose={() => setOpenPost(undefined)} />
    </>
  );
}
