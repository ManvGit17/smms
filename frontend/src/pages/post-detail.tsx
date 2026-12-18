import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "@tanstack/react-router";
import { CalendarClock, Pencil, RotateCw, Send, Trash2 } from "lucide-react";
import { useState } from "react";
import { ApiError } from "@/api/client";
import { postQuery, type Post, type Target } from "@/api/queries";
import { PostStatusBadge, TargetStatusBadge } from "@/components/post-status";
import { Button, buttonStyles } from "@/components/ui/button";
import { Card, ErrorState, PageHeader, Skeleton } from "@/components/ui/feedback";
import { Field, Input } from "@/components/ui/form";
import { Dialog } from "@/components/ui/overlay";
import { useDeletePost, usePostActions } from "@/features/post-actions";
import { useMe } from "@/lib/auth";
import { formatDateTime, instantToZoned, relativeFromNow, zonedToInstant } from "@/lib/format";
import { rulesFor } from "@/lib/platforms";

function ScheduleDialog({ post, open, onOpenChange }: { post: Post; open: boolean; onOpenChange: (o: boolean) => void }) {
  const me = useMe();
  const actions = usePostActions();
  const [when, setWhen] = useState(() => instantToZoned(post.scheduled_at ?? new Date(Date.now() + 3600_000).toISOString(), me.zone));
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={post.status === "scheduled" ? "Change the time" : "Schedule this post"}
      description={`Times are in your time zone (${me.zone}).`}
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            loading={busy}
            onClick={async () => {
              setBusy(true);
              setError(undefined);
              const iso = zonedToInstant(when, me.zone);
              try {
                await actions.schedule(post, iso);
                onOpenChange(false);
              } catch (e) {
                setError(e instanceof ApiError ? (e.fieldMessage("scheduled_at") ?? e.message) : "Something went wrong.");
              } finally {
                setBusy(false);
              }
            }}
          >
            Schedule
          </Button>
        </>
      }
    >
      <Field label="Date and time" error={error}>
        {(p) => <Input {...p} type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} />}
      </Field>
    </Dialog>
  );
}

function TargetRow({ post, target, canEdit }: { post: Post; target: Target; canEdit: boolean }) {
  const me = useMe();
  const actions = usePostActions();
  const [asking, setAsking] = useState(false);
  return (
    <li className="grid gap-1 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{rulesFor(target.platform).name}</span>
        <span className="text-sm text-muted">{target.display_name}</span>
        <span className="ml-auto">
          <TargetStatusBadge status={target.status} />
        </span>
      </div>
      {target.error && target.status !== "published" && <p className="text-sm text-danger">{target.error}</p>}
      {target.status === "waiting" && target.next_attempt_at && (
        <p className="text-sm text-muted">
          Trying again {relativeFromNow(target.next_attempt_at)} ({formatDateTime(target.next_attempt_at, me.zone)}).
        </p>
      )}
      {target.attempt_count > 0 && <p className="text-xs text-muted">Attempts: {target.attempt_count}</p>}
      {target.platform_url && (
        <p className="text-xs">
          <a href={target.platform_url} target="_blank" rel="noreferrer" className="text-primary underline underline-offset-2">
            View on platform
          </a>
        </p>
      )}
      {target.status === "needs_review" && canEdit && (
        <>
          <p className="text-sm">We could not tell whether this one went out. Please check the account, then tell us.</p>
          <div>
            <Button size="sm" variant="secondary" onClick={() => setAsking(true)}>
              Decide
            </Button>
          </div>
          <Dialog
            open={asking}
            onOpenChange={setAsking}
            title="Did this post go out?"
            description="Look at the account itself. If it is there, mark it as published. If it is not, we will send it again."
            footer={
              <>
                <Button
                  variant="secondary"
                  onClick={async () => {
                    await actions.resolve(post, target.id, false);
                    setAsking(false);
                  }}
                >
                  No, send it again
                </Button>
                <Button
                  onClick={async () => {
                    await actions.resolve(post, target.id, true);
                    setAsking(false);
                  }}
                >
                  Yes, it is there
                </Button>
              </>
            }
          />
        </>
      )}
    </li>
  );
}

