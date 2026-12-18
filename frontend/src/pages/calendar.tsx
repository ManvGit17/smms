import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import { CalendarDays, ChevronLeft, ChevronRight } from "lucide-react";
import { useMemo, useState } from "react";
import { postsQuery, type Post } from "@/api/queries";
import { PostRow } from "@/components/post-card";
import { Button, buttonStyles } from "@/components/ui/button";
import { Badge, Card, EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui/feedback";
import { usePostActions } from "@/features/post-actions";
import { useMe } from "@/lib/auth";
import { addDays, addMonths, dayLabel, monthGrid, sameMonth, WEEKDAYS, weekDays } from "@/lib/calendar";
import { dayKey, formatTime, instantToZoned, zonedToInstant } from "@/lib/format";
import { notifyWithUndo } from "@/lib/toast";
import { cn } from "@/lib/utils";

const CAL_STATUSES: Post["status"][] = ["scheduled", "queued", "publishing", "published", "partially_failed", "failed", "needs_review"];

function Chip({ post, zone, draggable }: { post: Post; zone: string; draggable: boolean }) {
  const at = post.published_at ?? post.scheduled_at ?? post.created_at;
  const tone = post.status === "published" ? "bg-success-soft text-success" : post.status === "failed" || post.status === "partially_failed" ? "bg-danger-soft text-danger" : post.status === "scheduled" ? "bg-primary-soft text-primary" : "bg-warning-soft text-warning";
  return (
    <Link
      to="/posts/$postId"
      params={{ postId: post.id }}
      draggable={draggable}
      onDragStart={(e) => {
        e.dataTransfer.setData("text/plain", post.id);
        e.dataTransfer.effectAllowed = "move";
      }}
      title={`${post.title || post.content}`}
      className={cn("block truncate rounded px-1.5 py-0.5 text-xs font-medium", tone, draggable && "cursor-grab active:cursor-grabbing")}
    >
      {formatTime(at, zone)} {post.title || post.content || "Untitled"}
    </Link>
  );
}

export function CalendarPage() {
  const me = useMe();
  const { view, date } = useSearch({ from: "/app/calendar" });
  const navigate = useNavigate({ from: "/calendar" });
  const actions = usePostActions();
  const posts = useQuery(postsQuery({ status: CAL_STATUSES }));
  const [over, setOver] = useState<string>();
  const today = dayKey(new Date(), me.zone);
  const anchor = date ?? today;
  const canEdit = me.can("edit_posts");

  const byDay = useMemo(() => {
    const map = new Map<string, Post[]>();
    for (const p of posts.data ?? []) {
      const at = p.published_at ?? p.scheduled_at;
      if (!at) continue;
      const key = dayKey(at, me.zone);
      map.set(key, [...(map.get(key) ?? []), p]);
    }
    return map;
  }, [posts.data, me.zone]);

  const go = (patch: { view?: "month" | "week" | "list"; date?: string | undefined }) => void navigate({ search: (prev) => ({ ...prev, ...patch }), replace: true });
  const step = (dir: -1 | 1) => go({ date: view === "month" ? addMonths(anchor, dir) : view === "week" ? addDays(anchor, 7 * dir) : addMonths(anchor, dir) });

  /** Move a scheduled post to another day, keeping its time of day in the person's zone. */
  const dropOn = async (day: string, id: string) => {
    setOver(undefined);
    const post = posts.data?.find((p) => p.id === id);
    if (!post || post.status !== "scheduled" || !post.scheduled_at) return;
    const timeOfDay = instantToZoned(post.scheduled_at, me.zone).slice(11);
    const target = zonedToInstant(`${day}T${timeOfDay}`, me.zone);
    if (dayKey(post.scheduled_at, me.zone) === day) return;
    const from = await actions.reschedule(post, target);
    if (from) notifyWithUndo(`Moved to ${dayLabel(day, { weekday: "long", day: "numeric", month: "long" })}.`, async () => void (await actions.reschedule({ ...post, scheduled_at: target }, from)));
  };

  const title = view === "week" ? `${dayLabel(weekDays(anchor)[0]!, { day: "numeric", month: "short" })} – ${dayLabel(weekDays(anchor)[6]!, { day: "numeric", month: "short", year: "numeric" })}` : dayLabel(anchor, { month: "long", year: "numeric" });

  const cell = (day: string, tall: boolean) => {
    const items = byDay.get(day) ?? [];
    return (
      <div
        key={day}
        role="gridcell"
        onDragOver={(e) => {
          if (!canEdit) return;
          e.preventDefault();
          setOver(day);
        }}
        onDragLeave={() => setOver((o) => (o === day ? undefined : o))}
        onDrop={(e) => {
          e.preventDefault();
          void dropOn(day, e.dataTransfer.getData("text/plain"));
        }}
        className={cn("min-w-0 border-b border-r border-line p-1.5", tall ? "min-h-48" : "min-h-24", view === "month" && !sameMonth(day, anchor) && "bg-surface-2/60 text-muted", over === day && "bg-primary-soft")}
      >
        <p className={cn("mb-1 text-xs", day === today ? "inline-grid size-5 place-items-center rounded-full bg-primary font-semibold text-primary-fg" : "text-muted")}>
          <span className="sr-only">{dayLabel(day, { weekday: "long", month: "long" })} </span>
          {Number(day.slice(8))}
        </p>
        <div className="grid gap-1">
          {items.slice(0, tall ? 20 : 3).map((p) => (
            <Chip key={p.id} post={p} zone={me.zone} draggable={canEdit && p.status === "scheduled"} />
          ))}
          {!tall && items.length > 3 && <span className="px-1 text-xs text-muted">+{items.length - 3} more</span>}
        </div>
      </div>
    );
  };

  const days = view === "week" ? weekDays(anchor) : monthGrid(anchor);
  const weeks = Array.from({ length: days.length / 7 }, (_, i) => days.slice(i * 7, i * 7 + 7));
  const listItems = (posts.data ?? []).filter((p) => sameMonth(dayKey(p.published_at ?? p.scheduled_at ?? p.created_at, me.zone), anchor));

  return (
    <>
      <PageHeader
        title="Calendar"
        description={canEdit ? "Drag a scheduled post to another day to move it. Times stay the same." : "Scheduled and published posts by day."}
        actions={
          canEdit && (
            <Link to="/compose" search={{ draft: undefined }} className={buttonStyles()}>
              New post
            </Link>
          )
        }
      />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Button variant="secondary" size="icon" aria-label={`Previous ${view === "week" ? "week" : "month"}`} onClick={() => step(-1)}>
          <ChevronLeft aria-hidden />
        </Button>
        <Button variant="secondary" size="icon" aria-label={`Next ${view === "week" ? "week" : "month"}`} onClick={() => step(1)}>
          <ChevronRight aria-hidden />
        </Button>
        <Button variant="secondary" onClick={() => go({ date: undefined })}>
          Today
        </Button>
        <h2 className="mx-2 text-lg font-semibold" aria-live="polite">
          {title}
        </h2>
        <div role="tablist" aria-label="Calendar view" className="ml-auto flex gap-1 rounded-lg bg-surface-2 p-1 text-sm">
          {(["month", "week", "list"] as const).map((v) => (
            <button key={v} role="tab" type="button" aria-selected={view === v} onClick={() => go({ view: v })} className={cn("rounded-md px-3 py-1 font-medium capitalize", view === v ? "bg-surface shadow-card" : "text-muted")}>
              {v}
            </button>
          ))}
        </div>
      </div>

      {posts.isPending ? (
        <Skeleton className="h-[28rem]" />
      ) : posts.isError ? (
        <ErrorState message={posts.error.message} onRetry={() => void posts.refetch()} />
      ) : view === "list" ? (
        listItems.length === 0 ? (
          <EmptyState title="Nothing this month" icon={<CalendarDays className="size-8" />}>
            Posts you schedule or publish in {dayLabel(anchor, { month: "long", year: "numeric" })} appear here.
          </EmptyState>
        ) : (
          <Card className="px-5">
            <ul className="divide-y divide-line">
              {listItems.map((p) => (
                <PostRow key={p.id} post={p} zone={me.zone} />
              ))}
            </ul>
          </Card>
        )
      ) : (
        <Card className="overflow-x-auto">
          <div role="grid" aria-label={title} className="min-w-[44rem]">
            <div role="row" className="grid grid-cols-7 border-b border-line bg-surface-2 text-center text-xs font-medium text-muted">
              {WEEKDAYS.map((w) => (
                <div role="columnheader" key={w} className="py-2">
                  {w}
                </div>
              ))}
            </div>
            <div role="rowgroup">
              {weeks.map((week) => (
                <div role="row" key={week[0]} className="grid grid-cols-7 [&>*:last-child]:border-r-0">
                  {week.map((d) => cell(d, view === "week"))}
                </div>
              ))}
            </div>
          </div>
        </Card>
      )}
      {posts.data && view !== "list" && posts.data.length === 0 && <p className="mt-3 text-sm text-muted">Nothing is scheduled yet. Posts you schedule will show on the day they go out.</p>}
      <p className="mt-3 flex items-center gap-2 text-xs text-muted">
        <Badge tone="primary">Scheduled</Badge>
        <Badge tone="success">Published</Badge>
        <Badge tone="danger">Failed</Badge>
        <Badge tone="warning">Sending or needs a decision</Badge>
        Shown in your time zone ({me.zone}).
      </p>
    </>
  );
}
