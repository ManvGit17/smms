import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { FileText, Pencil, PenSquare, Send, Trash2 } from "lucide-react";
import { postsQuery } from "@/api/queries";
import { PostRow } from "@/components/post-card";
import { Button, buttonStyles } from "@/components/ui/button";
import { Card, EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui/feedback";
import { useDeletePost, usePostActions } from "@/features/post-actions";
import { useMe } from "@/lib/auth";

export function DraftsPage() {
  const me = useMe();
  const drafts = useQuery(postsQuery({ status: ["draft"] }));
  const del = useDeletePost();
  const actions = usePostActions();
  const canEdit = me.can("edit_posts");
  const newPost = canEdit && (
    <Link to="/compose" search={{ draft: undefined }} className={buttonStyles()}>
      <PenSquare aria-hidden /> New post
    </Link>
  );
  return (
    <>
      <PageHeader title="Drafts" description="Posts you started but have not scheduled or sent." actions={newPost} />
      {drafts.isPending ? (
        <Card className="grid gap-3 p-5">
          <Skeleton className="h-14" />
          <Skeleton className="h-14" />
          <Skeleton className="h-14" />
        </Card>
      ) : drafts.isError ? (
        <ErrorState message={drafts.error.message} onRetry={() => void drafts.refetch()} />
      ) : drafts.data.length === 0 ? (
        <EmptyState title="No drafts" icon={<FileText className="size-8" />} action={newPost || undefined}>
          Drafts are saved automatically while you write, so you will find unfinished posts here.
        </EmptyState>
      ) : (
        <Card className="px-5">
          <ul className="divide-y divide-line">
            {drafts.data.map((p) => (
              <PostRow
                key={p.id}
                post={p}
                zone={me.zone}
                actions={
                  canEdit && (
                    <div className="flex items-center gap-1">
                      <Link to="/compose" search={{ draft: p.id }} className={buttonStyles({ variant: "ghost", size: "icon" })} aria-label="Edit draft">
                        <Pencil aria-hidden />
                      </Link>
                      <Button variant="ghost" size="icon" aria-label="Publish now" disabled={p.targets.length === 0 || (!p.content && p.media.length === 0)} onClick={() => void actions.publishNow(p)}>
                        <Send aria-hidden />
                      </Button>
                      <Button variant="ghost" size="icon" aria-label="Delete draft" onClick={() => del(p)}>
                        <Trash2 aria-hidden />
                      </Button>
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
