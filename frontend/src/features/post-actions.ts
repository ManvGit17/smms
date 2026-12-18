import { useQueryClient } from "@tanstack/react-query";
import { api, unwrap } from "@/api/client";
import { keys, type Post } from "@/api/queries";
import { deferred, notify, notifyError } from "@/lib/toast";

/** Delete with Undo, instead of an "Are you sure?" box. The post disappears from every list
 *  at once; the real request is sent after the Undo window closes. */
export function useDeletePost() {
  const queryClient = useQueryClient();
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: keys.posts });
    void queryClient.invalidateQueries({ queryKey: keys.summary });
  };
  return (post: Post, after?: () => void) => {
    queryClient.setQueriesData<Post[]>({ queryKey: [...keys.posts, "list"] }, (old) => old?.filter((p) => p.id !== post.id));
    after?.();
    deferred(
      "Post deleted.",
      async () => {
        try {
          await unwrap(api.DELETE("/api/v1/posts/{post_id}", { params: { path: { post_id: post.id } } }));
        } catch (e) {
          notifyError(e, "We could not delete that post.");
        } finally {
          refresh();
        }
      },
      refresh,
    );
  };
}

export function usePostActions() {
  const queryClient = useQueryClient();
  const refresh = (post?: Post) => {
    if (post) queryClient.setQueryData(keys.post(post.id), post);
    void queryClient.invalidateQueries({ queryKey: keys.posts });
    void queryClient.invalidateQueries({ queryKey: keys.summary });
  };
  return {
    async publishNow(post: Post) {
      try {
        refresh(await unwrap(api.POST("/api/v1/posts/{post_id}/publish", { params: { path: { post_id: post.id } } })));
        notify("Sending your post now.");
      } catch (e) {
        notifyError(e);
      }
    },
    async retry(post: Post) {
      try {
        refresh(await unwrap(api.POST("/api/v1/posts/{post_id}/retry", { params: { path: { post_id: post.id } } })));
        notify("Trying again.");
      } catch (e) {
        notifyError(e);
      }
    },
    async resolve(post: Post, targetId: string, posted: boolean) {
      try {
        refresh(await unwrap(api.POST("/api/v1/posts/{post_id}/targets/{target_id}/resolve", { params: { path: { post_id: post.id, target_id: targetId } }, body: { posted } })));
        notify(posted ? "Marked as published." : "Sending it again.");
      } catch (e) {
        notifyError(e);
      }
    },
    /** Schedule or move a post. Throws the server's error so a dialog can show it by the field. */
    async schedule(post: Post, to: string): Promise<Post> {
      const saved = await unwrap(api.POST("/api/v1/posts/{post_id}/schedule", { params: { path: { post_id: post.id } }, body: { scheduled_at: to } }));
      refresh(saved);
      return saved;
    },
    /** Move a scheduled post (calendar drag), reporting failures as a toast. Returns the time it had. */
    async reschedule(post: Post, to: string): Promise<string | null | undefined> {
      const from = post.scheduled_at;
      try {
        await this.schedule(post, to);
        return from;
      } catch (e) {
        notifyError(e);
        return undefined;
      }
    },
  };
}