export function PostDetailPage() {
  const { postId } = useParams({ from: "/app/posts/$postId" });
  const me = useMe();
  const navigate = useNavigate();
  const post = useQuery(postQuery(postId));
  const actions = usePostActions();
  const del = useDeletePost();
  const [scheduling, setScheduling] = useState(false);

  if (post.isPending) return <Skeleton className="h-72" />;
  if (post.isError) {
    const gone = post.error instanceof ApiError && post.error.status === 404;
    return <ErrorState title={gone ? "That post does not exist" : undefined} message={post.error.message} onRetry={gone ? undefined : () => void post.refetch()} />;
  }
  const p = post.data;
  const canEdit = me.can("edit_posts");
  const editable = p.status === "draft" || p.status === "scheduled";
  const canSend = editable && p.targets.length > 0 && (p.content.trim() !== "" || p.media.length > 0);

  return (
    <>
      <PageHeader
        title={p.title || "Post"}
        description={p.scheduled_at && p.status === "scheduled" ? `Goes out ${formatDateTime(p.scheduled_at, me.zone)}` : p.published_at ? `Published ${formatDateTime(p.published_at, me.zone)}` : undefined}
        actions={<PostStatusBadge status={p.status} />}
      />

      {canEdit && (
        <div className="mb-6 flex flex-wrap gap-2">
          {editable && (
            <Link to="/compose" search={{ draft: p.id }} className={buttonStyles({ variant: "secondary" })}>
              <Pencil aria-hidden /> Edit
            </Link>
          )}
          {editable && (
            <Button variant="secondary" disabled={!canSend} onClick={() => setScheduling(true)}>
              <CalendarClock aria-hidden /> {p.status === "scheduled" ? "Change the time" : "Schedule"}
            </Button>
          )}
          {editable && (
            <Button disabled={!canSend} onClick={() => void actions.publishNow(p)}>
              <Send aria-hidden /> Publish now
            </Button>
          )}
          {(p.status === "failed" || p.status === "partially_failed") && (
            <Button onClick={() => void actions.retry(p)}>
              <RotateCw aria-hidden /> Try again
            </Button>
          )}
          {editable && (
            <Button variant="ghost" onClick={() => del(p, () => void navigate({ to: p.status === "draft" ? "/drafts" : "/queue", search: p.status === "draft" ? undefined : { status: "all", account: undefined, from: undefined, to: undefined } }))}>
              <Trash2 aria-hidden /> Delete
            </Button>
          )}
        </div>
      )}

      {p.message && p.status !== "published" && (
        <p role="alert" className="mb-4 rounded-md bg-danger-soft px-3 py-2 text-sm text-danger">
          {p.message}
        </p>
      )}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Card className="p-5">
          <h2 className="mb-2 text-sm font-semibold text-muted">Text</h2>
          <p className="whitespace-pre-wrap break-words">{p.content || <span className="text-muted">No text.</span>}</p>
          {p.media.length > 0 && (
            <ul className="mt-4 grid grid-cols-3 gap-2">
              {p.media.map((m) => (
                <li key={m.id} className="overflow-hidden rounded-md border border-line bg-surface-2">
                  {m.mime.startsWith("image/") ? <img src={m.url} alt={m.filename} className="aspect-square w-full object-cover" /> : <video src={m.url} controls className="aspect-square w-full object-cover" />}
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card className="p-5">
          <h2 className="mb-1 text-sm font-semibold text-muted">Where it goes</h2>
          {p.targets.length === 0 ? (
            <p className="text-sm text-muted">No accounts chosen yet.</p>
          ) : (
            <ul className="divide-y divide-line">
              {p.targets.map((t) => (
                <TargetRow key={t.id} post={p} target={t} canEdit={canEdit} />
              ))}
            </ul>
          )}
        </Card>
      </div>
      {scheduling && <ScheduleDialog post={p} open onOpenChange={setScheduling} />}
    </>
  );
}
