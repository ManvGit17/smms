import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import { ListChecks, RotateCw, Trash2 } from "lucide-react";
import { accountsQuery, postsQuery, type Post, type PostStatus } from "@/api/queries";
import { PostRow } from "@/components/post-card";
import { Button, buttonStyles } from "@/components/ui/button";
import { Card, EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui/feedback";
import { Field, Input, Select } from "@/components/ui/form";
import { useDeletePost, usePostActions } from "@/features/post-actions";
import { useMe } from "@/lib/auth";
import { dayKey } from "@/lib/format";
import { rulesFor } from "@/lib/platforms";
import { cn } from "@/lib/utils";

type Filter = "all" | "scheduled" | "queued" | "published" | "failed" | "needs_review";

const TABS: { id: Filter; label: string; statuses: PostStatus[] }[] = [
  { id: "all", label: "Everything", statuses: ["scheduled", "queued", "publishing", "published", "partially_failed", "failed", "needs_review"] },
  { id: "scheduled", label: "Scheduled", statuses: ["scheduled"] },
  { id: "queued", label: "Sending", statuses: ["queued", "publishing"] },
  { id: "published", label: "Published", statuses: ["published"] },
  { id: "failed", label: "Failed", statuses: ["failed", "partially_failed"] },
  { id: "needs_review", label: "Needs a decision", statuses: ["needs_review"] },
];

export function QueuePage() {
  const me = useMe();
  const search = useSearch({ from: "/app/queue" });
  const navigate = useNavigate({ from: "/queue" });
  const tab = TABS.find((t) => t.id === search.status) ?? TABS[0]!;
  const all = useQuery(postsQuery({ status: TABS[0]!.statuses }));
  const accounts = useQuery(accountsQuery);
  const del = useDeletePost();
  const actions = usePostActions();
  const canEdit = me.can("edit_posts");

  const setFilter = (patch: Partial<typeof search>) => void navigate({ search: (prev) => ({ ...prev, ...patch }), replace: true });

  const counts = new Map<Filter, number>();
  for (const t of TABS) counts.set(t.id, all.data?.filter((p) => t.statuses.includes(p.status)).length ?? 0);

  const when = (p: Post) => dayKey(p.published_at ?? p.scheduled_at ?? p.created_at, me.zone);
  const moment = (p: Post) => p.published_at ?? p.scheduled_at ?? p.created_at;
  // What is coming up first, soonest first; everything else newest first.
  const direction = tab.id === "scheduled" ? 1 : -1;
  const shown = (all.data ?? [])
    .filter((p) => tab.statuses.includes(p.status))
    .sort((a, b) => direction * (new Date(moment(a)).getTime() - new Date(moment(b)).getTime()))
    .filter((p) => !search.account || p.targets.some((t) => t.social_account_id === search.account))
    .filter((p) => !search.from || when(p) >= search.from)
    .filter((p) => !search.to || when(p) <= search.to);
  const filtered = !!(search.account || search.from || search.to);

  return (
    <>
      <PageHeader title="Queue" description="Everything that is scheduled, being sent, or already out." />

      <div role="tablist" aria-label="Filter by status" className="mb-4 flex flex-wrap gap-1.5">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            type="button"
            aria-selected={tab.id === t.id}
            onClick={() => setFilter({ status: t.id })}
            className={cn("rounded-full border px-3 py-1 text-sm transition-colors", tab.id === t.id ? "border-primary bg-primary-soft font-medium text-primary" : "border-line hover:bg-surface-2")}
          >
            {t.label} <span className="tabular-nums text-muted">{counts.get(t.id)}</span>
          </button>
        ))}
      </div>

      <div className="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-[1fr_1fr_1fr_auto] sm:items-end">
        <Field label="Account" className="col-span-2 sm:col-span-1">
          {(p) => (
            <Select {...p} value={search.account ?? ""} onChange={(e) => setFilter({ account: e.target.value || undefined })}>
              <option value="">All accounts</option>
              {accounts.data?.items.map((a) => (
                <option key={a.id} value={a.id}>
                  {rulesFor(a.platform).name} · {a.display_name || a.account_id}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="From">{(p) => <Input {...p} type="date" value={search.from ?? ""} onChange={(e) => setFilter({ from: e.target.value || undefined })} />}</Field>
        <Field label="To">{(p) => <Input {...p} type="date" value={search.to ?? ""} onChange={(e) => setFilter({ to: e.target.value || undefined })} />}</Field>
        {filtered && (
          <Button variant="ghost" onClick={() => setFilter({ account: undefined, from: undefined, to: undefined })}>
            Clear filters
          </Button>
        )}
      </div>

      {all.isPending ? (
        <Card className="grid gap-3 p-5">
          <Skeleton className="h-14" />
          <Skeleton className="h-14" />
          <Skeleton className="h-14" />
        </Card>
      ) : all.isError ? (
        <ErrorState message={all.error.message} onRetry={() => void all.refetch()} />
      ) : shown.length === 0 ? (
        <EmptyState
          title={filtered ? "Nothing matches these filters" : "Nothing here yet"}
          icon={<ListChecks className="size-8" />}
          action={
            filtered ? (
              <Button variant="secondary" onClick={() => setFilter({ account: undefined, from: undefined, to: undefined })}>
                Clear filters
              </Button>
            ) : canEdit ? (
              <Link to="/compose" search={{ draft: undefined }} className={buttonStyles()}>
                Write a post
              </Link>
            ) : undefined
          }
        >
          {filtered ? "Try a wider date range or another account." : "Scheduled and published posts appear here."}
        </EmptyState>
      ) : (
        <Card className="px-5">
          <ul className="divide-y divide-line" aria-live="polite">
            {shown.map((p) => (
              <PostRow
                key={p.id}
                post={p}
                zone={me.zone}
                actions={
                  canEdit && (
                    <div className="flex items-center gap-1">
                      {(p.status === "failed" || p.status === "partially_failed") && (
                        <Button variant="secondary" size="sm" onClick={() => void actions.retry(p)}>
                          <RotateCw aria-hidden /> Try again
                        </Button>
                      )}
                      {p.status === "needs_review" && (
                        <Link to="/posts/$postId" params={{ postId: p.id }} className={buttonStyles({ variant: "secondary", size: "sm" })}>
                          Decide
                        </Link>
                      )}
                      {p.status === "scheduled" && (
                        <Button variant="ghost" size="icon" aria-label="Delete scheduled post" onClick={() => del(p)}>
                          <Trash2 aria-hidden />
                        </Button>
                      )}
                    </div>
                  )
                }
              />
            ))}
          </ul>
        </Card>
      )}
    </>
  );
}
